# VDJ YouTube Bridge

Aplicación de escritorio para Windows 11 que busca en YouTube, descarga pistas en MP3 de 320 kbps, calcula su BPM y te permite arrastrarlas directamente a un deck de **VirtualDJ 8**.

Está pensada para un PC donde VirtualDJ no tiene acceso a internet: la descarga la hace esta app y VirtualDJ solo lee archivos locales de la carpeta que elijas.

## Estructura del repositorio

```
prueba1_ra1/
├── VDJ_YouTube_Bridge.pyw  # Lanzador sin consola (doble clic)
├── iniciar.bat             # Atajo para abrir el lanzador
├── vdj_youtube_bridge.py   # Aplicación principal (interfaz PyQt6, descargas, BPM)
├── requirements.txt        # Dependencias de Python
├── .gitignore              # Excluye venv, config.json, MP3 y ffmpeg.exe
└── README.md               # Esta documentación
```

## Requisitos

- Windows 11.
- Python 3.10 o superior (con la opción *Add python.exe to PATH* marcada al instalarlo).
- FFmpeg con `ffmpeg.exe` y `ffprobe.exe` (ver más abajo).
- Conexión a internet en el PC donde corre esta app.

No necesitas ninguna API Key de YouTube: todo se hace con `yt-dlp`.

## Instalación en entorno virtual (venv)

Abre PowerShell en la carpeta del proyecto y ejecuta:

```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Si PowerShell bloquea la activación con un error de ejecución de scripts, ejecuta una vez:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## Configurar FFmpeg en Windows

`yt-dlp` necesita FFmpeg para convertir a MP3 y `librosa` lo usa para leer audio.

1. Descarga un build de FFmpeg para Windows desde <https://ffmpeg.org/download.html>.
2. Del paquete `bin/`, copia `ffmpeg.exe` y `ffprobe.exe` a la **misma carpeta que `vdj_youtube_bridge.py`**.

   Alternativa: agrega la carpeta `bin/` de FFmpeg al PATH de Windows. En ese caso no hace falta copiar los archivos.

Si la app muestra *FFmpeg no encontrado*, revisa que estos dos archivos estén en el lugar indicado.

## Ejecutar la aplicación

La forma recomendada es abrir el lanzador sin consola. Así solo aparece la ventana de la aplicación:

- Doble clic en **`iniciar.bat`**, o
- Doble clic en **`VDJ_YouTube_Bridge.pyw`**.

Si usas entorno virtual, también puedes ejecutar en PowerShell:

```powershell
.\venv\Scripts\pythonw.exe .\VDJ_YouTube_Bridge.pyw
```

Evita abrir `vdj_youtube_bridge.py` con doble clic: Windows abre una consola y, si hay un error, esa consola se cierra al instante.

### Carpeta de las pistas

Junto al programa se crea automáticamente la carpeta **`pistas`**, donde se guardan los MP3 por defecto. Puedes cambiarla con *Cambiar carpeta*; la elección se guarda en `config.json`, junto al script. Ese archivo no se sube a GitHub.

### Si la aplicación no abre

Revisa el archivo **`error.log`**, creado junto al programa. Ahí queda el detalle de cualquier error. Si el problema es una dependencia faltante, instala `requirements.txt` dentro del entorno virtual.

## Uso rápido

1. **Carpeta:** por defecto las pistas se guardan en `pistas`, junto al programa. Usa *Cambiar carpeta* para elegir otra. *Abrir carpeta* abre el Explorador de Windows en esa ruta.
2. **Buscar:** escribe un texto o pega un enlace de YouTube y pulsa *Buscar* o Enter. Con un enlace, la app lee los datos del video sin descargarlo.
3. **Solo Audio / Omitir Videoclips** (activado por defecto): agrega `audio` a la búsqueda, manda al final los videoclips oficiales o en vivo y marca con `[AUDIO / TOPIC]` los resultados de canales *- Topic* o con título de audio. Muestra hasta 8 resultados.
4. **Encolar** añade la pista al final de la cola. **Bajar ya** la pone al frente.
5. La cola descarga hasta **2 pistas a la vez**. Cada una pasa por *Descargando*, *Convirtiendo a 320kbps*, *Analizando BPM* y *Lista*.
6. Cuando una pista está lista aparece en **Listas para mezclar** con su BPM. Usa *Eliminar* para borrar solo esa pista.

## Cargar una pista en VirtualDJ 8

1. Deja VirtualDJ 8 abierto en el mismo PC.
2. En la lista **Listas para mezclar**, haz clic en el nombre de la pista (no en el botón *Eliminar*) y arrástrala hacia un deck de VirtualDJ.
3. Suelta la pista sobre el deck. VirtualDJ recibe la ruta local del MP3 y la carga.

Puedes arrastrar varias filas a la vez con Ctrl o Shift.

## Gestión de sesión

- Solo se registran las pistas descargadas **durante la sesión actual**.
- Al cerrar la ventana, aparece un diálogo con tres opciones:
  - **Purgar sesión y salir:** borra solo las pistas de esta sesión.
  - **Conservar pistas y salir:** deja los MP3 en la carpeta para la próxima vez.
  - **Cancelar:** vuelve a la aplicación.
- *Finalizar / Limpiar Sesión* borra las pistas de esta sesión y vacía las listas sin cerrar la app.
- Los MP3 de sesiones anteriores nunca se borran automáticamente.

## Solución de problemas

| Mensaje | Qué hacer |
|---|---|
| *FFmpeg no encontrado* | Copia `ffmpeg.exe` y `ffprobe.exe` junto al script o agrégalos al PATH. |
| *BPM: --* | El análisis falló o la pista no tiene ritmo claro. El MP3 se conserva. |
| *Sin resultados* | Prueba con otro texto o desactiva el filtro anti-videoclips. |
| Una pista no se arrastra | Arrastra desde el nombre de la pista; los botones no inician el arrastre. |

## Subir el proyecto a GitHub

Desde la carpeta del proyecto, la primera vez:

```powershell
git init
git add .
git commit -m "Proyecto inicial: VDJ YouTube Bridge"
git branch -M main
git remote add origin https://github.com/ELPOLLOVSKY/prueba1_ra1.git
git push -u origin main
```

Para trabajar en una rama nueva:

```powershell
git checkout -b nombre-de-la-rama
git add .
git commit -m "Descripción del cambio"
git push -u origin nombre-de-la-rama
```
