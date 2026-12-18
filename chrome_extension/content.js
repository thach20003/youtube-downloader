// Tự động bắt link video và phụ đề khi người dùng bấm mở video trên YouTube
let lastCapturedUrl = '';
let checkTimer = null;

function extractCurrentVideoInfo() {
  const currentUrl = window.location.href;
  let videoId = null;
  let cleanUrl = currentUrl;

  if (currentUrl.includes('/watch?v=')) {
    try {
      videoId = new URL(currentUrl).searchParams.get('v');
      if (videoId) {
        cleanUrl = 'https://www.youtube.com/watch?v=' + videoId;
      }
    } catch (e) {}
  } else if (currentUrl.includes('/shorts/')) {
    const m = currentUrl.match(/\/shorts\/([0-9A-Za-z_-]{11})/);
    if (m) {
      videoId = m[1];
      cleanUrl = 'https://www.youtube.com/shorts/' + videoId;
    }
  }

  return { videoId, cleanUrl };
}

function getCaptionTracksFromDOM(targetVideoId) {
  if (!targetVideoId) return [];
  try {
    const scripts = document.getElementsByTagName('script');
    for (let i = 0; i < scripts.length; i++) {
      const text = scripts[i].textContent || '';
      // Chỉ lấy captionTracks nếu đúng videoId hiện tại (tránh lấy nhầm sub của video cũ khi chuyển trang SPA)
      if (
        text.includes('captionTracks') &&
        text.includes('"videoId":"' + targetVideoId + '"')
      ) {
        const m = text.match(
          /"captionTracks":\s*(\[.*?\])\s*,\s*"(?:translationLanguages|defaultAudioTrackIndex)/
        );
        if (m) {
          return JSON.parse(m[1]);
        }
      }
    }
  } catch (e) {}
  return [];
}

function getVideoTitle() {
  try {
    const titleEl =
      document.querySelector('h1.ytd-watch-metadata yt-formatted-string') ||
      document.querySelector('#title h1 yt-formatted-string') ||
      document.querySelector('h1.title');
    if (titleEl && titleEl.textContent && titleEl.textContent.trim()) {
      return titleEl.textContent.trim();
    }
  } catch (e) {}

  let t = document.title || '';
  t = t.replace(/\s*-\s*YouTube$/, '').trim();
  return t;
}

function checkAndSendUrl() {
  // Kiểm tra Extension context còn hợp lệ không (tránh lỗi Extension context invalidated khi reload)
  if (typeof chrome === 'undefined' || !chrome.runtime || !chrome.runtime.id) {
    return;
  }

  const { videoId, cleanUrl } = extractCurrentVideoInfo();
  if (!videoId) return;

  if (cleanUrl !== lastCapturedUrl) {
    lastCapturedUrl = cleanUrl;
    const title = getVideoTitle();
    const captionTracks = getCaptionTracksFromDOM(videoId);

    try {
      chrome.runtime.sendMessage(
        {
          type: 'ADD_TO_QUEUE',
          payload: {
            url: cleanUrl,
            title: title,
            caption_tracks: captionTracks
          }
        },
        (response) => {
          // Đọc lastError để Chrome không báo lỗi "Unchecked runtime.lastError"
          if (chrome.runtime.lastError) {
            return;
          }
          if (response && response.ok) {
            console.log(
              '[YouTube Downloader Extension] Đã gửi video sang Tool:',
              cleanUrl,
              '| Sub DOM:',
              captionTracks.length
            );
          }
        }
      );
    } catch (e) {
      // Bỏ qua nếu extension vừa được reload
    }
  }
}

function scheduleCheck(delayMs) {
  if (checkTimer) {
    clearTimeout(checkTimer);
  }
  checkTimer = setTimeout(checkAndSendUrl, delayMs);
}

// Bắt sự kiện khi YouTube chuyển trang nội bộ (SPA - Single Page App)
window.addEventListener('yt-navigate-finish', () => {
  scheduleCheck(800);
});
window.addEventListener('popstate', () => {
  scheduleCheck(800);
});

// Kiểm tra định kỳ mỗi 1.5s để không bỏ sót bất kỳ lần click nào
setInterval(checkAndSendUrl, 1500);

// Chạy kiểm tra ngay khi nạp trang
scheduleCheck(600);
