@echo off
chcp 65001 >nul
title 商标注册建议书工作台
cd /d "%~dp0"

echo.
echo   商标注册建议书工作台
echo   ----------------------------------------
echo   正在启动本地服务...
echo.

start "" /b "%~dp0.venv310\Scripts\python.exe" "%~dp0app\server.py"
timeout /t 2 >nul
start "" http://127.0.0.1:8765

echo   浏览器已打开： http://127.0.0.1:8765
echo.
echo   这个窗口关掉服务就停了。用完再关。
echo.
pause >nul
