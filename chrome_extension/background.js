// Background Service Worker: nhận dữ liệu từ content.js và gửi về Tool Python ở cổng 5055
// Chạy ở background service worker giúp tránh lỗi Mixed Content / Private Network Access trên trang HTTPS YouTube.

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || message.type !== 'ADD_TO_QUEUE') {
    return false;
  }

  const payload = message.payload || {};

  fetch('http://127.0.0.1:5055/api/add_queue', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload)
  })
    .then(async (res) => {
      if (!res.ok) {
        sendResponse({ ok: false, status: res.status });
        return;
      }
      const data = await res.json().catch(() => ({ status: 'ok' }));
      sendResponse({ ok: true, data });
    })
    .catch(() => {
      // Tool Python chưa mở hoặc đang đóng - bỏ qua êm ái, không ghi lỗi vào Extensions
      sendResponse({ ok: false, offline: true });
    });

  return true; // Giữ kênh sendResponse mở cho async fetch
});
