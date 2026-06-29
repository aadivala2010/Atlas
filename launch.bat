@echo off
setlocal
title ATLAS Launcher
color 0B

echo.
echo  ================================================
echo   A T L A S  -  Starting Services
echo  ================================================
echo.

cd /d "%~dp0"

set "PYTHON_CMD="

if exist ".venv\Scripts\python.exe" (
    set "PYTHON_CMD=%CD%\.venv\Scripts\python.exe"
)

if not defined PYTHON_CMD (
    python --version >nul 2>&1
    if not errorlevel 1 set "PYTHON_CMD=python"
)

if not defined PYTHON_CMD (
    py -3 --version >nul 2>&1
    if not errorlevel 1 set "PYTHON_CMD=py -3"
)

set "CODEX_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not defined PYTHON_CMD if exist "%CODEX_PY%" set "PYTHON_CMD=%CODEX_PY%"

if not defined PYTHON_CMD (
    echo  [ERROR] Python not found.
    echo  Run setup_atlas.bat first or install Python 3.10+ and add it to PATH.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo  [WARN] Project virtual environment not found.
    echo  Run setup_atlas.bat once to install Atlas packages.
    echo.
)

echo  Clearing port 5000...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":5000 "') do (
    taskkill /PID %%a /F >nul 2>&1
)
echo  Clearing port 8000...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8000 "') do (
    taskkill /PID %%a /F >nul 2>&1
)
timeout /t 1 /nobreak >nul

echo  Starting Bridge...
start "ATLAS Bridge" /min cmd /c ""%PYTHON_CMD%" bridge.py & pause"

echo  Waiting for Bridge to come online...
set /a tries=0
:waitloop
timeout /t 1 /nobreak >nul
curl -s -o nul -w "%%{http_code}" http://localhost:5000/docs 2>nul | findstr "200" >nul
if not errorlevel 1 goto bridge_ready
set /a tries+=1
if %tries% lss 10 goto waitloop
echo  [WARN] Bridge did not respond in 10s - continuing anyway.

:bridge_ready
echo  Bridge ready.

echo  Starting Telegram Relay...
start "ATLAS Telegram" /min cmd /c ""%PYTHON_CMD%" telegram_relay.py & pause"

timeout /t 2 /nobreak >nul

echo  Building React frontend...
cd client
if not exist "node_modules" (
    echo  Installing client dependencies...
    call pnpm install
)
call pnpm build >nul 2>&1
cd ..

echo  Serving React frontend...
start "ATLAS Web" /min cmd /c ""%PYTHON_CMD%" -m http.server 8000 -d client/dist & pause"

timeout /t 2 /nobreak >nul
echo  Opening ATLAS...
start "" "http://localhost:8000"

echo.
echo  ================================================
echo   All services running. ATLAS is live.
echo   Close this window at any time.
echo  ================================================
echo.
echo  Bridge window:   minimized in taskbar
echo  Telegram window: minimized in taskbar
echo  Web window:      minimized in taskbar
echo.
pause
