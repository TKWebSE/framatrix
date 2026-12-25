@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist ".venv\Scripts\python.exe" (
    echo Run setup-windows.cmd first.
    pause
    exit /b 1
)
".venv\Scripts\python.exe" -m fmx
if errorlevel 1 (
    pause
    exit /b 1
)
