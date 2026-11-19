@echo off
title ORION (phone access)
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" -Lan %*
if errorlevel 1 pause
