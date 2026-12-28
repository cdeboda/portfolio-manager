@echo off
title Portfolio Manager
rem Runs the app with the Python inside this folder. Nothing is installed on the PC.
set "HERE=%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PORTFOLIO_DB=%HERE%data\portfolio.db"
cd /d "%HERE%app"
echo Starting Portfolio Manager...
rem 10: the app is already open. 11: another program is using its port.
"%HERE%python\python.exe" "%HERE%app\core\port.py" 8765
if %errorlevel%==10 exit /b 0
if %errorlevel%==11 (
  pause
  exit /b 1
)
echo Your browser opens at http://localhost:8765 as soon as the app is ready.
echo Close this window to stop the app.
rem Wait for the server to answer before opening the browser (no more refreshing a blank page).
start "" "%HERE%python\pythonw.exe" "%HERE%app\core\open_browser.py" http://localhost:8765
"%HERE%python\python.exe" -m streamlit run main.py
if errorlevel 1 pause
