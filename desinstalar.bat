@echo off
title Desinstalar OmniDeck
rem No hace "cd" a esta carpeta a proposito: el desinstalador la borra al final.

rem --- Pide permisos de administrador si no los tiene ---
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Pidiendo permisos de administrador...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0desinstalar.ps1"
exit /b
