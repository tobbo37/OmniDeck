@echo off
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ($_.CommandLine -like '*bandeja.ps1*' -or $_.CommandLine -like '*uvicorn app.main:app*' -or $_.CommandLine -like '*comworker.py*') } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
echo OmniDeck detenido (servidor y bandeja).
timeout /t 2 >nul
