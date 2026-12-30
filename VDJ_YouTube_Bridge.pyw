"""
VDJ_YouTube_Bridge.pyw
======================

Lanzador de VDJ YouTube Bridge sin ventana de consola.

Al abrirlo con doble clic (o con pythonw.exe) solo aparece la ventana de la
aplicación. Si falta una dependencia o algo falla al iniciar, se muestra un
aviso y los detalles se guardan en error.log junto al programa.

Si las dependencias se instalaron dentro de la carpeta del proyecto
(carpeta 'pylibs', usada en equipos donde AppData está restringido), este
lanzador también las busca ahí.
"""

import os
import sys
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(APP_DIR, "error.log")
TITLE = "VDJ YouTube Bridge"

# Carpeta local de dependencias: pylibs\Python311\site-packages (instalación con --user y PYTHONUSERBASE).
LOCAL_LIBS_DIR = os.path.join(APP_DIR, "pylibs", "Python311", "site-packages")


def write_log(text: str) -> None:
    """Guarda el texto en error.log sin lanzar excepciones."""
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")
    except OSError:
        pass


def show_error(text: str) -> None:
    """Muestra un cuadro de error nativo de Windows (no necesita PyQt6)."""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(0, text, TITLE, 0x10)  # 0x10 = icono de error
    except Exception:
        pass


# La carpeta del programa va primero, para importar vdj_youtube_bridge.py.
sys.path.insert(0, APP_DIR)
# Dependencias instaladas en la carpeta del proyecto, si existen.
if os.path.isdir(LOCAL_LIBS_DIR):
    sys.path.insert(1, LOCAL_LIBS_DIR)

try:
    from vdj_youtube_bridge import run_app
except ModuleNotFoundError as exc:
    write_log("Dependencia faltante:\n" + traceback.format_exc())
    show_error(
        f"Falta el módulo '{exc.name}'.\n\n"
        "Instala las dependencias con:\n"
        "    pip install -r requirements.txt\n\n"
        "Detalles en error.log."
    )
    raise SystemExit(1)
except Exception:
    write_log("Error al cargar la aplicación:\n" + traceback.format_exc())
    show_error("No se pudo cargar la aplicación. Detalles en error.log.")
    raise SystemExit(1)

raise SystemExit(run_app())
