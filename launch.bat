@echo off
title JARVIS Launcher
color 0B

echo.
echo  ================================================
echo   J A R V I S  -  Starting Services
echo  ================================================
echo.

:: ── Change to the folder this .bat lives in ──────────────────────────────────
cd /d "%~dp0"

:: ── Check Python is available ────────────────────────────────────────────────
python --version >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python not found. Install Python 3.10+ and add it to PATH.
    pause
    exit /b 1
)

:: ── Kill any leftover Python processes on port 5000 (stale bridge) ──────────
echo  Clearing port 5000...
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":5000 "') do (
    taskkill /PID %%a /F >nul 2>&1
)
timeout /t 1 /nobreak >nul

:: ── Start bridge.py in a minimised window ────────────────────────────────────
echo  Starting Bridge...
start "JARVIS Bridge" /min cmd /c "python bridge.py & pause"

:: ── Wait for bridge to be ready (poll /docs up to 10s) ───────────────────────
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

:: ── Start telegram_relay.py in a minimised window ───────────────────────────
echo  Starting Telegram Relay...
start "JARVIS Telegram" /min cmd /c "python telegram_relay.py & pause"

:: ── Brief pause then open index.html in default browser ─────────────────────
timeout /t 2 /nobreak >nul
echo  Opening JARVIS...
start "" "index.html"

echo.
echo  ================================================
echo   All services running. JARVIS is live.
echo   Close this window at any time.
echo  ================================================
echo.
echo  Bridge window:   minimised in taskbar
echo  Telegram window: minimised in taskbar
echo.
pause
