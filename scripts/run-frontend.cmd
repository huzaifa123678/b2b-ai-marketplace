@echo off
setlocal
title B2B Marketplace - React Vite Frontend (5173)
if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" (
    set "PATH=%LOCALAPPDATA%\Programs\nodejs;%PATH%"
)
cd /d "%~dp0..\frontend"
call npm.cmd run dev -- --host 127.0.0.1 --port 5173
echo.
echo [Frontend stopped with exit code %ERRORLEVEL%]
pause
endlocal
