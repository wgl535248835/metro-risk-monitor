@echo off
cd /d "%~dp0"
title Metro Line 5 Risk Monitoring Platform
echo ==========================================================
echo   Metro Line 5  Risk Monitoring Platform  (Demo)
echo ==========================================================
echo.
set "PY=python"
if exist "%LOCALAPPDATA%\Python\bin\python.exe" set "PY=%LOCALAPPDATA%\Python\bin\python.exe"
"%PY%" --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Python 3 was not found on this computer.
    echo.
    echo   Install Python 3 from https://www.python.org/downloads/
    echo   Tick "Add python.exe to PATH" during setup, then run this file again.
    echo.
    pause
    exit /b
)
echo Python found.
rem -- If the server is already running, do NOT start a second copy: just open the browser.
"%PY%" -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health',timeout=2)" >nul 2>nul
if not errorlevel 1 (
    echo [INFO] Server is already running on port 8000. Opening browser...
    start "" "http://127.0.0.1:8000/"
    timeout /t 2 >nul
    exit /b
)
echo Starting server...
echo Keep this window OPEN while using the platform.
echo Close this window to stop the server. Browser opens automatically.
echo.
"%PY%" app.py
echo.
echo Server stopped.
pause
