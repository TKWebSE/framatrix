@echo off
setlocal
cd /d "%~dp0" || exit /b 1
py -3.12 -I -m venv .venv || goto failed
".venv\Scripts\python.exe" -I -m pip --disable-pip-version-check install --only-binary=:all: --require-hashes -r windows-lock.txt || goto failed
".venv\Scripts\python.exe" -m fmx.check || goto failed
echo Setup complete. Run FRAMATRIX.cmd
pause
exit /b 0
:failed
echo Check Python 3.12 x64, FFmpeg, ffprobe and docs\WINDOWS.md
pause
exit /b 1
