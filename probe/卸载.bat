@echo off
chcp 65001 >nul
cd /d "%~dp0"
"%~dp0python\python.exe" "%~dp0probe\modinstall.py" uninstall
echo.
pause
