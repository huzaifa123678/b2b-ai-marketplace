@echo off
setlocal
title NexusB2B AI Marketplace - Start Dev
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\dev-launcher.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"
if not "%EXIT_CODE%"=="0" (
    echo.
    echo Startup failed with exit code %EXIT_CODE%. Review the messages above.
    pause
    exit /b %EXIT_CODE%
)
echo.
echo Press any key to close this launcher window (servers continue running in their own windows)...
pause >nul
endlocal
