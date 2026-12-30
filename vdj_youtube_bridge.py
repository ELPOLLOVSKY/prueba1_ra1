#!/usr/bin/env python3
"""
vdj_youtube_bridge.py
=====================

Buscador, descargador en cola y analizador de BPM de YouTube.

Descarga pistas en MP3 de 320 kbps a una carpeta local para mezclarlas en
VirtualDJ 8. La lista "Listas para mezclar" permite arrastrar cada pista
directamente a un deck de VirtualDJ como archivo local.

Requisitos:
    - Python 3.10 o superior en Windows 11.
    - Dependencias de requirements.txt.
    - ffmpeg.exe y ffprobe.exe junto a este script, o disponibles en el PATH.

Todas las operaciones de red, descarga, conversión y análisis de BPM se
ejecutan en hilos QThread separados para que la interfaz no se congele.
"""

from __future__ import annotations

import glob
import json
import os
import re
import shutil
import sys
import time
import traceback
import urllib.parse
from collections import deque
from dataclasses import dataclass
from itertools import count
from typing import Optional

import yt_dlp
from PyQt6.QtCore import QMimeData, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


# ---------------------------------------------------------------------------
# Constantes de configuración
# ---------------------------------------------------------------------------

# Carpeta donde vive este script. config.json, ffmpeg.exe y error.log se buscan aquí.
APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
LOG_PATH = os.path.join(APP_DIR, "error.log")

# Carpeta que se crea junto al script para guardar las pistas por defecto.
DEFAULT_TRACKS_DIR = os.path.join(APP_DIR, "pistas")

# Subcarpetas dentro de la carpeta de descargas.
CURRENT_SESSION_DIR_NAME = "Sesion_actual"
SAVED_SESSIONS_DIR_NAME = "Sesiones_guardadas"

# Máximo de descargas simultáneas en la cola.
MAX_PARALLEL_DOWNLOADS = 2

# Resultados que trae yt-dlp de la búsqueda y máximo que se muestran.
SEARCH_POOL_SIZE = 15
# En búsqueda por artista se piden más resultados para encontrar sus canciones.
SEARCH_POOL_SIZE_ARTIST = 30
# Filtros de orden de YouTube (códigos sp de la página de resultados).
# Duración máxima de una canción cuando está activo "Sin mix ni largos".
MAX_SONG_SECONDS = 10 * 60
# Clientes de YouTube que se prueban si la descarga responde 403 (None = cliente por defecto).
YOUTUBE_CLIENT_ATTEMPTS = [None, ["android"], ["ios"], ["mweb"]]
SORT_PARAMS = {"date": "CAI%3D", "views": "CAM%3D"}
MAX_SHOWN_RESULTS = 8

# Dominios aceptados para tratar el texto como enlace directo.
ALLOWED_LINK_HOSTS = ("youtube.com", "youtu.be")

# Términos que se penalizan (van al final) cuando el filtro anti-videoclips está activo.
EXCLUDED_TERMS = (
    "official video",
    "music video",
    "videoclip",
    "video oficial",
    "m/v",
    "en vivo",
    "live",
    "concert",
    "concierto",
)

# Términos que priorizan un resultado y disparan la etiqueta [AUDIO / TOPIC].
PRIORITY_TERMS = ("audio", "official audio", "lyrics", "letra", "audio oficial")

# Sufijos basura que se eliminan de los títulos cuando aparecen entre paréntesis o corchetes.
JUNK_TERMS = (
    "official audio",
    "audio oficial",
    "official video",
    "video oficial",
    "music video",
    "videoclip",
    "lyrics",
    "lyric",
    "letra",
    "topic",
    "hd",
    "hq",
    "4k",
    "visualizer",
    "m/v",
)

# Nombres reservados por Windows que no pueden usarse como nombre de archivo.
RESERVED_WINDOWS_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{number}" for number in range(1, 10)),
    *(f"LPT{number}" for number in range(1, 10)),
}


# ---------------------------------------------------------------------------
# Expresiones regulares y utilidades de texto
# ---------------------------------------------------------------------------

def _term_pattern(term: str) -> str:
    """Convierte un término en un patrón con bordes de palabra y espacios flexibles.

    Así "live" no coincide dentro de "deliver" y "official audio" acepta
    cualquier cantidad de espacios entre sus palabras.
    """
    return r"(?<!\w)" + re.escape(term).replace(r"\ ", r"\s+") + r"(?!\w)"


def _any_term_regex(terms: tuple[str, ...]) -> re.Pattern[str]:
    """Compila una expresión que coincide con cualquiera de los términos, sin distinguir mayúsculas."""
    return re.compile("|".join(_term_pattern(term) for term in terms), re.IGNORECASE)


EXCLUDED_RE = _any_term_regex(EXCLUDED_TERMS)
PRIORITY_RE = _any_term_regex(PRIORITY_TERMS)
MIX_RE = _any_term_regex(("mix", "mixes", "playlist", "lista de reproducción"))
KARAOKE_RE = _any_term_regex(("karaoke", "instrumental", "sin voz", "backing track"))
JUNK_BRACKET_RE = re.compile(
    r"[\(\[][^\(\)\[\]]*(?:"
    + "|".join(_term_pattern(term) for term in JUNK_TERMS)
    + r")[^\(\)\[\]]*[\)\]]",
    re.IGNORECASE,
)
TOPIC_SUFFIX_RE = re.compile(r"\s*-\s*Topic\s*$", re.IGNORECASE)
INVALID_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def clean_title(raw: str) -> str:
    """Quita sufijos basura como (Official Audio), [Lyrics], (Topic) o [HD] del título."""
    text = raw or ""
    while True:
        new_text = JUNK_BRACKET_RE.sub(" ", text)
        if new_text == text:
            break
        text = new_text
    text = re.sub(r"\s+", " ", text).strip(" -_.")
    return text or "Sin título"


def safe_filename(raw: str, max_length: int = 180) -> str:
    """Devuelve un nombre de archivo válido para Windows, sin el extensión."""
    name = INVALID_FILENAME_CHARS_RE.sub("", clean_title(raw))
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    if not name:
        name = "pista"
    if name.split(".")[0].upper() in RESERVED_WINDOWS_NAMES:
        name = "_" + name
    return name[:max_length].rstrip(". ")


def clean_channel(raw: str) -> str:
    """Quita el sufijo '- Topic' que YouTube añade a los canales de artista."""
    text = TOPIC_SUFFIX_RE.sub("", raw or "").strip()
    return text or "Desconocido"


def format_duration(seconds) -> str:
    """Formatea segundos como MM:SS."""
    if not seconds:
        return "--:--"
    total = int(seconds)
    return f"{total // 60:02d}:{total % 60:02d}"


def is_youtube_link(text: str) -> bool:
    """Indica si el texto es un enlace http(s) a YouTube."""
    lowered = text.lower()
    return lowered.startswith(("http://", "https://")) and any(
        host in lowered for host in ALLOWED_LINK_HOSTS
    )


# ---------------------------------------------------------------------------
# Configuración persistente (config.json junto al script)
# ---------------------------------------------------------------------------

def load_config() -> dict:
    """Carga config.json. Si no existe o está dañado, devuelve un diccionario vacío."""
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_config(data: dict) -> None:
    """Guarda config.json junto al script."""
    with open(CONFIG_PATH, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)


def find_bundled_ffmpeg() -> Optional[str]:
    """Devuelve la ruta de ffmpeg junto al script, o None para usar el PATH del sistema."""
    for name in ("ffmpeg.exe", "ffmpeg"):
        candidate = os.path.join(APP_DIR, name)
        if os.path.isfile(candidate):
            return candidate
    return None


def ensure_default_tracks_dir() -> str:
    """Crea la carpeta 'pistas' junto al script si no existe y la devuelve."""
    os.makedirs(DEFAULT_TRACKS_DIR, exist_ok=True)
    return DEFAULT_TRACKS_DIR


def ensure_session_dir(root_dir: str) -> str:
    """Crea 'Sesion_actual' y 'Sesiones_guardadas' dentro de la carpeta de descargas.

    Devuelve la ruta de 'Sesion_actual', donde se guardan las descargas de esta sesión.
    """
    session_dir = os.path.join(root_dir, CURRENT_SESSION_DIR_NAME)
    os.makedirs(session_dir, exist_ok=True)
    os.makedirs(os.path.join(root_dir, SAVED_SESSIONS_DIR_NAME), exist_ok=True)
    return session_dir


def log_message(text: str) -> None:
    """Escribe un mensaje en error.log. Nunca lanza excepciones.

    Se usa en lugar de print(), porque al ejecutar con pythonw no hay consola
    y los errores se perderían.
    """
    try:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(f"[{stamp}] {text}\n")
    except OSError:
        pass


def report_uncaught_exception(exc_type, exc_value, exc_traceback) -> None:
    """Captura errores no controlados: los guarda en error.log y muestra un aviso.

    PyQt6 cierra la aplicación sin aviso cuando una excepción escapa de un
    slot o de un evento de la interfaz. Con este gancho la app sigue viva.
    """
    details = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
    log_message("Error no controlado:\n" + details)
    try:
        QMessageBox.critical(
            None,
            "Error inesperado",
            f"{exc_value}\n\nLos detalles se guardaron en error.log junto al programa.",
        )
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Procesamiento de metadatos y filtro anti-videoclips
# ---------------------------------------------------------------------------

def build_video_url(info: dict) -> Optional[str]:
    """Obtiene una URL de video a partir de un resultado de yt-dlp (plano o completo)."""
    if info.get("webpage_url"):
        return info["webpage_url"]
    raw = info.get("url") or ""
    if raw.startswith("http"):
        return raw
    video_id = info.get("id") or raw
    return f"https://www.youtube.com/watch?v={video_id}" if video_id else None


def entry_to_result(info: dict) -> Optional[dict]:
    """Convierte un resultado de yt-dlp en el diccionario que usa la interfaz.

    'is_mix' marca mixes y listas de reproducción, que YouTube muestra como resultados.
    """
    url = build_video_url(info)
    if not url:
        return None
    raw_channel = info.get("channel") or info.get("uploader") or info.get("artist") or ""
    title = info.get("title") or "Sin título"
    is_mix = (
        info.get("_type") == "playlist"
        or str(info.get("id") or "").startswith("RD")
        or "list=" in url
        or MIX_RE.search(title) is not None
    )
    return {
        "title": title,
        "channel_raw": raw_channel,
        "channel": clean_channel(raw_channel),
        "duration": info.get("duration"),
        "url": url,
        "priority": False,
        "is_mix": is_mix,
    }


def apply_audio_filter(results: list[dict]) -> list[dict]:
    """Ordena resultados: prioritarios primero, neutros después y videoclips al final.

    Marca cada resultado con 'priority' si su canal termina en '- Topic' o
    su título contiene un término de audio.
    """
    preferred: list[dict] = []
    neutral: list[dict] = []
    penalized: list[dict] = []
    for result in results:
        is_topic = TOPIC_SUFFIX_RE.search(result["channel_raw"] or "") is not None
        result["priority"] = is_topic or PRIORITY_RE.search(result["title"]) is not None
        if EXCLUDED_RE.search(result["title"]):
            penalized.append(result)
        elif result["priority"]:
            preferred.append(result)
        else:
            neutral.append(result)
    return preferred + neutral + penalized


def is_ffmpeg_missing(exc: Exception) -> bool:
    """Indica si falta FFmpeg: cambiar de cliente no lo soluciona."""
    lowered = str(exc).lower()
    return ("ffmpeg" in lowered or "ffprobe" in lowered) and "not found" in lowered


def is_http_403(exc: Exception) -> bool:
    """Indica si el error corresponde a un 403 (acceso denegado) de YouTube."""
    text = str(exc)
    return "403" in text or "Forbidden" in text


def describe_error(exc: Exception) -> str:
    """Convierte una excepción de descarga en un mensaje claro para el estado."""
    text = str(exc)
    lowered = text.lower()
    if "ffmpeg" in lowered and "not found" in lowered:
        return (
            "FFmpeg no encontrado. Copia ffmpeg.exe y ffprobe.exe junto a este script "
            "o agrégalos al PATH de Windows."
        )
    if "ffprobe" in lowered and "not found" in lowered:
        return "ffprobe no encontrado. Copia ffprobe.exe junto a este script o agrégalo al PATH."
    if is_http_403(exc):
        return (
            "HTTP 403 de YouTube: bloqueó la descarga aun con otros clientes. "
            "Actualiza yt-dlp (py -3.11 -m pip install -U yt-dlp) o instala Deno y reintenta."
        )
    return text.replace("ERROR: ", "").strip() or exc.__class__.__name__


# ---------------------------------------------------------------------------
# Hilos de trabajo (QThread)
# ---------------------------------------------------------------------------

class DownloadCancelledError(Exception):
    """Se lanza desde los hooks de yt-dlp para detener una descarga en curso."""


class SearchWorker(QThread):
    """Ejecuta la búsqueda o la lectura de metadatos de un enlace fuera del hilo de la interfaz."""

    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, text: str, is_link: bool, options: dict, parent=None):
        super().__init__(parent)
        self.text = text
        self.is_link = is_link
        self.audio_only = options.get("audio_only", True)
        self.karaoke = options.get("karaoke", False)
        self.artist_mode = options.get("artist_mode", False)
        self.sort = options.get("sort", "relevance")
        self.songs_only = options.get("songs_only", True)

    def run(self) -> None:
        try:
            results = self._read_link() if self.is_link else self._search_text()
            self.succeeded.emit(results)
        except Exception as exc:  # Cualquier error de red o de yt-dlp llega a la interfaz.
            self.failed.emit(f"No se pudo completar la búsqueda: {exc}")

    def _read_link(self) -> list[dict]:
        """Obtiene los metadatos de un enlace directo sin descargar el video."""
        options = {"quiet": True, "no_warnings": True, "noplaylist": True}
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(self.text, download=False)
        if not info:
            return []
        if "entries" in info:
            entries = [entry for entry in (info.get("entries") or []) if entry]
            info = entries[0] if entries else None
            if info is None:
                return []
        result = entry_to_result(info)
        return [result] if result else []

    def _search_text(self) -> list[dict]:
        """Busca según el texto, el orden elegido y los filtros activos."""
        query = self.text
        if self.karaoke and "karaoke" not in query.lower():
            query = f"{query} karaoke"
        if self.audio_only and "audio" not in query.lower():
            query = f"{query} audio"

        options = {"quiet": True, "no_warnings": True, "extract_flat": True}
        if self.sort == "relevance":
            pool = SEARCH_POOL_SIZE_ARTIST if self.artist_mode else SEARCH_POOL_SIZE
            target = f"ytsearch{pool}:{query}"
        else:
            # Página de resultados de YouTube con el filtro de orden elegido.
            encoded = urllib.parse.quote_plus(query)
            target = f"https://www.youtube.com/results?search_query={encoded}&sp={SORT_PARAMS[self.sort]}"

        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(target, download=False)
        raw_entries = [entry for entry in ((info or {}).get("entries") or []) if entry]
        results = [result for result in (entry_to_result(e) for e in raw_entries) if result]
        if self.songs_only:
            results = [
                r for r in results
                if not r["is_mix"] and not (r["duration"] and r["duration"] > MAX_SONG_SECONDS)
            ]
        if self.audio_only:
            results = apply_audio_filter(results)
        return self._rank(results)[:MAX_SHOWN_RESULTS]

    def _rank(self, results: list[dict]) -> list[dict]:
        """Reordena manteniendo el orden de YouTube dentro de cada grupo.

        Videoclips al final; luego resultados de karaoke o del artista buscado.
        En orden 'Relevancia' también se respetan las etiquetas AUDIO / TOPIC.
        """
        wanted_artist = self.text.lower()

        def sort_key(result: dict) -> tuple:
            title = result["title"]
            penalized = self.audio_only and EXCLUDED_RE.search(title) is not None
            artist_hit = self.artist_mode and wanted_artist in (result["channel_raw"] or "").lower()
            karaoke_hit = self.karaoke and KARAOKE_RE.search(title) is not None
            priority_hit = self.sort == "relevance" and result.get("priority", False)
            return (penalized, not artist_hit, not karaoke_hit, not priority_hit)

        return sorted(results, key=sort_key)


class DownloadWorker(QThread):
    """Descarga una pista, la convierte a MP3 de 320 kbps y reporta su estado."""

    status_changed = pyqtSignal(str, str)   # item_id, texto de estado
    succeeded = pyqtSignal(str, str, str)   # item_id, ruta del MP3, nota ("" si es nueva)
    failed = pyqtSignal(str, str)           # item_id, mensaje de error

    def __init__(
        self,
        item_id: str,
        url: str,
        base_name: str,
        download_dir: str,
        ffmpeg_path: Optional[str],
        parent=None,
        codec: str = "mp3",
    ):
        super().__init__(parent)
        self.codec = codec
        self.extension = "." + codec
        self.item_id = item_id
        self.url = url
        self.base_name = base_name
        self.download_dir = download_dir
        self.ffmpeg_path = ffmpeg_path
        self._cancel_requested = False
        self._started_at = 0.0
        self._last_status = ""

    @property
    def target_path(self) -> str:
        """Ruta final esperada del archivo (MP3 o WAV)."""
        return os.path.join(self.download_dir, self.base_name + self.extension)

    def request_cancel(self) -> None:
        """Pide detener la descarga en el siguiente aviso de progreso."""
        self._cancel_requested = True

    def run(self) -> None:
        target = self.target_path
        # Si el archivo ya existe en la carpeta, no se vuelve a descargar.
        if os.path.isfile(target):
            self.succeeded.emit(self.item_id, target, "ya existía en la carpeta")
            return

        self._started_at = time.time()
        last_error: Optional[Exception] = None
        for attempt, clients in enumerate(YOUTUBE_CLIENT_ATTEMPTS):
            if attempt > 0:
                self._emit_status(
                    f"Reintentando con otro cliente de YouTube ({attempt}/{len(YOUTUBE_CLIENT_ATTEMPTS) - 1})..."
                )
            try:
                with yt_dlp.YoutubeDL(self._build_options(clients)) as ydl:
                    ydl.download([self.url])
                if not os.path.isfile(target):
                    raise RuntimeError("La conversión terminó pero no se encontró el archivo esperado.")
                self.succeeded.emit(self.item_id, target, "")
                return
            except Exception as exc:
                self._remove_intermediate_files()
                last_error = exc
                if self._cancel_requested or is_ffmpeg_missing(exc):
                    break
                # Cualquier otro fallo prueba el siguiente cliente de YouTube de respaldo.

        if self._cancel_requested:
            self.failed.emit(self.item_id, "Cancelada")
        else:
            self.failed.emit(self.item_id, describe_error(last_error) if last_error else "Error desconocido")

    def _build_options(self, clients: Optional[list[str]]) -> dict:
        """Opciones de yt-dlp para un intento. 'clients' cambia el cliente de YouTube usado."""
        options = {
            "format": "bestaudio/best",
            "outtmpl": os.path.join(self.download_dir, self.base_name + ".%(ext)s"),
            "postprocessors": [self._postprocessor_options()],
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "retries": 3,
            "progress_hooks": [self._on_progress],
            "postprocessor_hooks": [self._on_postprocess],
        }
        if clients:
            options["extractor_args"] = {"youtube": {"player_client": clients}}
        if self.ffmpeg_path:
            options["ffmpeg_location"] = self.ffmpeg_path
        return options

    def _postprocessor_options(self) -> dict:
        """Opciones de conversión: MP3 a 320 kbps, o WAV sin pérdida."""
        options = {"key": "FFmpegExtractAudio", "preferredcodec": self.codec}
        if self.codec == "mp3":
            options["preferredquality"] = "320"
        return options

    def _check_cancel(self) -> None:
        if self._cancel_requested:
            raise DownloadCancelledError("cancelada por el usuario")

    def _emit_status(self, text: str) -> None:
        if text != self._last_status:
            self._last_status = text
            self.status_changed.emit(self.item_id, text)

    def _on_progress(self, status: dict) -> None:
        """Hook de yt-dlp para el progreso de la descarga."""
        self._check_cancel()
        state = status.get("status")
        if state == "downloading":
            percent = (status.get("_percent_str") or "").strip()
            self._emit_status(f"Descargando... {percent}".rstrip())
        elif state == "finished":
            self._emit_status("Descarga completa, preparando conversión...")

    def _on_postprocess(self, status: dict) -> None:
        """Hook de yt-dlp para las etapas de postprocesado (conversión a MP3)."""
        self._check_cancel()
        if status.get("postprocessor") == "ExtractAudio" and status.get("status") == "started":
            label = "320kbps" if self.codec == "mp3" else "WAV"
            self._emit_status(f"Convirtiendo a {label}...")

    def _remove_intermediate_files(self) -> None:
        """Borra restos de una descarga fallida o cancelada (sin tocar MP3 ni archivos antiguos)."""
        pattern = os.path.join(glob.escape(self.download_dir), glob.escape(self.base_name) + ".*")
        for path in glob.glob(pattern):
            if path.lower().endswith(self.extension):
                continue
            try:
                if os.path.getmtime(path) >= self._started_at - 1:
                    os.remove(path)
            except OSError:
                pass


class BpmWorker(QThread):
    """Calcula el BPM de 45 segundos centrales de una pista."""

    finished_analysis = pyqtSignal(str, object)  # ruta, BPM (float) o None si falla

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path

    def run(self) -> None:
        self.finished_analysis.emit(self.path, analyze_bpm(self.path))


def analyze_bpm(path: str) -> Optional[float]:
    """Estima el BPM con librosa. Devuelve None si el análisis falla; nunca lanza excepciones."""
    try:
        import librosa
        import numpy as np  # noqa: F401  (librosa depende de numpy; se importa para validar el entorno)

        sample_rate = 22050
        samples, sample_rate = librosa.load(
            path, sr=sample_rate, mono=True, offset=15.0, duration=45.0
        )
        # Si la pista dura menos de 20 segundos, el desplazamiento deja el audio casi vacío.
        if samples.size < sample_rate * 5:
            samples, sample_rate = librosa.load(
                path, sr=sample_rate, mono=True, offset=0.0, duration=45.0
            )
        if samples.size == 0:
            return None
        tempo, _beats = librosa.beat.beat_track(y=samples, sr=sample_rate)
        bpm = float(tempo.item()) if hasattr(tempo, "item") else float(tempo)
        if bpm <= 0 or bpm != bpm:  # bpm != bpm detecta NaN
            return None
        return round(bpm, 1)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Widgets personalizados
# ---------------------------------------------------------------------------

class ReadyTracksList(QListWidget):
    """Lista de pistas listas. Cada fila se arrastra como archivo local hacia VirtualDJ 8."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSpacing(2)

    def mimeData(self, items):  # noqa: N802  (firma de Qt)
        """Devuelve las rutas locales de las filas arrastradas como URLs de archivo."""
        mime = QMimeData()
        urls = []
        for item in items:
            path = item.data(Qt.ItemDataRole.UserRole)
            if path and os.path.isfile(path):
                urls.append(QUrl.fromLocalFile(path))
        mime.setUrls(urls)
        return mime


@dataclass
class QueueItem:
    """Una pista en la cola de descargas."""

    item_id: str
    title: str
    url: str
    priority: bool
    path: str = ""
    status: str = "En espera"


# ---------------------------------------------------------------------------
# Ventana principal
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    """Ventana principal: búsqueda, cola de descargas, listas para mezclar y gestión de sesión."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("VDJ YouTube Bridge")
        self.resize(560, 700)

        self.config = load_config()
        # Carpeta guardada por el usuario o, si no hay, la carpeta 'pistas' junto al script.
        self.download_dir: str = self._saved_download_dir() or ensure_default_tracks_dir()
        self.ffmpeg_path: Optional[str] = find_bundled_ffmpeg()

        # Solo MP3 descargados durante esta sesión (lo que se purga al salir).
        self.session_files: set[str] = set()
        self.queue_items: dict[str, QueueItem] = {}
        self.queue_status_cells: dict[str, QTableWidgetItem] = {}
        self.pending: deque[str] = deque()
        self.active_downloads: dict[str, DownloadWorker] = {}
        self.bpm_workers: set[BpmWorker] = set()
        self.ready_widgets: dict[str, tuple[QListWidgetItem, QLabel]] = {}
        self.search_results: list[dict] = []
        self.search_worker: Optional[SearchWorker] = None
        self._id_counter = count(1)

        self.session_dir: str = ensure_session_dir(self.download_dir)
        self._build_ui()
        self.path_edit.setText(self.download_dir)
        self._load_current_session_files()

        if self.ffmpeg_path is None:
            self.statusBar().showMessage(
                "ffmpeg.exe no está junto al script; se usará el PATH del sistema."
            )

    # ----- Construcción de la interfaz -------------------------------------

    def _build_ui(self) -> None:
        """Construye una interfaz compacta, pensada para ventanas angostas."""
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(4)

        # Fila 1: carpeta y formato.
        folder_row = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        self.path_edit.setPlaceholderText("Sin carpeta configurada")
        self.format_combo = QComboBox()
        self.format_combo.addItems(["MP3 320 kbps", "WAV"])
        self.format_combo.setCurrentIndex(1 if self.config.get("audio_format") == "wav" else 0)
        self.format_combo.currentIndexChanged.connect(self._on_format_changed)
        change_button = QPushButton("Carpeta...")
        change_button.clicked.connect(self._choose_download_dir)
        open_button = QPushButton("Abrir")
        open_button.clicked.connect(self.open_download_dir)
        folder_row.addWidget(self.path_edit, 1)
        folder_row.addWidget(self.format_combo)
        folder_row.addWidget(change_button)
        folder_row.addWidget(open_button)
        root.addLayout(folder_row)

        # Fila 2: búsqueda.
        search_row = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Canción, artista o enlace de YouTube")
        self.search_edit.returnPressed.connect(self.start_search)
        self.search_button = QPushButton("Buscar")
        self.search_button.clicked.connect(self.start_search)
        search_row.addWidget(self.search_edit, 1)
        search_row.addWidget(self.search_button)
        root.addLayout(search_row)

        # Fila 3: modo, orden y filtros.
        options_row = QHBoxLayout()
        self.mode_combo = QComboBox()
        self.mode_combo.addItems(["Por canción", "Por artista"])
        self.sort_combo = QComboBox()
        self.sort_combo.addItems(["Relevancia", "Más nuevos", "Más vistos"])
        self.audio_only_check = QCheckBox("Solo audio")
        self.audio_only_check.setChecked(True)
        self.karaoke_check = QCheckBox("Karaoke / sin voz")
        self.songs_only_check = QCheckBox("Sin mix ni largos")
        self.songs_only_check.setChecked(True)
        options_row.addWidget(self.mode_combo)
        options_row.addWidget(self.sort_combo)
        options_row.addWidget(self.audio_only_check)
        options_row.addWidget(self.karaoke_check)
        options_row.addWidget(self.songs_only_check)
        root.addLayout(options_row)

        # Resultados (máximo 8).
        self.results_table = QTableWidget(0, 4)
        self.results_table.setHorizontalHeaderLabels(["Título", "Canal / Artista", "Duración", ""])
        self._configure_table(self.results_table)
        header = self.results_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.results_table.setColumnWidth(1, 110)
        root.addWidget(self.results_table, 3)

        # Pestañas: cola y listas para mezclar (así caben en una ventana angosta).
        self.tabs = QTabWidget()
        queue_page = QWidget()
        queue_layout = QVBoxLayout(queue_page)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        self.queue_table = QTableWidget(0, 2)
        self.queue_table.setHorizontalHeaderLabels(["Pista", "Estado"])
        self._configure_table(self.queue_table)
        queue_header = self.queue_table.horizontalHeader()
        queue_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        queue_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        queue_layout.addWidget(self.queue_table)

        ready_page = QWidget()
        ready_layout = QVBoxLayout(ready_page)
        ready_layout.setContentsMargins(0, 0, 0, 0)
        self.ready_list = ReadyTracksList()
        ready_layout.addWidget(self.ready_list)

        self.tabs.addTab(queue_page, "Cola de descargas")
        self.tabs.addTab(ready_page, "Listas para mezclar (arrastrar)")
        root.addWidget(self.tabs, 2)

        footer_row = QHBoxLayout()
        footer_row.addStretch(1)
        save_button = QPushButton("Guardar sesión")
        save_button.clicked.connect(self.save_session)
        footer_row.addWidget(save_button)
        clean_button = QPushButton("Finalizar / Limpiar Sesión")
        clean_button.clicked.connect(self.finish_session)
        footer_row.addWidget(clean_button)
        root.addLayout(footer_row)

    @staticmethod
    def _configure_table(table: QTableWidget) -> None:
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(38)

    # ----- Carpeta de descarga -------------------------------------------

    def _saved_download_dir(self) -> Optional[str]:
        """Devuelve la carpeta guardada en config.json si todavía existe."""
        saved = self.config.get("download_dir")
        if isinstance(saved, str) and os.path.isdir(saved):
            return os.path.normpath(saved)
        return None

    def _choose_download_dir(self) -> None:
        """Abre el selector de carpeta y guarda la elección en config.json."""
        chosen = QFileDialog.getExistingDirectory(self, "Elegir carpeta de descargas", self.download_dir)
        if not chosen:
            return
        self.download_dir = os.path.normpath(chosen)
        self.path_edit.setText(self.download_dir)
        self.config["download_dir"] = self.download_dir
        try:
            save_config(self.config)
        except OSError as exc:
            QMessageBox.warning(self, "Error", f"No se pudo guardar config.json: {exc}")
        self.statusBar().showMessage(f"Carpeta de descargas: {self.download_dir}")

    def selected_codec(self) -> str:
        """Devuelve el formato elegido: 'mp3' o 'wav'."""
        return "wav" if self.format_combo.currentIndex() == 1 else "mp3"

    def _on_format_changed(self, _index: int) -> None:
        """Guarda el formato elegido. Solo afecta a las descargas que empiecen después."""
        self.config["audio_format"] = self.selected_codec()
        try:
            save_config(self.config)
        except OSError:
            pass
        self.statusBar().showMessage(f"Formato para nuevas descargas: {self.selected_codec().upper()}")

    def open_download_dir(self) -> None:
        """Abre la carpeta de descargas en el Explorador de Windows."""
        if not self.download_dir or not os.path.isdir(self.download_dir):
            QMessageBox.warning(self, "Sin carpeta", "Configura primero una carpeta de descarga válida.")
            return
        if hasattr(os, "startfile"):
            os.startfile(self.download_dir)  # Windows
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.download_dir))

    # ----- Búsqueda --------------------------------------------------------

    def start_search(self) -> None:
        """Lanza la búsqueda o la lectura del enlace en un hilo separado."""
        text = self.search_edit.text().strip()
        if not text:
            self.statusBar().showMessage("Escribe algo para buscar.")
            return
        if self.search_worker is not None and self.search_worker.isRunning():
            return

        is_link = is_youtube_link(text)
        options = {
            "audio_only": self.audio_only_check.isChecked(),
            "karaoke": self.karaoke_check.isChecked(),
            "songs_only": self.songs_only_check.isChecked(),
            "artist_mode": self.mode_combo.currentIndex() == 1,
            "sort": ["relevance", "date", "views"][self.sort_combo.currentIndex()],
        }
        self.search_button.setEnabled(False)
        self.results_table.setRowCount(0)
        self.search_results = []
        self.statusBar().showMessage("Buscando en YouTube...")

        worker = SearchWorker(text, is_link, options, self)
        worker.succeeded.connect(self._on_search_succeeded)
        worker.failed.connect(self._on_search_failed)
        worker.finished.connect(lambda: self.search_button.setEnabled(True))
        self.search_worker = worker
        worker.start()

    def _on_search_succeeded(self, results: list) -> None:
        self.search_results = results
        self.results_table.setRowCount(len(results))
        for row, result in enumerate(results):
            title = result["title"]
            if result["priority"]:
                title = f"[AUDIO / TOPIC] {title}"
            self.results_table.setItem(row, 0, QTableWidgetItem(title))
            self.results_table.setItem(row, 1, QTableWidgetItem(result["channel"]))
            self.results_table.setItem(row, 2, QTableWidgetItem(format_duration(result["duration"])))

            buttons = QWidget()
            buttons_layout = QHBoxLayout(buttons)
            buttons_layout.setContentsMargins(2, 2, 2, 2)
            queue_button = QPushButton("Encolar")
            priority_button = QPushButton("Bajar ya")
            queue_button.clicked.connect(lambda _checked=False, index=row: self.enqueue_result(index, False))
            priority_button.clicked.connect(lambda _checked=False, index=row: self.enqueue_result(index, True))
            buttons_layout.addWidget(queue_button)
            buttons_layout.addWidget(priority_button)
            self.results_table.setCellWidget(row, 3, buttons)

        if results:
            self.statusBar().showMessage(f"{len(results)} resultado(s).")
        else:
            self.statusBar().showMessage("Sin resultados para esa búsqueda.")

    def _on_search_failed(self, message: str) -> None:
        self.statusBar().showMessage("La búsqueda falló.")
        QMessageBox.warning(self, "Búsqueda", message)

    # ----- Cola de descargas -----------------------------------------------

    def enqueue_result(self, index: int, priority: bool) -> None:
        """Añade a la cola el resultado de la tabla en la posición indicada."""
        if index < 0 or index >= len(self.search_results):
            return
        result = self.search_results[index]
        self.enqueue_track(result["title"], result["url"], priority)

    def enqueue_track(self, title: str, url: str, priority: bool) -> None:
        """Crea un elemento de cola y arranca el procesamiento si hay hueco."""
        if not self.download_dir or not os.path.isdir(self.download_dir):
            QMessageBox.warning(
                self, "Sin carpeta", "Configura una carpeta de descarga antes de encolar pistas."
            )
            return

        for existing in self.queue_items.values():
            if existing.url == url and existing.status not in ("Lista",) and not existing.status.startswith("Error"):
                self.statusBar().showMessage("Esa pista ya está en la cola.")
                return

        item = QueueItem(
            item_id=str(next(self._id_counter)),
            title=title,
            url=url,
            priority=priority,
        )
        self.queue_items[item.item_id] = item
        self._add_queue_row(item)

        if priority:
            self.pending.appendleft(item.item_id)
        else:
            self.pending.append(item.item_id)
        self._pump_queue()

    def _add_queue_row(self, item: QueueItem) -> None:
        row = self.queue_table.rowCount()
        self.queue_table.insertRow(row)
        name = clean_title(item.title)
        if item.priority:
            name = f"{name}  [prioritaria]"
        self.queue_table.setItem(row, 0, QTableWidgetItem(name))
        status_cell = QTableWidgetItem(item.status)
        self.queue_table.setItem(row, 1, status_cell)
        self.queue_status_cells[item.item_id] = status_cell

    def _pump_queue(self) -> None:
        """Inicia descargas mientras haya hueco (máximo MAX_PARALLEL_DOWNLOADS)."""
        while len(self.active_downloads) < MAX_PARALLEL_DOWNLOADS and self.pending:
            item_id = self.pending.popleft()
            item = self.queue_items.get(item_id)
            if item is None:
                continue
            base_name = safe_filename(item.title)
            worker = DownloadWorker(
                item_id,
                item.url,
                base_name,
                self.session_dir,
                self.ffmpeg_path,
                self,
                codec=self.selected_codec(),
            )
            worker.status_changed.connect(self._on_download_status)
            worker.succeeded.connect(self._on_download_succeeded)
            worker.failed.connect(self._on_download_failed)
            self.active_downloads[item_id] = worker
            self._set_queue_status(item_id, "Descargando...")
            worker.start()

    def _set_queue_status(self, item_id: str, text: str) -> None:
        item = self.queue_items.get(item_id)
        if item is None:
            return
        item.status = text
        cell = self.queue_status_cells.get(item_id)
        if cell is not None:
            cell.setText(text)
            self._paint_status(cell, text)

    @staticmethod
    def _paint_status(cell: QTableWidgetItem, text: str) -> None:
        """Verde si la pista quedó lista, rojo si falló o se canceló; sin color en otros casos."""
        if text == "Lista":
            cell.setForeground(QBrush(QColor("#2ea043")))
        elif text.startswith("Error") or text == "Cancelada":
            cell.setForeground(QBrush(QColor("#f85149")))
        else:
            cell.setData(Qt.ItemDataRole.ForegroundRole, None)

    def _on_download_status(self, item_id: str, text: str) -> None:
        self._set_queue_status(item_id, text)

    def _on_download_succeeded(self, item_id: str, path: str, note: str) -> None:
        self.active_downloads.pop(item_id, None)
        if not note:
            # Solo se consideran de la sesión las descargas hechas ahora mismo.
            self.session_files.add(path)
        item = self.queue_items.get(item_id)
        if item is not None:
            item.path = path
        self._set_queue_status(item_id, "Analizando BPM...")
        self._add_ready_track(path)
        if note:
            self.statusBar().showMessage(f"{os.path.basename(path)}: {note}.")
        self._pump_queue()

    def _on_download_failed(self, item_id: str, message: str) -> None:
        self.active_downloads.pop(item_id, None)
        self._set_queue_status(item_id, message if message == "Cancelada" else f"Error: {message}")
        self.statusBar().showMessage(f"Descarga fallida: {message}")
        self._pump_queue()

    # ----- Listas para mezclar ---------------------------------------------

    def _add_ready_track(self, path: str) -> None:
        """Añade una pista a la lista de mezcla y lanza el análisis de BPM en segundo plano."""
        if path in self.ready_widgets:
            # Ya estaba en la lista (descarga repetida): solo se actualiza la cola.
            for item in self.queue_items.values():
                if item.path == path:
                    self._set_queue_status(item.item_id, "Lista")
            return

        display_name = clean_title(os.path.splitext(os.path.basename(path))[0])
        row_widget = QWidget()
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(6, 4, 6, 4)

        name_label = QLabel(display_name)
        name_label.setWordWrap(True)
        bpm_label = QLabel("BPM...")
        bpm_label.setStyleSheet("font-weight: bold; font-size: 14px; color: #1b7f3b;")
        bpm_label.setMinimumWidth(80)
        delete_button = QPushButton("Eliminar")
        delete_button.clicked.connect(lambda _checked=False, p=path: self.delete_ready_track(p))

        row_layout.addWidget(name_label, 1)
        row_layout.addWidget(bpm_label)
        row_layout.addWidget(delete_button)

        list_item = QListWidgetItem()
        list_item.setData(Qt.ItemDataRole.UserRole, path)
        list_item.setSizeHint(row_widget.sizeHint().expandedTo(row_widget.minimumSizeHint()))
        self.ready_list.addItem(list_item)
        self.ready_list.setItemWidget(list_item, row_widget)
        self.ready_widgets[path] = (list_item, bpm_label)
        self.tabs.setCurrentIndex(1)

        worker = BpmWorker(path, self)
        worker.finished_analysis.connect(self._on_bpm_result)
        worker.finished.connect(lambda w=worker: self.bpm_workers.discard(w))
        self.bpm_workers.add(worker)
        worker.start()

    def _on_bpm_result(self, path: str, bpm) -> None:
        entry = self.ready_widgets.get(path)
        if entry is not None:
            _list_item, bpm_label = entry
            bpm_label.setText(f"{round(bpm)} BPM" if bpm else "BPM: --")
        for item in self.queue_items.values():
            if item.path == path:
                self._set_queue_status(item.item_id, "Lista")

    def delete_ready_track(self, path: str) -> None:
        """Borra solo el archivo de esa fila y la quita de la lista."""
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError as exc:
            QMessageBox.warning(self, "No se pudo eliminar", f"{os.path.basename(path)}\n{exc}")
            return
        self.session_files.discard(path)
        entry = self.ready_widgets.pop(path, None)
        if entry is not None:
            list_item, _label = entry
            self.ready_list.removeItemWidget(list_item)
            self.ready_list.takeItem(self.ready_list.row(list_item))
        self.statusBar().showMessage(f"Eliminada: {os.path.basename(path)}")

    # ----- Gestión de sesión -----------------------------------------------

    def _stop_all_work(self) -> None:
        """Cancela descargas en curso, vacía la cola y espera a que los hilos terminen."""
        self.pending.clear()
        workers = list(self.active_downloads.values())
        for worker in workers:
            worker.request_cancel()
        for worker in workers:
            worker.wait(15000)
        self.active_downloads.clear()
        for worker in list(self.bpm_workers):
            worker.wait(15000)
        # Procesa señales pendientes para que no se registren descargas después de purgar.
        QApplication.processEvents()

    def _purge_session_files(self) -> tuple[int, list[str]]:
        """Borra solo los MP3 registrados en la sesión actual."""
        removed = 0
        errors: list[str] = []
        for path in sorted(self.session_files):
            if not os.path.isfile(path):
                continue
            try:
                os.remove(path)
                removed += 1
            except OSError as exc:
                errors.append(f"{os.path.basename(path)}: {exc}")
        self.session_files.clear()
        return removed, errors

    def _load_current_session_files(self) -> None:
        """Carga las pistas que ya están en 'Sesion_actual' (por ejemplo, tras cerrar con 'Conservar')."""
        for name in sorted(os.listdir(self.session_dir)):
            if name.lower().endswith((".mp3", ".wav")):
                path = os.path.join(self.session_dir, name)
                self.session_files.add(path)
                self._add_ready_track(path)

    def _clear_session_view(self) -> None:
        """Vacía el registro y las listas de la sesión. No borra ningún archivo."""
        self.session_files.clear()
        self.ready_list.clear()
        self.ready_widgets.clear()
        self.queue_items.clear()
        self.queue_status_cells.clear()
        self.queue_table.setRowCount(0)

    def save_session(self) -> None:
        """Mueve las pistas de 'Sesion_actual' a una subcarpeta nueva de 'Sesiones_guardadas'."""
        if self.active_downloads or self.pending:
            QMessageBox.information(
                self, "Espera", "Espera a que terminen las descargas antes de guardar la sesión."
            )
            return
        existing = sorted(path for path in self.session_files if os.path.isfile(path))
        if not existing:
            QMessageBox.information(self, "Sin pistas", "La sesión actual no tiene pistas para guardar.")
            return

        default_name = time.strftime("Sesion_%Y-%m-%d_%H%M")
        name, accepted = QInputDialog.getText(
            self, "Guardar sesión", "Nombre de la sesión:", text=default_name
        )
        if not accepted:
            return

        base_name = safe_filename(name.strip() or default_name)
        saved_root = os.path.join(self.download_dir, SAVED_SESSIONS_DIR_NAME)
        target_dir = os.path.join(saved_root, base_name)
        counter = 2
        while os.path.exists(target_dir):
            target_dir = os.path.join(saved_root, f"{base_name}_{counter}")
            counter += 1
        os.makedirs(target_dir)

        moved = 0
        errors: list[str] = []
        for path in existing:
            try:
                shutil.move(path, os.path.join(target_dir, os.path.basename(path)))
                moved += 1
            except OSError as exc:
                errors.append(f"{os.path.basename(path)}: {exc}")

        self._clear_session_view()
        if errors:
            QMessageBox.warning(self, "Algunas pistas no se movieron", "\n".join(errors))
        self.statusBar().showMessage(
            f"Sesión guardada en {os.path.basename(target_dir)}: {moved} pista(s)."
        )

    def finish_session(self) -> None:
        """Detiene la cola, purga las pistas de esta sesión y limpia las listas. La app sigue abierta."""
        answer = QMessageBox.question(
            self,
            "Finalizar sesión",
            "Se detendrán las descargas en curso y se borrarán solo las pistas descargadas "
            "en esta sesión. ¿Continuar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self._stop_all_work()
        removed, errors = self._purge_session_files()

        self.ready_list.clear()
        self.ready_widgets.clear()
        self.queue_items.clear()
        self.queue_status_cells.clear()
        self.queue_table.setRowCount(0)

        message = f"Sesión limpiada: {removed} archivo(s) eliminado(s)."
        if errors:
            QMessageBox.warning(self, "Algunos archivos no se borraron", "\n".join(errors))
        self.statusBar().showMessage(message)

    def closeEvent(self, event) -> None:  # noqa: N802  (firma de Qt)
        """Pregunta qué hacer con las pistas de la sesión antes de cerrar."""
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Cerrar aplicación")
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setText(
            f"Hay {len(self.session_files)} pista(s) descargada(s) en esta sesión.\n"
            "¿Qué quieres hacer con ellas?"
        )
        purge_button = dialog.addButton("Purgar sesión y salir", QMessageBox.ButtonRole.DestructiveRole)
        keep_button = dialog.addButton("Conservar pistas y salir", QMessageBox.ButtonRole.AcceptRole)
        cancel_button = dialog.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel_button)
        dialog.exec()

        clicked = dialog.clickedButton()
        if clicked is None or clicked is cancel_button:
            event.ignore()
            return

        self._stop_all_work()
        if clicked is purge_button:
            _removed, errors = self._purge_session_files()
            if errors:
                QMessageBox.warning(self, "Algunos archivos no se borraron", "\n".join(errors))
        event.accept()


# ---------------------------------------------------------------------------
# Punto de entrada
# ---------------------------------------------------------------------------

def run_app() -> int:
    """Crea la aplicación gráfica y entra en su bucle de eventos."""
    sys.excepthook = report_uncaught_exception
    log_message("Inicio de VDJ YouTube Bridge")
    app = QApplication.instance() or QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec()


def main() -> int:
    """Punto de entrada cuando se ejecuta el archivo directamente."""
    return run_app()


if __name__ == "__main__":
    raise SystemExit(main())
