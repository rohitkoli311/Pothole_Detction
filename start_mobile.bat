@echo off
title PotholeAI Mobile Server
cd /d "%~dp0"
if exist "backend\.venv\Scripts\python.exe" (
    backend\.venv\Scripts\python.exe start_mobile.py
) else (
    python start_mobile.py
)
if errorlevel 1 pause
