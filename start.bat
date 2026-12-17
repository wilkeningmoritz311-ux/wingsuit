@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo [Freefall Desktop] .venv fehlt. Einmalig anlegen:
  echo     py -3 -m venv .venv
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -u app.py %*
