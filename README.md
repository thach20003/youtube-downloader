# 🎬 YouTube Batch Downloader (Tải Song Song Đa Luồng Siêu Tốc)

Bộ công cụ tự động hóa tải Thumbnail HD & Sub SRT hàng loạt trên YouTube.
Được đóng gói thành file **`.exe` độc lập**, tự động đưa biểu tượng ra ngoài màn hình **Desktop** để nhấp đúp là dùng ngay!

---

## ⚡ Các tính năng nổi bật mới:

1. **Tải song song nhiều file cùng lúc**: Không cần chờ từng video một. Bạn có thể chọn tải cùng lúc 3, 5, 8 hoặc 10 video đồng thời, tăng tốc độ tải lên gấp 5 - 10 lần!
2. **Quy tắc an toàn (Bắt buộc đủ ảnh + SRT)**: Chỉ tải và tạo thư mục khi video có đủ cả Thumbnail HD và phụ đề `.srt`. Nếu thiếu sẽ không tạo thư mục rác và đánh dấu đỏ `⚠️ Thiếu SRT (Không tải)` để bạn biết rõ.
3. **Tự động bắt link khi Click mở video**: Tiện ích mở rộng tự nhận diện khi bạn click mở video bất kỳ trên YouTube và đưa thẳng vào hàng chờ của Tool.
4. **Tải xong tự động xóa khỏi danh sách**: Các video tải thành công sẽ tự biến mất khỏi bảng, chỉ giữ lại các video thiếu sub để bạn tiện theo dõi.
5. **Nút dọn dẹp `🧹 Xóa video bỏ qua`**: Dọn sạch các video bị lỗi/thiếu sub chỉ với 1 cú click.

---

## 🚀 Cách sử dụng & Đóng gói:

1. **Chạy ngay từ mã nguồn**:
   - Nhấp đúp chuột vào file **[run_gui.bat](file:///C:/Users/Admin/.gemini/antigravity/scratch/youtube-downloader/run_gui.bat)**.
2. **Đóng gói lại thành file `.exe` mới**:
   - Nhấp đúp chuột vào file **[build_exe.bat](file:///C:/Users/Admin/.gemini/antigravity/scratch/youtube-downloader/build_exe.bat)**.
   - Kịch bản sẽ tự động tạo file `dist\YouTubeDownloader.exe` và tạo sẵn Shortcut ngoài màn hình Desktop.
3. **Gửi sang máy tính khác**:
   - Chỉ cần gửi file `dist\YouTube_Tool_Portable.zip`.
   - Máy nhận chỉ cần giải nén ra là dùng được ngay, không cần cài Python.

---

## 📂 Danh sách các file:
- [run_gui.bat](file:///C:/Users/Admin/.gemini/antigravity/scratch/youtube-downloader/run_gui.bat): File chạy trực tiếp giao diện GUI.
- [build_exe.bat](file:///C:/Users/Admin/.gemini/antigravity/scratch/youtube-downloader/build_exe.bat): Nhấp đúp để đóng gói file EXE và đưa icon ra Desktop.
- [app_gui.py](file:///C:/Users/Admin/.gemini/antigravity/scratch/youtube-downloader/app_gui.py): Mã nguồn giao diện chính (Hỗ trợ tải song song đa luồng).
- [downloader.py](file:///C:/Users/Admin/.gemini/antigravity/scratch/youtube-downloader/downloader.py): Bộ xử lý tải video, thumbnail HD, và phụ đề SRT.
- [chrome_extension/](file:///C:/Users/Admin/.gemini/antigravity/scratch/youtube-downloader/chrome_extension): Tiện ích trình duyệt tự động bắt link khi click mở video.
