@echo off
rem ============================================================
rem  OmniDeck - ABRIR (este es el .bat que se usa dia a dia)
rem  Busca actualizaciones y arranca servidor + icono de la bandeja
rem  en segundo plano, sin ventana de consola.
rem  Es lo mismo que el acceso directo "OmniDeck" del escritorio.
rem ============================================================
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo OmniDeck todavia no esta instalado. Ejecuta instalar.bat primero.
    echo.
    pause
    exit /b 1
)
start "" wscript.exe "%~dp0lanzador.vbs"
