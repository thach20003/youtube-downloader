@echo off
chcp 65001 >nul
title YouTube Thumbnail & Subtitle Downloader - Desktop GUI
cd /d "%~dp0"

echo ========================================================
echo   YOUTUBE THUMBNAIL & SUBTITLE (.SRT) DOWNLOADER
echo ========================================================
echo.
echo [1/2] Dang kiem tra va cap nhat thu vien can thiet...
python -m pip install -r requirements.txt --upgrade yt-dlp --quiet --no-warn-script-location --disable-pip-version-check

echo [2/2] Dang khoi chay giao dien Desktop...
python app_gui.py

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [LOI] Khong the khoi chay. Vui long kiem tra Python da duoc cai dat hay chua!
    pause
)
