import os
import sys
import json
import io
import zipfile
import urllib.parse
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
from downloader import YouTubeTool, extract_video_id, sanitize_filename, clean_video_title, fetch_url, vtt_to_srt, json3_to_srt

tool = YouTubeTool()

HTML_PAGE = """<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>YouTube Batch Downloader - Tải Hàng Loạt</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0/css/all.min.css" rel="stylesheet">
  <style>
    body { background-color: #0f172a; color: #f8fafc; font-family: system-ui, -apple-system, sans-serif; }
    .card { background-color: #1e293b; border: 1px solid #334155; }
  </style>
</head>
<body class="min-h-screen flex flex-col items-center py-8 px-4">
  <div class="w-full max-w-3xl space-y-5">
    
    <!-- Header -->
    <div class="text-center space-y-1">
      <div class="inline-flex items-center gap-3 text-red-500 text-3xl font-bold">
        <i class="fa-brands fa-youtube text-4xl"></i>
        <span>YouTube Batch Tool</span>
      </div>
      <p class="text-slate-400 text-sm">Dán nhiều link cùng lúc hoặc tự động nhận link từ Clipboard để tải Thumbnail & Sub SRT vào thư mục riêng</p>
    </div>

    <!-- Mode Selector Tabs -->
    <div class="flex gap-2 border-b border-slate-700/80 pb-2">
      <button id="tabBatch" class="px-4 py-2 font-bold text-sm rounded-lg bg-red-600 text-white transition flex items-center gap-2">
        <i class="fa-solid fa-list-check"></i> Tải hàng loạt (Nhiều link)
      </button>
      <button id="tabSingle" class="px-4 py-2 font-semibold text-sm rounded-lg text-slate-400 hover:text-white transition flex items-center gap-2">
        <i class="fa-solid fa-bolt"></i> Tải 1 link nhanh
      </button>
      <div class="ml-auto flex items-center gap-2">
        <span class="text-xs text-emerald-400 font-semibold flex items-center gap-1">
          <i class="fa-solid fa-circle-check"></i> Tự động tải mọi loại Sub có sẵn
        </span>
      </div>
    </div>

    <!-- 1. BATCH MODE VIEW -->
    <div id="batchView" class="card rounded-2xl p-5 shadow-xl space-y-4">
      <!-- Dòng dán link Kênh YouTube -->
      <div class="p-3 rounded-xl bg-slate-900/80 border border-purple-500/40 space-y-2">
        <label class="block text-xs font-bold text-purple-300">
          <i class="fa-solid fa-tv mr-1"></i> Quét toàn bộ video dài của Kênh YouTube (Tự động bỏ qua video Shorts):
        </label>
        <div class="flex gap-2">
          <input id="channelUrlInput" type="text" placeholder="https://www.youtube.com/@TenKenh hoặc https://www.youtube.com/channel/UC..."
                 class="flex-1 px-3 py-2 bg-slate-950 border border-slate-700 rounded-lg text-white text-xs placeholder-slate-500 focus:outline-none focus:border-purple-500" />
          <button id="btnScanChannel" class="px-4 py-2 bg-purple-600 hover:bg-purple-700 font-bold rounded-lg text-xs text-white transition flex items-center gap-1.5 whitespace-nowrap">
            <i class="fa-solid fa-magnifying-glass"></i> Lấy toàn bộ Video dài
          </button>
        </div>
      </div>

      <div class="flex justify-between items-center">
        <label class="text-sm font-semibold text-slate-200">Dán danh sách link YouTube (Mỗi link 1 dòng):</label>
        <button id="btnPasteClipboardBatch" class="text-xs px-3 py-1.5 bg-slate-700 hover:bg-slate-600 rounded-lg font-semibold transition flex items-center gap-1.5 text-sky-300">
          <i class="fa-regular fa-paste"></i> Dán từ Clipboard
        </button>
      </div>

      <textarea id="batchUrlsInput" rows="5" placeholder="https://www.youtube.com/watch?v=...&#10;https://youtu.be/...&#10;https://www.youtube.com/shorts/..." 
                class="w-full p-3 bg-slate-900 border border-slate-700 rounded-xl text-white font-mono text-xs placeholder-slate-500 focus:outline-none focus:border-red-500"></textarea>

      <!-- Action Button -->
      <div class="flex gap-3">
        <button id="btnStartBatch" class="flex-1 py-3 px-4 bg-red-600 hover:bg-red-700 font-bold rounded-xl text-sm sm:text-base transition flex items-center justify-center gap-2 shadow-lg shadow-red-600/30">
          <i class="fa-solid fa-download"></i> 🚀 TẢI TẤT CẢ DANH SÁCH (Mỗi video 1 thư mục riêng)
        </button>
        <button id="btnClearBatch" class="px-4 py-3 bg-slate-800 hover:bg-slate-700 font-semibold rounded-xl text-sm transition">
          Xóa
        </button>
      </div>

      <!-- Batch Results Table -->
      <div id="batchResultsContainer" class="hidden space-y-3 pt-3 border-t border-slate-700/60">
        <div class="flex justify-between items-center text-xs text-slate-400 font-medium">
          <span id="batchSummaryText">Đang tải...</span>
          <button id="btnOpenFolderBatch" class="text-emerald-400 hover:underline flex items-center gap-1">
            <i class="fa-regular fa-folder-open"></i> Mở thư mục Downloads
          </button>
        </div>

        <div class="max-h-64 overflow-y-auto space-y-2 pr-1" id="batchList"></div>
      </div>
    </div>

    <!-- 2. SINGLE MODE VIEW -->
    <div id="singleView" class="hidden card rounded-2xl p-5 shadow-xl space-y-4">
      <label class="block text-sm font-semibold text-slate-300">Nhập đường link Video YouTube:</label>
      <div class="flex gap-2">
        <input id="singleUrlInput" type="text" placeholder="https://www.youtube.com/watch?v=..." 
               class="flex-1 px-3 py-2.5 bg-slate-900 border border-slate-700 rounded-xl text-white text-sm focus:outline-none focus:border-red-500" />
        <button id="btnSingleFetch" class="px-5 py-2.5 bg-red-600 hover:bg-red-700 font-semibold rounded-xl text-sm transition">
          Quét Video
        </button>
      </div>

      <!-- Result Card -->
      <div id="singleResultBox" class="hidden pt-3 border-t border-slate-700/60 space-y-3">
        <div class="flex gap-4 items-start">
          <img id="singleThumbImg" src="" alt="Thumbnail" class="w-48 aspect-video rounded-lg object-cover bg-slate-900 border border-slate-700" />
          <div class="space-y-1.5 flex-1">
            <h3 id="singleTitle" class="text-sm font-bold text-white line-clamp-2"></h3>
            <div class="text-xs text-sky-400 font-medium">Thư mục: <span id="singleCleanTitle" class="font-bold underline"></span></div>
            <select id="singleSubSelect" class="w-full py-1.5 px-2 bg-slate-900 border border-slate-700 rounded-lg text-xs text-white"></select>
          </div>
        </div>
        <button id="btnSingleDownloadBoth" class="w-full py-3 bg-red-600 hover:bg-red-700 font-bold rounded-xl text-sm transition flex items-center justify-center gap-2">
          <i class="fa-solid fa-folder-plus"></i> TẢI VÀO THƯ MỤC TÊN VIDEO
        </button>
      </div>
    </div>

    <!-- Global Toast / Status -->
    <div id="statusToast" class="hidden text-xs py-2 px-3 rounded-xl bg-slate-800 text-slate-300 border border-slate-700 flex items-center gap-2"></div>

  </div>

  <script>
    const tabBatch = document.getElementById('tabBatch');
    const tabSingle = document.getElementById('tabSingle');
    const batchView = document.getElementById('batchView');
    const singleView = document.getElementById('singleView');
    const prefLang = document.getElementById('prefLang');
    const statusToast = document.getElementById('statusToast');

    function showToast(msg, isSuccess = false) {
      statusToast.classList.remove('hidden');
      statusToast.innerHTML = (isSuccess ? '<i class="fa-solid fa-circle-check text-emerald-400"></i> ' : '<i class="fa-solid fa-circle-info text-sky-400"></i> ') + msg;
      setTimeout(() => statusToast.classList.add('hidden'), 5000);
    }

    // Switch Tabs
    tabBatch.addEventListener('click', () => {
      tabBatch.classList.add('bg-red-600', 'text-white');
      tabBatch.classList.remove('text-slate-400');
      tabSingle.classList.remove('bg-red-600', 'text-white');
      tabSingle.classList.add('text-slate-400');
      batchView.classList.remove('hidden');
      singleView.classList.add('hidden');
    });

    tabSingle.addEventListener('click', () => {
      tabSingle.classList.add('bg-red-600', 'text-white');
      tabSingle.classList.remove('text-slate-400');
      tabBatch.classList.remove('bg-red-600', 'text-white');
      tabBatch.classList.add('text-slate-400');
      singleView.classList.remove('hidden');
      batchView.classList.add('hidden');
    });

    // Auto-detect Clipboard when browser tab gains focus
    window.addEventListener('focus', async () => {
      try {
        const text = await navigator.clipboard.readText();
        if (text && (text.includes('youtube.com') || text.includes('youtu.be'))) {
          const area = document.getElementById('batchUrlsInput');
          if (!area.value.includes(text.trim())) {
            showToast('⚡ Phát hiện link YouTube trong Clipboard! Bấm nút "Dán từ Clipboard" để thêm.');
          }
        }
      } catch (e) {}
    });

    document.getElementById('btnPasteClipboardBatch').addEventListener('click', async () => {
      try {
        const text = await navigator.clipboard.readText();
        if (text) {
          const area = document.getElementById('batchUrlsInput');
          const trimmed = text.trim();
          area.value = area.value ? (area.value.trim() + '\\n' + trimmed) : trimmed;
          showToast('✓ Đã dán link từ Clipboard vào danh sách!', true);
        }
      } catch (e) {
        showToast('Trình duyệt chưa cho phép truy cập Clipboard tự động.');
      }
    });

    document.getElementById('btnScanChannel').addEventListener('click', async () => {
      const chUrl = document.getElementById('channelUrlInput').value.trim();
      if (!chUrl) {
        showToast('Vui lòng dán link kênh YouTube!');
        return;
      }
      const btn = document.getElementById('btnScanChannel');
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> Đang quét kênh...';
      showToast('Đang quét danh sách video dài của kênh (bỏ qua Shorts)...', true);
      try {
        const res = await fetch(`/api/channel?url=${encodeURIComponent(chUrl)}`);
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || 'Lỗi quét kênh');
        const videos = data.videos || [];
        if (videos.length === 0) {
          showToast('Không tìm thấy video dài nào trong kênh này.');
        } else {
          const area = document.getElementById('batchUrlsInput');
          const links = videos.map(v => v.url).join('\\n');
          area.value = area.value.trim() ? (area.value.trim() + '\\n' + links) : links;
          showToast(`✓ Đã lấy ${videos.length} video dài từ kênh "${data.channel_name}" (đã bỏ Shorts)!`, true);
        }
      } catch (err) {
        showToast(err.message || 'Không thể quét kênh');
      } finally {
        btn.disabled = false;
        btn.innerHTML = '<i class="fa-solid fa-magnifying-glass"></i> Lấy toàn bộ Video dài';
      }
    });

    document.getElementById('btnClearBatch').addEventListener('click', () => {
      document.getElementById('batchUrlsInput').value = '';
      document.getElementById('batchResultsContainer').classList.add('hidden');
      document.getElementById('batchList').innerHTML = '';
    });

    // Start Batch Download
    document.getElementById('btnStartBatch').addEventListener('click', async () => {
      const urlsText = document.getElementById('batchUrlsInput').value.trim();
      if (!urlsText) {
        showToast('Vui lòng nhập hoặc dán danh sách link YouTube!');
        return;
      }

      const urls = urlsText.split(/\\r?\\n/).map(u => u.trim()).filter(u => u.length > 0);
      if (urls.length === 0) return;

      const btn = document.getElementById('btnStartBatch');
      btn.disabled = true;
      btn.innerHTML = '<i class="fa-solid fa-spinner fa-spin"></i> ĐANG TẢI HÀNG LOẠT...';

      const resultsContainer = document.getElementById('batchResultsContainer');
      const batchList = document.getElementById('batchList');
      const summaryText = document.getElementById('batchSummaryText');
      resultsContainer.classList.remove('hidden');
      batchList.innerHTML = '';
      summaryText.textContent = `Đang xử lý ${urls.length} video...`;

      // Render initial pending cards
      urls.forEach((url, i) => {
        const row = document.createElement('div');
        row.id = `batch-row-${i}`;
        row.className = 'p-2.5 rounded-lg bg-slate-900 border border-slate-700/70 text-xs flex justify-between items-center';
        row.innerHTML = `<span class="truncate max-w-md font-mono text-slate-300">#${i+1} ${url}</span><span class="status-badge text-yellow-400 font-semibold"><i class="fa-solid fa-clock"></i> Chờ...</span>`;
        batchList.appendChild(row);
      });

      let completedCount = 0;
      let currentIndex = 0;
      const CONCURRENCY = 8; // Tải 8 video cùng lúc siêu tốc

      async function worker() {
        while (currentIndex < urls.length) {
          const i = currentIndex++;
          const url = urls[i];
          const row = document.getElementById(`batch-row-${i}`);
          if (row) {
            row.querySelector('.status-badge').innerHTML = '<i class="fa-solid fa-spinner fa-spin text-sky-400"></i> Đang tải...';
          }

          try {
            const res = await fetch('/api/download/process_one', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ url: url, preferred_lang: 'auto' })
            });
            const data = await res.json();
            if (!res.ok || data.error) throw new Error(data.error || 'Lỗi tải video');

            completedCount++;
            if (row) {
              row.classList.remove('border-slate-700/70');
              row.classList.add('border-emerald-600/60', 'bg-emerald-950/20');
              row.innerHTML = `
                <div class="truncate max-w-lg">
                  <div class="font-bold text-white text-xs truncate">📁 ${data.clean_title}</div>
                  <div class="text-[11px] text-slate-400">Thumb HD + Sub (${data.sub_lang})</div>
                </div>
                <span class="text-emerald-400 font-bold"><i class="fa-solid fa-check"></i> Xong</span>
              `;
            }
          } catch (err) {
            if (row) {
              row.classList.add('border-red-600/60', 'bg-red-950/20');
              row.innerHTML = `<span class="truncate max-w-md text-red-300 font-mono text-xs">${url}</span><span class="text-red-400 font-bold"><i class="fa-solid fa-triangle-exclamation"></i> ${err.message.slice(0, 24)}</span>`;
            }
          }
          summaryText.textContent = `Hoàn tất: ${completedCount}/${urls.length} video. (Đang tải song song 5 luồng)`;
        }
      }

      // Khởi động đồng thời các worker tải song song
      const workerCount = Math.min(CONCURRENCY, urls.length);
      await Promise.all(Array.from({ length: workerCount }, () => worker()));

      btn.disabled = false;
      btn.innerHTML = '<i class="fa-solid fa-download"></i> 🚀 TẢI TẤT CẢ DANH SÁCH (Mỗi video 1 thư mục riêng)';
      showToast(`✓ Đã hoàn tất tải hàng loạt! ${completedCount}/${urls.length} video thành công.`, true);
    });

    document.getElementById('btnOpenFolderBatch').addEventListener('click', async () => {
      await fetch('/api/open_folder');
    });

    // Single mode logic
    let singleData = null;
    document.getElementById('btnSingleFetch').addEventListener('click', async () => {
      const url = document.getElementById('singleUrlInput').value.trim();
      if (!url) return;
      showToast('Đang quét video...');
      try {
        const res = await fetch(`/api/info?url=${encodeURIComponent(url)}`);
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || 'Lỗi quét');
        singleData = data;
        document.getElementById('singleResultBox').classList.remove('hidden');
        document.getElementById('singleThumbImg').src = data.thumbnail_url;
        document.getElementById('singleTitle').textContent = data.title;
        document.getElementById('singleCleanTitle').textContent = data.clean_title || data.title;

        const subSel = document.getElementById('singleSubSelect');
        subSel.innerHTML = '';
        if (data.subtitles && data.subtitles.length > 0) {
          data.subtitles.forEach((s, idx) => {
            const opt = document.createElement('option');
            opt.value = idx;
            opt.textContent = `${s.name} [${s.code}]`;
            subSel.appendChild(opt);
          });
        } else {
          subSel.innerHTML = '<option>(Không có sub Tiếng Nhật hoặc Tiếng Hàn)</option>';
        }
        showToast('✓ Quét video thành công!', true);
      } catch (e) {
        showToast(e.message);
      }
    });

    document.getElementById('btnSingleDownloadBoth').addEventListener('click', async () => {
      if (!singleData) return;
      const subIdx = document.getElementById('singleSubSelect').value;
      const sub = singleData.subtitles ? singleData.subtitles[subIdx] : null;
      try {
        showToast('Đang tải video vào thư mục...');
        const res = await fetch('/api/download/both_folder', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ video_info: singleData, sub_info: sub })
        });
        const data = await res.json();
        if (!res.ok || data.error) throw new Error(data.error || 'Lỗi');
        showToast(`✓ Đã lưu vào thư mục: ${data.folder}`, true);
      } catch (e) {
        showToast(e.message);
      }
    });
  </script>
</body>
</html>
"""


class RequestHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_PAGE.encode("utf-8"))
            return

        elif path == "/api/info":
            urls = query.get("url", [])
            if not urls:
                self.send_json({"error": "Thiếu tham số url"}, status=400)
                return
            try:
                info = tool.get_info(urls[0])
                self.send_json(info)
            except Exception as e:
                self.send_json({"error": str(e)}, status=500)
            return

        elif path == "/api/channel":
            urls = query.get("url", [])
            if not urls:
                self.send_json({"error": "Thiếu tham số url kênh"}, status=400)
                return
            try:
                res = tool.get_channel_long_videos(urls[0])
                self.send_json(res)
            except Exception as e:
                self.send_json({"error": str(e)}, status=500)
            return

        elif path == "/api/open_folder":
            paths = query.get("path", [])
            target = paths[0] if paths else os.path.join(os.path.expanduser("~"), "Downloads")
            if os.path.exists(target):
                os.startfile(target)
                self.send_json({"success": True})
            else:
                self.send_json({"error": "Không tìm thấy thư mục"}, status=404)
            return

        else:
            self.send_error(404, "Not Found")

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        content_length = int(self.headers.get("Content-Length", 0))
        post_body = self.rfile.read(content_length)

        # 1. API tải trọn gói 1 video trong batch
        if path == "/api/download/process_one":
            try:
                payload = json.loads(post_body.decode("utf-8"))
                url = payload.get("url")
                pref_lang = payload.get("preferred_lang", "auto")

                if not url:
                    self.send_json({"error": "Thiếu URL"}, status=400)
                    return

                downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
                if not os.path.exists(downloads_dir):
                    downloads_dir = os.path.expanduser("~")

                res = tool.process_single_video(
                    url=url,
                    base_output_dir=downloads_dir,
                    preferred_lang=pref_lang
                )
                self.send_json(res)
            except Exception as e:
                self.send_json({"error": str(e)}, status=500)
            return

        # 2. API tải cả 2 cho single mode
        elif path == "/api/download/both_folder":
            try:
                payload = json.loads(post_body.decode("utf-8"))
                video_info = payload.get("video_info")
                sub_info = payload.get("sub_info")

                if not video_info:
                    self.send_json({"error": "Thiếu thông tin video"}, status=400)
                    return

                if not sub_info:
                    self.send_json({"error": "Video này không có phụ đề (.srt)! Bắt buộc phải có cả ảnh và phụ đề mới cho tải."}, status=400)
                    return

                downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
                if not os.path.exists(downloads_dir):
                    downloads_dir = os.path.expanduser("~")

                target_folder, saved_files, errors, _ = tool.download_both_to_folder(
                    video_info=video_info,
                    candidate_subs=[sub_info],
                    base_output_dir=downloads_dir,
                    require_both=True
                )

                self.send_json({
                    "success": True,
                    "folder": target_folder,
                    "files": [os.path.basename(f) for f in saved_files],
                    "errors": errors
                })
            except Exception as e:
                self.send_json({"error": str(e)}, status=500)
            return

        else:
            self.send_error(404, "Not Found")

    def send_json(self, data: dict, status: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        return


def run_web(port=5000):
    server = HTTPServer(("127.0.0.1", port), RequestHandler)
    url = f"http://127.0.0.1:{port}"
    print("=" * 60)
    print(f"🎬 YouTube Batch Downloader Web UI đang chạy tại: {url}")
    print("👉 Mở trình duyệt để sử dụng tool!")
    print("Nhấn Ctrl + C để dừng.")
    print("=" * 60)
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nĐã dừng server.")


if __name__ == "__main__":
    port = 5000
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
    run_web(port)
