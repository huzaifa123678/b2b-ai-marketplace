@echo off
setlocal
title NexusB2B AI Marketplace - Seed Persistent Demo Data
echo.
echo ============================================================
echo   NexusB2B AI Marketplace - Explicit Demo Data Seeder
echo ============================================================
echo.

set "REPO_ROOT=%~dp0"
set "VENV_PY=%REPO_ROOT%backend\.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [ERROR] Backend virtual environment not found at:
    echo         %VENV_PY%
    echo Run: cd backend ^&^& python -m venv .venv ^&^& .\.venv\Scripts\pip install -r requirements.txt
    echo.
    pause
    exit /b 1
)

echo [*] Ensuring Alembic migrations are up to date on DATABASE_URL...
pushd "%REPO_ROOT%backend"
"%VENV_PY%" -m alembic upgrade head
if errorlevel 1 (
    popd
    echo.
    echo [ERROR] Alembic migration failed. Verify PostgreSQL is running and .env DATABASE_URL is valid.
    pause
    exit /b 1
)

echo [*] Running idempotent demo seeder (existing records will be preserved)...
"%VENV_PY%" scripts\seed_demo.py
set "SEED_EXIT=%ERRORLEVEL%"
popd

echo.
if not "%SEED_EXIT%"=="0" (
    echo [ERROR] Demo seed failed with exit code %SEED_EXIT%.
    echo         Verify local credentials in gitignored .env.demo.local (see .env.example).
    pause
    exit /b %SEED_EXIT%
)

echo Done. You can safely re-run seed-demo.bat anytime without duplicating data.
pause
endlocal
