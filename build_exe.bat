@echo off
title Packaging YouTube Downloader to EXE
cd /d "%~dp0"
taskkill /F /IM YouTubeDownloader.exe >nul 2>&1
python build_exe.py
pause
