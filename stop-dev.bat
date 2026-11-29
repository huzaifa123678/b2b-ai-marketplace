@echo off
setlocal
title NexusB2B AI Marketplace - Stop Dev
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\dev-stop.ps1" %*
echo.
pause
endlocal
