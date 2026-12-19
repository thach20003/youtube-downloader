import os
import sys
import json
import py_compile
import socket
import shutil
import subprocess
import zipfile
from datetime import datetime, timezone, timedelta


def get_local_lan_ip() -> str:
    """Lấy địa chỉ IP LAN hiện tại của máy để hỗ trợ máy cùng Wi-Fi cập nhật 1-click."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    return ""


def create_desktop_shortcut(exe_path: str, shortcut_name: str = "YouTube Downloader"):
    """Tạo phím tắt (Shortcut .lnk) ngoài màn hình Desktop của Windows."""
    try:
        work_dir = os.path.dirname(os.path.abspath(exe_path))
        target_path = os.path.abspath(exe_path)

        env = os.environ.copy()
        env["YTD_EXE"] = target_path
        env["YTD_DIR"] = work_dir
        env["YTD_NAME"] = f"{shortcut_name}.lnk"

        # PowerShell lấy chính xác thư mục Desktop (kể cả khi dùng OneDrive)
        ps_cmd = (
            "$ws = New-Object -ComObject WScript.Shell; "
            "$desktop = $ws.SpecialFolders('Desktop'); "
            "if (-not $desktop) { $desktop = [Environment]::GetFolderPath('Desktop') }; "
            "$lnk = Join-Path $desktop $env:YTD_NAME; "
            "$s = $ws.CreateShortcut($lnk); "
            "$s.TargetPath = $env:YTD_EXE; "
            "$s.WorkingDirectory = $env:YTD_DIR; "
            "$s.IconLocation = $env:YTD_EXE + ',0'; "
            "$s.Description = 'YouTube Thumbnail and Subtitle Downloader'; "
            "$s.Save(); "
            "if (-not (Test-Path $lnk)) { exit 1 }"
        )

        ret = subprocess.call(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd], env=env)
        if ret == 0:
            print(f"[OK] Da tao thanh cong bieu tuong Shortcut tren man hinh Desktop: '{shortcut_name}.lnk'")
            return True
    except Exception as e:
        print(f"[Canh bao] Khong the tao Shortcut tren Desktop: {e}")
    return False


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    print("=" * 65)
    print("   DONG GOI YOUTUBE DOWNLOADER THANH FILE EXE DOC LAP")
    print("=" * 65)

    base_dir = os.path.dirname(os.path.abspath(__file__))
    os.chdir(base_dir)

    # 0. Kiem tra va tat tien trinh cu neu dang chay
    print("\n[Chu y] Dang kiem tra va tat YouTubeDownloader.exe cu (neu dang mo)...")
    try:
        subprocess.call(["taskkill", "/F", "/IM", "YouTubeDownloader.exe"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass

    old_exe = os.path.join(base_dir, "dist", "YouTubeDownloader.exe")
    if os.path.exists(old_exe):
        try:
            os.remove(old_exe)
        except Exception:
            try:
                import time
                time.sleep(1)
                os.remove(old_exe)
            except Exception:
                print("\n" + "!" * 65)
                print("[CANH BAO] File YouTubeDownloader.exe dang mo boi mot chuong trinh khac!")
                print("Vui long dong phan mem YouTubeDownloader roi chay lai build_exe.bat")
                print("!" * 65 + "\n")
                sys.exit(1)

    # 1. Kiem tra va cai dat thu vien
    print("\n[1/5] Dang kiem tra va cap nhat thu vien (PyInstaller, yt-dlp moi nhat, Pillow)...")
    req_file = os.path.join(base_dir, "requirements.txt")
    try:
        subprocess.check_call([
            sys.executable, "-m", "pip", "install", "-r", req_file,
            "--upgrade", "yt-dlp",
            "--quiet", "--no-warn-script-location", "--disable-pip-version-check"
        ])
    except Exception as e:
        print(f"[CANH BAO] Khong the cai dat requirements qua pip: {e}")

    # 2. Chay PyInstaller de dong goi
    print("\n[2/5] Dang dong goi app_gui.py thanh file YouTubeDownloader.exe...")
    print("      (Qua trinh nay mat khoang 30 giay - 1 phut, xin vui long cho...)")

    for src_name in ("app_gui.py", "downloader.py"):
        src_p = os.path.join(base_dir, src_name)
        if not os.path.isfile(src_p):
            print(f"[LOI] Thieu file ma nguon bat buoc: {src_p}")
            sys.exit(1)
        try:
            py_compile.compile(src_p, doraise=True)
        except py_compile.PyCompileError as exc:
            print(f"[LOI] File {src_name} bi loi cu phap: {exc}")
            sys.exit(1)

    dist_dir = os.path.join(base_dir, "dist")
    os.makedirs(dist_dir, exist_ok=True)
    tz_vn = timezone(timedelta(hours=7))
    now_vn = datetime.now(tz_vn).strftime("%d/%m/%Y %H:%M")
    gh_run = os.environ.get("GITHUB_RUN_NUMBER", "").strip()
    gh_sha = os.environ.get("GITHUB_SHA", "").strip()[:7]
    version_meta_path = os.path.join(dist_dir, "version.json")
    with open(version_meta_path, "w", encoding="utf-8") as vf:
        json.dump({
            "build": f"Build #{gh_run}" if gh_run else "Local",
            "run_number": gh_run,
            "commit": gh_sha,
            "built_at": now_vn,
        }, vf, ensure_ascii=False, indent=2)

    pyinstaller_cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name", "YouTubeDownloader",
        "--paths", base_dir,
        "--hidden-import", "downloader",
        "--add-data", f"{version_meta_path}{os.pathsep}.",
        "--collect-all", "yt_dlp",
        "--copy-metadata", "yt-dlp",
        "app_gui.py"
    ]

    try:
        ret = subprocess.call(pyinstaller_cmd)
        if ret != 0:
            print("\n[LOI] PyInstaller tra ve ma loi. Dong goi that bai!")
            sys.exit(1)
    except Exception as e:
        print(f"\n[LOI] Khong the chay PyInstaller: {e}")
        sys.exit(1)

    # 3. Chuan bi thu muc Portable
    print("\n[3/5] Dang tao goi YouTube_Tool_Portable de gui sang may khac...")
    portable_dir = os.path.join(dist_dir, "YouTube_Tool_Portable")

    if os.path.exists(portable_dir):
        shutil.rmtree(portable_dir, ignore_errors=True)
    os.makedirs(portable_dir, exist_ok=True)

    exe_path = os.path.join(dist_dir, "YouTubeDownloader.exe")
    if not os.path.exists(exe_path):
        print(f"[LOI] Khong tim thay file {exe_path}")
        sys.exit(1)

    # Copy file EXE vao thu muc Portable
    shutil.copy2(exe_path, portable_dir)

    # Copy thu muc chrome_extension
    chrome_ext_src = os.path.join(base_dir, "chrome_extension")
    chrome_ext_dst = os.path.join(portable_dir, "chrome_extension")
    if os.path.exists(chrome_ext_src):
        shutil.copytree(chrome_ext_src, chrome_ext_dst, dirs_exist_ok=True)

    # Tao file Tao_Shortcut_Desktop.bat danh cho may khac
    shortcut_bat_content = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "set \"APP_DIR=%~dp0\"\r\n"
        "if \"%APP_DIR:~-1%\"==\"\\\" set \"APP_DIR=%APP_DIR:~0,-1%\"\r\n"
        "set \"EXE_PATH=%APP_DIR%\\YouTubeDownloader.exe\"\r\n"
        "\r\n"
        "if not exist \"%EXE_PATH%\" (\r\n"
        "    echo [LOI] Khong tim thay file YouTubeDownloader.exe trong thu muc nay!\r\n"
        "    echo Hay chac chan ban da GIAI NEN file ZIP truoc khi chay file nay.\r\n"
        "    pause\r\n"
        "    exit /b 1\r\n"
        ")\r\n"
        "\r\n"
        "powershell -NoProfile -ExecutionPolicy Bypass -Command \"$ws = New-Object -ComObject WScript.Shell; $desktop = $ws.SpecialFolders('Desktop'); if (-not $desktop) { $desktop = [Environment]::GetFolderPath('Desktop') }; $lnk = Join-Path $desktop 'YouTube Downloader.lnk'; $s = $ws.CreateShortcut($lnk); $s.TargetPath = $env:EXE_PATH; $s.WorkingDirectory = $env:APP_DIR; $s.IconLocation = $env:EXE_PATH + ',0'; $s.Description = 'YouTube Thumbnail and Subtitle Downloader'; $s.Save(); if (Test-Path $lnk) { Write-Host ('[OK] Da tao shortcut tai: ' + $lnk) -ForegroundColor Green } else { exit 1 }\"\r\n"
        "\r\n"
        "if %ERRORLEVEL% NEQ 0 (\r\n"
        "    echo.\r\n"
        "    echo [LOI] Khong the tu dong tao Shortcut tren Desktop!\r\n"
        "    echo Ban co the bam chuot phai vao YouTubeDownloader.exe -^> Send to -^> Desktop ^(create shortcut^).\r\n"
        "    pause\r\n"
        "    exit /b 1\r\n"
        ")\r\n"
        "\r\n"
        "echo.\r\n"
        "echo Hoan tat! Hay kiem tra bieu tuong \"YouTube Downloader\" ngoai man hinh Desktop.\r\n"
        "timeout /t 3 >nul\r\n"
    )
    with open(os.path.join(portable_dir, "Tao_Shortcut_Desktop.bat"), "w", encoding="ascii", errors="ignore", newline="") as f:
        f.write(shortcut_bat_content)

    # Tao file Huong_Dan.txt
    guide_text = (
        "HUONG DAN SU DUNG TOOL YOUTUBE DOWNLOADER\n"
        "==========================================================\n"
        "1. Nhap dup vao file YouTubeDownloader.exe de mo phan mem.\n"
        "2. Nhanh hon: Nhap dup vao 'Tao_Shortcut_Desktop.bat' de dua icon ra Desktop!\n"
        "3. Phan mem hoan toan doc lap, khong can cai dat Python hay bat ky thu vien nao!\n"
        "4. Cap nhat phien ban moi: Bam nut 'Cap nhat Tool' ngay tren goc phai giao dien.\n\n"
        "TINH NANG CLICK MO VIDEO LA TU DONG BAT LINK:\n"
        "- Mo Chrome hoac Edge, vao: chrome://extensions hoac edge://extensions\n"
        "- Bat 'Che do danh cho nha phat trien' (Developer mode) o goc tren ben phai\n"
        "- Bam 'Tai tien ich da giai nen' (Load unpacked) va chon thu muc chrome_extension\n"
        "==========================================================\n"
    )
    with open(os.path.join(portable_dir, "Huong_Dan.txt"), "w", encoding="utf-8") as f:
        f.write(guide_text)

    # Tao/copy update_config.json (tu dong gan link GitHub Releases neu build tren GitHub Actions)
    root_cfg_path = os.path.join(base_dir, "update_config.json")
    cfg_data = {"update_url": ""}
    if os.path.isfile(root_cfg_path):
        try:
            with open(root_cfg_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                if isinstance(loaded, dict):
                    cfg_data.update(loaded)
        except Exception:
            pass
    else:
        try:
            with open(root_cfg_path, "w", encoding="utf-8") as f:
                json.dump(cfg_data, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    gh_repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if gh_repo and not cfg_data.get("update_url"):
        cfg_data["update_url"] = f"https://github.com/{gh_repo}/releases/latest/download/YouTube_Tool_Portable.zip"

    if not gh_repo:
        lan_ip = get_local_lan_ip()
        if lan_ip:
            cfg_data["lan_url"] = f"http://{lan_ip}:5056/YouTube_Tool_Portable.zip"
    with open(os.path.join(portable_dir, "update_config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg_data, f, ensure_ascii=False, indent=2)

    # 4. Nen thanh file ZIP
    print("\n[4/5] Dang tao file nen YouTube_Tool_Portable.zip...")
    zip_path = os.path.join(dist_dir, "YouTube_Tool_Portable.zip")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(portable_dir):
            for file in files:
                full_path = os.path.join(root, file)
                rel_path = os.path.relpath(full_path, portable_dir)
                zf.write(full_path, os.path.join("YouTube_Tool_Portable", rel_path))

    # 5. Tao Shortcut ngay ngoai man hinh Desktop (bo qua tren may chu CI)
    is_ci = bool(os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS"))
    if not is_ci:
        print("\n[5/5] Dang tao bieu tuong Shortcut ngoai man hinh Desktop de su dung ngay...")
        create_desktop_shortcut(exe_path, "YouTube Downloader")

    print("\n" + "=" * 65)
    print("   DONG GOI & CAI DAT HOAN TAT!")
    print("=" * 65)
    if not is_ci:
        print("[OK] Bieu tuong 'YouTube Downloader' da duoc tao tren Desktop.")
        print("  -> Ban co the ra ngoai man hinh Desktop va mo len su dung ngay!")
    print(f"[OK] File ZIP de gui sang may khac: {zip_path}")
    print("=" * 65)

    # Mo thu muc dist (bo qua khi dang tu dong update tu trong app hoac tren CI)
    if sys.platform == "win32" and not is_ci and "--no-open-folder" not in sys.argv:
        try:
            os.startfile(dist_dir)
        except Exception:
            pass


if __name__ == "__main__":
    main()
