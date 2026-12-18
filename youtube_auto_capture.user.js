// ==UserScript==
// @name         YouTube Auto-Capture to Tool
// @namespace    http://tampermonkey.net/
// @version      1.1
// @description  Tự động gửi link + phụ đề khi bấm click mở video trên YouTube vào Tool tải Thumbnail & Sub
// @author       Antigravity
// @match        https://www.youtube.com/*
// @grant        GM_xmlhttpRequest
// ==/UserScript==

(function() {
    'use strict';

    let lastSent = '';

    function getCaptionTracks() {
        try {
            if (window.ytInitialPlayerResponse?.captions?.playerCaptionsTracklistRenderer?.captionTracks) {
                return window.ytInitialPlayerResponse.captions.playerCaptionsTracklistRenderer.captionTracks;
            }
        } catch(e) {}

        try {
            const player = document.getElementById('movie_player');
            if (player && typeof player.getPlayerResponse === 'function') {
                const resp = player.getPlayerResponse();
                const tracks = resp?.captions?.playerCaptionsTracklistRenderer?.captionTracks;
                if (tracks && tracks.length > 0) return tracks;
            }
        } catch(e) {}

        try {
            const scripts = document.getElementsByTagName('script');
            for (let i = 0; i < scripts.length; i++) {
                const text = scripts[i].textContent || '';
                if (text.includes('captionTracks')) {
                    const m = text.match(/"captionTracks":\s*(\[.*?\])\s*,\s*"(?:translationLanguages|defaultAudioTrackIndex)/);
                    if (m) return JSON.parse(m[1]);
                }
            }
        } catch(e) {}

        return [];
    }

    function checkVideo() {
        const url = window.location.href;
        if (url.includes('/watch?v=') || url.includes('/shorts/')) {
            let cleanUrl = url;
            if (url.includes('/watch?v=')) {
                try {
                    const vid = new URL(url).searchParams.get('v');
                    if (vid) cleanUrl = 'https://www.youtube.com/watch?v=' + vid;
                } catch(e) {}
            }

            if (cleanUrl !== lastSent) {
                lastSent = cleanUrl;
                const captionTracks = getCaptionTracks();
                let title = document.title || '';
                title = title.replace(/\s*-\s*YouTube$/, '').trim();

                GM_xmlhttpRequest({
                    method: "POST",
                    url: "http://127.0.0.1:5055/api/add_queue",
                    headers: { "Content-Type": "application/json" },
                    data: JSON.stringify({
                        url: cleanUrl,
                        title: title,
                        caption_tracks: captionTracks
                    }),
                    onload: function(response) {
                        console.log("[Userscript] Đã gửi video sang Tool thành công!");
                    }
                });
            }
        }
    }

    window.addEventListener('yt-navigate-finish', () => setTimeout(checkVideo, 500));
    window.addEventListener('popstate', () => setTimeout(checkVideo, 500));
    setInterval(checkVideo, 1200);
    checkVideo();
})();
