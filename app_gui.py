import os
import re
import sys
import json
import html
import shutil
import zipfile
import tempfile
import subprocess
import threading
import concurrent.futures
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import List, Dict, Optional

try:
    import requests
except ImportError:
    requests = None

from downloader import YouTubeTool, extract_video_id, sanitize_filename, clean_video_title, detect_video_language, is_channel_url, fetch_url

DEFAULT_SOURCE_DIR = r"C:\Users\Admin\.gemini\antigravity\scratch\youtube-downloader"
DEFAULT_REMOTE_UPDATE_URL = "https://github.com/thach20003/youtube-downloader/releases/latest/download/YouTube_Tool_Portable.zip"
APP_VERSION = "v1.9"


def get_app_version_text() -> str:
    """Đọc thông tin build từ version.json đóng gói kèm EXE (nếu có) để hiển thị rõ phiên bản đang chạy."""
    search_dirs = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        search_dirs.append(meipass)
    if getattr(sys, "frozen", False):
        search_dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
    else:
        search_dirs.append(os.path.dirname(os.path.abspath(__file__)))

    for base_d in search_dirs:
        vpath = os.path.join(base_d, "version.json")
        if os.path.isfile(vpath):
            try:
                with open(vpath, "r", encoding="utf-8") as f:
                    meta = json.load(f)
                build_lbl = (meta.get("build") or "").strip()
                built_at = (meta.get("built_at") or "").strip()
                parts = [APP_VERSION]
                if build_lbl:
                    parts.append(build_lbl)
                text = " • ".join(parts)
                if built_at:
                    text += f" ({built_at})"
                return text
            except Exception:
                pass
    return f"{APP_VERSION} (Python)" if not getattr(sys, "frozen", False) else APP_VERSION


# ==============================================================================
# HTTP Server nền nhận link từ Tiện ích Chrome / Tampermonkey (Cổng 5055)
# ==============================================================================
app_instance = None

class QueueReceiverHandler(BaseHTTPRequestHandler):
    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def do_POST(self):
        if self.path == "/api/add_queue":
            try:
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length)
                data = json.loads(body.decode("utf-8"))
                url = data.get("url")
                title = data.get("title")
                caption_tracks = data.get("caption_tracks") or []
                if url and app_instance:
                    app_instance.after(0, app_instance.on_external_video_received, url, title, caption_tracks)
                
                self.send_response(200)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"status": "ok", "message": "Video added to queue"}')
            except Exception as e:
                self.send_response(500)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.end_headers()
                self.wfile.write(str(e).encode("utf-8"))
        else:
            self.send_error(404)

    def log_message(self, format, *args):
        return  # Tắt log console để màn hình sạch


def start_local_receiver_server(port=5055):
    try:
        server = HTTPServer(("127.0.0.1", port), QueueReceiverHandler)
        server.serve_forever()
    except Exception as e:
        print(f"Không thể khởi động bộ nhận link cổng {port}: {e}")


class LanUpdateHandler(BaseHTTPRequestHandler):
    """HTTP Server nội bộ trên Wi-Fi/LAN giúp các máy khác bấm 1 nút Update là kéo bản mới về."""
    zip_file_path = ""

    def do_GET(self):
        if self.path == "/ping":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')
            return

        if self.path == "/YouTube_Tool_Portable.zip" and self.zip_file_path and os.path.isfile(self.zip_file_path):
            try:
                file_size = os.path.getsize(self.zip_file_path)
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(file_size))
                self.end_headers()
                with open(self.zip_file_path, "rb") as f:
                    while True:
                        chunk = f.read(262144)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            except Exception:
                pass
            return

        self.send_error(404)

    def log_message(self, format, *args):
        return


def start_lan_update_server(zip_path: str, port: int = 5056):
    try:
        LanUpdateHandler.zip_file_path = zip_path
        server = HTTPServer(("0.0.0.0", port), LanUpdateHandler)
        server.serve_forever()
    except Exception:
        pass


# ==============================================================================
# Giao diện chính YouTube Batch Downloader (Tự nhận diện ngôn ngữ Hàn/Nhật)
# ==============================================================================
class YouTubeBatchDownloaderGUI(tk.Tk):
    def __init__(self):
        super().__init__()
        global app_instance
        app_instance = self

        self.app_version_text = get_app_version_text()
        self.title(f"YouTube Batch Downloader [{self.app_version_text}] - Tự Động Tải Đúng Ngôn Ngữ Sub")
        self.geometry("1040x780")
        self.minsize(920, 660)
        self.configure(bg="#18181b")

        self.tool = YouTubeTool()
        self.queue_items: List[Dict] = []  # Danh sách video chờ
        self.is_downloading = False
        self.is_scanning_channel = False
        self.stop_requested = False
        self.last_clipboard = ""
        self.current_executor = None
        self._drag_start_item = None

        # Thư mục lưu mặc định: Downloads
        default_dl = os.path.join(os.path.expanduser("~"), "Downloads")
        if not os.path.exists(default_dl):
            default_dl = os.path.expanduser("~")
        self.output_dir = tk.StringVar(value=default_dl)

        # Cài đặt
        self.auto_clipboard_var = tk.BooleanVar(value=True)
        # YÊU CẦU ĐỦ CẢ ẢNH VÀ SRT MỚI CHO TẢI (Mặc định: BẬT)
        self.require_both_var = tk.BooleanVar(value=True)

        self._setup_styles()
        self._build_ui()

        # 1. Bật Server nền nhận link khi click mở video trên trình duyệt
        threading.Thread(target=start_local_receiver_server, daemon=True).start()

        # 1b. Nếu đang chạy trên máy chính có gói ZIP, bật cổng chia sẻ cập nhật 1-click cho máy cùng Wi-Fi/LAN
        src_dir = self._find_source_project_dir()
        if src_dir:
            lan_zip = os.path.join(src_dir, "dist", "YouTube_Tool_Portable.zip")
            threading.Thread(target=start_lan_update_server, args=(lan_zip,), daemon=True).start()

        # 2. Vòng lặp dự phòng theo dõi Clipboard
        self.after(1000, self._clipboard_monitor_loop)

    def _setup_styles(self):
        self.style = ttk.Style(self)
        try:
            self.style.theme_use("clam")
        except Exception:
            pass

        self.style.configure(".", background="#18181b", foreground="#f4f4f5")
        self.style.configure("TLabel", background="#18181b", foreground="#f4f4f5", font=("Segoe UI", 10))
        self.style.configure("Treeview", 
                             background="#27272a", 
                             foreground="#ffffff", 
                             fieldbackground="#27272a", 
                             font=("Segoe UI", 9),
                             rowheight=28)
        self.style.configure("Treeview.Heading", 
                             background="#3f3f46", 
                             foreground="#f4f4f5", 
                             font=("Segoe UI", 9, "bold"))
        self.style.map("Treeview", background=[("selected", "#2563eb")], foreground=[("selected", "#ffffff")])
        self.style.configure("Horizontal.TProgressbar", background="#ef4444", troughcolor="#27272a")

    def _build_ui(self):
        # 1. Header Frame
        header = tk.Frame(self, bg="#18181b", pady=10)
        header.pack(fill="x", padx=16)

        title_row = tk.Frame(header, bg="#18181b")
        title_row.pack(fill="x")

        tk.Label(
            title_row,
            text="🎬 YouTube Downloader",
            font=("Segoe UI", 16, "bold"),
            bg="#18181b",
            fg="#ef4444"
        ).pack(side="left")

        # Nút cập nhật đồng bộ bản mới nhất
        btn_update = tk.Button(
            title_row,
            text="🔄 Cập nhật Tool",
            font=("Segoe UI", 9, "bold"),
            bg="#059669",
            fg="#ffffff",
            activebackground="#047857",
            activeforeground="#ffffff",
            relief="flat",
            padx=10,
            pady=3,
            cursor="hand2",
            command=self.on_update_tool
        )
        btn_update.pack(side="right", padx=(8, 0))

        # Nút hướng dẫn cài extension
        btn_ext_guide = tk.Button(
            title_row,
            text="🌐 Bật tự động bắt link khi Click video YouTube",
            font=("Segoe UI", 9, "bold"),
            bg="#0369a1",
            fg="#ffffff",
            activebackground="#0284c7",
            activeforeground="#ffffff",
            relief="flat",
            padx=10,
            pady=3,
            cursor="hand2",
            command=self.show_extension_guide
        )
        btn_ext_guide.pack(side="right", padx=(8, 0))

        # Checkbox clipboard
        chk_clip = tk.Checkbutton(
            title_row,
            text="📋 Bắt link khi Copy",
            variable=self.auto_clipboard_var,
            font=("Segoe UI", 8),
            bg="#18181b",
            fg="#a1a1aa",
            activebackground="#18181b",
            activeforeground="#38bdf8",
            selectcolor="#27272a",
            cursor="hand2"
        )
        chk_clip.pack(side="right")

        tk.Label(
            header,
            text="Tự động nhận diện ngôn ngữ video: Tiêu đề tiếng Hàn ➔ Tải Sub tiếng Hàn (.ko.srt), Tiêu đề tiếng Nhật ➔ Sub tiếng Nhật (.ja.srt)!",
            font=("Segoe UI", 9),
            bg="#18181b",
            fg="#38bdf8"
        ).pack(anchor="w", pady=(2, 0))

        # 2. Controls & Input Card
        ctrl_card = tk.Frame(self, bg="#27272a", bd=1, relief="flat", padx=12, pady=10)
        ctrl_card.pack(fill="x", padx=16, pady=4)

        # Row 1: Thư mục lưu & Ngôn ngữ phụ đề
        row1 = tk.Frame(ctrl_card, bg="#27272a")
        row1.pack(fill="x", pady=(0, 6))

        tk.Label(row1, text="📁 Thư mục lưu:", font=("Segoe UI", 9, "bold"), bg="#27272a", fg="#f4f4f5").pack(side="left")
        entry_dir = tk.Entry(row1, textvariable=self.output_dir, font=("Segoe UI", 9), bg="#3f3f46", fg="#fff", relief="flat", bd=4)
        entry_dir.pack(side="left", fill="x", expand=True, padx=(6, 6))

        tk.Button(row1, text="Chọn...", font=("Segoe UI", 8), bg="#52525b", fg="#fff", relief="flat", cursor="hand2", command=self.on_browse_dir).pack(side="left", padx=(0, 16))

        tk.Label(row1, text="🌐 Ngôn ngữ Sub:", font=("Segoe UI", 9, "bold"), bg="#27272a", fg="#38bdf8").pack(side="left")
        self.combo_lang = ttk.Combobox(
            row1,
            values=[
                "🎯 Tự động theo video (Hàn tải Sub Hàn, Nhật tải Sub Nhật)",
                "🇰🇷 Ưu tiên Tiếng Hàn (ko)",
                "🇯🇵 Ưu tiên Tiếng Nhật (ja)",
            ],
            state="readonly",
            width=38,
            font=("Segoe UI", 9)
        )
        self.combo_lang.set("🎯 Tự động theo video (Hàn tải Sub Hàn, Nhật tải Sub Nhật)")
        self.combo_lang.pack(side="left", padx=(6, 0))

        # Row 2: Quy tắc tải & Số luồng tải song song
        row2 = tk.Frame(ctrl_card, bg="#27272a")
        row2.pack(fill="x", pady=(0, 8))

        chk_both = tk.Checkbutton(
            row2,
            text="🔒 Bắt buộc đủ cả ảnh & Sub (.srt) mới tải (Thiếu sẽ giữ lại báo lỗi)",
            variable=self.require_both_var,
            font=("Segoe UI", 9, "bold"),
            bg="#27272a",
            fg="#4ade80",
            activebackground="#27272a",
            activeforeground="#86efac",
            selectcolor="#18181b",
            cursor="hand2"
        )
        chk_both.pack(side="left")

        tk.Label(row2, text="⚡ Tải song song:", font=("Segoe UI", 9, "bold"), bg="#27272a", fg="#facc15").pack(side="left", padx=(20, 0))
        self.combo_threads = ttk.Combobox(
            row2,
            values=[
                "8 file cùng lúc (Ổn định)",
                "15 file cùng lúc (Khuyên dùng - Siêu tốc)",
                "20 file cùng lúc (Cực nhanh)",
                "30 file cùng lúc (Tối đa - Siêu tốc)"
            ],
            state="readonly",
            width=32,
            font=("Segoe UI", 9)
        )
        self.combo_threads.set("15 file cùng lúc (Khuyên dùng - Siêu tốc)")
        self.combo_threads.pack(side="left", padx=(6, 0))

        # Row 3: Nhập link trực tiếp hoặc dán nhiều link
        input_row = tk.Frame(ctrl_card, bg="#27272a")
        input_row.pack(fill="x", pady=(0, 8))

        tk.Label(input_row, text="🔗 Link Video:", font=("Segoe UI", 9, "bold"), bg="#27272a", fg="#f4f4f5").pack(side="left", padx=(0, 6))
        self.url_entry = tk.Entry(input_row, font=("Segoe UI", 10), bg="#3f3f46", fg="#ffffff", insertbackground="#ffffff", relief="flat", bd=5)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.url_entry.bind("<Return>", lambda e: self.on_add_single_link())

        tk.Button(input_row, text="➕ Thêm link", font=("Segoe UI", 9, "bold"), bg="#2563eb", fg="#fff", relief="flat", padx=10, pady=4, cursor="hand2", command=self.on_add_single_link).pack(side="left", padx=(0, 6))
        tk.Button(input_row, text="📝 Dán nhiều link...", font=("Segoe UI", 9, "bold"), bg="#475569", fg="#fff", relief="flat", padx=10, pady=4, cursor="hand2", command=self.on_open_multi_dialog).pack(side="left", padx=(0, 6))
        tk.Button(input_row, text="🧹 Xóa video bỏ qua", font=("Segoe UI", 9), bg="#713f12", fg="#fef08a", relief="flat", padx=8, pady=4, cursor="hand2", command=self.on_clear_skipped).pack(side="left", padx=(0, 6))
        tk.Button(input_row, text="🗑️ Xóa hết", font=("Segoe UI", 9), bg="#52525b", fg="#fff", relief="flat", padx=8, pady=4, cursor="hand2", command=self.on_clear_queue).pack(side="left")

        # Row 4: Dán link Kênh YouTube (Chỉ lấy video dài, bỏ qua Shorts)
        channel_row = tk.Frame(ctrl_card, bg="#27272a")
        channel_row.pack(fill="x")

        tk.Label(channel_row, text="📺 Link Kênh (Chỉ video dài):", font=("Segoe UI", 9, "bold"), bg="#27272a", fg="#c084fc").pack(side="left", padx=(0, 6))
        self.channel_entry = tk.Entry(channel_row, font=("Segoe UI", 10), bg="#3f3f46", fg="#ffffff", insertbackground="#ffffff", relief="flat", bd=5)
        self.channel_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.channel_entry.bind("<Return>", lambda e: self.on_fetch_channel(auto_download=False))

        tk.Button(channel_row, text="📋 Dán", font=("Segoe UI", 9), bg="#52525b", fg="#fff", relief="flat", padx=8, pady=4, cursor="hand2", command=self.on_paste_channel_link).pack(side="left", padx=(0, 6))
        self.btn_scan_channel = tk.Button(channel_row, text="🔍 Lấy Video Kênh", font=("Segoe UI", 9, "bold"), bg="#7c3aed", fg="#fff", relief="flat", padx=10, pady=4, cursor="hand2", command=lambda: self.on_fetch_channel(auto_download=False))
        self.btn_scan_channel.pack(side="left", padx=(0, 6))
        self.btn_scan_dl_channel = tk.Button(channel_row, text="🚀 Lấy & Tải Kênh", font=("Segoe UI", 9, "bold"), bg="#059669", fg="#fff", relief="flat", padx=10, pady=4, cursor="hand2", command=lambda: self.on_fetch_channel(auto_download=True))
        self.btn_scan_dl_channel.pack(side="left")

        # 3. Table / Queue List
        table_frame = tk.Frame(self, bg="#18181b")
        table_frame.pack(fill="both", expand=True, padx=16, pady=6)

        columns = ("id", "title", "url", "status")
        self.tree = ttk.Treeview(table_frame, columns=columns, show="headings", selectmode="extended")

        self.tree.heading("id", text="ID Video")
        self.tree.heading("title", text="Tên Video (Click / Giữ Shift-Ctrl hoặc Kéo chuột để chọn nhiều dòng xóa)")
        self.tree.heading("url", text="Đường dẫn")
        self.tree.heading("status", text="Trạng thái")

        self.tree.column("id", width=110, anchor="center")
        self.tree.column("title", width=420, anchor="w")
        self.tree.column("url", width=200, anchor="w")
        self.tree.column("status", width=160, anchor="center")

        # Đặt màu chữ cho từng trạng thái:
        self.tree.tag_configure("skipped", foreground="#f87171")      # Màu đỏ/cam nổi bật cho video thiếu SRT
        self.tree.tag_configure("downloading", foreground="#38bdf8")  # Màu xanh dương khi đang tải
        self.tree.tag_configure("normal", foreground="#f4f4f5")       # Màu trắng bình thường

        # Hỗ trợ chọn từng dòng, bôi đen kéo chuột nhiều dòng, Ctrl+A, Delete và Chuột phải
        self.tree.bind("<<TreeviewSelect>>", self._on_tree_select_changed)
        self.tree.bind("<Delete>", lambda e: self.on_delete_selected())
        self.tree.bind("<BackSpace>", lambda e: self.on_delete_selected())
        self.tree.bind("<Control-a>", self._on_select_all_rows)
        self.tree.bind("<Control-A>", self._on_select_all_rows)
        self.tree.bind("<ButtonPress-1>", self._on_tree_drag_start)
        self.tree.bind("<B1-Motion>", self._on_tree_drag_motion)
        self.tree.bind("<ButtonRelease-1>", self._on_tree_drag_end)
        self.tree.bind("<Button-3>", self._on_tree_right_click)

        # Menu chuột phải trên bảng
        self.tree_menu = tk.Menu(self, tearoff=0, bg="#27272a", fg="#f4f4f5", activebackground="#2563eb", activeforeground="#ffffff")
        self.tree_menu.add_command(label="🗑️ Xóa các video đang chọn (Delete)", command=self.on_delete_selected)
        self.tree_menu.add_separator()
        self.tree_menu.add_command(label="✅ Chọn tất cả (Ctrl+A)", command=self._on_select_all_rows)
        self.tree_menu.add_command(label="🔄 Bỏ chọn tất cả", command=lambda: self.tree.selection_remove(self.tree.selection()))
        self.tree_menu.add_command(label="🧹 Xóa video thiếu SRT / lỗi", command=self.on_clear_skipped)

        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)

        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # 4. Progress Bar & Action Footer
        action_card = tk.Frame(self, bg="#27272a", padx=12, pady=10)
        action_card.pack(fill="x", padx=16, pady=4)

        # Progress bar
        prog_row = tk.Frame(action_card, bg="#27272a")
        prog_row.pack(fill="x", pady=(0, 8))

        self.lbl_progress = tk.Label(prog_row, text="Đang chờ: 0 video", font=("Segoe UI", 9, "bold"), bg="#27272a", fg="#facc15")
        self.lbl_progress.pack(side="left")

        self.progress_bar = ttk.Progressbar(prog_row, orient="horizontal", mode="determinate")
        self.progress_bar.pack(side="right", fill="x", expand=True, padx=(12, 0))

        # Big Action Buttons
        btn_row = tk.Frame(action_card, bg="#27272a")
        btn_row.pack(fill="x")

        self.btn_start = tk.Button(
            btn_row,
            text="🚀 TẢI TẤT CẢ (Tải Song Song Đa Luồng Siêu Tốc)",
            font=("Segoe UI", 11, "bold"),
            bg="#ef4444",
            fg="#ffffff",
            activebackground="#dc2626",
            activeforeground="#ffffff",
            relief="flat",
            padx=16,
            pady=8,
            cursor="hand2",
            command=self.start_batch_download
        )
        self.btn_start.pack(side="left", padx=(0, 8))

        self.btn_stop = tk.Button(
            btn_row,
            text="⏹️ Dừng",
            font=("Segoe UI", 9, "bold"),
            bg="#52525b",
            fg="#ffffff",
            relief="flat",
            padx=12,
            pady=8,
            cursor="hand2",
            state="disabled",
            command=self.stop_download
        )
        self.btn_stop.pack(side="left", padx=(0, 8))

        self.btn_delete_selected = tk.Button(
            btn_row,
            text="🗑️ Xóa đã chọn (Del)",
            font=("Segoe UI", 9, "bold"),
            bg="#7f1d1d",
            fg="#fecaca",
            activebackground="#991b1b",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=8,
            cursor="hand2",
            command=self.on_delete_selected
        )
        self.btn_delete_selected.pack(side="left", padx=(0, 8))

        tk.Button(
            btn_row,
            text="📂 Mở thư mục lưu",
            font=("Segoe UI", 9),
            bg="#3f3f46",
            fg="#ffffff",
            relief="flat",
            padx=10,
            pady=8,
            cursor="hand2",
            command=self.on_open_folder
        ).pack(side="right")

        # 5. Status Footer + Tên phiên bản ở thanh dưới cùng
        footer_frame = tk.Frame(self, bg="#27272a")
        footer_frame.pack(side="bottom", fill="x")

        self.status_bar = tk.Label(
            footer_frame,
            text="🟢 Đang lắng nghe: Mở video trên YouTube sẽ tự động thêm link vào tool!",
            font=("Segoe UI", 9),
            bg="#27272a",
            fg="#4ade80",
            anchor="w",
            padx=16,
            pady=6
        )
        self.status_bar.pack(side="left", fill="x", expand=True)

        self.lbl_version = tk.Label(
            footer_frame,
            text=f"🏷️ Phiên bản: {self.app_version_text}",
            font=("Segoe UI", 9, "bold"),
            bg="#27272a",
            fg="#38bdf8",
            anchor="e",
            padx=16,
            pady=6
        )
        self.lbl_version.pack(side="right")

    def get_max_workers(self) -> int:
        """Lấy số luồng tải song song từ combobox."""
        try:
            val = self.combo_threads.get()
            num = int(val.split()[0])
            return max(1, min(num, 30))
        except Exception:
            return 15

    def get_preferred_lang(self) -> str:
        """Lấy mã ngôn ngữ ưu tiên từ combobox (chỉ Tiếng Hàn / Tiếng Nhật)."""
        try:
            val = self.combo_lang.get()
            if "Tiếng Hàn" in val or "(ko)" in val:
                return "ko"
            elif "Tiếng Nhật" in val or "(ja)" in val:
                return "ja"
        except Exception:
            pass
        return "auto"

    def set_status(self, text: str, color="#4ade80"):
        self.status_bar.config(text=text, fg=color)

    # ==========================
    # Nhận link tự động từ Trình duyệt (Khi Click mở video)
    # ==========================
    def on_external_video_received(self, url: str, title: str = None, caption_tracks: list = None):
        """Được gọi khi người dùng bấm click mở 1 video trên YouTube ở trình duyệt."""
        vid_id = extract_video_id(url)
        if not vid_id:
            return

        if self._is_in_queue(vid_id):
            return

        self._add_to_queue(url, vid_id, title=title, caption_tracks=caption_tracks)
        self.set_status(f"⚡ Đã tự động nhận video: [{vid_id}] (Hàng chờ: {len(self.queue_items)} video)", "#38bdf8")

    def show_extension_guide(self):
        """Hiển thị hướng dẫn bật tính năng tự động nhận link khi click video."""
        if getattr(sys, 'frozen', False):
            base_dir = os.path.dirname(sys.executable)
        else:
            base_dir = os.path.dirname(os.path.abspath(__file__))
        ext_folder = os.path.abspath(os.path.join(base_dir, "chrome_extension"))
        msg = (
            "Cách bật tự động nhận link khi bạn Click mở video trên YouTube:\n\n"
            "Bước 1: Mở trình duyệt Chrome / Edge / Cốc Cốc.\n"
            "Bước 2: Truy cập đường dẫn: chrome://extensions (hoặc edge://extensions).\n"
            "Bước 3: Bật công tắc 'Chế độ dành cho nhà phát triển' (Developer mode) ở góc trên bên phải.\n"
            "Bước 4: Bấm 'Tải tiện ích đã giải nén' (Load unpacked) và chọn thư mục:\n"
            f"{ext_folder}\n\n"
            "-> Xong! Từ nay mỗi khi bạn click mở xem video bất kỳ trên YouTube, link sẽ tự động nhảy thẳng vào Tool này!"
        )
        
        dlg = tk.Toplevel(self)
        dlg.title("Hướng dẫn kết nối Trình duyệt")
        dlg.geometry("620x350")
        dlg.configure(bg="#18181b")
        dlg.transient(self)

        tk.Label(dlg, text="🚀 Kết nối Tự Động Bắt Link Trình Duyệt", font=("Segoe UI", 12, "bold"), bg="#18181b", fg="#38bdf8").pack(anchor="w", padx=16, pady=(12, 6))

        txt = tk.Text(dlg, font=("Segoe UI", 9), bg="#27272a", fg="#f4f4f5", relief="flat", bd=8, wrap="word")
        txt.insert("1.0", msg)
        txt.config(state="disabled")
        txt.pack(fill="both", expand=True, padx=16, pady=4)

        btn_row = tk.Frame(dlg, bg="#18181b")
        btn_row.pack(fill="x", padx=16, pady=10)

        tk.Button(btn_row, text="📂 Mở thư mục tiện ích (chrome_extension)", font=("Segoe UI", 9, "bold"), bg="#2563eb", fg="#fff", relief="flat", padx=10, pady=6, cursor="hand2", command=lambda: os.startfile(ext_folder)).pack(side="left")
        tk.Button(btn_row, text="Đóng", font=("Segoe UI", 9), bg="#52525b", fg="#fff", relief="flat", padx=12, pady=6, cursor="hand2", command=dlg.destroy).pack(side="right")

    # ==========================
    # Cập nhật & Đồng bộ phiên bản mới nhất
    # ==========================
    def _find_source_project_dir(self) -> Optional[str]:
        candidates = []
        if getattr(sys, 'frozen', False):
            exe_dir = os.path.dirname(os.path.abspath(sys.executable))
            candidates.extend([
                os.path.dirname(exe_dir),
                os.path.dirname(os.path.dirname(exe_dir)),
                DEFAULT_SOURCE_DIR,
            ])
        else:
            candidates.extend([
                os.path.dirname(os.path.abspath(__file__)),
                DEFAULT_SOURCE_DIR,
            ])

        for path in candidates:
            if (
                path
                and os.path.isdir(path)
                and os.path.isfile(os.path.join(path, "app_gui.py"))
                and os.path.isfile(os.path.join(path, "downloader.py"))
                and os.path.isfile(os.path.join(path, "build_exe.py"))
            ):
                return os.path.abspath(path)
        return None

    def _clean_restart_env(self) -> Dict[str, str]:
        """Xóa toàn bộ biến môi trường nội bộ của PyInstaller (_MEIPASS2, _PYI_*) để tiến trình mới tự giải nén Temp sạch."""
        env = os.environ.copy()
        for k in list(env.keys()):
            uk = k.upper()
            if uk.startswith(("_MEI", "_PYI_")) or uk in ("TCL_LIBRARY", "TK_LIBRARY", "PYTHONHOME", "PYTHONPATH"):
                env.pop(k, None)
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass and "PATH" in env:
            norm_mei = os.path.normcase(os.path.abspath(meipass))
            parts = [
                p for p in env["PATH"].split(os.pathsep)
                if p and not os.path.normcase(os.path.abspath(p)).startswith(norm_mei)
            ]
            env["PATH"] = os.pathsep.join(parts)
        return env

    def _launch_source_exe_update(self, source_dir: str, current_exe: str, current_dir: str):
        """Biên dịch lại từ thư mục mã nguồn, đồng bộ file EXE/Extension sang bản đang chạy và tự mở lại."""
        bat_path = os.path.join(tempfile.gettempdir(), "yt_tool_update_exe.bat")
        dist_dir = os.path.join(source_dir, "dist")
        dist_exe = os.path.join(dist_dir, "YouTubeDownloader.exe")
        build_script = os.path.join(source_dir, "build_exe.py")
        ext_src = os.path.join(source_dir, "chrome_extension")
        shortcut_src = os.path.join(dist_dir, "YouTube_Tool_Portable", "Tao_Shortcut_Desktop.bat")

        bat_content = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            "title Dang cap nhat & dong bo YouTubeDownloader.exe...\r\n"
            "set \"_MEIPASS2=\"\r\n"
            "set \"_PYI_APPLICATION_HOME_DIR=\"\r\n"
            "set \"_PYI_ARCHIVE_FILE=\"\r\n"
            "set \"_PYI_PARENT_PROCESS_LEVEL=\"\r\n"
            "set \"_PYI_SPLASH_IPC=\"\r\n"
            "set \"TCL_LIBRARY=\"\r\n"
            "set \"TK_LIBRARY=\"\r\n"
            "set \"PYTHONHOME=\"\r\n"
            "set \"PYTHONPATH=\"\r\n"
            "echo ============================================================\r\n"
            "echo   DANG DONG BO MA NGUON MOI NHAT CHO YOUTUBE DOWNLOADER\r\n"
            "echo ============================================================\r\n"
            "echo.\r\n"
            "echo [1/4] Dang dong phien ban cu de mo khoa file...\r\n"
            "timeout /t 2 /nobreak >nul\r\n"
            "taskkill /F /IM YouTubeDownloader.exe >nul 2>&1\r\n"
            "timeout /t 1 /nobreak >nul\r\n"
            "\r\n"
            "set \"PY_EXE=\"\r\n"
            "for /f \"delims=\" %%P in ('where python 2^>nul') do (\r\n"
            "    echo %%P | findstr /I /C:\"WindowsApps\" >nul || if not defined PY_EXE set \"PY_EXE=%%P\"\r\n"
            ")\r\n"
            "if not defined PY_EXE for /f \"delims=\" %%P in ('where py 2^>nul') do (\r\n"
            "    echo %%P | findstr /I /C:\"WindowsApps\" >nul || if not defined PY_EXE set \"PY_EXE=%%P\"\r\n"
            ")\r\n"
            "if not defined PY_EXE for /d %%D in (\"%LocalAppData%\\Python\\pythoncore-*\") do if exist \"%%D\\python.exe\" set \"PY_EXE=%%D\\python.exe\"\r\n"
            "if not defined PY_EXE for /d %%D in (\"%LocalAppData%\\Programs\\Python\\Python*\") do if exist \"%%D\\python.exe\" set \"PY_EXE=%%D\\python.exe\"\r\n"
            "\r\n"
            "if not defined PY_EXE (\r\n"
            "    echo [LOI] Khong tim thay Python tren may de bien dich lai EXE!\r\n"
            "    pause\r\n"
            "    exit /b 1\r\n"
            ")\r\n"
            "\r\n"
            "echo [2/4] Dang dong bo code moi & dong goi lai EXE (30-60 giay)...\r\n"
            f"cd /d \"{source_dir}\"\r\n"
            f"\"%PY_EXE%\" \"{build_script}\" --no-open-folder\r\n"
            "if %ERRORLEVEL% NEQ 0 (\r\n"
            "    echo.\r\n"
            "    echo [LOI] Qua trinh dong goi bi loi! Vui long kiem tra lai.\r\n"
            "    pause\r\n"
            "    exit /b 1\r\n"
            ")\r\n"
            "\r\n"
            "echo [3/4] Dang dong bo file sang thu muc ban dang dung...\r\n"
            f"if /I not \"{current_exe}\"==\"{dist_exe}\" (\r\n"
            f"    copy /Y \"{dist_exe}\" \"{current_exe}\" >nul\r\n"
            ")\r\n"
            f"if exist \"{ext_src}\" if /I not \"{current_dir}\"==\"{dist_dir}\" (\r\n"
            f"    xcopy /E /I /Y \"{ext_src}\" \"{os.path.join(current_dir, 'chrome_extension')}\" >nul\r\n"
            ")\r\n"
            f"if exist \"{shortcut_src}\" if /I not \"{current_dir}\"==\"{dist_dir}\" (\r\n"
            f"    copy /Y \"{shortcut_src}\" \"{os.path.join(current_dir, 'Tao_Shortcut_Desktop.bat')}\" >nul\r\n"
            ")\r\n"
            "\r\n"
            "echo [4/4] Cap nhat hoan tat! Dang mo lai phan mem...\r\n"
            f"start \"\" /D \"{current_dir}\" \"{current_exe}\"\r\n"
            "timeout /t 2 >nul\r\n"
            "exit\r\n"
        )
        with open(bat_path, "w", encoding="utf-8") as f:
            f.write(bat_content)
        subprocess.Popen(
            ["cmd", "/c", bat_path],
            env=self._clean_restart_env(),
            cwd=tempfile.gettempdir(),
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        )
        self.destroy()

    def on_update_tool(self):
        if self.is_downloading or self.is_scanning_channel:
            messagebox.showwarning("Đang bận", "Vui lòng đợi hoặc bấm Dừng tải trước khi cập nhật Tool!")
            return

        is_frozen = getattr(sys, 'frozen', False)
        source_dir = self._find_source_project_dir()

        if not is_frozen:
            app_dir = source_dir or os.path.dirname(os.path.abspath(__file__))
            ans = messagebox.askyesno(
                "Cập nhật & Đồng bộ Tool",
                f"Phiên bản hiện tại: {self.app_version_text}\n"
                f"Thư mục mã nguồn: {app_dir}\n\n"
                "Tool sẽ tự động:\n"
                "1. Cập nhật thư viện yt-dlp mới nhất.\n"
                "2. Khởi động lại giao diện để áp dụng toàn bộ code mới nhất.\n\n"
                "Bạn có muốn cập nhật ngay bây giờ?"
            )
            if not ans:
                return

            bat_path = os.path.join(tempfile.gettempdir(), "yt_tool_update_py.bat")
            bat_content = (
                "@echo off\r\n"
                "chcp 65001 >nul\r\n"
                "title Dang cap nhat YouTube Downloader...\r\n"
                "echo ========================================================\r\n"
                "echo   DANG CAP NHAT & DONG BO YOUTUBE DOWNLOADER...\r\n"
                "echo ========================================================\r\n"
                "timeout /t 1 /nobreak >nul\r\n"
                f"cd /d \"{app_dir}\"\r\n"
                "echo [1/2] Dang cap nhat thu vien yt-dlp moi nhat...\r\n"
                f"\"{sys.executable}\" -m pip install -r \"{os.path.join(app_dir, 'requirements.txt')}\" --upgrade yt-dlp --quiet --no-warn-script-location --disable-pip-version-check\r\n"
                "echo [2/2] Dang khoi dong lai giao dien moi nhat...\r\n"
                f"start \"\" \"{sys.executable}\" \"{os.path.join(app_dir, 'app_gui.py')}\"\r\n"
                "exit\r\n"
            )
            with open(bat_path, "w", encoding="utf-8") as f:
                f.write(bat_content)
            subprocess.Popen(["cmd", "/c", bat_path], creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            self.destroy()
            return

        # Chế độ EXE (YouTubeDownloader.exe)
        current_exe = os.path.abspath(sys.executable)
        current_dir = os.path.dirname(current_exe)

        if source_dir:

            self._open_main_pc_update_dialog(source_dir, current_exe, current_dir)
            return

        # Trường hợp chạy trên máy khác không có thư mục dự án mặc định:
        # Tự kiểm tra nếu có link cập nhật tự động (Internet update_url hoặc cùng Wi-Fi lan_url) -> 1-click Update luôn!
        self._check_auto_remote_update_then_fallback(current_exe, current_dir)

    def _open_main_pc_update_dialog(self, source_dir: str, current_exe: str, current_dir: str):
        """Hộp thoại cập nhật trên máy chính: đồng bộ code mới + cài sẵn Link Update Internet cho máy khác."""
        cfg = self._read_update_config(source_dir)
        saved_url = (cfg.get("update_url") or "").strip()

        dlg = tk.Toplevel(self)
        dlg.title("Cập nhật & Đồng bộ Tool (Máy chính)")
        dlg.geometry("600x330")
        dlg.configure(bg="#18181b")
        dlg.transient(self)
        dlg.grab_set()

        tk.Label(dlg, text="🔄 Cập nhật & Đóng gói bản mới nhất", font=("Segoe UI", 12, "bold"), bg="#18181b", fg="#4ade80").pack(anchor="w", padx=16, pady=(14, 4))
        tk.Label(
            dlg,
            text=f"Phiên bản hiện tại: {self.app_version_text}\n"
                 f"Thư mục mã nguồn: {source_dir}\n"
                 "Tool sẽ tự đồng bộ code mới nhất, cập nhật yt-dlp, đóng gói lại file EXE + ZIP và tự mở lại.",
            font=("Segoe UI", 9),
            bg="#18181b",
            fg="#a1a1aa",
            justify="left"
        ).pack(anchor="w", padx=16, pady=(0, 10))

        box = tk.Frame(dlg, bg="#27272a", padx=12, pady=10)
        box.pack(fill="x", padx=16, pady=(0, 12))
        tk.Label(
            box,
            text="🌐 Link GitHub Repo / Releases cho máy khác tự động Update (VD: https://github.com/TenUser/youtube-downloader):",
            font=("Segoe UI", 9, "bold"),
            bg="#27272a",
            fg="#38bdf8"
        ).pack(anchor="w", pady=(0, 4))
        tk.Label(
            box,
            text="Link này sẽ được cài sẵn vào trong file YouTube_Tool_Portable.zip để máy khác chỉ cần bấm Update là tự tải!",
            font=("Segoe UI", 8),
            bg="#27272a",
            fg="#a1a1aa"
        ).pack(anchor="w", pady=(0, 6))

        url_var = tk.StringVar(value=saved_url)
        tk.Entry(box, textvariable=url_var, font=("Segoe UI", 9), bg="#3f3f46", fg="#fff", insertbackground="#fff", relief="flat", bd=5).pack(fill="x")

        btn_row = tk.Frame(dlg, bg="#18181b")
        btn_row.pack(fill="x", padx=16, pady=(4, 14))

        def start_sync():
            new_url = url_var.get().strip()
            cfg_path = os.path.join(source_dir, "update_config.json")
            try:
                cfg_data = self._read_update_config(source_dir)
                cfg_data["update_url"] = new_url
                with open(cfg_path, "w", encoding="utf-8") as f:
                    json.dump(cfg_data, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
            dlg.destroy()
            self._launch_source_exe_update(source_dir, current_exe, current_dir)

        tk.Button(
            btn_row,
            text="🚀 Lưu Link & Cập nhật ngay (30-60s)",
            font=("Segoe UI", 10, "bold"),
            bg="#059669",
            fg="#fff",
            relief="flat",
            padx=14,
            pady=7,
            cursor="hand2",
            command=start_sync
        ).pack(side="left")
        tk.Button(btn_row, text="Hủy", font=("Segoe UI", 9), bg="#52525b", fg="#fff", relief="flat", padx=14, pady=7, cursor="hand2", command=dlg.destroy).pack(side="right")

    def _read_update_config(self, current_dir: str) -> Dict:
        config_path = os.path.join(current_dir, "update_config.json")
        data = {}
        try:
            if os.path.isfile(config_path):
                with open(config_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                    if isinstance(loaded, dict):
                        data = loaded
        except Exception:
            pass
        if not (data.get("update_url") or "").strip():
            data["update_url"] = DEFAULT_REMOTE_UPDATE_URL
        return data

    def _check_auto_remote_update_then_fallback(self, current_exe: str, current_dir: str):
        cfg = self._read_update_config(current_dir)
        update_url = (cfg.get("update_url") or "").strip()
        lan_url = (cfg.get("lan_url") or "").strip()

        if not update_url and not lan_url:
            self._open_remote_update_dialog(current_exe, current_dir)
            return

        self.set_status("🔍 Đang kiểm tra nguồn cập nhật tự động...", "#38bdf8")

        def probe():
            chosen_url = None
            source_label = ""
            # Ưu tiên 1: Link Internet cố định (GitHub / Server...)
            if update_url and update_url.lower().startswith(("http://", "https://")):
                chosen_url = update_url
                source_label = "Link cập nhật trực tuyến"
            # Ưu tiên 2: Máy chính cùng mạng Wi-Fi / LAN
            if not chosen_url and lan_url and lan_url.lower().startswith("http://"):
                try:
                    ping_url = lan_url.rsplit("/", 1)[0] + "/ping"
                    resp = fetch_url(ping_url, timeout=2, custom_headers={'Referer': '', 'Origin': ''})
                    if b"ok" in resp:
                        chosen_url = lan_url
                        source_label = "Máy chủ cùng mạng Wi-Fi / LAN"
                except Exception:
                    pass

            def on_done():
                if chosen_url:
                    ans = messagebox.askyesno(
                        "Tìm thấy nguồn cập nhật tự động",
                        f"Phiên bản hiện tại: {self.app_version_text}\n"
                        f"Nguồn cập nhật: {source_label}\n\n"
                        "Bấm 'Yes' để phần mềm tự động tải phiên bản mới nhất, ghi đè và khởi động lại ngay!"
                    )
                    if ans:
                        self.set_status("⏳ Đang tải bản cập nhật tự động...", "#38bdf8")
                        threading.Thread(
                            target=self._download_and_apply_update_url,
                            args=(chosen_url, current_exe, current_dir, None, None, True),
                            daemon=True
                        ).start()
                    else:
                        self.set_status("Đã hủy cập nhật.", "#a1a1aa")
                else:
                    self.set_status("⚠️ Không kết nối được máy chủ Wi-Fi/LAN. Đang mở bảng cập nhật thủ công...", "#facc15")
                    self._open_remote_update_dialog(current_exe, current_dir)

            self.after(0, on_done)

        threading.Thread(target=probe, daemon=True).start()

    def _fetch_update_binary_smart(self, url: str) -> bytes:
        """Tải file cập nhật (.zip/.exe) thông minh: hỗ trợ link trực tiếp, GitHub Releases, Google Drive (>25MB), Dropbox."""
        u = url.strip()

        # 1. Chuẩn hóa link GitHub repo / releases -> releases/latest/download/YouTube_Tool_Portable.zip
        gh_m = re.match(r'^https?://github\.com/([^/]+)/([^/]+?)(?:\.git)?(?:/|/releases(?:/latest)?)?/?$', u, re.IGNORECASE)
        if gh_m:
            u = f"https://github.com/{gh_m.group(1)}/{gh_m.group(2)}/releases/latest/download/YouTube_Tool_Portable.zip"

        # 2. Chuẩn hóa link Dropbox -> dl=1
        if "dropbox.com" in u.lower():
            if "dl=0" in u:
                u = u.replace("dl=0", "dl=1")
            elif "dl=1" not in u:
                u += ("&dl=1" if "?" in u else "?dl=1")

        # 3. Chuẩn hóa link Google Drive -> xử lý cả cảnh báo file lớn (>25MB)
        gd_m = re.search(r'drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:[^#]*&)?id=)([a-zA-Z0-9_-]{10,})', u)
        if gd_m and requests:
            file_id = gd_m.group(1)
            sess = requests.Session()
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0'}
            direct_u = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"
            resp = sess.get(direct_u, headers=headers, timeout=60, allow_redirects=True)
            resp.raise_for_status()
            if resp.content[:2] in (b'PK', b'MZ'):
                return resp.content

            # Nếu vẫn ra trang HTML xác nhận quét virus, bóc tách form xác nhận
            text_html = resp.content.decode('utf-8', errors='ignore')
            form_m = re.search(r'<form[^>]+id="download-form"[^>]+action="([^"]+)"[^>]*>(.*?)</form>', text_html, re.DOTALL | re.IGNORECASE)
            if form_m:
                action_url = html.unescape(form_m.group(1))
                form_body = form_m.group(2)
                params = {}
                for inp_m in re.finditer(r'<input[^>]+type="hidden"[^>]+name="([^"]+)"[^>]+value="([^"]*)"', form_body, re.IGNORECASE):
                    params[html.unescape(inp_m.group(1))] = html.unescape(inp_m.group(2))
                resp2 = sess.get(action_url, params=params, headers=headers, timeout=60, allow_redirects=True)
                resp2.raise_for_status()
                return resp2.content

        return fetch_url(u, timeout=60, custom_headers={'Referer': '', 'Origin': ''})

    def _download_and_apply_update_url(
        self,
        url: str,
        current_exe: str,
        current_dir: str,
        parent_dlg: Optional[tk.Toplevel],
        on_error_cb=None,
        fallback_open_dialog: bool = False
    ):
        try:
            raw = self._fetch_update_binary_smart(url)
            if len(raw) < 10000:
                raise RuntimeError("File tải về quá nhỏ hoặc không phải bản cài đặt hợp lệ.")
            if raw[:2] == b'PK':
                tmp_zip = os.path.join(tempfile.gettempdir(), "yt_tool_remote_update.zip")
                with open(tmp_zip, "wb") as f:
                    f.write(raw)
                self.after(0, self._extract_and_apply_zip, tmp_zip, current_exe, current_dir, parent_dlg)
            elif raw[:2] == b'MZ':
                stage_dir = os.path.join(tempfile.gettempdir(), "yt_tool_staged_update")
                os.makedirs(stage_dir, exist_ok=True)
                tmp_exe = os.path.join(stage_dir, "YouTubeDownloader.exe")
                with open(tmp_exe, "wb") as f:
                    f.write(raw)

                def finish_exe():
                    if parent_dlg:
                        parent_dlg.destroy()
                    self._apply_prebuilt_exe_update(tmp_exe, current_exe, current_dir, cleanup_dir=stage_dir)

                self.after(0, finish_exe)
            else:
                raise RuntimeError("Link không trả về file .zip hoặc .exe trực tiếp (có thể là trang HTML).")
        except Exception as exc:
            def handle_err():
                if on_error_cb:
                    on_error_cb(str(exc))
                else:
                    self.set_status("❌ Lỗi tải cập nhật tự động.", "#f87171")
                    messagebox.showerror("Lỗi cập nhật", f"Không thể tải cập nhật tự động:\n{exc}")
                    if fallback_open_dialog:
                        self._open_remote_update_dialog(current_exe, current_dir)
            self.after(0, handle_err)

    def _apply_prebuilt_exe_update(self, new_exe: str, current_exe: str, current_dir: str, cleanup_dir: Optional[str] = None):
        """Ghi đè YouTubeDownloader.exe mới + extension/shortcut vào thư mục hiện tại và tự mở lại."""
        if os.path.abspath(new_exe) == current_exe:
            messagebox.showinfo("Thông báo", "Bạn đang chạy chính file EXE này rồi!")
            return

        new_base = os.path.dirname(os.path.abspath(new_exe))
        ext_src = os.path.join(new_base, "chrome_extension")
        shortcut_src = os.path.join(new_base, "Tao_Shortcut_Desktop.bat")
        cfg_src = os.path.join(new_base, "update_config.json")
        bat_path = os.path.join(tempfile.gettempdir(), "yt_tool_copy_update.bat")

        cleanup_line = f"rmdir /S /Q \"{cleanup_dir}\" >nul 2>&1\r\n" if cleanup_dir else ""
        bat_content = (
            "@echo off\r\n"
            "chcp 65001 >nul\r\n"
            "title Dang cap nhat YouTube Downloader...\r\n"
            "set \"_MEIPASS2=\"\r\n"
            "set \"_PYI_APPLICATION_HOME_DIR=\"\r\n"
            "set \"_PYI_ARCHIVE_FILE=\"\r\n"
            "set \"_PYI_PARENT_PROCESS_LEVEL=\"\r\n"
            "set \"_PYI_SPLASH_IPC=\"\r\n"
            "set \"TCL_LIBRARY=\"\r\n"
            "set \"TK_LIBRARY=\"\r\n"
            "set \"PYTHONHOME=\"\r\n"
            "set \"PYTHONPATH=\"\r\n"
            "echo ============================================================\r\n"
            "echo   DANG CAP NHAT PHIEN BAN MOI CHO YOUTUBE DOWNLOADER...\r\n"
            "echo ============================================================\r\n"
            "timeout /t 2 /nobreak >nul\r\n"
            "taskkill /F /IM YouTubeDownloader.exe >nul 2>&1\r\n"
            "timeout /t 1 /nobreak >nul\r\n"
            f"copy /Y \"{new_exe}\" \"{current_exe}\" >nul\r\n"
            "if %ERRORLEVEL% NEQ 0 (\r\n"
            "    timeout /t 2 /nobreak >nul\r\n"
            f"    copy /Y \"{new_exe}\" \"{current_exe}\" >nul\r\n"
            ")\r\n"
            "if %ERRORLEVEL% NEQ 0 (\r\n"
            "    echo [LOI] Khong the ghi de file YouTubeDownloader.exe!\r\n"
            "    pause\r\n"
            "    exit /b 1\r\n"
            ")\r\n"
            f"if exist \"{ext_src}\" xcopy /E /I /Y \"{ext_src}\" \"{os.path.join(current_dir, 'chrome_extension')}\" >nul\r\n"
            f"if exist \"{shortcut_src}\" copy /Y \"{shortcut_src}\" \"{os.path.join(current_dir, 'Tao_Shortcut_Desktop.bat')}\" >nul\r\n"
            f"if exist \"{cfg_src}\" copy /Y \"{cfg_src}\" \"{os.path.join(current_dir, 'update_config.json')}\" >nul\r\n"
            f"{cleanup_line}"
            "echo [OK] Cap nhat thanh cong! Dang mo lai phan mem...\r\n"
            f"start \"\" /D \"{current_dir}\" \"{current_exe}\"\r\n"
            "timeout /t 2 >nul\r\n"
            "exit\r\n"
        )
        with open(bat_path, "w", encoding="utf-8") as f:
            f.write(bat_content)
        subprocess.Popen(
            ["cmd", "/c", bat_path],
            env=self._clean_restart_env(),
            cwd=tempfile.gettempdir(),
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
        )
        self.destroy()

    def _extract_and_apply_zip(self, zip_path: str, current_exe: str, current_dir: str, parent_dlg: Optional[tk.Toplevel] = None):
        """Giải nén file YouTube_Tool_Portable.zip vào thư mục tạm, kiểm tra hợp lệ rồi cập nhật."""
        stage_dir = os.path.join(tempfile.gettempdir(), "yt_tool_staged_update")
        try:
            if os.path.exists(stage_dir):
                shutil.rmtree(stage_dir, ignore_errors=True)
            os.makedirs(stage_dir, exist_ok=True)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(stage_dir)

            found_exe = None
            for root, _, files in os.walk(stage_dir):
                for fname in files:
                    if fname.lower() == "youtubedownloader.exe":
                        found_exe = os.path.join(root, fname)
                        break
                if found_exe:
                    break

            if not found_exe:
                shutil.rmtree(stage_dir, ignore_errors=True)
                messagebox.showerror("File ZIP không hợp lệ", "Không tìm thấy YouTubeDownloader.exe bên trong file ZIP vừa chọn!", parent=parent_dlg)
                return

            if parent_dlg:
                parent_dlg.destroy()
            self._apply_prebuilt_exe_update(found_exe, current_exe, current_dir, cleanup_dir=stage_dir)
        except Exception as e:
            shutil.rmtree(stage_dir, ignore_errors=True)
            messagebox.showerror("Lỗi giải nén", f"Không thể giải nén file cập nhật:\n{e}", parent=parent_dlg)

    def _open_remote_update_dialog(self, current_exe: str, current_dir: str):
        """Hộp thoại cập nhật dành cho máy khác (chọn file ZIP, chọn thư mục, hoặc tải qua Link URL)."""
        config_path = os.path.join(current_dir, "update_config.json")
        saved_url = (self._read_update_config(current_dir).get("update_url") or "").strip()

        dlg = tk.Toplevel(self)
        dlg.title("Cập nhật YouTube Downloader")
        dlg.geometry("580x360")
        dlg.configure(bg="#18181b")
        dlg.transient(self)
        dlg.grab_set()

        tk.Label(dlg, text="🔄 Cập nhật phiên bản mới (Dành cho máy khác)", font=("Segoe UI", 12, "bold"), bg="#18181b", fg="#4ade80").pack(anchor="w", padx=16, pady=(14, 4))
        tk.Label(
            dlg,
            text="Chọn 1 trong 3 cách dưới đây — Tool sẽ tự giải nén, giữ nguyên icon Desktop và tự mở lại bản mới:",
            font=("Segoe UI", 9),
            bg="#18181b",
            fg="#a1a1aa",
            wraplength=540,
            justify="left"
        ).pack(anchor="w", padx=16, pady=(0, 12))

        # Cách 1 & 2: Chọn file ZIP hoặc Thư mục
        box1 = tk.Frame(dlg, bg="#27272a", padx=12, pady=10)
        box1.pack(fill="x", padx=16, pady=(0, 10))
        tk.Label(box1, text="Cách 1 (Khuyên dùng): Chọn file .zip hoặc thư mục bản mới vừa nhận", font=("Segoe UI", 9, "bold"), bg="#27272a", fg="#f4f4f5").pack(anchor="w", pady=(0, 8))

        row_files = tk.Frame(box1, bg="#27272a")
        row_files.pack(fill="x")

        def pick_zip():
            zpath = filedialog.askopenfilename(
                parent=dlg,
                title="Chọn file YouTube_Tool_Portable.zip mới",
                filetypes=[("ZIP archive", "*.zip"), ("All files", "*.*")]
            )
            if zpath:
                self._extract_and_apply_zip(zpath, current_exe, current_dir, dlg)

        def pick_dir():
            chosen_dir = filedialog.askdirectory(parent=dlg, title="Chọn thư mục chứa bản cập nhật mới")
            if not chosen_dir:
                return
            if os.path.isfile(os.path.join(chosen_dir, "build_exe.py")) and os.path.isfile(os.path.join(chosen_dir, "app_gui.py")):
                dlg.destroy()
                self._launch_source_exe_update(chosen_dir, current_exe, current_dir)
                return
            new_exe = os.path.join(chosen_dir, "YouTubeDownloader.exe")
            if not os.path.isfile(new_exe):
                new_exe = os.path.join(chosen_dir, "dist", "YouTubeDownloader.exe")
            if os.path.isfile(new_exe):
                dlg.destroy()
                self._apply_prebuilt_exe_update(new_exe, current_exe, current_dir)
            else:
                messagebox.showerror("Không tìm thấy", "Thư mục vừa chọn không chứa file YouTubeDownloader.exe!", parent=dlg)

        tk.Button(row_files, text="📦 Chọn file ZIP mới (.zip)", font=("Segoe UI", 9, "bold"), bg="#059669", fg="#fff", relief="flat", padx=12, pady=6, cursor="hand2", command=pick_zip).pack(side="left", padx=(0, 8))
        tk.Button(row_files, text="📁 Chọn thư mục / Drive đồng bộ", font=("Segoe UI", 9, "bold"), bg="#2563eb", fg="#fff", relief="flat", padx=12, pady=6, cursor="hand2", command=pick_dir).pack(side="left")

        # Cách 3: Tải trực tiếp từ Link URL (GitHub / Server / Direct Link)
        box2 = tk.Frame(dlg, bg="#27272a", padx=12, pady=10)
        box2.pack(fill="x", padx=16, pady=(0, 10))
        tk.Label(box2, text="Cách 2: Dán Link tải trực tiếp bản mới (.zip hoặc .exe — tự lưu cho lần sau)", font=("Segoe UI", 9, "bold"), bg="#27272a", fg="#38bdf8").pack(anchor="w", pady=(0, 6))

        url_var = tk.StringVar(value=saved_url)
        url_entry = tk.Entry(box2, textvariable=url_var, font=("Segoe UI", 9), bg="#3f3f46", fg="#fff", insertbackground="#fff", relief="flat", bd=5)
        url_entry.pack(fill="x", pady=(0, 8))

        lbl_dl_status = tk.Label(box2, text="", font=("Segoe UI", 8), bg="#27272a", fg="#facc15")
        lbl_dl_status.pack(anchor="w")

        def download_from_url():
            u = url_var.get().strip()
            if not u or not u.lower().startswith(('http://', 'https://')):
                messagebox.showwarning("Thiếu Link", "Vui lòng nhập đường link http:// hoặc https:// hợp lệ!", parent=dlg)
                return
            try:
                cfg = self._read_update_config(current_dir)
                cfg["update_url"] = u
                with open(config_path, "w", encoding="utf-8") as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

            lbl_dl_status.config(text="⏳ Đang tải bản cập nhật từ link, vui lòng chờ...")
            btn_url_dl.config(state="disabled")

            def on_err(err_text):
                btn_url_dl.config(state="normal")
                lbl_dl_status.config(text="")
                messagebox.showerror("Lỗi tải cập nhật", f"Không thể tải từ link này:\n{err_text}", parent=dlg)

            threading.Thread(
                target=self._download_and_apply_update_url,
                args=(u, current_exe, current_dir, dlg, on_err, False),
                daemon=True
            ).start()

        btn_url_dl = tk.Button(box2, text="⬇️ Tải về & Cập nhật ngay", font=("Segoe UI", 9, "bold"), bg="#7c3aed", fg="#fff", relief="flat", padx=12, pady=5, cursor="hand2", command=download_from_url)
        btn_url_dl.pack(anchor="w")

        tk.Button(dlg, text="Đóng", font=("Segoe UI", 9), bg="#52525b", fg="#fff", relief="flat", padx=14, pady=5, cursor="hand2", command=dlg.destroy).pack(side="right", padx=16, pady=(0, 12))

    # ==========================
    # Clipboard Auto-Monitoring (Dự phòng)
    # ==========================
    def _clipboard_monitor_loop(self):
        if self.auto_clipboard_var.get() and not self.is_downloading:
            try:
                content = self.clipboard_get().strip()
                if content and content != self.last_clipboard:
                    self.last_clipboard = content
                    for line in content.splitlines():
                        vid_id = extract_video_id(line)
                        if vid_id and not self._is_in_queue(vid_id):
                            self._add_to_queue(line.strip(), vid_id)
            except Exception:
                pass
        self.after(1000, self._clipboard_monitor_loop)

    def _is_in_queue(self, video_id: str) -> bool:
        return any(item['id'] == video_id for item in self.queue_items)

    def _add_to_queue(self, url: str, video_id: str, title: str = None, caption_tracks: list = None):
        clean_name = clean_video_title(title) if title else f"YouTube Video [{video_id}]"
        item = {
            'id': video_id,
            'url': url,
            'title': clean_name,
            'caption_tracks': caption_tracks or [],
            'status': "⏳ Đang chờ"
        }
        self.queue_items.append(item)
        self.tree.insert("", "end", iid=video_id, values=(video_id, clean_name, url, item['status']), tags=("normal",))
        self._update_queue_count()

    def _update_queue_count(self):
        total = len(self.queue_items)
        self.lbl_progress.config(text=f"Đang chờ: {total} video")

    def on_add_single_link(self):
        text = self.url_entry.get().strip()
        if not text:
            return
        vid_id = extract_video_id(text)
        if not vid_id:
            if is_channel_url(text):
                self.url_entry.delete(0, tk.END)
                self.channel_entry.delete(0, tk.END)
                self.channel_entry.insert(0, text)
                self.on_fetch_channel(auto_download=False)
                return
            messagebox.showerror("Lỗi", "Đường link YouTube không hợp lệ!")
            return
        if self._is_in_queue(vid_id):
            messagebox.showinfo("Thông báo", "Video này đã có trong danh sách chờ!")
            return
        self._add_to_queue(text, vid_id)
        self.url_entry.delete(0, tk.END)
        self.set_status(f"✓ Đã thêm video: {vid_id}")

    def on_paste_channel_link(self):
        try:
            clip = self.clipboard_get().strip()
            if clip:
                self.channel_entry.delete(0, tk.END)
                self.channel_entry.insert(0, clip)
        except Exception:
            pass

    def on_fetch_channel(self, auto_download: bool = False):
        if self.is_downloading:
            messagebox.showwarning("Cảnh báo", "Đang tải video, vui lòng đợi tải xong rồi mới quét kênh!")
            return
        if self.is_scanning_channel:
            messagebox.showinfo("Thông báo", "Đang quét video từ kênh, vui lòng đợi...")
            return

        channel_url = self.channel_entry.get().strip()
        if not channel_url:
            messagebox.showwarning("Thiếu thông tin", "Vui lòng dán đường link kênh YouTube vào ô Link Kênh!")
            return

        if extract_video_id(channel_url) and not is_channel_url(channel_url):
            messagebox.showwarning("Sai định dạng", "Đây là link 1 video lẻ, vui lòng dán link Kênh YouTube (VD: https://www.youtube.com/@TenKenh)!")
            return

        self.is_scanning_channel = True
        self.btn_scan_channel.config(state="disabled")
        self.btn_scan_dl_channel.config(state="disabled")
        self.set_status("🔍 Đang quét toàn bộ video dài của kênh (tự động bỏ qua Shorts)...", "#c084fc")

        threading.Thread(
            target=self._async_fetch_channel,
            args=(channel_url, auto_download),
            daemon=True
        ).start()

    def _async_fetch_channel(self, channel_url: str, auto_download: bool):
        try:
            def on_prog(count):
                self.after(0, self.set_status, f"🔍 Đang quét video dài từ kênh... (đã tìm thấy {count} video)", "#c084fc")

            res = self.tool.get_channel_long_videos(channel_url, progress_callback=on_prog)
            self.after(0, self._on_channel_scanned, res, auto_download, None)
        except Exception as e:
            self.after(0, self._on_channel_scanned, None, auto_download, str(e))

    def _on_channel_scanned(self, result: Dict, auto_download: bool, err_msg: str):
        self.is_scanning_channel = False
        self.btn_scan_channel.config(state="normal")
        self.btn_scan_dl_channel.config(state="normal")

        if err_msg or not result:
            self.set_status(f"❌ Lỗi quét kênh: {err_msg}", "#f87171")
            messagebox.showerror("Lỗi quét kênh", f"Không thể lấy danh sách video từ kênh:\n{err_msg}")
            return

        videos = result.get('videos', [])
        channel_name = result.get('channel_name', 'Kênh YouTube')
        if not videos:
            self.set_status(f"⚠️ Không tìm thấy video dài nào trong kênh '{channel_name}'.", "#facc15")
            messagebox.showinfo("Kết quả", f"Không tìm thấy video dài nào trên kênh '{channel_name}'.")
            return

        existing_ids = {item['id'] for item in self.queue_items}
        added_count = 0
        for v in videos:
            vid_id = v['id']
            if vid_id in existing_ids:
                continue
            existing_ids.add(vid_id)
            clean_name = clean_video_title(v.get('title')) if v.get('title') else f"YouTube Video [{vid_id}]"
            item = {
                'id': vid_id,
                'url': v['url'],
                'title': clean_name,
                'caption_tracks': [],
                'status': "⏳ Đang chờ"
            }
            self.queue_items.append(item)
            self.tree.insert("", "end", iid=vid_id, values=(vid_id, clean_name, v['url'], item['status']), tags=("normal",))
            added_count += 1

        self._update_queue_count()
        self.channel_entry.delete(0, tk.END)
        self.set_status(
            f"✓ Đã lấy {added_count} video dài từ kênh '{channel_name}' (đã loại bỏ hoàn toàn Shorts)!",
            "#4ade80"
        )

        if auto_download:
            if self.queue_items:
                self.start_batch_download()
        else:
            messagebox.showinfo(
                "Quét kênh thành công!",
                f"Kênh: {channel_name}\n"
                f"• Tổng video dài tìm thấy: {len(videos)}\n"
                f"• Đã thêm mới vào danh sách: {added_count} video\n"
                f"• Video Shorts: Đã tự động loại bỏ 100%\n\n"
                f"Bạn có thể bấm nút '🚀 TẢI TẤT CẢ' để bắt đầu tải!"
            )

    def on_open_multi_dialog(self):
        dlg = tk.Toplevel(self)
        dlg.title("Dán nhiều link YouTube (Mỗi link 1 dòng)")
        dlg.geometry("520x400")
        dlg.configure(bg="#18181b")
        dlg.transient(self)
        dlg.grab_set()

        tk.Label(dlg, text="Dán danh sách link YouTube vào đây (mỗi link 1 dòng):", font=("Segoe UI", 9, "bold"), bg="#18181b", fg="#f4f4f5").pack(anchor="w", padx=14, pady=(12, 6))

        txt_box = tk.Text(dlg, font=("Segoe UI", 9), bg="#27272a", fg="#ffffff", insertbackground="#fff", relief="flat", bd=6)
        txt_box.pack(fill="both", expand=True, padx=14, pady=(0, 10))

        btn_row = tk.Frame(dlg, bg="#18181b")
        btn_row.pack(fill="x", padx=14, pady=(0, 12))

        def add_batch():
            content = txt_box.get("1.0", tk.END).strip()
            if not content:
                dlg.destroy()
                return
            added = 0
            for line in content.splitlines():
                vid_id = extract_video_id(line)
                if vid_id and not self._is_in_queue(vid_id):
                    self._add_to_queue(line.strip(), vid_id)
                    added += 1
            dlg.destroy()
            self.set_status(f"✓ Đã thêm {added} video vào danh sách chờ!")

        tk.Button(btn_row, text="➕ Thêm tất cả vào danh sách", font=("Segoe UI", 9, "bold"), bg="#ef4444", fg="#fff", relief="flat", padx=12, pady=6, cursor="hand2", command=add_batch).pack(side="left")
        tk.Button(btn_row, text="Hủy", font=("Segoe UI", 9), bg="#52525b", fg="#fff", relief="flat", padx=10, pady=6, cursor="hand2", command=dlg.destroy).pack(side="right")

    def _on_tree_select_changed(self, event=None):
        count = len(self.tree.selection())
        if count > 0:
            self.btn_delete_selected.config(
                text=f"🗑️ Xóa {count} link đã chọn (Del)",
                bg="#dc2626",
                fg="#ffffff"
            )
        else:
            self.btn_delete_selected.config(
                text="🗑️ Xóa đã chọn (Del)",
                bg="#7f1d1d",
                fg="#fecaca"
            )

    def _on_select_all_rows(self, event=None):
        all_items = self.tree.get_children()
        if all_items:
            self.tree.selection_set(all_items)
        return "break"

    def _on_tree_drag_start(self, event):
        region = self.tree.identify_region(event.x, event.y)
        # Bỏ qua nếu đang bấm vào tiêu đề cột hoặc đang giữ Shift/Ctrl
        if region not in ("cell", "tree") or (event.state & 0x0001) or (event.state & 0x0004):
            self._drag_start_item = None
            return
        self._drag_start_item = self.tree.identify_row(event.y) or None

    def _on_tree_drag_motion(self, event):
        if not self._drag_start_item:
            return
        cur_item = self.tree.identify_row(event.y)
        if not cur_item:
            return
        all_items = self.tree.get_children()
        try:
            idx1 = all_items.index(self._drag_start_item)
            idx2 = all_items.index(cur_item)
        except ValueError:
            return
        start_i, end_i = min(idx1, idx2), max(idx1, idx2)
        self.tree.selection_set(all_items[start_i:end_i + 1])
        self.tree.see(cur_item)

    def _on_tree_drag_end(self, event):
        self._drag_start_item = None

    def _on_tree_right_click(self, event):
        row = self.tree.identify_row(event.y)
        if row and row not in self.tree.selection():
            self.tree.selection_set(row)
        try:
            self.tree_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.tree_menu.grab_release()

    def on_delete_selected(self):
        """Xóa 1 hoặc nhiều video đang được chọn / bôi đen trên bảng."""
        if self.is_downloading:
            messagebox.showwarning("Cảnh báo", "Đang trong quá trình tải, hãy bấm Dừng trước khi xóa!")
            return

        selected_ids = list(self.tree.selection())
        if not selected_ids:
            self.set_status("Hãy click chọn hoặc kéo bôi đen các dòng link muốn xóa!", "#facc15")
            return

        selected_set = set(selected_ids)
        for vid_id in selected_ids:
            if self.tree.exists(vid_id):
                self.tree.delete(vid_id)

        self.queue_items = [it for it in self.queue_items if it['id'] not in selected_set]
        self._update_queue_count()
        self._on_tree_select_changed()
        self.set_status(f"✓ Đã xóa {len(selected_ids)} link khỏi danh sách chờ.", "#4ade80")

    def on_clear_skipped(self):
        """Xóa các video có trạng thái cảnh báo / bị bỏ qua khỏi danh sách."""
        if self.is_downloading:
            messagebox.showwarning("Cảnh báo", "Đang trong quá trình tải, không thể xóa!")
            return

        to_remove = [it['id'] for it in self.queue_items if "thiếu" in it['status'].lower() or "lỗi" in it['status'].lower()]
        if not to_remove:
            self.set_status("Không có video bị bỏ qua nào trong danh sách.")
            return

        for vid_id in to_remove:
            if self.tree.exists(vid_id):
                self.tree.delete(vid_id)

        self.queue_items = [it for it in self.queue_items if it['id'] not in to_remove]
        self._update_queue_count()
        self._on_tree_select_changed()
        self.set_status(f"✓ Đã dọn dẹp {len(to_remove)} video bị bỏ qua khỏi danh sách.")

    def on_clear_queue(self):
        if self.is_downloading:
            messagebox.showwarning("Cảnh báo", "Đang trong quá trình tải, không thể xóa!")
            return
        self.queue_items.clear()
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._update_queue_count()
        self._on_tree_select_changed()
        self.progress_bar['value'] = 0
        self.set_status("Đã làm trống danh sách chờ.")

    def on_browse_dir(self):
        chosen = filedialog.askdirectory(initialdir=self.output_dir.get())
        if chosen:
            self.output_dir.set(chosen)

    def on_open_folder(self):
        path = self.output_dir.get()
        if os.path.exists(path):
            os.startfile(path)
        else:
            messagebox.showwarning("Thông báo", "Thư mục không tồn tại!")

    # ==========================================================================
    # Tiến trình Tải Hàng Loạt: TẢI SONG SONG ĐA LUỒNG & ĐÚNG NGÔN NGỮ
    # ==========================================================================
    def start_batch_download(self):
        if not self.queue_items:
            messagebox.showwarning("Cảnh báo", "Hàng chờ đang trống! Hãy click mở video trên YouTube hoặc dán link.")
            return

        out_dir = self.output_dir.get().strip()
        if not out_dir:
            messagebox.showwarning("Cảnh báo", "Vui lòng chọn thư mục lưu!")
            return

        self.is_downloading = True
        self.stop_requested = False
        self.btn_start.config(state="disabled")
        self.btn_stop.config(state="normal")
        self.progress_bar['maximum'] = len(self.queue_items)
        self.progress_bar['value'] = 0

        # Chạy tải đa luồng trên background thread
        threading.Thread(target=self._async_batch_download, args=(out_dir,), daemon=True).start()

    def stop_download(self):
        self.stop_requested = True
        self.set_status("Đang dừng các luồng tải...", "#facc15")
        if self.current_executor:
            try:
                self.current_executor.shutdown(wait=False, cancel_futures=True)
            except Exception:
                pass

    def _async_batch_download(self, out_dir: str):
        items_to_process = list(self.queue_items)
        total_initial = len(items_to_process)
        if total_initial == 0:
            self.is_downloading = False
            return

        require_both = self.require_both_var.get()
        max_workers = self.get_max_workers()
        preferred_lang = self.get_preferred_lang()

        success_count = 0
        skipped_items = []
        processed_count = 0
        lock = threading.Lock()

        self.after(0, self.set_status, f"🚀 Đang tải song song {max_workers} video cùng lúc...", "#38bdf8")

        def worker_task(item):
            nonlocal success_count, processed_count
            if self.stop_requested:
                return

            vid_id = item['id']
            self.after(0, self._set_row_status, vid_id, "🔄 Đang tải...", "downloading")

            try:
                res = self.tool.process_single_video(
                    url=item['url'],
                    base_output_dir=out_dir,
                    preferred_lang=preferred_lang,
                    custom_caption_tracks=item.get('caption_tracks'),
                    require_both=require_both,
                    initial_title=item.get('title')
                )
                clean_name = res['clean_title']
                has_srt = res.get('has_srt', False)
                sub_lang = res.get('sub_lang', 'Không có Sub')
                sub_code = res.get('sub_code', '').upper()

                with lock:
                    success_count += 1
                    processed_count += 1
                    cur_processed = processed_count
                    cur_success = success_count

                # TẢI XONG THÀNH CÔNG -> GỘP CẬP NHẬT UI VÀO 1 LƯỢT ĐỂ TĂNG TỐC!
                self.after(
                    0,
                    lambda vid=vid_id, cn=clean_name, hs=has_srt, sl=sub_lang, sc=sub_code, cp=cur_processed, cs=cur_success: (
                        self._remove_success_item(vid, cn, hs, sl, sc),
                        self._step_progress(cp),
                        self.set_status(f"⚡ Đang tải ({max_workers} luồng) — Hoàn tất: {cs}/{total_initial}", "#38bdf8")
                    )
                )

            except Exception as e:
                err_msg = str(e)
                if "không có phụ đề" in err_msg.lower() or "thiếu phụ đề" in err_msg.lower() or "srt" in err_msg.lower():
                    status_text = "⚠️ Thiếu SRT (Không tải)"
                elif "thumbnail" in err_msg.lower() or "ảnh" in err_msg.lower():
                    status_text = "⚠️ Thiếu ảnh (Không tải)"
                else:
                    status_text = f"❌ {err_msg[:24]}"

                with lock:
                    processed_count += 1
                    cur_processed = processed_count
                    skipped_items.append({
                        'id': vid_id,
                        'title': item.get('title') or vid_id,
                        'reason': status_text,
                        'detail': err_msg
                    })

                self.after(0, self._mark_skipped_item, vid_id, status_text, err_msg)
                self.after(0, self._step_progress, cur_processed)

        # Chạy ThreadPoolExecutor với số luồng người dùng cấu hình
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            self.current_executor = executor
            futures = [executor.submit(worker_task, it) for it in items_to_process]
            for future in concurrent.futures.as_completed(futures):
                if self.stop_requested:
                    try:
                        executor.shutdown(wait=False, cancel_futures=True)
                    except TypeError:
                        executor.shutdown(wait=False)
                    break

        self.current_executor = None
        self.after(0, self._batch_finished, success_count, skipped_items, total_initial)

    def _set_row_status(self, vid_id: str, status_text: str, tag: str = "normal"):
        if self.tree.exists(vid_id):
            vals = list(self.tree.item(vid_id, 'values'))
            vals[3] = status_text
            self.tree.item(vid_id, values=vals, tags=(tag,))

    def _mark_skipped_item(self, vid_id: str, status_text: str, err_detail: str):
        """Giữ lại video không đủ điều kiện trên bảng và đổi sang màu cảnh báo để người dùng thấy rõ."""
        if self.tree.exists(vid_id):
            vals = list(self.tree.item(vid_id, 'values'))
            vals[3] = status_text
            self.tree.item(vid_id, values=vals, tags=("skipped",))

        for it in self.queue_items:
            if it['id'] == vid_id:
                it['status'] = status_text
                break

        self.set_status(f"⚠️ Bỏ qua video [{vid_id}]: {err_detail}", "#f87171")

    def _remove_success_item(self, vid_id: str, clean_name: str, has_srt: bool = True, sub_lang: str = "", sub_code: str = ""):
        """Xóa video vừa tải thành công khỏi Treeview và khỏi queue_items."""
        if self.tree.exists(vid_id):
            self.tree.delete(vid_id)

        self.queue_items = [it for it in self.queue_items if it['id'] != vid_id]
        self._update_queue_count()
        code_tag = f" [{sub_code}]" if sub_code else ""
        self.set_status(f"✓ Đã tải xong đủ Thumbnail + Sub{code_tag}: '{clean_name}' ({sub_lang})", "#4ade80")

    def _step_progress(self, current_done: int):
        self.progress_bar['value'] = current_done

    def _batch_finished(self, success_count: int, skipped_items: list, total_initial: int):
        self.is_downloading = False
        self.btn_start.config(state="normal")
        self.btn_stop.config(state="disabled")

        if len(skipped_items) == 0:
            msg = (
                f"🎉 HOÀN TẤT 100%!\n\n"
                f"Đã tải thành công toàn bộ {success_count}/{total_initial} video (đủ cả ảnh và phụ đề SRT chuẩn ngôn ngữ)!\n"
                f"Tất cả video hợp lệ đã được tự động dọn sạch khỏi danh sách chờ.\n\n"
                f"Bạn có muốn mở thư mục lưu ngay bây giờ?"
            )
            self.set_status(f"✓ Hoàn tất 100%! Đã tải xong {success_count} video.", "#4ade80")
        else:
            skipped_list_str = "\n".join([f"• [{it['id']}] {it['reason']}: {it['title'][:45]}" for it in skipped_items[:10]])
            if len(skipped_items) > 10:
                skipped_list_str += f"\n... và còn {len(skipped_items) - 10} video khác."

            msg = (
                f"🏁 ĐÃ HOÀN TẤT QUÁ TRÌNH TẢI:\n\n"
                f"✓ Đã tải thành công: {success_count}/{total_initial} video (Đủ cả Thumbnail & SRT).\n\n"
                f"⚠️ Có {len(skipped_items)} video KHÔNG ĐỦ điều kiện (thiếu SRT hoặc ảnh) nên KHÔNG tải:\n"
                f"{skipped_list_str}\n\n"
                f"👉 Các video bị bỏ qua vẫn được GIỮ LẠI trên bảng với màu đỏ để bạn kiểm tra!\n\n"
                f"Bạn có muốn mở thư mục lưu các video đã tải thành công?"
            )
            self.set_status(f"Hoàn tất: Tải thành công {success_count} video. Bỏ qua {len(skipped_items)} video thiếu SRT/ảnh.", "#facc15")

        ans = messagebox.askyesno("Kết quả tải video", msg)
        if ans:
            self.on_open_folder()


if __name__ == "__main__":
    app = YouTubeBatchDownloaderGUI()
    app.mainloop()
