@echo off
rem Starts the app with its own Python environment (see README, Setup).
rem Right-click -> "Run as administrator" if the hotkey only works while
rem the app window is focused.
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
  echo The app is not installed yet. See "Setup" in README.md.
  pause
  exit /b 1
)
"venv\Scripts\python.exe" main.py
if errorlevel 1 pause
