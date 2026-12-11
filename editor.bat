@echo off
rem Abre el editor de OmniDeck en una ventana propia (el servidor tiene que estar corriendo: abrir.bat)
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" editor_window.py
) else (
    start "" pythonw editor_window.py
)
