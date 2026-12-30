@echo off
rem Instala las dependencias de VDJ YouTube Bridge con Python 3.11.
rem Ejecutar una vez (y de nuevo si cambia requirements.txt).
cd /d "%~dp0"
title Instalando dependencias - VDJ YouTube Bridge

where py >nul 2>&1
if errorlevel 1 (
    echo No se encontro el lanzador "py". Instala Python 3.11 desde python.org.
    pause
    exit /b 1
)

py -3.11 -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo La instalacion fallo. Revisa el mensaje de arriba.
    pause
    exit /b 1
)

echo.
echo Dependencias instaladas. Ya puedes abrir iniciar.bat.
pause
