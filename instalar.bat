@echo off
cd /d "%~dp0"
title Instalador de StreamDeck

rem --- Verifica que el proyecto este descomprimido y completo ---
if not exist "%~dp0instalar.ps1" goto faltan
if not exist "%~dp0requirements.txt" goto faltan
goto admin

:faltan
echo.
echo No encuentro los archivos del proyecto junto a este instalador.
echo Descomprimi TODO el ZIP en una carpeta y volve a abrir instalar.bat desde ahi.
echo.
pause
exit /b 1

:admin
rem --- Pide permisos de administrador si no los tiene ---
net session >nul 2>&1
if %errorlevel% neq 0 (
  echo Pidiendo permisos de administrador...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0instalar.ps1"
echo.
pause
