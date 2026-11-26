@echo off
setlocal
title B2B Marketplace - FastAPI Backend (8000)
cd /d "%~dp0..\backend"
"%~dp0..\backend\.venv\Scripts\python.exe" -m uvicorn app.main:app --reload --reload-dir app --host 127.0.0.1 --port 8000 --no-proxy-headers
echo.
echo [Backend stopped with exit code %ERRORLEVEL%]
pause
endlocal
