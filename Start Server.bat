@echo off
cd /d "%~dp0"
echo Starting StarManager server (Calendar + Sheet + SQLite + Telegram Bot)...
echo PC:    http://127.0.0.1:7860/  (Sheet: /sheet/)
echo.
".venv\Scripts\uvicorn.exe" app:app --host 0.0.0.0 --port 7860
pause
