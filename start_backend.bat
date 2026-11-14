@echo off
echo Starting PotholeAI Backend Server...
cd /d "%~dp0backend"
if not exist ".venv\Scripts\python.exe" (
    echo Virtual environment not found. Please run setup first.
    pause
    exit /b 1
)
.venv\Scripts\python.exe app.py
pause
