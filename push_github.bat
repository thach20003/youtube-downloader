@echo off
chcp 65001 >nul
title Day du an YouTube Downloader len GitHub
cd /d "%~dp0"

echo ============================================================
echo   DAY DU AN YOUTUBE DOWNLOADER LEN GITHUB
echo ============================================================
echo.

where git >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [LOI] May chua cai dat Git!
    echo Ban co the tai Git tai: https://git-scm.com/download/win
    echo Hoac dung GitHub Desktop de day thu muc nay len GitHub.
    pause
    exit /b 1
)

if not exist ".git" (
    git init
    git branch -M main
)

set "REPO_URL="
for /f "delims=" %%U in ('git remote get-url origin 2^>nul') do set "REPO_URL=%%U"

if not defined REPO_URL (
    echo Hay tao 1 Repository trong (Public) tren https://github.com/new truoc.
    echo Sau do dan duong link Repo vao day (VD: https://github.com/TenCuaBan/youtube-downloader):
    set /p "REPO_URL=Link GitHub Repo: "
)

if not defined REPO_URL (
    echo [LOI] Ban chua nhap link GitHub Repo!
    pause
    exit /b 1
)

:: Chuan hoa bo dau / cuoi va .git de luu update_config.json
powershell -NoProfile -Command "$u = $env:REPO_URL.Trim().TrimEnd('/'); if ($u.EndsWith('.git')) { $u = $u.Substring(0, $u.Length - 4) }; $cfg = @{ update_url = ($u + '/releases/latest/download/YouTube_Tool_Portable.zip') } | ConvertTo-Json; [System.IO.File]::WriteAllText((Join-Path $PWD 'update_config.json'), $cfg, (New-Object System.Text.UTF8Encoding $false))"

git remote get-url origin >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    git remote add origin "%REPO_URL%"
) else (
    git remote set-url origin "%REPO_URL%"
)

git add .
git commit -m "Cap nhat YouTube Downloader"
git push -u origin main

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [LOI] Day len GitHub that bai! Hay kiem tra dang nhap GitHub hoac quyen truy cap Repo.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo   [OK] DA DAY LEN GITHUB THANH CONG!
echo   Hay vao tab Actions tren GitHub cho ~2 phut de tu dong dong goi
echo   file YouTube_Tool_Portable.zip trong muc Releases (latest).
echo ============================================================
pause
