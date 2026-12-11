@echo off
rem Solo para diagnostico: arranca el servidor MOSTRANDO la consola, para ver los errores.
rem Para uso normal usa abrir.bat (o el acceso directo OmniDeck del escritorio).
title OmniDeck - modo diagnostico
cd /d "%~dp0"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 0.0.0.0 --port 8000
pause
