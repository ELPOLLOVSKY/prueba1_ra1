@echo off
rem Abre VDJ YouTube Bridge sin ventana de consola.
rem Usa el entorno virtual "venv" si existe; si no, el Python del sistema (lanzador pyw).
cd /d "%~dp0"
if exist "venv\Scripts\pythonw.exe" (
    start "" "venv\Scripts\pythonw.exe" "VDJ_YouTube_Bridge.pyw"
) else (
    start "" pyw "VDJ_YouTube_Bridge.pyw"
)
