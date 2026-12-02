@echo off
cd /d "%~dp0"
start "" /min powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0bandeja.ps1"
