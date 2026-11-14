@echo off
echo Starting PotholeAI Frontend Server on http://localhost:8000 ...
cd /d "%~dp0"
backend\.venv\Scripts\python.exe -m http.server 8000 --directory frontend
pause
