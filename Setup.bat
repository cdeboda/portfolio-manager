@echo off
title Portfolio Rebalancer setup
rem Only needed after downloading the app from GitHub: sets up the python folder. The full Windows zip already has it.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\setup-windows.ps1"
pause
