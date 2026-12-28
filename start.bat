@echo off
cd /d "%~dp0backend"
if not exist config.json (
  copy config.example.json config.json >nul
  echo Set the password in config.json, save, then run start.bat again.
  start notepad config.json
  pause
  exit /b
)
if not exist .venv py -m venv .venv
.venv\Scripts\python -m pip install -q -r requirements.txt
.venv\Scripts\python app.py
pause
