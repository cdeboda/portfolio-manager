@echo off
title Portfolio Rebalancer
rem Runs the app with the Python inside this folder. Nothing is installed on the PC.
set "HERE=%~dp0"
set "PYTHONHOME="
set "PYTHONPATH="
set "PYTHONNOUSERSITE=1"
set "PYTHONDONTWRITEBYTECODE=1"
set "PORTFOLIO_DB=%HERE%data\portfolio.db"
cd /d "%HERE%app"
echo Starting Portfolio Rebalancer...
echo Your browser opens at http://localhost:8765 as soon as the app is ready.
echo Close this window to stop the app.
rem Wait for the server to answer before opening the browser (no more refreshing a blank page).
start "" "%HERE%python\pythonw.exe" "%HERE%app\core\open_browser.py" http://localhost:8765
"%HERE%python\python.exe" -m streamlit run main.py
if errorlevel 1 pause
