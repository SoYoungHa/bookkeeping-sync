@echo off
chcp 65001 >nul
setlocal
title Bookkeeping 记账看板

set "BASE=%~dp0"
if "%BASE:~-1%"=="\" set "BASE=%BASE:~0,-1%"
if not defined BOOKKEEPING_DB_PATH set "BOOKKEEPING_DB_PATH=%BASE%\data\bookkeeping.db"

set "SCRIPT=%USERPROFILE%\.gemini\config\skills\bookkeeping\scripts\bookkeeping.py"
if not exist "%SCRIPT%" set "SCRIPT=%USERPROFILE%\.codex\skills\bookkeeping\scripts\bookkeeping.py"

set "PORT=18765"
set "URL=http://127.0.0.1:%PORT%/"

set "PYTHON_BIN=%USERPROFILE%\miniconda3\python.exe"
if not exist "%PYTHON_BIN%" set "PYTHON_BIN=python"

netstat -ano | findstr /R /C:"127\.0\.0\.1:%PORT% .*LISTENING" >nul
if %errorlevel%==0 (
    echo 记账看板已在运行，正在打开浏览器: %URL%
    start "" "%URL%"
    timeout /t 1 /nobreak >nul
    exit /b 0
)

echo ==================================================
echo   账簿 · 本地记账看板
echo   数据库: %BOOKKEEPING_DB_PATH%
echo   访问地址: %URL%
echo   提示: 关闭此窗口即可停止服务，不占任何内存
echo ==================================================
echo.

start "" /min cmd /c "timeout /t 1 /nobreak >nul && start "" "%URL%""
"%PYTHON_BIN%" "%SCRIPT%" dashboard --host 127.0.0.1 --port %PORT%

if errorlevel 1 (
    echo.
    echo 启动失败，请检查上方错误信息。
    pause
)
