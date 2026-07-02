@echo off
title ATLAS Phone
cd /d "%~dp0"
"..\.venv\Scripts\python.exe" phone_server.py
pause
