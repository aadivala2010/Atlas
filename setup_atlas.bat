@echo off
setlocal
title ATLAS Setup
color 0B

cd /d "%~dp0"

echo.
echo  ================================================
echo   A T L A S  -  Environment Setup
echo  ================================================
echo.

set "PYTHON_EXE="

python --version >nul 2>&1
if not errorlevel 1 set "PYTHON_EXE=python"

if not defined PYTHON_EXE (
    py -3 --version >nul 2>&1
    if not errorlevel 1 set "PYTHON_EXE=py -3"
)

set "CODEX_PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if not defined PYTHON_EXE if exist "%CODEX_PY%" set "PYTHON_EXE=%CODEX_PY%"

if not defined PYTHON_EXE (
    echo  [ERROR] Python 3.10+ was not found.
    echo  Install Python from https://www.python.org/downloads/windows/
    echo  During install, check "Add python.exe to PATH", then run this file again.
    pause
    exit /b 1
)

echo  Using Python:
%PYTHON_EXE% --version

if not exist ".venv\Scripts\python.exe" (
    echo.
    echo  Creating virtual environment...
    %PYTHON_EXE% -m venv .venv
    if errorlevel 1 (
        echo  [ERROR] Could not create .venv.
        pause
        exit /b 1
    )
)

echo.
echo  Upgrading pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 (
    echo  [ERROR] pip upgrade failed.
    pause
    exit /b 1
)

echo.
echo  Installing Atlas packages...
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo  [ERROR] Package install failed.
    pause
    exit /b 1
)

echo.
echo  Installing Playwright browser (Chromium)...
".venv\Scripts\python.exe" -m playwright install chromium
if errorlevel 1 (
    echo  [WARN] Playwright browser install failed — browser_control will be unavailable.
)

echo.
echo  Verifying imports...
".venv\Scripts\python.exe" -c "import fastapi, pydantic, requests, pyautogui, PIL, ddgs, telegram, uvicorn, bs4, openpyxl, pypdf, docx, send2trash, playwright; print('All required Python packages are installed.')"
if errorlevel 1 (
    echo  [ERROR] Import check failed.
    pause
    exit /b 1
)

echo.
echo  ================================================
echo   Setup complete. Run launch.bat to start Atlas.
echo  ================================================
echo.
pause
