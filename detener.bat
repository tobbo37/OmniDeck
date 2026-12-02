@echo off
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*uvicorn app.main:app*' -or $_.CommandLine -like '*comworker.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo Servidor detenido.
timeout /t 2 >nul
