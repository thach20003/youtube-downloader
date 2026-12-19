import os
import re
import json
import html
import gzip
import time
import random
import shutil
import tempfile
import threading
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

try:
    import requests
except ImportError:
    requests = None


# ==============================================================================
# HTTP Connection Pool theo từng Thread (An toàn đa luồng & Tốc độ cao)
# ==============================================================================
_thread_local = threading.local()
_keys_lock = threading.Lock()
_innertube_keys_cache: Dict[str, Optional[str]] = {"api_key": None, "visitor_data": None}
_innertube_keys_ts: float = 0.0
_KEYS_CACHE_TTL: float = 600.0

def reset_session():
    """Đặt lại HTTP session của thread hiện tại (hữu ích khi VPN/Proxy vừa đổi IP hoặc rớt kết nối)."""
    sess = getattr(_thread_local, "session", None)
    if sess is not None:
        try:
            sess.close()
        except Exception:
            pass
        _thread_local.session = None


def get_session():
    """Tạo hoặc tái sử dụng session HTTP riêng cho từng luồng để tránh xung đột đa luồng."""
    if not requests:
        return None
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        sess = requests.Session()
        adapter = requests.adapters.HTTPAdapter(
            pool_connections=64,
            pool_maxsize=64,
            max_retries=1
        )
        sess.mount('https://', adapter)
        sess.mount('http://', adapter)
        # Dùng CONSENT=YES+ trung tính; chỉ nạp thêm SOCS nếu IP thực sự gặp màn hình consent.youtube.com (EU/UK)
        for dom in ('.youtube.com', '.google.com'):
            sess.cookies.set('CONSENT', 'YES+1', domain=dom)
        _thread_local.session = sess
    return sess


def clean_video_title(title: str) -> str:
    """
    Làm sạch tiêu đề video theo yêu cầu:
    1. Bỏ toàn bộ phần sau dấu gạch đứng | hoặc ｜ (kể cả dấu gạch)
    2. Bỏ tất cả nội dung trong các cặp ngoặc: 【...】, [...], ［...］, 〖...〗, 〔...〕
    3. Bỏ toàn bộ hashtag (#... hoặc ＃...)
    4. Bỏ ngày tháng năm trong ngoặc đơn hoặc đứng riêng:
       - VD: "이재명 민주당 지지율 동반 하락 충격 여론조사 (2026.11.30)" -> bỏ "(2026.11.30)"
       - VD: "11/30 日韓共同ドラマが視聴率で大爆死..." -> bỏ "11/30"
    """
    if not title:
        return "youtube_video"

    # 1. Cắt bỏ phần sau dấu | hoặc ｜
    title = re.split(r'[|｜]', title)[0]

    # 2. Bỏ tất cả nội dung trong các loại ngoặc trang trí
    title = re.sub(r'【[^】]*】', '', title)
    title = re.sub(r'\[[^\]]*\]', '', title)
    title = re.sub(r'［[^］]*］', '', title)
    title = re.sub(r'〖[^〗]*〗', '', title)
    title = re.sub(r'〔[^〕]*〕', '', title)

    # 3. Bỏ toàn bộ hashtag
    title = re.sub(r'[#＃][^\s#＃]+', '', title)
    title = re.sub(r'[#＃]', '', title)

    # 4. Bỏ ngày tháng năm:
    before_date = title
    # 4a. Ngày tháng trong ngoặc đơn: (2026.11.30), (2026/11/30), (2026-11-30), (26.11.30), (11.30), (11/30), （2026.11.30）...
    title = re.sub(
        r'[（(]\s*(?:(?:19|20)?\d{2}\s*[./-]\s*)?(?:0?[1-9]|1[0-2])\s*[./-]\s*(?:0?[1-9]|[12]\d|3[01])\.?(?:\s*[（(]?[월화수목금토일月火水木金土日][)）]?)?\s*[)）]',
        ' ',
        title
    )
    # 4b. Ngày tháng dạng chữ Hàn/Nhật trong ngoặc đơn: (2026년 11월 30일), (11월 30일), (2026年11月30日), (11月30日)
    title = re.sub(
        r'[（(]\s*(?:\d{2,4}\s*[년年]\s*)?(?:0?[1-9]|1[0-2])\s*[월月]\s*(?:0?[1-9]|[12]\d|3[01])\s*[일日]?(?:\s*[（(]?[월화수목금토일月火水木金土日][)）]?)?\s*[)）]',
        ' ',
        title
    )
    # 4c. Ngày tháng đầy đủ YYYY.MM.DD / YYYY/MM/DD / YYYY-MM-DD đứng độc lập
    title = re.sub(
        r'(?<!\d)(?:19|20)\d{2}\s*[./-]\s*(?:0?[1-9]|1[0-2])\s*[./-]\s*(?:0?[1-9]|[12]\d|3[01])\.?(?!\d)',
        ' ',
        title
    )
    # 4d. Ngày tháng ngắn MM/DD (hoặc M/D) đứng đầu tiêu đề (VD: "11/30 日韓共同..." hoặc "11/30 - ...")
    title = re.sub(
        r'^\s*(?:0?[1-9]|1[0-2])\s*[/／]\s*(?:0?[1-9]|[12]\d|3[01])(?:\s*[-–—:：~～]\s*|\s+|(?=[【\[「『（(]|[^\x00-\x7F]))',
        ' ',
        title
    )
    # 4e. Ngày tháng ngắn MM/DD đứng giữa (tách biệt khoảng trắng) hoặc đứng cuối tiêu đề
    title = re.sub(
        r'(?<=[\s,，。.\-–—:：])(?:0?[1-9]|1[0-2])\s*[/／]\s*(?:0?[1-9]|[12]\d|3[01])(?=\s|$|[-–—:：,，。.\[【「『（(])',
        ' ',
        title
    )
    # 4f. Ngày tháng ngắn MM.DD đứng đầu hoặc cuối (2 chữ số ngày để tránh nhầm số thập phân như 1.5배)
    title = re.sub(
        r'^\s*(?:0?[1-9]|1[0-2])\.(?:0[1-9]|[12]\d|3[01])\.?(?:\s*[-–—:：~～]\s*|\s+)',
        ' ',
        title
    )
    title = re.sub(
        r'(?:\s*[-–—:：]\s*|\s+)(?:0?[1-9]|1[0-2])\.(?:0[1-9]|[12]\d|3[01])\.?\s*$',
        ' ',
        title
    )

    if title != before_date:
        title = re.sub(r'^\s*[-–—:：]+\s*', '', title)
        title = re.sub(r'\s*[-–—:：]+\s*$', '', title)

    title = re.sub(r'\s+', ' ', title).strip()
    return title or "youtube_video"


def detect_video_language(title: str) -> str:
    """
    Tự động nhận diện ngôn ngữ của video dựa trên tiêu đề:
    - Tiếng Hàn (ko): chứa ký tự Hangul (\uAC00-\uD7A3, \u1100-\u11FF, \u3130-\u318F)
    - Tiếng Nhật (ja): chứa Hiragana (\u3040-\u309F) hoặc Katakana (\u30A0-\u30FF)
    - Tiếng Việt (vi): chứa chữ có dấu tiếng Việt
    - Tiếng Trung (zh): chứa chữ Hán mà không có Kana/Hangul
    - Mặc định: 'en'
    """
    if not title:
        return 'en'

    # 1. Đếm ký tự Hangul (Tiếng Hàn)
    korean_chars = re.findall(r'[\uAC00-\uD7A3\u1100-\u11FF\u3130-\u318F]', title)
    
    # 2. Đếm ký tự Hiragana & Katakana (Tiếng Nhật)
    japanese_chars = re.findall(r'[\u3040-\u309F\u30A0-\u30FF]', title)
    
    # 3. Đếm ký tự tiếng Việt
    vietnamese_chars = re.findall(r'[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđĐ]', title, re.IGNORECASE)

    # Đánh giá: Nếu có ký tự Hàn -> chắc chắn là video tiếng Hàn!
    if len(korean_chars) > 0 and len(korean_chars) >= len(japanese_chars):
        return 'ko'

    # Nếu có Hiragana/Katakana -> chắc chắn là video tiếng Nhật!
    if len(japanese_chars) > 0:
        return 'ja'

    # Nếu có tiếng Việt
    if len(vietnamese_chars) >= 2:
        return 'vi'

    # Nếu có chữ Hán nhưng không có Kana/Hangul
    chinese_chars = re.findall(r'[\u4E00-\u9FFF]', title)
    if len(chinese_chars) >= 4:
        return 'zh'

    return 'en'


def title_matches_lang(title: str, lang: str) -> bool:
    """Kiểm tra tiêu đề hiện tại đã mang đúng ngôn ngữ/bộ chữ của target_lang hay chưa."""
    if not title or title.startswith("YouTube Video"):
        return False
    code = (lang or "").lower().split('-')[0].split('_')[0]
    if code == 'ko':
        return bool(re.search(r'[\uAC00-\uD7A3\u1100-\u11FF\u3130-\u318F]', title))
    if code == 'ja':
        if re.search(r'[\u3040-\u309F\u30A0-\u30FF]', title):
            return True
        return bool(re.search(r'[\u4E00-\u9FFF]', title)) and not re.search(r'[\uAC00-\uD7A3]', title)
    if code == 'vi':
        return bool(re.search(r'[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđĐ]', title, re.IGNORECASE))
    if code == 'zh':
        return bool(re.search(r'[\u4E00-\u9FFF]', title)) and not re.search(r'[\u3040-\u30FF\uAC00-\uD7A3]', title)
    if code == 'en':
        has_latin = bool(re.search(r'[A-Za-z]', title))
        has_other = bool(re.search(
            r'[\u3040-\u30FF\uAC00-\uD7A3\u4E00-\u9FFFàáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđĐ]',
            title,
            re.IGNORECASE
        ))
        return has_latin and not has_other
    return True


def _accept_lang_for(lang_hint: Optional[str]) -> Optional[str]:
    code = (lang_hint or "").lower().split('-')[0].split('_')[0]
    mapping = {
        'ko': 'ko-KR,ko;q=0.9,en-US;q=0.6,en;q=0.5',
        'ja': 'ja-JP,ja;q=0.9,en-US;q=0.6,en;q=0.5',
        'vi': 'vi-VN,vi;q=0.9,en-US;q=0.6,en;q=0.5',
        'en': 'en-US,en;q=0.9',
        'zh': 'zh-CN,zh;q=0.9,en;q=0.6',
    }
    return mapping.get(code)


def sanitize_filename(name: str, max_length: int = 100, auto_clean_title: bool = True) -> str:
    """Loại bỏ các ký tự không hợp lệ trong tên file/thư mục Windows và làm sạch tiêu đề."""
    if auto_clean_title:
        name = clean_video_title(name)

    clean = re.sub(r'[<>:"/\\|?*]', '_', name)
    clean = re.sub(r'\s+', ' ', clean).strip(' ._')
    if len(clean) > max_length:
        clean = clean[:max_length].rstrip(' ._')
    return clean or "youtube_media"


def extract_video_id(url: str) -> Optional[str]:
    """Trích xuất YouTube Video ID (11 ký tự) từ URL bất kỳ."""
    url = url.strip()
    if re.fullmatch(r'[0-9A-Za-z_-]{11}', url):
        return url

    patterns = [
        r'(?:v=|\/v\/|embed\/|shorts\/|live\/)([0-9A-Za-z_-]{11})',
        r'youtu\.be\/([0-9A-Za-z_-]{11})',
        r'(?:watch\?.*v=)([0-9A-Za-z_-]{11})',
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None


def is_channel_url(url: str) -> bool:
    """Kiểm tra xem chuỗi nhập vào có phải đường link kênh YouTube hay không."""
    if not url:
        return False
    u = url.strip()
    if u.startswith('@') and '/' not in u and ' ' not in u:
        return True
    if not re.match(r'^https?://', u, re.IGNORECASE):
        if 'youtube.com/' in u.lower():
            u = 'https://' + u
        else:
            return False
    try:
        parsed = urllib.parse.urlparse(u)
        if 'youtube.com' not in parsed.netloc.lower():
            return False
        path = parsed.path.strip('/')
        if not path:
            return False
        first_seg = path.split('/')[0].lower()
        if first_seg.startswith('@') or first_seg in ('channel', 'c', 'user'):
            return True
        if first_seg not in ('watch', 'shorts', 'playlist', 'live', 'embed', 'feed', 'results', 'clip', 'post', 'gaming'):
            return True
    except Exception:
        return False
    return False


def normalize_channel_videos_url(url: str) -> str:
    """
    Chuẩn hóa link kênh YouTube bất kỳ về thẳng tab '/videos' (chỉ chứa video dài, loại bỏ Shorts).
    """
    u = (url or "").strip()
    if not u:
        raise ValueError("Vui lòng nhập link kênh YouTube!")

    if u.startswith('@') and ' ' not in u:
        handle = u.split('/')[0].split('?')[0]
        return f"https://www.youtube.com/{handle}/videos"

    if not re.match(r'^https?://', u, re.IGNORECASE):
        u = 'https://' + u

    parsed = urllib.parse.urlparse(u)
    if 'youtube.com' not in parsed.netloc.lower():
        raise ValueError("Đường link không phải kênh YouTube hợp lệ!")

    parts = [p for p in parsed.path.strip('/').split('/') if p]
    if not parts:
        raise ValueError("Đường link chưa trỏ tới kênh YouTube cụ thể!")

    first = parts[0].lower()
    if first in ('watch', 'shorts', 'playlist', 'live', 'embed'):
        raise ValueError("Đây là link video/playlist lẻ, vui lòng dán link Kênh YouTube!")

    if first.startswith('@'):
        base_path = f"/{parts[0]}"
    elif first in ('channel', 'c', 'user') and len(parts) >= 2:
        base_path = f"/{parts[0]}/{parts[1]}"
    else:
        base_path = f"/{parts[0]}"

    return f"https://www.youtube.com{base_path}/videos"


def _default_web_headers(custom_headers: Optional[Dict] = None) -> Dict[str, str]:
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        'Referer': 'https://www.youtube.com/',
        'Origin': 'https://www.youtube.com',
        'Accept': '*/*',
        'Accept-Encoding': 'gzip, deflate',
    }
    if custom_headers:
        for k, v in custom_headers.items():
            if v is None or v == "":
                headers.pop(k, None)
            else:
                headers[k] = v
    return headers


def _apply_consent_cookies(session):
    """Nạp đầy đủ cookie CONSENT + SOCS khi gặp tường GDPR consent.youtube.com."""
    if not session:
        return
    for dom in ('.youtube.com', '.google.com'):
        session.cookies.set('CONSENT', 'YES+cb.20210328-17-p0.en+FX+999', domain=dom)
        session.cookies.set('SOCS', 'CAISNQgDEitib3FfaWRlbnRpdHlmcm9udGVuZHVpc2VydmVyXzIwMjMwODI5LjA3X3AxGgJlbiACGgYIgJnPpwY', domain=dom)


def fetch_url(url: str, timeout: int = 7, custom_headers: Optional[Dict] = None) -> bytes:
    """Tải nội dung nhị phân từ URL qua connection pool, fail-fast với 404/403 và tự động retry khi VPN bị 429/timeout."""
    headers = _default_web_headers(custom_headers)

    if requests:
        last_exc = None
        for attempt in range(3):
            session = get_session()
            try:
                resp = session.get(url, headers=headers, timeout=timeout)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep((0.45 * (attempt + 1)) + random.uniform(0.05, 0.2))
                    continue
                # Nếu VPN IP ở Châu Âu bị chuyển sang consent.youtube.com thì nạp thêm cookie SOCS và thử lại
                if ('consent.youtube.com' in (resp.url or '').lower() or b'consent.youtube.com' in resp.content[:4096]) and attempt < 2:
                    _apply_consent_cookies(session)
                    continue
                resp.raise_for_status()
                return resp.content
            except requests.exceptions.HTTPError:
                raise
            except requests.exceptions.RequestException as exc:
                last_exc = exc
                reset_session()
                if attempt < 2:
                    time.sleep(0.35 * (attempt + 1))
                    continue
        if last_exc:
            raise last_exc

    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
        if response.headers.get('Content-Encoding', '').lower() == 'gzip':
            raw = gzip.decompress(raw)
        return raw


def post_json(url: str, payload: Dict, headers: Dict[str, str], timeout: int = 10) -> Optional[Dict]:
    """Gửi HTTP POST JSON có retry khi VPN gặp 429/5xx hoặc rớt kết nối tạm thời."""
    if requests:
        for attempt in range(2):
            session = get_session()
            try:
                resp = session.post(url, headers=headers, json=payload, timeout=timeout)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt == 0:
                    time.sleep(1.0 + random.uniform(0.1, 0.4))
                    continue
                if resp.status_code != 200:
                    return None
                return resp.json()
            except requests.exceptions.RequestException:
                reset_session()
                if attempt == 0:
                    time.sleep(0.6)
                    continue
                return None
            except Exception:
                return None
        return None

    req_data = json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=req_data, headers=headers, method='POST')
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8'))


def vtt_to_srt(vtt_text: str) -> str:
    """Chuyển đổi định dạng phụ đề WebVTT sang SRT chuẩn."""
    lines = vtt_text.replace('\r\n', '\n').split('\n')
    
    time_pattern = re.compile(
        r'(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})\.(\d{3})'
    )
    
    cues: List[Tuple[str, List[str]]] = []
    current_time_str = ""
    current_text: List[str] = []
    in_cue = False
    
    for line in lines:
        line_clean = line.strip()
        if not line_clean or line_clean.startswith(('WEBVTT', 'Kind:', 'Language:', 'NOTE', 'STYLE', 'REGION')):
            continue
            
        time_match = time_pattern.search(line_clean)
        if time_match:
            if current_time_str and current_text:
                cues.append((current_time_str, current_text))
                current_text = []
            
            h1, m1, s1, ms1, h2, m2, s2, ms2 = time_match.groups()
            sh1 = (h1 or "00").zfill(2)
            sh2 = (h2 or "00").zfill(2)
            srt_time = f"{sh1}:{m1}:{s1},{ms1} --> {sh2}:{m2}:{s2},{ms2}"
            current_time_str = srt_time
            in_cue = True
        elif in_cue:
            stripped = re.sub(r'<[^>]+>', '', line_clean).strip()
            stripped = html.unescape(html.unescape(stripped))
            if stripped:
                if not current_text or current_text[-1] != stripped:
                    current_text.append(stripped)
                    
    if current_time_str and current_text:
        cues.append((current_time_str, current_text))
        
    srt_output = []
    for idx, (timestamp, text_lines) in enumerate(cues, 1):
        content = "\n".join(text_lines)
        srt_output.append(f"{idx}\n{timestamp}\n{content}")
        
    return ("\n\n".join(srt_output) + "\n") if srt_output else ""


def json3_to_srt(json_data: dict) -> str:
    """Chuyển đổi YouTube JSON3 subtitle format sang SRT."""
    events = json_data.get('events', [])
    cues = []
    
    def format_ts(ms: int) -> str:
        if ms < 0:
            ms = 0
        s, ms = divmod(ms, 1000)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
        
    idx = 1
    for ev in events:
        start_ms = ev.get('tStartMs', 0)
        dur_ms = ev.get('dDurationMs', 0)
        end_ms = start_ms + dur_ms
        
        segs = ev.get('segs', [])
        text = "".join(seg.get('utf8', '') for seg in segs).strip()
        text = html.unescape(html.unescape(text))
        text = re.sub(r'[\r\n]+', '\n', text).strip()
        
        if text and text != '\n':
            time_str = f"{format_ts(start_ms)} --> {format_ts(end_ms)}"
            cues.append(f"{idx}\n{time_str}\n{text}")
            idx += 1
            
    return ("\n\n".join(cues) + "\n") if cues else ""


def xml_to_srt(xml_text: str) -> str:
    """
    Chuyển đổi YouTube TimedText XML (srv1, srv2, srv3, ttml, transcript) sang SRT.
    """
    def parse_time_val(val_str: Optional[str], is_ms: bool = False) -> Optional[float]:
        if not val_str:
            return None
        val_str = str(val_str).strip()
        if ':' in val_str:
            parts = val_str.split(':')
            try:
                if len(parts) == 3:
                    return float(parts[0]) * 3600 + float(parts[1]) * 60 + float(parts[2])
                elif len(parts) == 2:
                    return float(parts[0]) * 60 + float(parts[1])
            except Exception:
                pass
        try:
            v = float(val_str)
            if is_ms or (v > 10000 and '.' not in val_str):
                return v / 1000.0
            return v
        except Exception:
            return None

    def format_time(seconds_val: float) -> str:
        if seconds_val < 0:
            seconds_val = 0.0
        ms = int(round(seconds_val * 1000))
        s, ms = divmod(ms, 1000)
        m, s = divmod(s, 60)
        h, m = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    cues = []
    idx = 1

    # Loại bỏ UTF-8 BOM và các ký tự điều khiển không hợp lệ trong XML
    xml_clean = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', (xml_text or '').lstrip('\ufeff'))

    try:
        root = ET.fromstring(xml_clean)
        nodes = (
            root.findall('.//text') or 
            root.findall('.//{http://www.w3.org/ns/ttml}p') or 
            root.findall('.//p') or
            root.findall('.//body//p')
        )
        for node in nodes:
            start = None
            if 't' in node.attrib:
                start = parse_time_val(node.attrib['t'], is_ms=True)
            elif 'start' in node.attrib:
                start = parse_time_val(node.attrib['start'], is_ms=False)
            elif 'begin' in node.attrib:
                start = parse_time_val(node.attrib['begin'])

            if start is None:
                continue

            dur = None
            if 'd' in node.attrib:
                dur = parse_time_val(node.attrib['d'], is_ms=True)
            elif 'dur' in node.attrib:
                dur = parse_time_val(node.attrib['dur'], is_ms=False)
            elif 'end' in node.attrib:
                end_val = parse_time_val(node.attrib['end'])
                if end_val is not None:
                    dur = end_val - start

            if dur is None or dur <= 0:
                dur = 2.0
            end = start + dur

            text = "".join(node.itertext()).strip()
            text = html.unescape(html.unescape(text))
            text = re.sub(r'<[^>]+>', '', text).strip()
            text = re.sub(r'[ \t]+', ' ', text)

            if text:
                cues.append(f"{idx}\n{format_time(start)} --> {format_time(end)}\n{text}")
                idx += 1
    except Exception:
        pass

    if not cues:
        pattern1 = re.compile(r'<text[^>]*start="([\d\.]+)"[^>]*(?:dur="([\d\.]+)")?[^>]*>(.*?)</text>', re.DOTALL)
        for m in pattern1.finditer(xml_text):
            try:
                start = float(m.group(1))
                dur = float(m.group(2)) if m.group(2) else 2.0
                end = start + dur
                text = html.unescape(html.unescape(m.group(3)))
                text = re.sub(r'<[^>]+>', '', text).strip()
                if text:
                    cues.append(f"{idx}\n{format_time(start)} --> {format_time(end)}\n{text}")
                    idx += 1
            except Exception:
                continue

    if not cues:
        pattern2 = re.compile(r'<text[^>]*t="(\d+)"[^>]*(?:d="(\d+)")?[^>]*>(.*?)</text>', re.DOTALL)
        for m in pattern2.finditer(xml_clean):
            try:
                start = float(m.group(1)) / 1000.0
                dur = (float(m.group(2)) / 1000.0) if m.group(2) else 2.0
                end = start + dur
                text = html.unescape(html.unescape(m.group(3)))
                text = re.sub(r'<[^>]+>', '', text).strip()
                if text:
                    cues.append(f"{idx}\n{format_time(start)} --> {format_time(end)}\n{text}")
                    idx += 1
            except Exception:
                continue

    if not cues:
        pattern3 = re.compile(r'<p[^>]*t="(\d+)"[^>]*(?:d="(\d+)")?[^>]*>(.*?)</p>', re.DOTALL)
        for m in pattern3.finditer(xml_clean):
            try:
                start = float(m.group(1)) / 1000.0
                dur = (float(m.group(2)) / 1000.0) if m.group(2) else 2.0
                end = start + dur
                text = html.unescape(html.unescape(m.group(3)))
                text = re.sub(r'<[^>]+>', '', text).strip()
                text = re.sub(r'[ \t]+', ' ', text)
                if text:
                    cues.append(f"{idx}\n{format_time(start)} --> {format_time(end)}\n{text}")
                    idx += 1
            except Exception:
                continue

    return ("\n\n".join(cues) + "\n") if cues else ""


def parse_raw_caption_tracks(tracks: List[Dict], req_headers: Optional[Dict] = None) -> List[Dict]:
    """Chuyển đổi danh sách captionTracks từ YouTube sang định dạng chuẩn của Tool."""
    subs_list = []
    seen = set()
    for t in tracks:
        lang_code = t.get('languageCode')
        base_url = t.get('baseUrl')
        if not lang_code or not base_url:
            continue

        name_obj = t.get('name', {})
        name_str = name_obj.get('simpleText') if isinstance(name_obj, dict) else str(name_obj)
        if not name_str and isinstance(name_obj, dict) and 'runs' in name_obj:
            name_str = "".join(r.get('text', '') for r in name_obj['runs'])
        name_str = name_str or lang_code

        is_auto = (t.get('kind') == 'asr') or (t.get('vssId', '').startswith('a.'))
        if is_auto and 'tự động' not in name_str.lower() and 'auto' not in name_str.lower():
            name_str += ' (Tự động)'

        key = (lang_code, is_auto)
        if key in seen:
            continue
        seen.add(key)

        item = {
            'code': lang_code,
            'name': name_str,
            'is_auto': is_auto,
            'url': base_url,
            'ext': 'vtt'
        }
        if req_headers:
            item['headers'] = req_headers
        subs_list.append(item)
    return subs_list


def _extract_keys_from_html(raw_html: str) -> Tuple[Optional[str], Optional[str]]:
    key_m = re.search(r'"INNERTUBE_API_KEY"\s*:\s*"([a-zA-Z0-9_-]+)"', raw_html)
    vis_m = re.search(r'"visitorData"\s*:\s*"([^"]+)"', raw_html)
    return (key_m.group(1) if key_m else None), (vis_m.group(1) if vis_m else None)


def _fetch_innertube_keys(video_id: str) -> Tuple[Optional[str], Optional[str]]:
    """Lấy & cache toàn cục INNERTUBE_API_KEY và visitorData (tiết kiệm 1-2s HTML fetch cho mỗi video)."""
    global _innertube_keys_ts
    now = time.time()
    cached_k = _innertube_keys_cache.get("api_key")
    cached_v = _innertube_keys_cache.get("visitor_data")
    if cached_k and cached_v and (now - _innertube_keys_ts) < _KEYS_CACHE_TTL:
        return cached_k, cached_v

    with _keys_lock:
        now = time.time()
        cached_k = _innertube_keys_cache.get("api_key")
        cached_v = _innertube_keys_cache.get("visitor_data")
        if cached_k and cached_v and (now - _innertube_keys_ts) < _KEYS_CACHE_TTL:
            return cached_k, cached_v

        api_key = cached_k
        visitor_data = cached_v
        # Ưu tiên /embed (nhẹ hơn /watch ~10 lần) trước, sau đó mới tới /watch nếu cần
        for page_url in (
            f"https://www.youtube.com/embed/{video_id}",
            f"https://www.youtube.com/watch?v={video_id}",
        ):
            try:
                raw_html = fetch_url(page_url, timeout=6).decode('utf-8', errors='ignore')
                k, v = _extract_keys_from_html(raw_html)
                api_key = api_key or k
                visitor_data = visitor_data or v
                if api_key and visitor_data:
                    break
            except Exception:
                continue

        if not visitor_data:
            try:
                sw_raw = fetch_url("https://www.youtube.com/sw.js_data", timeout=5).decode('utf-8', errors='ignore')
                sw_clean = re.sub(r"^\)\]\}'\s*", '', sw_raw)
                vis_m = re.search(r'(Cg[a-zA-Z0-9_%-]{16,})', sw_clean)
                if vis_m:
                    visitor_data = vis_m.group(1)
            except Exception:
                pass

        if api_key or visitor_data:
            _innertube_keys_cache["api_key"] = api_key
            _innertube_keys_cache["visitor_data"] = visitor_data
            _innertube_keys_ts = time.time()

        return api_key, visitor_data


def _gl_for_lang(lang_hint: Optional[str]) -> Optional[str]:
    code = (lang_hint or "").lower().split('-')[0].split('_')[0]
    return {"ko": "KR", "ja": "JP", "vi": "VN", "en": "US", "zh": "TW"}.get(code)


def _client_locale_fields(lang_hint: Optional[str]) -> Dict[str, str]:
    """Chỉ gắn hl/gl khi có ngôn ngữ cụ thể; nếu None/auto thì để YouTube tự dùng theo IP/video gốc."""
    code = (lang_hint or "").lower().split('-')[0].split('_')[0]
    if code in ("ko", "ja", "vi", "en", "zh"):
        out = {"hl": code}
        gl = _gl_for_lang(code)
        if gl:
            out["gl"] = gl
        return out
    return {}


def get_info_from_innertube(video_id: str, lang_hint: Optional[str] = None) -> Tuple[List[Dict], Optional[str], Optional[str]]:
    """
    Gọi YouTube InnerTube API (WEB_EMBEDDED_PLAYER / ANDROID_VR / TVHTML5 / MWEB) siêu nhanh.
    Trả về đồng thời: (danh_sách_phụ_đề, tiêu_đề_video, tác_giả)
    """
    api_key, visitor_data = _fetch_innertube_keys(video_id)
    api_url = (
        f"https://www.youtube.com/youtubei/v1/player?key={api_key}&prettyPrint=false"
        if api_key else
        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
    )
    locale_fields = _client_locale_fields(lang_hint)
    accept_lang = _accept_lang_for(lang_hint)

    def add_visitor(base_h: Dict[str, str]) -> Dict[str, str]:
        h = dict(base_h)
        if visitor_data:
            h['X-Goog-Visitor-Id'] = visitor_data
        if accept_lang:
            h['Accept-Language'] = accept_lang
        return h

    configs = [
        (
            add_visitor({
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip',
                'X-YouTube-Client-Name': '28',
                'X-YouTube-Client-Version': '1.65.10'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "ANDROID_VR",
                        "clientVersion": "1.65.10",
                        "deviceMake": "Oculus",
                        "deviceModel": "Quest 3",
                        "androidSdkVersion": 32,
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            },
            {'User-Agent': 'com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip', 'Referer': '', 'Origin': ''}
        ),
        (
            add_visitor({
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Referer': f'https://www.youtube.com/embed/{video_id}',
                'Origin': 'https://www.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '56',
                'X-YouTube-Client-Version': '1.20260101.01.00'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "WEB_EMBEDDED_PLAYER",

                        "clientVersion": "1.20260101.01.00",
                        **locale_fields
                    },
                    "thirdParty": {
                        "embedUrl": f"https://www.youtube.com/embed/{video_id}"
                    }
                },
                "videoId": video_id,
                "playbackContext": {
                    "contentPlaybackContext": {
                        "html5Preference": "HTML5_PREF_WANTS"
                    }
                }
            },
            None
        ),
        (
            add_visitor({
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Referer': 'https://www.youtube.com/tv',
                'Origin': 'https://www.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '85',
                'X-YouTube-Client-Version': '2.0'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "TVHTML5_SIMPLY_EMBEDDED_PLAYER",
                        "clientVersion": "2.0",
                        **locale_fields
                    },
                    "thirdParty": {
                        "embedUrl": "https://www.youtube.com/"
                    }
                },
                "videoId": video_id
            },
            None
        ),
        (
            add_visitor({
                'User-Agent': 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36',
                'Referer': f'https://m.youtube.com/watch?v={video_id}',
                'Origin': 'https://m.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '2',
                'X-YouTube-Client-Version': '2.20250312.01.00'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "MWEB",
                        "clientVersion": "2.20250312.01.00",
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            },
            None
        )
    ]

    best_title = None
    best_author = None

    for headers, payload, track_headers in configs:
        try:
            data = post_json(api_url, payload, headers, timeout=6)
            if not data:
                continue

            v_details = data.get('videoDetails', {})
            best_title = best_title or v_details.get('title')
            best_author = best_author or v_details.get('author')
            captions_obj = data.get('captions', {}).get('playerCaptionsTracklistRenderer', {})
            raw_tracks = captions_obj.get('captionTracks', [])
            tracks = parse_raw_caption_tracks(raw_tracks, req_headers=track_headers) if raw_tracks else []
            if tracks:
                return tracks, best_title, best_author
        except Exception:
            continue

    return [], best_title, best_author


def get_caption_tracks_from_webpage(video_id: str, lang_hint: Optional[str] = None) -> Tuple[List[Dict], Optional[str], Optional[str]]:
    """Cào trực tiếp HTML trang xem video https://www.youtube.com/watch?v=... theo ngôn ngữ đã chọn (không ép hl=en)."""
    title = None
    author = None
    tracks = []

    loc = _client_locale_fields(lang_hint)
    hl_param = f"&hl={loc['hl']}" if loc.get('hl') else ""
    accept_lang = _accept_lang_for(lang_hint)
    req_h = {'Accept-Language': accept_lang} if accept_lang else None

    for page_url in (
        f"https://www.youtube.com/watch?v={video_id}{hl_param}",
        f"https://m.youtube.com/watch?v={video_id}{hl_param}",
    ):
        try:
            raw_html = fetch_url(page_url, timeout=10, custom_headers=req_h).decode('utf-8', errors='ignore')
        except Exception:
            continue

        if 'consent.youtube.com' in raw_html and 'ytInitialPlayerResponse' not in raw_html:
            continue

        m = re.search(r'var\s+ytInitialPlayerResponse\s*=\s*({.+?});(?:var\s+|const\s+|let\s+|<\/script)', raw_html, re.DOTALL)
        if not m:
            m = re.search(r'ytInitialPlayerResponse\s*=\s*({.+?});', raw_html, re.DOTALL)

        if m:
            try:
                player_data = json.loads(m.group(1))
                video_details = player_data.get('videoDetails', {})
                title = title or video_details.get('title')
                author = author or video_details.get('author')
                captions_obj = player_data.get('captions', {}).get('playerCaptionsTracklistRenderer', {})
                raw_tracks = captions_obj.get('captionTracks', [])
                if raw_tracks:
                    tracks = parse_raw_caption_tracks(raw_tracks)
            except Exception:
                pass

        if not tracks:
            match_tracks = re.search(r'"captionTracks":\s*(\[.*?\])\s*,\s*"(?:translationLanguages|defaultAudioTrackIndex)', raw_html, re.DOTALL)
            if match_tracks:
                try:
                    raw_tracks = json.loads(match_tracks.group(1))
                    tracks = parse_raw_caption_tracks(raw_tracks)
                except Exception:
                    pass

        if not title:
            t_match = re.search(r'<title>(.*?)</title>', raw_html)
            if t_match:
                raw_title = html.unescape(t_match.group(1))
                cleaned_t = re.sub(r'\s*-\s*YouTube$', '', raw_title).strip()
                if cleaned_t and 'before you continue' not in cleaned_t.lower():
                    title = cleaned_t

        if tracks:
            return tracks, title, author

    return tracks, title, author


def iter_innertube_mobile_track_batches(video_id: str, lang_hint: Optional[str] = None) -> List[List[Dict]]:
    """
    Trả về từng nhóm track từ các InnerTube client khác nhau (ANDROID_VR, TVHTML5, IOS, ANDROID, MWEB).
    Giúp caller thử từng client lần lượt nếu URL timedtext của client trước bị chặn khi bật VPN.
    """
    api_key, visitor_data = _fetch_innertube_keys(video_id)
    api_url = (
        f"https://www.youtube.com/youtubei/v1/player?key={api_key}&prettyPrint=false"
        if api_key else
        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
    )
    locale_fields = _client_locale_fields(lang_hint)
    accept_lang = _accept_lang_for(lang_hint)

    def make_headers(base_h: Dict[str, str]) -> Dict[str, str]:
        h = dict(base_h)
        if visitor_data:
            h['X-Goog-Visitor-Id'] = visitor_data
        if accept_lang:
            h['Accept-Language'] = accept_lang
        return h

    client_configs = [
        (
            'com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip',
            {
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip',
                'X-YouTube-Client-Name': '28',
                'X-YouTube-Client-Version': '1.65.10'
            },
            {
                "context": {
                    "client": {
                        "clientName": "ANDROID_VR",
                        "clientVersion": "1.65.10",
                        "deviceMake": "Oculus",
                        "deviceModel": "Quest 3",
                        "androidSdkVersion": 32,
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        ),
        (
            'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/Version',
            {
                'Content-Type': 'application/json',
                'User-Agent': 'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/Version',
                'Origin': 'https://www.youtube.com',
                'Referer': 'https://www.youtube.com/tv',
                'X-YouTube-Client-Name': '7',
                'X-YouTube-Client-Version': '7.20250312.16.00'
            },
            {
                "context": {
                    "client": {
                        "clientName": "TVHTML5",
                        "clientVersion": "7.20250312.16.00",
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        ),
        (
            'com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)',
            {
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)',
                'X-YouTube-Client-Name': '5',
                'X-YouTube-Client-Version': '20.10.4'
            },
            {
                "context": {
                    "client": {
                        "clientName": "IOS",
                        "clientVersion": "20.10.4",
                        "deviceModel": "iPhone16,2",
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        ),
        (
            'com.google.android.youtube/20.10.38 (Linux; U; Android 14; Pixel 8 Build/AP1A.240305.019.A1) gzip',
            {
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.android.youtube/20.10.38 (Linux; U; Android 14; Pixel 8 Build/AP1A.240305.019.A1) gzip',
                'X-YouTube-Client-Name': '3',
                'X-YouTube-Client-Version': '20.10.38'
            },
            {
                "context": {
                    "client": {
                        "clientName": "ANDROID",
                        "clientVersion": "20.10.38",
                        "androidSdkVersion": 34,
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        )
    ]

    batches: List[List[Dict]] = []
    for client_ua, raw_headers, payload in client_configs:
        req_headers = make_headers(raw_headers)
        try:
            data = post_json(api_url, payload, req_headers, timeout=8)
            if not data:
                continue
            captions_obj = data.get('captions', {}).get('playerCaptionsTracklistRenderer', {})
            raw_tracks = captions_obj.get('captionTracks', [])
            if raw_tracks:
                track_fetch_headers = {'User-Agent': client_ua, 'Referer': '', 'Origin': ''}
                parsed = parse_raw_caption_tracks(raw_tracks, req_headers=track_fetch_headers)
                if parsed:
                    batches.append(parsed)
        except Exception:
            continue
    return batches


def get_caption_tracks_innertube_mobile(video_id: str, lang_hint: Optional[str] = None) -> List[Dict]:
    """Lấy danh sách track đầu tiên từ Mobile/TV InnerTube client."""
    batches = iter_innertube_mobile_track_batches(video_id, lang_hint=lang_hint)
    return batches[0] if batches else []


def fetch_localized_youtube_title(video_id: str, target_lang: str) -> Optional[str]:
    """
    Lấy tiêu đề video bản địa hóa từ YouTube theo đúng ngôn ngữ target_lang (vd: ja -> tiêu đề tiếng Nhật).
    Trả về tiêu đề đầu tiên khớp bộ chữ target_lang, hoặc tiêu đề YouTube trả về khi ép hl=target_lang.
    """
    loc = _client_locale_fields(target_lang)
    if not loc:
        return None
    accept_lang = _accept_lang_for(target_lang)
    api_key, visitor_data = _fetch_innertube_keys(video_id)
    api_url = (
        f"https://www.youtube.com/youtubei/v1/player?key={api_key}&prettyPrint=false"
        if api_key else
        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
    )
    fallback_title = None

    def make_h(extra: Dict[str, str]) -> Dict[str, str]:
        h = dict(extra)
        if visitor_data:
            h['X-Goog-Visitor-Id'] = visitor_data
        if accept_lang:
            h['Accept-Language'] = accept_lang
        return h

    candidates = [
        (
            make_h({
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Referer': f'https://www.youtube.com/watch?v={video_id}',
                'Origin': 'https://www.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '1',
                'X-YouTube-Client-Version': '2.20250312.00.00'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "WEB",
                        "clientVersion": "2.20250312.00.00",
                        **loc
                    }
                },
                "videoId": video_id
            }
        ),
        (
            make_h({
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Referer': f'https://www.youtube.com/embed/{video_id}',
                'Origin': 'https://www.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '56',
                'X-YouTube-Client-Version': '1.20260101.01.00'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "WEB_EMBEDDED_PLAYER",
                        "clientVersion": "1.20260101.01.00",
                        **loc
                    },
                    "thirdParty": {"embedUrl": f"https://www.youtube.com/embed/{video_id}"}
                },
                "videoId": video_id
            }
        ),
        (
            make_h({
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip',
                'X-YouTube-Client-Name': '28',
                'X-YouTube-Client-Version': '1.65.10'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "ANDROID_VR",
                        "clientVersion": "1.65.10",
                        "deviceMake": "Oculus",
                        "deviceModel": "Quest 3",
                        "androidSdkVersion": 32,
                        **loc
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        )
    ]

    for hdrs, payload in candidates:
        try:
            data = post_json(api_url, payload, hdrs, timeout=5)
            if not data:
                continue
            t = (data.get('videoDetails') or {}).get('title')
            if t:
                if title_matches_lang(t, target_lang):
                    return t
                fallback_title = fallback_title or t
        except Exception:
            continue

    if not fallback_title:
        try:
            watch_h = {'Accept-Language': accept_lang} if accept_lang else None
            raw_html = fetch_url(f"https://www.youtube.com/watch?v={video_id}&hl={loc['hl']}", timeout=6, custom_headers=watch_h).decode('utf-8', errors='ignore')
            t_m = re.search(r'<title>(.*?)</title>', raw_html)
            if t_m:
                t_clean = re.sub(r'\s*-\s*YouTube$', '', html.unescape(t_m.group(1))).strip()
                if t_clean and 'before you continue' not in t_clean.lower():
                    if title_matches_lang(t_clean, target_lang):
                        return t_clean
                    fallback_title = fallback_title or t_clean
        except Exception:
            pass

    return fallback_title


def translate_title_to_lang(title: str, target_lang: str) -> Optional[str]:
    """Dịch tiêu đề sang ngôn ngữ mục tiêu khi video trên YouTube chỉ có tiêu đề ngôn ngữ khác."""
    if not title or not target_lang:
        return None
    code = target_lang.lower().split('-')[0].split('_')[0]
    tl_map = {'ko': 'ko', 'ja': 'ja', 'vi': 'vi', 'en': 'en', 'zh': 'zh-CN'}
    tl = tl_map.get(code)
    if not tl:
        return None
    try:
        q = urllib.parse.quote(title)
        url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl={tl}&dt=t&q={q}"
        raw = fetch_url(url, timeout=6, custom_headers={'Referer': '', 'Origin': '', 'Accept-Language': None})
        data = json.loads(raw.decode('utf-8', errors='ignore'))
        if isinstance(data, list) and data and isinstance(data[0], list):
            translated = "".join(seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0])
            translated = re.sub(r'\s+', ' ', translated).strip()
            if translated:
                return translated
    except Exception:
        pass
    return None


def resolve_localized_title(video_id: str, current_title: str, target_lang: str, allow_translate: bool = False) -> str:
    """
    Đảm bảo tiêu đề video khớp đúng ngôn ngữ phụ đề được chọn:
    1. Nếu current_title đã đúng ngôn ngữ target_lang -> giữ nguyên ngay.
    2. Hỏi lại YouTube với hl=target_lang (lấy tiêu đề bản địa hóa chính thức của YouTube).
    3. Nếu YouTube chỉ có tiêu đề tiếng khác và allow_translate=True -> dịch tiêu đề sang target_lang.
    """
    code = (target_lang or "").lower().split('-')[0].split('_')[0]
    if code not in ('ko', 'ja', 'vi', 'en', 'zh'):
        return current_title
    if current_title and not current_title.startswith("YouTube Video") and title_matches_lang(current_title, code):
        return current_title

    yt_loc = fetch_localized_youtube_title(video_id, code)
    if yt_loc and title_matches_lang(yt_loc, code):
        return yt_loc

    base_title = yt_loc or current_title
    if allow_translate and base_title and not base_title.startswith("YouTube Video"):
        cleaned = clean_video_title(base_title)
        translated = translate_title_to_lang(cleaned, code)
        if translated:
            return translated
    return base_title


def get_transcript_innertube_srt(video_id: str, target_lang: str = "auto", require_both: bool = True) -> Tuple[str, Optional[Dict]]:
    """
    Cứu cánh qua InnerTube `/youtubei/v1/get_transcript`:
    Lấy trực tiếp nội dung phụ đề từ JSON transcript của YouTube mà không cần gọi `/api/timedtext`
    (hữu ích khi VPN/Fake IP bị YouTube chặn PO Token hoặc 429 ở endpoint timedtext).
    """
    try:
        api_key, visitor_data = _fetch_innertube_keys(video_id)
        web_headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
            'Origin': 'https://www.youtube.com',
            'Referer': f'https://www.youtube.com/watch?v={video_id}',
            'Content-Type': 'application/json',
            'X-YouTube-Client-Name': '1',
            'X-YouTube-Client-Version': '2.20250312.00.00'
        }
        if visitor_data:
            web_headers['X-Goog-Visitor-Id'] = visitor_data

        gl_c = _gl_for_lang(target_lang)
        next_client = {
            "clientName": "WEB",
            "clientVersion": "2.20250312.00.00",
            "hl": "en",
        }
        if gl_c:
            next_client["gl"] = gl_c

        next_url = f"https://www.youtube.com/youtubei/v1/next?key={api_key}&prettyPrint=false" if api_key else "https://www.youtube.com/youtubei/v1/next?prettyPrint=false"
        next_payload = {
            "context": {
                "client": next_client
            },
            "videoId": video_id
        }
        next_data = post_json(next_url, next_payload, web_headers, timeout=10)
        if not next_data:
            return "", None

        m_params = re.search(r'"getTranscriptEndpoint"\s*:\s*\{\s*"params"\s*:\s*"([^"]+)"', json.dumps(next_data))
        if not m_params:
            return "", None

        transcript_url = f"https://www.youtube.com/youtubei/v1/get_transcript?key={api_key}&prettyPrint=false" if api_key else "https://www.youtube.com/youtubei/v1/get_transcript?prettyPrint=false"

        def fetch_transcript_json(params_token: str) -> Optional[Dict]:
            payload = {
                "context": {
                    "client": dict(next_client)
                },
                "params": params_token
            }
            return post_json(transcript_url, payload, web_headers, timeout=10)

        t_data = fetch_transcript_json(m_params.group(1))
        if not t_data:
            return "", None

        def collect_menu_and_segments(obj, menu_out: List[Dict], segs_out: List[Dict]):
            if isinstance(obj, dict):
                if 'transcriptSegmentRenderer' in obj:
                    segs_out.append(obj['transcriptSegmentRenderer'])
                if 'sortFilterSubMenuRenderer' in obj:
                    for it in obj['sortFilterSubMenuRenderer'].get('subMenuItems', []) or []:
                        if isinstance(it, dict) and 'title' in it:
                            menu_out.append(it)
                for v in obj.values():
                    collect_menu_and_segments(v, menu_out, segs_out)
            elif isinstance(obj, list):
                for item in obj:
                    collect_menu_and_segments(item, menu_out, segs_out)

        menu_items: List[Dict] = []
        segments: List[Dict] = []
        collect_menu_and_segments(t_data, menu_items, segments)

        lang_keywords = {
            'ko': ('korean', '한국어'),
            'ja': ('japanese', '日本語'),
            'vi': ('vietnamese', 'tiếng việt'),
            'en': ('english',),
            'zh': ('chinese', '中文', '漢語', '汉语'),
        }

        chosen_title = ""
        eff_lang = (target_lang or '').lower()
        if menu_items and eff_lang and eff_lang not in ('auto', 'all'):
            kws = lang_keywords.get(eff_lang, (eff_lang,))
            matched_items = [
                it for it in menu_items
                if any(kw in (it.get('title') or '').lower() for kw in kws)
            ]
            # Ưu tiên bản thủ công (không có chữ auto-generated)
            matched_items.sort(key=lambda it: 1 if 'auto' in (it.get('title') or '').lower() else 0)
            if matched_items:
                best_item = matched_items[0]
                chosen_title = best_item.get('title') or eff_lang
                if not best_item.get('selected'):
                    cont = (best_item.get('continuation') or {}).get('reloadContinuationData', {}).get('continuation')
                    if cont:
                        t_data2 = fetch_transcript_json(cont)
                        if t_data2:
                            segments2: List[Dict] = []
                            collect_menu_and_segments(t_data2, [], segments2)
                            if segments2:
                                segments = segments2
            elif require_both:
                return "", None

        if not segments:
            return "", None

        def fmt_ms(ms_val: int) -> str:
            if ms_val < 0:
                ms_val = 0
            s, ms = divmod(ms_val, 1000)
            m, s = divmod(s, 60)
            h, m = divmod(m, 60)
            return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

        cues = []
        idx = 1
        for seg in segments:
            try:
                start_ms = int(seg.get('startMs', 0))
                end_ms = int(seg.get('endMs', start_ms + 2000))
                if end_ms <= start_ms:
                    end_ms = start_ms + 2000
                snip = seg.get('snippet', {})
                text = snip.get('simpleText') or "".join(r.get('text', '') for r in (snip.get('runs') or []))
                text = html.unescape(html.unescape(text)).strip()
                text = re.sub(r'[ \t]+', ' ', text)
                if text:
                    cues.append(f"{idx}\n{fmt_ms(start_ms)} --> {fmt_ms(end_ms)}\n{text}")
                    idx += 1
            except Exception:
                continue

        if cues:
            srt_str = "\n\n".join(cues) + "\n"
            code = eff_lang if (eff_lang and eff_lang not in ('auto', 'all')) else 'sub'
            return srt_str, {'code': code, 'name': chosen_title or f"{code} (Transcript)", 'is_auto': 'auto' in chosen_title.lower()}
    except Exception:
        pass
    return "", None


def get_caption_tracks_timedtext_endpoint(video_id: str) -> List[Dict]:
    """Fallback qua endpoint cổ điển: https://www.youtube.com/api/timedtext?type=list&v=..."""
    list_url = f"https://www.youtube.com/api/timedtext?type=list&v={video_id}"
    try:
        content = fetch_url(list_url, timeout=5).decode('utf-8', errors='ignore')
        if not content or '<track' not in content:
            return []
            
        root = ET.fromstring(content)
        tracks = []
        for tr in root.findall('.//track'):
            lang_code = tr.attrib.get('lang_code')
            if not lang_code:
                continue
            name = tr.attrib.get('name') or tr.attrib.get('lang_original') or lang_code
            base_url = f"https://www.youtube.com/api/timedtext?v={video_id}&lang={lang_code}"
            if tr.attrib.get('name'):
                base_url += f"&name={urllib.parse.quote(tr.attrib['name'])}"
            tracks.append({
                'code': lang_code,
                'name': name,
                'is_auto': False,
                'url': base_url,
                'ext': 'srv1'
            })
        return tracks
    except Exception:
        return []


class YouTubeTool:
    def __init__(self):
        pass

    def get_info(
        self,
        url: str,
        custom_caption_tracks: Optional[List[Dict]] = None,
        initial_title: Optional[str] = None,
        preferred_lang: Optional[str] = None
    ) -> Dict:
        """
        Lấy thông tin video, thumbnail và danh sách phụ đề có sẵn SIÊU TỐC.
        Tôn trọng preferred_lang (hoặc IP VPN/ngôn ngữ gốc khi để 'auto') để không bị ép về tiêu đề tiếng Anh.
        """
        video_id = extract_video_id(url)
        if not video_id:
            raise ValueError("Đường link YouTube không hợp lệ!")

        pref_clean = (preferred_lang or "").strip().lower()
        explicit_pref = pref_clean if pref_clean not in ("", "auto", "all") else None

        info_result = {
            'id': video_id,
            'title': initial_title or f"YouTube Video {video_id}",
            'author': "Unknown",
            'thumbnail_url': f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg",
            'subtitles': []
        }

        subs_list: List[Dict] = []

        # 1. Nếu có caption_tracks gửi trực tiếp từ Extension trên trình duyệt
        if custom_caption_tracks:
            subs_list.extend(parse_raw_caption_tracks(custom_caption_tracks))

        # Gợi ý ngôn ngữ: ưu tiên lựa chọn người dùng -> hoặc chữ Hàn/Nhật/Việt trong tiêu đề sẵn có (KHÔNG tự ép 'en')
        if explicit_pref:
            lang_hint = explicit_pref
        elif initial_title and not initial_title.startswith("YouTube Video"):
            det = detect_video_language(initial_title)
            lang_hint = det if det != 'en' else None
        else:
            lang_hint = None

        need_localized_title = bool(explicit_pref and not title_matches_lang(info_result['title'], explicit_pref))

        # 2. Gọi InnerTube API (~120ms, trả về cả Title + Tracks trong 1 lượt)
        if not subs_list or info_result['title'].startswith("YouTube Video") or need_localized_title:
            inner_tracks, inner_title, inner_author = get_info_from_innertube(video_id, lang_hint=lang_hint)
            if inner_title and (info_result['title'].startswith("YouTube Video") or (explicit_pref and title_matches_lang(inner_title, explicit_pref))):
                info_result['title'] = inner_title
                if not explicit_pref:
                    det = detect_video_language(inner_title)
                    lang_hint = det if det != 'en' else None
            if inner_author:
                info_result['author'] = inner_author
            for it in inner_tracks:
                if not any(s['code'] == it['code'] and s['is_auto'] == it['is_auto'] for s in subs_list):
                    subs_list.append(it)

        # 3. Fallback cào HTML trang xem video nếu InnerTube chưa có
        if not subs_list:
            web_tracks, web_title, web_author = get_caption_tracks_from_webpage(video_id, lang_hint=lang_hint)
            if web_title and (info_result['title'].startswith("YouTube Video") or (explicit_pref and title_matches_lang(web_title, explicit_pref))):
                info_result['title'] = web_title
                if not explicit_pref:
                    det = detect_video_language(web_title)
                    lang_hint = det if det != 'en' else None
            if web_author and info_result['author'] == "Unknown":
                info_result['author'] = web_author
            for wt in web_tracks:
                if not any(s['code'] == wt['code'] and s['is_auto'] == wt['is_auto'] for s in subs_list):
                    subs_list.append(wt)

        # 4. Fallback qua Android InnerTube
        if not subs_list:
            mobile_tracks = get_caption_tracks_innertube_mobile(video_id, lang_hint=lang_hint)
            subs_list.extend(mobile_tracks)

        # 5. Fallback endpoint timedtext list cổ điển
        if not subs_list:
            timedtext_tracks = get_caption_tracks_timedtext_endpoint(video_id)
            subs_list.extend(timedtext_tracks)

        # 6. yt-dlp (chế độ nhanh không dùng cookie trình duyệt; cookie sẽ dùng ở bước tải cứu cánh nếu bị VPN bot-check)
        if not subs_list and yt_dlp:
            yt_tracks, yt_title, yt_author, yt_thumb = self._get_tracks_from_ytdlp(video_id, quick=True, include_browser_cookies=False)
            if yt_title and info_result['title'].startswith("YouTube Video"):
                info_result['title'] = yt_title
            if yt_author and info_result['author'] == "Unknown":
                info_result['author'] = yt_author
            if yt_thumb:
                info_result['thumbnail_url'] = yt_thumb
            for yt_t in yt_tracks:
                if not any(s['code'] == yt_t['code'] and s['is_auto'] == yt_t['is_auto'] for s in subs_list):
                    subs_list.append(yt_t)

        # 7. Fallback oEmbed lấy Title nếu vẫn chưa có
        if info_result['author'] == "Unknown" or info_result['title'].startswith("YouTube Video"):
            try:
                oembed_url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
                oembed_h = {'Accept-Language': _accept_lang_for(lang_hint)} if _accept_lang_for(lang_hint) else None
                content = fetch_url(oembed_url, timeout=5, custom_headers=oembed_h)
                data = json.loads(content.decode('utf-8'))
                if info_result['title'].startswith("YouTube Video"):
                    info_result['title'] = data.get('title', info_result['title'])
                if info_result['author'] == "Unknown":
                    info_result['author'] = data.get('author_name', info_result['author'])
            except Exception:
                pass

        # Sắp xếp tự nhiên: Thủ công lên trước, tự động theo sau (KHÔNG thiên vị cứng bất kỳ thứ tiếng nào)
        subs_list.sort(key=lambda s: (1 if s.get('is_auto') else 0, s.get('code', '')))
        info_result['subtitles'] = subs_list
        info_result['clean_title'] = clean_video_title(info_result['title'])
        return info_result

    def _installed_browsers(self) -> List[str]:
        """Kiểm tra nhanh các trình duyệt đã cài trên máy (tránh mất thời gian thử cookie trình duyệt không tồn tại)."""
        local_app = os.environ.get('LOCALAPPDATA', '')
        roaming_app = os.environ.get('APPDATA', '')
        checks = [
            ('edge', os.path.join(local_app, 'Microsoft', 'Edge', 'User Data')),
            ('chrome', os.path.join(local_app, 'Google', 'Chrome', 'User Data')),
            ('firefox', os.path.join(roaming_app, 'Mozilla', 'Firefox', 'Profiles')),
            ('brave', os.path.join(local_app, 'BraveSoftware', 'Brave-Browser', 'User Data')),
        ]
        found = [name for name, p in checks if p and os.path.exists(p)]
        return found or ['edge', 'chrome', 'firefox']

    def _ytdlp_attempt_configs(self, quick: bool = False, include_browser_cookies: bool = False) -> List[Dict]:
        """Danh sách cấu hình yt-dlp tối ưu theo thứ tự: không cookie -> các client chống chặn VPN -> cookie trình duyệt."""
        if quick:
            return [
                {},
                {'extractor_args': {'youtube': {'player_client': ['android_vr']}}},
            ]
        configs: List[Dict] = [
            {'extractor_args': {'youtube': {'player_client': ['android_vr']}}},
            {'extractor_args': {'youtube': {'player_client': ['tv_simply', 'web_embedded']}}},
            {'extractor_args': {'youtube': {'player_client': ['ios', 'mweb']}}},
        ]
        if include_browser_cookies:
            for browser in self._installed_browsers()[:2]:
                configs.append({'cookiesfrombrowser': (browser,)})
        return configs

    def _get_tracks_from_ytdlp(self, video_id: str, quick: bool = False, include_browser_cookies: bool = False) -> Tuple[List[Dict], Optional[str], Optional[str], Optional[str]]:
        """Lấy danh sách track phụ đề từ yt-dlp (hỗ trợ cả VPN/Fake IP qua đa client & cookie trình duyệt)."""
        tracks: List[Dict] = []
        title = None
        author = None
        thumb = None
        if not yt_dlp:
            return tracks, title, author, thumb

        for extra_opts in self._ytdlp_attempt_configs(quick=quick, include_browser_cookies=include_browser_cookies):
            try:

                        "clientVersion": "1.20260101.01.00",
                        **locale_fields
                    },
                    "thirdParty": {
                        "embedUrl": f"https://www.youtube.com/embed/{video_id}"
                    }
                },
                "videoId": video_id,
                "playbackContext": {
                    "contentPlaybackContext": {
                        "html5Preference": "HTML5_PREF_WANTS"
                    }
                }
            },
            None
        ),
        (
            add_visitor({
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Referer': 'https://www.youtube.com/tv',
                'Origin': 'https://www.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '85',
                'X-YouTube-Client-Version': '2.0'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "TVHTML5_SIMPLY_EMBEDDED_PLAYER",
                        "clientVersion": "2.0",
                        **locale_fields
                    },
                    "thirdParty": {
                        "embedUrl": "https://www.youtube.com/"
                    }
                },
                "videoId": video_id
            },
            None
        ),
        (
            add_visitor({
                'User-Agent': 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36',
                'Referer': f'https://m.youtube.com/watch?v={video_id}',
                'Origin': 'https://m.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '2',
                'X-YouTube-Client-Version': '2.20250312.01.00'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "MWEB",
                        "clientVersion": "2.20250312.01.00",
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            },
            None
        )
    ]

    best_title = None
    best_author = None

    for headers, payload, track_headers in configs:
        try:
            data = post_json(api_url, payload, headers, timeout=6)
            if not data:
                continue

            v_details = data.get('videoDetails', {})
            best_title = best_title or v_details.get('title')
            best_author = best_author or v_details.get('author')
            captions_obj = data.get('captions', {}).get('playerCaptionsTracklistRenderer', {})
            raw_tracks = captions_obj.get('captionTracks', [])
            tracks = parse_raw_caption_tracks(raw_tracks, req_headers=track_headers) if raw_tracks else []
            if tracks:
                return tracks, best_title, best_author
        except Exception:
            continue

    return [], best_title, best_author


def get_caption_tracks_from_webpage(video_id: str, lang_hint: Optional[str] = None) -> Tuple[List[Dict], Optional[str], Optional[str]]:
    """Cào trực tiếp HTML trang xem video https://www.youtube.com/watch?v=... theo ngôn ngữ đã chọn (không ép hl=en)."""
    title = None
    author = None
    tracks = []

    loc = _client_locale_fields(lang_hint)
    hl_param = f"&hl={loc['hl']}" if loc.get('hl') else ""
    accept_lang = _accept_lang_for(lang_hint)
    req_h = {'Accept-Language': accept_lang} if accept_lang else None

    for page_url in (
        f"https://www.youtube.com/watch?v={video_id}{hl_param}",
        f"https://m.youtube.com/watch?v={video_id}{hl_param}",
    ):
        try:
            raw_html = fetch_url(page_url, timeout=10, custom_headers=req_h).decode('utf-8', errors='ignore')
        except Exception:
            continue

        if 'consent.youtube.com' in raw_html and 'ytInitialPlayerResponse' not in raw_html:
            continue

        m = re.search(r'var\s+ytInitialPlayerResponse\s*=\s*({.+?});(?:var\s+|const\s+|let\s+|<\/script)', raw_html, re.DOTALL)
        if not m:
            m = re.search(r'ytInitialPlayerResponse\s*=\s*({.+?});', raw_html, re.DOTALL)

        if m:
            try:
                player_data = json.loads(m.group(1))
                video_details = player_data.get('videoDetails', {})
                title = title or video_details.get('title')
                author = author or video_details.get('author')
                captions_obj = player_data.get('captions', {}).get('playerCaptionsTracklistRenderer', {})
                raw_tracks = captions_obj.get('captionTracks', [])
                if raw_tracks:
                    tracks = parse_raw_caption_tracks(raw_tracks)
            except Exception:
                pass

        if not tracks:
            match_tracks = re.search(r'"captionTracks":\s*(\[.*?\])\s*,\s*"(?:translationLanguages|defaultAudioTrackIndex)', raw_html, re.DOTALL)
            if match_tracks:
                try:
                    raw_tracks = json.loads(match_tracks.group(1))
                    tracks = parse_raw_caption_tracks(raw_tracks)
                except Exception:
                    pass

        if not title:
            t_match = re.search(r'<title>(.*?)</title>', raw_html)
            if t_match:
                raw_title = html.unescape(t_match.group(1))
                cleaned_t = re.sub(r'\s*-\s*YouTube$', '', raw_title).strip()
                if cleaned_t and 'before you continue' not in cleaned_t.lower():
                    title = cleaned_t

        if tracks:
            return tracks, title, author

    return tracks, title, author


def iter_innertube_mobile_track_batches(video_id: str, lang_hint: Optional[str] = None) -> List[List[Dict]]:
    """
    Trả về từng nhóm track từ các InnerTube client khác nhau (ANDROID_VR, TVHTML5, IOS, ANDROID, MWEB).
    Giúp caller thử từng client lần lượt nếu URL timedtext của client trước bị chặn khi bật VPN.
    """
    api_key, visitor_data = _fetch_innertube_keys(video_id)
    api_url = (
        f"https://www.youtube.com/youtubei/v1/player?key={api_key}&prettyPrint=false"
        if api_key else
        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
    )
    locale_fields = _client_locale_fields(lang_hint)
    accept_lang = _accept_lang_for(lang_hint)

    def make_headers(base_h: Dict[str, str]) -> Dict[str, str]:
        h = dict(base_h)
        if visitor_data:
            h['X-Goog-Visitor-Id'] = visitor_data
        if accept_lang:
            h['Accept-Language'] = accept_lang
        return h

    client_configs = [
        (
            'com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip',
            {
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip',
                'X-YouTube-Client-Name': '28',
                'X-YouTube-Client-Version': '1.65.10'
            },
            {
                "context": {
                    "client": {
                        "clientName": "ANDROID_VR",
                        "clientVersion": "1.65.10",
                        "deviceMake": "Oculus",
                        "deviceModel": "Quest 3",
                        "androidSdkVersion": 32,
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        ),
        (
            'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/Version',
            {
                'Content-Type': 'application/json',
                'User-Agent': 'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/Version',
                'Origin': 'https://www.youtube.com',
                'Referer': 'https://www.youtube.com/tv',
                'X-YouTube-Client-Name': '7',
                'X-YouTube-Client-Version': '7.20250312.16.00'
            },
            {
                "context": {
                    "client": {
                        "clientName": "TVHTML5",
                        "clientVersion": "7.20250312.16.00",
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        ),
        (
            'com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)',
            {
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.ios.youtube/20.10.4 (iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)',
                'X-YouTube-Client-Name': '5',
                'X-YouTube-Client-Version': '20.10.4'
            },
            {
                "context": {
                    "client": {
                        "clientName": "IOS",
                        "clientVersion": "20.10.4",
                        "deviceModel": "iPhone16,2",
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        ),
        (
            'com.google.android.youtube/20.10.38 (Linux; U; Android 14; Pixel 8 Build/AP1A.240305.019.A1) gzip',
            {
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.android.youtube/20.10.38 (Linux; U; Android 14; Pixel 8 Build/AP1A.240305.019.A1) gzip',
                'X-YouTube-Client-Name': '3',
                'X-YouTube-Client-Version': '20.10.38'
            },
            {
                "context": {
                    "client": {
                        "clientName": "ANDROID",
                        "clientVersion": "20.10.38",
                        "androidSdkVersion": 34,
                        **locale_fields
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        )
    ]

    batches: List[List[Dict]] = []
    for client_ua, raw_headers, payload in client_configs:
        req_headers = make_headers(raw_headers)
        try:
            data = post_json(api_url, payload, req_headers, timeout=8)
            if not data:
                continue
            captions_obj = data.get('captions', {}).get('playerCaptionsTracklistRenderer', {})
            raw_tracks = captions_obj.get('captionTracks', [])
            if raw_tracks:
                track_fetch_headers = {'User-Agent': client_ua, 'Referer': '', 'Origin': ''}
                parsed = parse_raw_caption_tracks(raw_tracks, req_headers=track_fetch_headers)
                if parsed:
                    batches.append(parsed)
        except Exception:
            continue
    return batches


def get_caption_tracks_innertube_mobile(video_id: str, lang_hint: Optional[str] = None) -> List[Dict]:
    """Lấy danh sách track đầu tiên từ Mobile/TV InnerTube client."""
    batches = iter_innertube_mobile_track_batches(video_id, lang_hint=lang_hint)
    return batches[0] if batches else []


def fetch_localized_youtube_title(video_id: str, target_lang: str) -> Optional[str]:
    """
    Lấy tiêu đề video bản địa hóa từ YouTube theo đúng ngôn ngữ target_lang (vd: ja -> tiêu đề tiếng Nhật).
    Trả về tiêu đề đầu tiên khớp bộ chữ target_lang, hoặc tiêu đề YouTube trả về khi ép hl=target_lang.
    """
    loc = _client_locale_fields(target_lang)
    if not loc:
        return None
    accept_lang = _accept_lang_for(target_lang)
    api_key, visitor_data = _fetch_innertube_keys(video_id)
    api_url = (
        f"https://www.youtube.com/youtubei/v1/player?key={api_key}&prettyPrint=false"
        if api_key else
        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false"
    )
    fallback_title = None

    def make_h(extra: Dict[str, str]) -> Dict[str, str]:
        h = dict(extra)
        if visitor_data:
            h['X-Goog-Visitor-Id'] = visitor_data
        if accept_lang:
            h['Accept-Language'] = accept_lang
        return h

    candidates = [
        (
            make_h({
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Referer': f'https://www.youtube.com/watch?v={video_id}',
                'Origin': 'https://www.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '1',
                'X-YouTube-Client-Version': '2.20250312.00.00'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "WEB",
                        "clientVersion": "2.20250312.00.00",
                        **loc
                    }
                },
                "videoId": video_id
            }
        ),
        (
            make_h({
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
                'Referer': f'https://www.youtube.com/embed/{video_id}',
                'Origin': 'https://www.youtube.com',
                'Content-Type': 'application/json',
                'X-YouTube-Client-Name': '56',
                'X-YouTube-Client-Version': '1.20260101.01.00'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "WEB_EMBEDDED_PLAYER",
                        "clientVersion": "1.20260101.01.00",
                        **loc
                    },
                    "thirdParty": {"embedUrl": f"https://www.youtube.com/embed/{video_id}"}
                },
                "videoId": video_id
            }
        ),
        (
            make_h({
                'Content-Type': 'application/json',
                'User-Agent': 'com.google.android.apps.youtube.vr.oculus/1.65.10 (Linux; U; Android 12L; eureka-user Build/SQ3A.220605.009.A1) gzip',
                'X-YouTube-Client-Name': '28',
                'X-YouTube-Client-Version': '1.65.10'
            }),
            {
                "context": {
                    "client": {
                        "clientName": "ANDROID_VR",
                        "clientVersion": "1.65.10",
                        "deviceMake": "Oculus",
                        "deviceModel": "Quest 3",
                        "androidSdkVersion": 32,
                        **loc
                    }
                },
                "videoId": video_id,
                "contentCheckOk": True,
                "racyCheckOk": True
            }
        )
    ]

    for hdrs, payload in candidates:
        try:
            data = post_json(api_url, payload, hdrs, timeout=5)
            if not data:
                continue
            t = (data.get('videoDetails') or {}).get('title')
            if t:
                if title_matches_lang(t, target_lang):
                    return t
                fallback_title = fallback_title or t
        except Exception:
            continue

    if not fallback_title:
        try:
            watch_h = {'Accept-Language': accept_lang} if accept_lang else None
            raw_html = fetch_url(f"https://www.youtube.com/watch?v={video_id}&hl={loc['hl']}", timeout=6, custom_headers=watch_h).decode('utf-8', errors='ignore')
            t_m = re.search(r'<title>(.*?)</title>', raw_html)
            if t_m:
                t_clean = re.sub(r'\s*-\s*YouTube$', '', html.unescape(t_m.group(1))).strip()
                if t_clean and 'before you continue' not in t_clean.lower():
                    if title_matches_lang(t_clean, target_lang):
                        return t_clean
                    fallback_title = fallback_title or t_clean
        except Exception:
            pass

    return fallback_title


def translate_title_to_lang(title: str, target_lang: str) -> Optional[str]:
    """Dịch tiêu đề sang ngôn ngữ mục tiêu khi video trên YouTube chỉ có tiêu đề ngôn ngữ khác."""
    if not title or not target_lang:
        return None
    code = target_lang.lower().split('-')[0].split('_')[0]
    tl_map = {'ko': 'ko', 'ja': 'ja', 'vi': 'vi', 'en': 'en', 'zh': 'zh-CN'}
    tl = tl_map.get(code)
    if not tl:
        return None
    try:
        q = urllib.parse.quote(title)
        url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl={tl}&dt=t&q={q}"
        raw = fetch_url(url, timeout=6, custom_headers={'Referer': '', 'Origin': '', 'Accept-Language': None})
        data = json.loads(raw.decode('utf-8', errors='ignore'))
        if isinstance(data, list) and data and isinstance(data[0], list):
            translated = "".join(seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0])
            translated = re.sub(r'\s+', ' ', translated).strip()
            if translated:
                return translated
    except Exception:
        pass
    return None


def resolve_localized_title(video_id: str, current_title: str, target_lang: str, allow_translate: bool = False) -> str:
    """
    Đảm bảo tiêu đề video khớp đúng ngôn ngữ phụ đề được chọn:
    1. Nếu current_title đã đúng ngôn ngữ target_lang -> giữ nguyên ngay.
    2. Hỏi lại YouTube với hl=target_lang (lấy tiêu đề bản địa hóa chính thức của YouTube).
    3. Nếu YouTube chỉ có tiêu đề tiếng khác và allow_translate=True -> dịch tiêu đề sang target_lang.
    """
    code = (target_lang or "").lower().split('-')[0].split('_')[0]
    if code not in ('ko', 'ja', 'vi', 'en', 'zh'):
        return current_title
    if current_title and not current_title.startswith("YouTube Video") and title_matches_lang(current_title, code):
        return current_title

    yt_loc = fetch_localized_youtube_title(video_id, code)
    if yt_loc and title_matches_lang(yt_loc, code):
        return yt_loc

    base_title = yt_loc or current_title
    if allow_translate and base_title and not base_title.startswith("YouTube Video"):
        cleaned = clean_video_title(base_title)
        translated = translate_title_to_lang(cleaned, code)
        if translated:
            return translated
    return base_title


def get_transcript_innertube_srt(video_id: str, target_lang: str = "auto", require_both: bool = True) -> Tuple[str, Optional[Dict]]:
    """
    Cứu cánh qua InnerTube `/youtubei/v1/get_transcript`:
    Lấy trực tiếp nội dung phụ đề từ JSON transcript của YouTube mà không cần gọi `/api/timedtext`
    (hữu ích khi VPN/Fake IP bị YouTube chặn PO Token hoặc 429 ở endpoint timedtext).
    """
    try:
        api_key, visitor_data = _fetch_innertube_keys(video_id)
        web_headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
            'Origin': 'https://www.youtube.com',
            'Referer': f'https://www.youtube.com/watch?v={video_id}',
            'Content-Type': 'application/json',
            'X-YouTube-Client-Name': '1',
            'X-YouTube-Client-Version': '2.20250312.00.00'
        }
        if visitor_data:
            web_headers['X-Goog-Visitor-Id'] = visitor_data

        gl_c = _gl_for_lang(target_lang)
        next_client = {
            "clientName": "WEB",
            "clientVersion": "2.20250312.00.00",
            "hl": "en",
        }
        if gl_c:
            next_client["gl"] = gl_c

        next_url = f"https://www.youtube.com/youtubei/v1/next?key={api_key}&prettyPrint=false" if api_key else "https://www.youtube.com/youtubei/v1/next?prettyPrint=false"
        next_payload = {
            "context": {
                "client": next_client
            },
            "videoId": video_id
        }
        next_data = post_json(next_url, next_payload, web_headers, timeout=10)
        if not next_data:
            return "", None

        m_params = re.search(r'"getTranscriptEndpoint"\s*:\s*\{\s*"params"\s*:\s*"([^"]+)"', json.dumps(next_data))
        if not m_params:
            return "", None

        transcript_url = f"https://www.youtube.com/youtubei/v1/get_transcript?key={api_key}&prettyPrint=false" if api_key else "https://www.youtube.com/youtubei/v1/get_transcript?prettyPrint=false"

        def fetch_transcript_json(params_token: str) -> Optional[Dict]:
            payload = {
                "context": {
                    "client": dict(next_client)
                },
                "params": params_token
            }
            return post_json(transcript_url, payload, web_headers, timeout=10)

        t_data = fetch_transcript_json(m_params.group(1))
        if not t_data:
            return "", None

        def collect_menu_and_segments(obj, menu_out: List[Dict], segs_out: List[Dict]):
            if isinstance(obj, dict):
                if 'transcriptSegmentRenderer' in obj:
                    segs_out.append(obj['transcriptSegmentRenderer'])
                if 'sortFilterSubMenuRenderer' in obj:
                    for it in obj['sortFilterSubMenuRenderer'].get('subMenuItems', []) or []:
                        if isinstance(it, dict) and 'title' in it:
                            menu_out.append(it)
                for v in obj.values():
                    collect_menu_and_segments(v, menu_out, segs_out)
            elif isinstance(obj, list):
                for item in obj:
                    collect_menu_and_segments(item, menu_out, segs_out)

        menu_items: List[Dict] = []
        segments: List[Dict] = []
        collect_menu_and_segments(t_data, menu_items, segments)

        lang_keywords = {
            'ko': ('korean', '한국어'),
            'ja': ('japanese', '日本語'),
            'vi': ('vietnamese', 'tiếng việt'),
            'en': ('english',),
            'zh': ('chinese', '中文', '漢語', '汉语'),
        }

        chosen_title = ""
        eff_lang = (target_lang or '').lower()
        if menu_items and eff_lang and eff_lang not in ('auto', 'all'):
            kws = lang_keywords.get(eff_lang, (eff_lang,))
            matched_items = [
                it for it in menu_items
                if any(kw in (it.get('title') or '').lower() for kw in kws)
            ]
            # Ưu tiên bản thủ công (không có chữ auto-generated)
            matched_items.sort(key=lambda it: 1 if 'auto' in (it.get('title') or '').lower() else 0)
            if matched_items:
                best_item = matched_items[0]
                chosen_title = best_item.get('title') or eff_lang
                if not best_item.get('selected'):
                    cont = (best_item.get('continuation') or {}).get('reloadContinuationData', {}).get('continuation')
                    if cont:
                        t_data2 = fetch_transcript_json(cont)
                        if t_data2:
                            segments2: List[Dict] = []
                            collect_menu_and_segments(t_data2, [], segments2)
                            if segments2:
                                segments = segments2
            elif require_both:
                return "", None

        if not segments:
            return "", None

        def fmt_ms(ms_val: int) -> str:
            if ms_val < 0:
                ms_val = 0
            s, ms = divmod(ms_val, 1000)
            m, s = divmod(s, 60)
            h, m = divmod(m, 60)
            return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

        cues = []
        idx = 1
        for seg in segments:
            try:
                start_ms = int(seg.get('startMs', 0))
                end_ms = int(seg.get('endMs', start_ms + 2000))
                if end_ms <= start_ms:
                    end_ms = start_ms + 2000
                snip = seg.get('snippet', {})
                text = snip.get('simpleText') or "".join(r.get('text', '') for r in (snip.get('runs') or []))
                text = html.unescape(html.unescape(text)).strip()
                text = re.sub(r'[ \t]+', ' ', text)
                if text:
                    cues.append(f"{idx}\n{fmt_ms(start_ms)} --> {fmt_ms(end_ms)}\n{text}")
                    idx += 1
            except Exception:
                continue

        if cues:
            srt_str = "\n\n".join(cues) + "\n"
            code = eff_lang if (eff_lang and eff_lang not in ('auto', 'all')) else 'sub'
            return srt_str, {'code': code, 'name': chosen_title or f"{code} (Transcript)", 'is_auto': 'auto' in chosen_title.lower()}
    except Exception:
        pass
    return "", None


def get_caption_tracks_timedtext_endpoint(video_id: str) -> List[Dict]:
    """Fallback qua endpoint cổ điển: https://www.youtube.com/api/timedtext?type=list&v=..."""
    list_url = f"https://www.youtube.com/api/timedtext?type=list&v={video_id}"
    try:
        content = fetch_url(list_url, timeout=5).decode('utf-8', errors='ignore')
        if not content or '<track' not in content:
            return []
            
        root = ET.fromstring(content)
        tracks = []
        for tr in root.findall('.//track'):
            lang_code = tr.attrib.get('lang_code')
            if not lang_code:
                continue
            name = tr.attrib.get('name') or tr.attrib.get('lang_original') or lang_code
            base_url = f"https://www.youtube.com/api/timedtext?v={video_id}&lang={lang_code}"
            if tr.attrib.get('name'):
                base_url += f"&name={urllib.parse.quote(tr.attrib['name'])}"
            tracks.append({
                'code': lang_code,
                'name': name,
                'is_auto': False,
                'url': base_url,
                'ext': 'srv1'
            })
        return tracks
    except Exception:
        return []


class YouTubeTool:
    def __init__(self):
        pass

    def get_info(
        self,
        url: str,
        custom_caption_tracks: Optional[List[Dict]] = None,
        initial_title: Optional[str] = None,
        preferred_lang: Optional[str] = None
    ) -> Dict:
        """
        Lấy thông tin video, thumbnail và danh sách phụ đề có sẵn SIÊU TỐC.
        Tôn trọng preferred_lang (hoặc IP VPN/ngôn ngữ gốc khi để 'auto') để không bị ép về tiêu đề tiếng Anh.
        """
        video_id = extract_video_id(url)
        if not video_id:
            raise ValueError("Đường link YouTube không hợp lệ!")

        pref_clean = (preferred_lang or "").strip().lower()
        explicit_pref = pref_clean if pref_clean not in ("", "auto", "all") else None

        info_result = {
            'id': video_id,
            'title': initial_title or f"YouTube Video {video_id}",
            'author': "Unknown",
            'thumbnail_url': f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg",
            'subtitles': []
        }

        subs_list: List[Dict] = []

        # 1. Nếu có caption_tracks gửi trực tiếp từ Extension trên trình duyệt
        if custom_caption_tracks:
            subs_list.extend(parse_raw_caption_tracks(custom_caption_tracks))

        # Gợi ý ngôn ngữ: ưu tiên lựa chọn người dùng -> hoặc chữ Hàn/Nhật/Việt trong tiêu đề sẵn có (KHÔNG tự ép 'en')
        if explicit_pref:
            lang_hint = explicit_pref
        elif initial_title and not initial_title.startswith("YouTube Video"):
            det = detect_video_language(initial_title)
            lang_hint = det if det != 'en' else None
        else:
            lang_hint = None

        need_localized_title = bool(explicit_pref and not title_matches_lang(info_result['title'], explicit_pref))

        # 2. Gọi InnerTube API (~120ms, trả về cả Title + Tracks trong 1 lượt)
        if not subs_list or info_result['title'].startswith("YouTube Video") or need_localized_title:
            inner_tracks, inner_title, inner_author = get_info_from_innertube(video_id, lang_hint=lang_hint)
            if inner_title and (info_result['title'].startswith("YouTube Video") or (explicit_pref and title_matches_lang(inner_title, explicit_pref))):
                info_result['title'] = inner_title
                if not explicit_pref:
                    det = detect_video_language(inner_title)
                    lang_hint = det if det != 'en' else None
            if inner_author:
                info_result['author'] = inner_author
            for it in inner_tracks:
                if not any(s['code'] == it['code'] and s['is_auto'] == it['is_auto'] for s in subs_list):
                    subs_list.append(it)

        # 3. Fallback cào HTML trang xem video nếu InnerTube chưa có
        if not subs_list:
            web_tracks, web_title, web_author = get_caption_tracks_from_webpage(video_id, lang_hint=lang_hint)
            if web_title and (info_result['title'].startswith("YouTube Video") or (explicit_pref and title_matches_lang(web_title, explicit_pref))):
                info_result['title'] = web_title
                if not explicit_pref:
                    det = detect_video_language(web_title)
                    lang_hint = det if det != 'en' else None
            if web_author and info_result['author'] == "Unknown":
                info_result['author'] = web_author
            for wt in web_tracks:
                if not any(s['code'] == wt['code'] and s['is_auto'] == wt['is_auto'] for s in subs_list):
                    subs_list.append(wt)

        # 4. Fallback qua Android InnerTube
        if not subs_list:
            mobile_tracks = get_caption_tracks_innertube_mobile(video_id, lang_hint=lang_hint)
            subs_list.extend(mobile_tracks)

        # 5. Fallback endpoint timedtext list cổ điển
        if not subs_list:
            timedtext_tracks = get_caption_tracks_timedtext_endpoint(video_id)
            subs_list.extend(timedtext_tracks)

        # 6. yt-dlp (chế độ nhanh không dùng cookie trình duyệt; cookie sẽ dùng ở bước tải cứu cánh nếu bị VPN bot-check)
        if not subs_list and yt_dlp:
            yt_tracks, yt_title, yt_author, yt_thumb = self._get_tracks_from_ytdlp(video_id, quick=True, include_browser_cookies=False)
            if yt_title and info_result['title'].startswith("YouTube Video"):
                info_result['title'] = yt_title
            if yt_author and info_result['author'] == "Unknown":
                info_result['author'] = yt_author
            if yt_thumb:
                info_result['thumbnail_url'] = yt_thumb
            for yt_t in yt_tracks:
                if not any(s['code'] == yt_t['code'] and s['is_auto'] == yt_t['is_auto'] for s in subs_list):
                    subs_list.append(yt_t)

        # 7. Fallback oEmbed lấy Title nếu vẫn chưa có
        if info_result['author'] == "Unknown" or info_result['title'].startswith("YouTube Video"):
            try:
                oembed_url = f"https://www.youtube.com/oembed?url=https://www.youtube.com/watch?v={video_id}&format=json"
                oembed_h = {'Accept-Language': _accept_lang_for(lang_hint)} if _accept_lang_for(lang_hint) else None
                content = fetch_url(oembed_url, timeout=5, custom_headers=oembed_h)
                data = json.loads(content.decode('utf-8'))
                if info_result['title'].startswith("YouTube Video"):
                    info_result['title'] = data.get('title', info_result['title'])
                if info_result['author'] == "Unknown":
                    info_result['author'] = data.get('author_name', info_result['author'])
            except Exception:
                pass

        # Sắp xếp tự nhiên: Thủ công lên trước, tự động theo sau (KHÔNG thiên vị cứng bất kỳ thứ tiếng nào)
        subs_list.sort(key=lambda s: (1 if s.get('is_auto') else 0, s.get('code', '')))
        info_result['subtitles'] = subs_list
        info_result['clean_title'] = clean_video_title(info_result['title'])
        return info_result

    def _installed_browsers(self) -> List[str]:
        """Kiểm tra nhanh các trình duyệt đã cài trên máy (tránh mất thời gian thử cookie trình duyệt không tồn tại)."""
        local_app = os.environ.get('LOCALAPPDATA', '')
        roaming_app = os.environ.get('APPDATA', '')
        checks = [
            ('edge', os.path.join(local_app, 'Microsoft', 'Edge', 'User Data')),
            ('chrome', os.path.join(local_app, 'Google', 'Chrome', 'User Data')),
            ('firefox', os.path.join(roaming_app, 'Mozilla', 'Firefox', 'Profiles')),
            ('brave', os.path.join(local_app, 'BraveSoftware', 'Brave-Browser', 'User Data')),
        ]
        found = [name for name, p in checks if p and os.path.exists(p)]
        return found or ['edge', 'chrome', 'firefox']

    def _ytdlp_attempt_configs(self, quick: bool = False, include_browser_cookies: bool = False) -> List[Dict]:
        """Danh sách cấu hình yt-dlp tối ưu theo thứ tự: không cookie -> các client chống chặn VPN -> cookie trình duyệt."""
        if quick:
            return [
                {},
                {'extractor_args': {'youtube': {'player_client': ['android_vr']}}},
            ]
        configs: List[Dict] = [
            {'extractor_args': {'youtube': {'player_client': ['android_vr']}}},
            {'extractor_args': {'youtube': {'player_client': ['tv_simply', 'web_embedded']}}},
            {'extractor_args': {'youtube': {'player_client': ['ios', 'mweb']}}},
        ]
        if include_browser_cookies:
            for browser in self._installed_browsers()[:2]:
                configs.append({'cookiesfrombrowser': (browser,)})
        return configs

    def _get_tracks_from_ytdlp(self, video_id: str, quick: bool = False, include_browser_cookies: bool = False) -> Tuple[List[Dict], Optional[str], Optional[str], Optional[str]]:
        """Lấy danh sách track phụ đề từ yt-dlp (hỗ trợ cả VPN/Fake IP qua đa client & cookie trình duyệt)."""
        tracks: List[Dict] = []
        title = None
        author = None
        thumb = None
        if not yt_dlp:
            return tracks, title, author, thumb

        for extra_opts in self._ytdlp_attempt_configs(quick=quick, include_browser_cookies=include_browser_cookies):
            try:

                ydl_opts = {
                    'skip_download': True,
                    'quiet': True,
                    'no_warnings': True,
                    'extract_flat': False,
                    'ignore_no_formats_error': True,
                    'allow_unplayable_formats': True,
                    'check_formats': False,
                    'socket_timeout': 8,
                    'retries': 1,
                    'extractor_retries': 1,
                    'writesubtitles': True,
                    'writeautomaticsub': True,
                    'subtitleslangs': ['all'],
                }
                ydl_opts.update(extra_opts)
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
                    if not info:
                        continue
                    title = title or info.get('title')
                    author = author or info.get('uploader') or info.get('channel')
                    thumb = thumb or info.get('thumbnail')

                    def pick_fmt(formats):
                        for ext in ('vtt', 'srv1', 'ttml', 'json3'):
                            found = next((f for f in formats if f.get('ext') == ext and f.get('url')), None)
                            if found:
                                return found
                        return next((f for f in formats if f.get('url')), None)

                    for code, formats in (info.get('subtitles') or {}).items():
                        best_fmt = pick_fmt(formats)
                        if best_fmt:
                            tr = {
                                'code': code,
                                'name': best_fmt.get('name') or code,
                                'is_auto': False,
                                'url': best_fmt.get('url'),
                                'ext': best_fmt.get('ext') or 'vtt'
                            }
                            if best_fmt.get('http_headers'):
                                tr['headers'] = best_fmt['http_headers']
                            tracks.append(tr)

                    for code, formats in (info.get('automatic_captions') or {}).items():
                        if not any(s['code'] == code for s in tracks):
                            best_fmt = pick_fmt(formats)
                            if best_fmt:
                                lang_name = best_fmt.get('name') or code
                                tr = {
                                    'code': code,
                                    'name': f"{lang_name} (Tự động)",
                                    'is_auto': True,
                                    'url': best_fmt.get('url'),
                                    'ext': best_fmt.get('ext') or 'vtt'
                                }
                                if best_fmt.get('http_headers'):
                                    tr['headers'] = best_fmt['http_headers']
                                tracks.append(tr)
                    if tracks:
                        return tracks, title, author, thumb
            except Exception:
                continue
        return tracks, title, author, thumb

    def _parse_subtitle_text_to_srt(self, text: str) -> str:
        """Giải mã chuỗi phụ đề (VTT / JSON3 / XML / SRT) thành định dạng SRT chuẩn."""
        text = (text or "").strip()
        if not text or len(text) < 20:
            return ""
        srt_content = ""
        if 'WEBVTT' in text or '-->' in text:
            srt_content = vtt_to_srt(text)
        elif text.startswith('{') or '"events"' in text:
            try:
                srt_content = json3_to_srt(json.loads(text))
            except Exception:
                pass
        if not srt_content and ('<text' in text or '<transcript' in text or '<p' in text or '<timedtext' in text):
            srt_content = xml_to_srt(text)
        if not srt_content:
            srt_content = vtt_to_srt(text) or xml_to_srt(text)
        if srt_content and '-->' in srt_content and len(srt_content.strip()) > 20:
            return srt_content
        return ""

    def _download_subtitle_via_ytdlp(self, video_id: str, target_lang: str, require_both: bool) -> Tuple[str, Optional[Dict]]:
        """Tải trực tiếp phụ đề bằng engine yt-dlp vào thư mục tạm (cứu cánh khi IP VPN bị chặn PO Token/Bot check)."""
        if not yt_dlp:
            return "", None

        for extra_opts in self._ytdlp_attempt_configs(quick=False, include_browser_cookies=True):
            try:
                with tempfile.TemporaryDirectory() as tmpdir:
                    sub_langs = [rf"{re.escape(target_lang)}(?:[-_].*)?"] if target_lang and target_lang not in ('auto', 'all') else ['all']
                    if not require_both and target_lang:
                        sub_langs.append('all')
                    ydl_opts = {
                        'skip_download': True,
                        'quiet': True,
                        'no_warnings': True,
                        'ignore_no_formats_error': True,
                        'allow_unplayable_formats': True,
                        'check_formats': False,
                        'socket_timeout': 8,
                        'retries': 1,
                        'extractor_retries': 1,
                        'writesubtitles': True,
                        'writeautomaticsub': True,
                        'subtitleslangs': sub_langs,
                        'subtitlesformat': 'vtt/srt/srv1/srv3/ttml/json3/best',
                        'outtmpl': os.path.join(tmpdir, '%(id)s.%(ext)s'),
                    }
                    ydl_opts.update(extra_opts)
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        ydl.download([f"https://www.youtube.com/watch?v={video_id}"])

                    files = [f for f in os.listdir(tmpdir) if os.path.isfile(os.path.join(tmpdir, f))]
                    if not files:
                        continue

                    # Ưu tiên file khớp đúng target_lang
                    def file_score(fname: str) -> Tuple[int, int]:
                        low = fname.lower()
                        lang_match = 0 if (target_lang and f".{target_lang.lower()}" in low) else 1
                        ext_prio = 0 if low.endswith('.srt') else (1 if low.endswith('.vtt') else 2)
                        return (lang_match, ext_prio)

                    files.sort(key=file_score)
                    for fname in files:
                        fpath = os.path.join(tmpdir, fname)
                        with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                            raw_text = f.read()
                        srt_content = self._parse_subtitle_text_to_srt(raw_text)
                        if srt_content:
                            parts = fname.rsplit('.', 2)
                            lang_code = parts[1] if len(parts) >= 3 else (target_lang or 'sub')
                            return srt_content, {'code': lang_code, 'name': f"{lang_code} (yt-dlp)", 'is_auto': True}
            except Exception:
                continue
        return "", None

    def _build_candidate_subs(self, subs: List[Dict], target_lang: str, require_both: bool) -> List[Dict]:
        """Xây dựng danh sách phụ đề ứng viên ưu tiên đúng ngôn ngữ của video."""
        candidate_subs: List[Dict] = []

        # Ưu tiên 1: Phụ đề THỦ CÔNG trùng khớp đúng ngôn ngữ của video
        for s in subs:
            if s.get('code', '').lower().startswith(target_lang) and not s.get('is_auto'):
                candidate_subs.append(s)

        # Ưu tiên 2: Phụ đề TỰ ĐỘNG trùng khớp đúng ngôn ngữ của video
        for s in subs:
            if s.get('code', '').lower().startswith(target_lang) and s.get('is_auto') and s not in candidate_subs:
                candidate_subs.append(s)

        # Ưu tiên 3: Dịch tự động sang đúng ngôn ngữ của video (&tlang=target_lang)
        if not candidate_subs and subs:
            primary = next((s for s in subs if not s.get('is_auto')), subs[0])
            base_u = primary.get('url', '')
            if 'api/timedtext' in base_u and 'tlang=' not in base_u:
                lang_display = "Hàn (ko)" if target_lang == "ko" else ("Nhật (ja)" if target_lang == "ja" else target_lang.upper())
                trans_item = {
                    'code': target_lang,
                    'name': f"{primary.get('name', 'Sub')} (Dịch tự động sang {lang_display})",
                    'is_auto': True,
                    'url': f"{base_u}&tlang={target_lang}",
                    'ext': primary.get('ext', 'srv1')
                }
                if primary.get('headers'):
                    trans_item['headers'] = primary['headers']
                candidate_subs.append(trans_item)

        # Ưu tiên 4: Dự phòng nếu không bắt buộc chặt chẽ ngôn ngữ
        if not require_both:
            for s in subs:
                if s not in candidate_subs:
                    candidate_subs.append(s)

        return candidate_subs

    def _fetch_thumbnail_bytes(self, video_id: str) -> bytes:
        """Tải ảnh thumbnail chất lượng cao nhất vào bộ nhớ (fail-fast với 404)."""
        candidates = [
            f"https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
            f"https://i.ytimg.com/vi/{video_id}/sddefault.jpg",
            f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
            f"https://i.ytimg.com/vi/{video_id}/mqdefault.jpg",
        ]

        for thumb_url in candidates:
            try:
                data = fetch_url(thumb_url, timeout=5)
                if len(data) > 2000:
                    return data
            except Exception:
                continue

        raise RuntimeError("Không thể tải ảnh Thumbnail của video này!")

    def download_thumbnail(self, video_id: str, output_dir: str, filename_base: str = None) -> str:
        """Tải ảnh thumbnail chất lượng cao nhất siêu nhanh."""
        data = self._fetch_thumbnail_bytes(video_id)
        os.makedirs(output_dir, exist_ok=True)
        if not filename_base:
            filename_base = video_id

        safe_name = sanitize_filename(filename_base)
        out_path = os.path.join(output_dir, f"{safe_name}.jpg")
        with open(out_path, "wb") as f:
            f.write(data)
        return out_path

    def fetch_subtitle_srt_content(self, sub_info: Dict) -> str:
        """
        Tải phụ đề và chuyển đổi sang chuỗi SRT chuẩn (UTF-8) trong bộ nhớ cực nhanh.
        """
        base_url = sub_info.get('url')
        if not base_url:
            raise ValueError("Không tìm thấy đường link phụ đề!")

        clean_url = re.sub(r'&fmt=[^&]+', '', base_url)
        clean_url = re.sub(r'\?fmt=[^&]+&?', '?', clean_url).rstrip('?&')
        sep = '&' if '?' in clean_url else '?'
        candidate_urls = [base_url]
        for extra_u in [
            f"{clean_url}{sep}fmt=vtt",
            f"{clean_url}{sep}fmt=srv1",
            f"{clean_url}{sep}fmt=json3",
            clean_url,
        ]:
            if extra_u not in candidate_urls:
                candidate_urls.append(extra_u)

        custom_h = sub_info.get('headers')
        header_variants = [custom_h]
        if custom_h and (custom_h.get('Referer') or custom_h.get('Origin')):
            header_variants.append({'Referer': '', 'Origin': ''})

        last_error = "Không tải được phụ đề"
        for hdr_opt in header_variants:
            for candidate_url in candidate_urls:
                try:
                    raw_bytes = fetch_url(candidate_url, timeout=6, custom_headers=hdr_opt)
                    text = raw_bytes.decode('utf-8', errors='ignore').strip()
                    srt_content = self._parse_subtitle_text_to_srt(text)
                    if srt_content:
                        return srt_content
                except Exception as e:
                    last_error = str(e)
                    continue

        raise RuntimeError(f"Không thể tải hoặc giải mã phụ đề: {last_error}")

    def download_subtitle_srt(self, sub_info: Dict, output_dir: str, filename_base: str = None) -> str:
        """Tải phụ đề và xuất ra file .srt chuẩn UTF-8 with BOM (utf-8-sig)."""
        srt_content = self.fetch_subtitle_srt_content(sub_info)
        os.makedirs(output_dir, exist_ok=True)
        if not filename_base:
            filename_base = "subtitle"

        lang_code = sub_info.get('code', 'sub')
        safe_name = sanitize_filename(f"{filename_base}.{lang_code}")
        out_path = os.path.join(output_dir, f"{safe_name}.srt")

        with open(out_path, "w", encoding="utf-8-sig") as f:
            f.write(srt_content)

        return out_path

    def download_both_to_folder(
        self,
        video_info: Dict,
        candidate_subs: Optional[List[Dict]] = None,
        base_output_dir: str = "",
        sub_info: Optional[Dict] = None,
        require_both: bool = True,
        target_lang: Optional[str] = None
    ) -> Tuple[str, List[str], List[str], Optional[Dict]]:
        """
        Tạo thư mục riêng mang tên video đã làm sạch và lưu Thumbnail + SRT.
        Tải SONG SONG ảnh Thumbnail vào RAM trong lúc tải phụ đề để tăng tốc tối đa.
        """
        video_id = video_info['id']
        title = video_info.get('title') or video_id
        safe_folder_name = sanitize_filename(title)
        eff_lang = (target_lang or detect_video_language(title)).lower()

        # Bắt đầu tải ảnh Thumbnail song song vào RAM ngay lập tức
        thumb_holder: Dict[str, Optional[bytes]] = {"data": None}
        thumb_err_holder: Dict[str, Optional[str]] = {"err": None}

        def _bg_thumb():
            try:
                thumb_holder["data"] = self._fetch_thumbnail_bytes(video_id)
            except Exception as exc:
                thumb_err_holder["err"] = str(exc)

        thumb_thread = threading.Thread(target=_bg_thumb, daemon=True)
        thumb_thread.start()

        if sub_info and not candidate_subs:
            candidate_subs = [sub_info]
        elif not candidate_subs:
            candidate_subs = []

        successful_sub = None
        srt_content = ""
        sub_errors = []

        def try_candidates(cands: List[Dict]) -> Tuple[str, Optional[Dict]]:
            for sub_cand in cands:
                try:
                    content = self.fetch_subtitle_srt_content(sub_cand)
                    if content:
                        return content, sub_cand
                except Exception as e:
                    sub_errors.append(f"{sub_cand.get('name')}: {str(e)}")
                    continue
            return "", None

        if candidate_subs:
            srt_content, successful_sub = try_candidates(candidate_subs)

        # Cứu cánh 1: Thử lần lượt tất cả các client Mobile/TV InnerTube (ANDROID_VR -> TVHTML5 -> IOS -> ANDROID)
        # Không dừng lại ở client đầu tiên nếu URL timedtext của client đó trả về rỗng/403 trên IP VPN
        if not srt_content:
            for mobile_tracks in iter_innertube_mobile_track_batches(video_id, lang_hint=eff_lang):
                mobile_cands = self._build_candidate_subs(mobile_tracks, eff_lang, require_both)
                if mobile_cands:
                    srt_content, successful_sub = try_candidates(mobile_cands)
                    if srt_content:
                        break

        # Cứu cánh 2: Gọi thẳng InnerTube get_transcript (vượt mặt hoàn toàn endpoint /api/timedtext nếu VPN bị chặn)
        if not srt_content:
            srt_content, successful_sub = get_transcript_innertube_srt(video_id, eff_lang, require_both=require_both)

        # Cứu cánh 3: Dùng yt-dlp đa client + cookie trình duyệt tải thẳng vào thư mục tạm
        if not srt_content and yt_dlp:
            srt_content, successful_sub = self._download_subtitle_via_ytdlp(video_id, eff_lang, require_both)

        if require_both and not srt_content:
            reason = f" ({sub_errors[-1][:90]})" if sub_errors else ""
            raise RuntimeError(f"Video không có phụ đề (.srt) trên YouTube{reason}")

        # Đồng bộ lại tiêu đề/tên thư mục theo đúng ngôn ngữ file sub thực tế đã tải được
        if srt_content and successful_sub:
            actual_sub_code = (successful_sub.get('code') or '').lower().split('-')[0].split('_')[0]
            if actual_sub_code in ('ko', 'ja', 'vi', 'en', 'zh') and not title_matches_lang(title, actual_sub_code):
                title = resolve_localized_title(video_id, title, actual_sub_code, allow_translate=True)
                video_info['title'] = title
                safe_folder_name = sanitize_filename(title)

        # Chờ luồng tải ảnh Thumbnail hoàn tất (thường đã xong trước cả lúc tải xong sub)
        thumb_thread.join(timeout=10)

        target_folder = os.path.join(base_output_dir, safe_folder_name)
        saved_files = []
        errors = []

        thumb_bytes = thumb_holder["data"]
        if require_both and not thumb_bytes:
            raise RuntimeError(f"Không thể tải ảnh Thumbnail của video này ({thumb_err_holder['err'] or 'Timeout'})")

        os.makedirs(target_folder, exist_ok=True)

        # Ghi file phụ đề nếu có
        if srt_content and successful_sub:
            lang_code = successful_sub.get('code', 'sub')
            safe_name = sanitize_filename(f"{safe_folder_name}.{lang_code}")
            srt_path = os.path.join(target_folder, f"{safe_name}.srt")
            with open(srt_path, "w", encoding="utf-8-sig") as f:
                f.write(srt_content)
            saved_files.append(srt_path)
        elif not require_both:
            errors.append("Không tìm thấy phụ đề nào cho video này")

        # Ghi ảnh Thumbnail từ RAM
        if thumb_bytes:
            thumb_path = os.path.join(target_folder, f"{safe_folder_name}.jpg")
            with open(thumb_path, "wb") as f:
                f.write(thumb_bytes)
            saved_files.append(thumb_path)
        elif thumb_err_holder["err"]:
            errors.append(f"Lỗi tải Thumbnail: {thumb_err_holder['err']}")

        return target_folder, saved_files, errors, successful_sub

    def process_single_video(
        self,
        url: str,
        base_output_dir: str,
        preferred_lang: Optional[str] = None,
        custom_caption_tracks: Optional[List[Dict]] = None,
        require_both: bool = True,
        initial_title: Optional[str] = None
    ) -> Dict:
        """
        Xử lý trọn gói 1 video từ URL siêu tốc:
        - Tự động nhận diện ngôn ngữ của video dựa trên tiêu đề (Hàn -> Sub Hàn, Nhật -> Sub Nhật).
        - Nếu video tiếng Hàn -> Tuyệt đối không bao giờ lấy phụ đề tiếng Nhật!
        """
        video_id = extract_video_id(url)
        if not video_id:
            raise ValueError(f"Link YouTube không hợp lệ: {url}")

        info = self.get_info(
            url,
            custom_caption_tracks=custom_caption_tracks,
            initial_title=initial_title,
            preferred_lang=preferred_lang
        )
        raw_title = info.get('title') or video_id
        subs = info.get('subtitles', [])

        # 1. TỰ ĐỘNG NHẬN DIỆN NGÔN NGỮ & ĐỒNG BỘ TIÊU ĐỀ THEO NGÔN NGỮ SUB ĐƯỢC CHỌN:
        pref_clean = (preferred_lang or '').strip().lower()
        is_explicit_pref = pref_clean not in ('', 'auto', 'all')
        if is_explicit_pref:
            target_lang = pref_clean
        else:
            target_lang = detect_video_language(raw_title)
            # Chỉ giữ Tiếng Nhật (ja) và Tiếng Hàn (ko): nếu tiêu đề là tiếng Anh/Việt, tự ưu tiên lấy sub Nhật/Hàn nếu có
            if target_lang not in ('ko', 'ja') and subs:
                picked = None
                for code_prefix in ('ja', 'ko'):
                    if any(not s.get('is_auto') and s.get('code', '').lower().startswith(code_prefix) for s in subs):
                        picked = code_prefix
                        break
                if not picked:
                    for code_prefix in ('ja', 'ko'):
                        if any(s.get('code', '').lower().startswith(code_prefix) for s in subs):
                            picked = code_prefix
                            break
                if picked:
                    target_lang = picked
                elif require_both:
                    raise RuntimeError("Video không có phụ đề Tiếng Nhật (ja) hoặc Tiếng Hàn (ko)")

        # Đảm bảo tiêu đề video mang đúng ngôn ngữ của sub sẽ tải (lấy tiêu đề bản địa hóa từ YouTube hoặc dịch khi cần)
        raw_title = resolve_localized_title(
            video_id,
            raw_title,
            target_lang,
            allow_translate=(is_explicit_pref or target_lang in ('ja', 'ko'))
        )
        info['title'] = raw_title
        clean_name = sanitize_filename(raw_title)

        # 2. XÂY DỰNG DANH SÁCH PHỤ ĐỀ ƯU TIÊN THEO ĐÚNG NGÔN NGỮ CỦA VIDEO:
        # Lưu ý: Nếu subs/candidate_subs tạm thời rỗng (VD do VPN chặn bước quét đầu),
        # vẫn đi tiếp vào download_both_to_folder để chạy đầy đủ các tầng cứu cánh (Mobile InnerTube, get_transcript, yt-dlp + cookie).
        candidate_subs = self._build_candidate_subs(subs, target_lang, require_both) if subs else []

        target_folder, saved_files, errors, successful_sub = self.download_both_to_folder(
            video_info=info,
            candidate_subs=candidate_subs,
            base_output_dir=base_output_dir,
            require_both=require_both,
            target_lang=target_lang
        )

        has_srt = any(f.endswith('.srt') for f in saved_files)
        has_thumb = any(f.endswith('.jpg') for f in saved_files)

        if require_both and (not has_srt or not has_thumb):
            raise RuntimeError("Không thể tải đủ cả ảnh và phụ đề (.srt)")

        sub_name = successful_sub.get('name') if (successful_sub and has_srt) else 'Không có Sub'
        sub_code = successful_sub.get('code') if (successful_sub and has_srt) else ''
        final_raw_title = info.get('title') or raw_title
        final_clean_name = sanitize_filename(final_raw_title)

        return {
            'video_id': video_id,
            'original_title': final_raw_title,
            'clean_title': final_clean_name,
            'folder': target_folder,
            'saved_files': [os.path.basename(f) for f in saved_files],
            'sub_lang': sub_name,
            'sub_code': sub_code,
            'detected_lang': target_lang,
            'has_srt': has_srt,
            'has_thumb': has_thumb,
            'errors': errors
        }

    def get_channel_long_videos(
        self,
        channel_url: str,
        progress_callback=None,
        max_pages: int = 100
    ) -> Dict:
        """
        Quét toàn bộ video dài của một kênh YouTube (từ tab /videos),
        tuyệt đối KHÔNG lấy video Shorts (/shorts).
        Trả về: {'channel_name': ..., 'channel_url': ..., 'videos': [{'id', 'url', 'title'}]}
        """
        videos_url = normalize_channel_videos_url(channel_url)
        videos: List[Dict] = []
        seen_ids = set()
        channel_name = ""

        def add_video_item(vid_id: str, title: str, raw_url: str = "", live_status: str = ""):
            if not vid_id or not re.fullmatch(r'[0-9A-Za-z_-]{11}', vid_id):
                return
            if vid_id in seen_ids:
                return
            low_url = (raw_url or "").lower()
            # Tuyệt đối loại bỏ video Shorts và video sắp công chiếu chưa phát
            if "/shorts/" in low_url or live_status == "is_upcoming":
                return
            seen_ids.add(vid_id)
            videos.append({
                'id': vid_id,
                'url': f"https://www.youtube.com/watch?v={vid_id}",
                'title': title or f"YouTube Video {vid_id}"
            })
            if progress_callback and len(videos) % 10 == 0:
                try:
                    progress_callback(len(videos))
                except Exception:
                    pass

        # Cách 1: Dùng yt-dlp extract_flat trên tab /videos (Nhanh, ổn định nhất)
        if yt_dlp:
            try:
                ydl_opts = {
                    'quiet': True,
                    'no_warnings': True,
                    'extract_flat': 'in_playlist',
                    'skip_download': True,
                    'ignoreerrors': True,
                    'socket_timeout': 10,
                }

                def collect_flat_entries(entries_iter):
                    for entry in entries_iter or []:
                        if not entry:
                            continue
                        # Nếu vô tình có playlist tab lồng nhau, bỏ qua tab Shorts và Streams
                        if entry.get('_type') == 'playlist' or 'entries' in entry:
                            tab_u = (entry.get('url') or entry.get('webpage_url') or '').lower()
                            tab_t = (entry.get('title') or '').lower()
                            if '/shorts' in tab_u or tab_t == 'shorts' or '/streams' in tab_u:
                                continue
                            collect_flat_entries(entry.get('entries'))
                            continue

                        vid_id = entry.get('id') or ''
                        entry_url = entry.get('url') or entry.get('webpage_url') or ''
                        if not vid_id and entry_url:
                            vid_id = extract_video_id(entry_url) or ''
                        add_video_item(
                            vid_id=vid_id,
                            title=entry.get('title') or '',
                            raw_url=entry_url,
                            live_status=entry.get('live_status') or ''
                        )

                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(videos_url, download=False)
                    if info:
                        channel_name = (
                            info.get('channel')
                            or info.get('uploader')
                            or info.get('title')
                            or ''
                        )
                        channel_name = re.sub(r'\s*-\s*Videos$', '', channel_name, flags=re.IGNORECASE).strip()
                        collect_flat_entries(info.get('entries'))
            except Exception:
                pass

        # Cách 2: Fallback tự quét HTML ytInitialData + InnerTube browse (nếu yt-dlp chưa lấy được)
        if not videos:
            try:
                raw_html = fetch_url(videos_url, timeout=12).decode('utf-8', errors='ignore')
                api_key_m = re.search(r'"INNERTUBE_API_KEY"\s*:\s*"([^"]+)"', raw_html)
                api_key = api_key_m.group(1) if api_key_m else None

                data_m = re.search(r'var\s+ytInitialData\s*=\s*({.+?});(?:var\s+|const\s+|let\s+|<\/script)', raw_html, re.DOTALL)
                if not data_m:
                    data_m = re.search(r'ytInitialData\s*=\s*({.+?});', raw_html, re.DOTALL)

                if data_m:
                    init_data = json.loads(data_m.group(1))
                    if not channel_name:
                        meta = init_data.get('metadata', {}).get('channelMetadataRenderer', {})
                        channel_name = meta.get('title') or ''

                    def walk_json(obj, tokens_out: List[str]):
                        if isinstance(obj, dict):
                            for r_key in ('videoRenderer', 'gridVideoRenderer'):
                                if r_key in obj:
                                    vr = obj[r_key]
                                    vid = vr.get('videoId', '')
                                    nav_u = (
                                        vr.get('navigationEndpoint', {})
                                        .get('commandMetadata', {})
                                        .get('webCommandMetadata', {})
                                        .get('url', '')
                                    )
                                    if 'upcomingEventData' not in vr and '/shorts/' not in nav_u.lower():
                                        t_obj = vr.get('title', {})
                                        t_str = t_obj.get('simpleText') or "".join(r.get('text', '') for r in t_obj.get('runs', []))
                                        add_video_item(vid, t_str, nav_u)
                                    return
                            if 'continuationCommand' in obj:
                                tok = obj['continuationCommand'].get('token')
                                if tok:
                                    tokens_out.append(tok)
                            for k, v in obj.items():
                                # Không đi vào nhánh Shorts nếu có
                                if k in ('reelShelfRenderer', 'shortsLockupViewModel'):
                                    continue
                                walk_json(v, tokens_out)
                        elif isinstance(obj, list):
                            for item in obj:
                                walk_json(item, tokens_out)

                    tokens: List[str] = []
                    walk_json(init_data, tokens)

                    visited_tokens = set()
                    page = 0
                    while tokens and api_key and page < max_pages:
                        tok = tokens.pop(0)
                        if tok in visited_tokens:
                            continue
                        visited_tokens.add(tok)
                        page += 1

                        browse_url = f"https://www.youtube.com/youtubei/v1/browse?key={api_key}"
                        payload = {
                            "context": {
                                "client": {
                                    "clientName": "WEB",
                                    "clientVersion": "2.20240801.00.00"
                                }
                            },
                            "continuation": tok
                        }
                        session = get_session()
                        resp_data = None
                        if session:
                            r = session.post(browse_url, json=payload, timeout=8)
                            if r.status_code == 200:
                                resp_data = r.json()
                        else:
                            req = urllib.request.Request(
                                browse_url,
                                data=json.dumps(payload).encode('utf-8'),
                                headers={'Content-Type': 'application/json'},
                                method='POST'
                            )
                            with urllib.request.urlopen(req, timeout=8) as r:
                                resp_data = json.loads(r.read().decode('utf-8'))

                        if resp_data:
                            new_tokens: List[str] = []
                            walk_json(resp_data, new_tokens)
                            tokens.extend(new_tokens)
            except Exception as e:
                if not videos:
                    raise RuntimeError(f"Không thể quét video của kênh: {str(e)}")

        if progress_callback:
            try:
                progress_callback(len(videos))
            except Exception:
                pass

        return {
            'channel_name': channel_name or "Kênh YouTube",
            'channel_url': videos_url,
            'videos': videos
        }
