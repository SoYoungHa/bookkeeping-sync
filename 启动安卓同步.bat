@echo off
setlocal
cd /d "%~dp0"
set "PYW=%USERPROFILE%\miniconda3\pythonw.exe"
if exist "%PYW%" (
    start "" "%PYW%" -B "sync\desktop.py"
    exit /b 0
)
set "PY=%USERPROFILE%\miniconda3\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -B "sync\desktop.py"
if errorlevel 1 pause
