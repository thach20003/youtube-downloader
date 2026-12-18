@echo off
chcp 65001 >nul
title YouTube Thumbnail & Subtitle Downloader - Web UI
cd /d "%~dp0"

echo ========================================================
echo   YOUTUBE THUMBNAIL & SUBTITLE (.SRT) DOWNLOADER (WEB)
echo ========================================================
echo.
echo [1/2] Dang kiem tra va cai dat thu vien can thiet...
python -m pip install -r requirements.txt --quiet --no-warn-script-location

echo [2/2] Dang khoi chay Web Server tai http://localhost:5000 ...
python app_web.py

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [LOI] Khong the khoi chay. Vui long kiem tra Python da duoc cai dat hay chua!
    pause
)
