import datetime
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Tuple
from urllib import error, parse, request

try:
    import urllib3 as _urllib3  # type: ignore

    _HTTP_POOL = _urllib3.PoolManager(
        num_pools=16,
        maxsize=32,
        block=False,
        retries=_urllib3.Retry(total=0),
    )
except Exception:
    _urllib3 = None
    _HTTP_POOL = None

# ==========================================
# CẤU HÌNH BOT ANH ĐỨC PC (ZALO BOT API)
# ==========================================
BOT_NAME = "BOT ANH ĐỨC PC"
BOT_CREATOR_URL = "https://zalo.me/s/botcreator/"
BOT_DOCS_URL = "https://bot.zaloplatforms.com/docs/build-your-bot/"

# Cấu hình kết nối Zalo (giữ tương thích với phần khởi chạy cũ)
# Không nhúng token thật vào mã nguồn; đặt ZALO_BOT_TOKEN trong Environment của Render.
ZALO_BOT_TOKEN = os.getenv("ZALO_BOT_TOKEN", "3537354686555609745:RmpPquQJpGLmqshqrxJHWBQnlqBKtvmoeQyEDgzeTnFUpKDwmzIONLjHlkbDzFMg").strip()
ZALO_API_BASE = f"https://bot-api.zaloplatforms.com/bot{ZALO_BOT_TOKEN}"

# Chế độ chạy: polling cho Background Worker, webhook cho Web Service của Render.
MODE = os.getenv("ZALO_BOT_MODE", "polling").strip().lower()
WEBHOOK_HOST = "0.0.0.0"
# Render cấp PORT cho Web Service; local có thể dùng ZALO_WEBHOOK_PORT hoặc 8443.
WEBHOOK_PORT = int(os.getenv("PORT", os.getenv("ZALO_WEBHOOK_PORT", "8443")))
# Secret Token (8 - 256 ký tự) khớp với ô Secret Token trong Thiết lập chung
WEBHOOK_SECRET_TOKEN = os.getenv("ZALO_WEBHOOK_SECRET", "")

# Danh sách ID Zalo của ADMIN gốc (dạng chuỗi)
ADMIN_IDS = {
    "e62b86563408dd568419",
}

VIP_SCRIPT_PATH = "vip.py"
DATA_FILE = "bot_data.json"
KEY_SECRET = "ANH_DUC_PC_ZALO_DAILY_SECRET_2026"

# Cấu hình AI: chạy đua song song, tự tìm nguồn web, giải bài tập, hội thoại đa lượt
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
AI_API_KEY = os.getenv("AI_API_KEY", "")
AI_API_URL = os.getenv("AI_API_URL", "")
AI_MODEL = os.getenv("AI_MODEL", "")
AI_TIMEOUT_SEC = float(os.getenv("AI_TIMEOUT_SEC", "14.0"))

# Cấu hình chống spam / bảo vệ tài nguyên hệ thống
SPAM_WINDOW_SEC = 5.0
SPAM_MAX_CMDS = 4
SPAM_STRIKE_LIMIT = 3
SPAM_TEMP_LOCK_SEC = 30
MAX_JOBS_PER_USER = 3
MAX_TOTAL_JOBS = 20


# ==========================================
# TIỆN ÍCH CHE SỐ & ĐỊNH DẠNG HACKER
# ==========================================
def mask_phone(phone: str) -> str:
    s = str(phone or "").strip()
    if len(s) >= 4:
        return f"{s[:2]}*******{s[-2:]}"
    if len(s) > 0:
        return f"{s[0]}*******"
    return "*******"


# ==========================================
# LƯU TRỮ DỮ LIỆU (VIP, BAN & ADMIN)
# ==========================================
def load_data() -> dict:
    if not os.path.exists(DATA_FILE):
        default_data = {"vip": [], "ban": [], "admin": []}
        save_data(default_data)
        return default_data
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            data.setdefault("vip", [])
            data.setdefault("ban", [])
            data.setdefault("admin", [])
            return data
    except Exception as e:
        print(f"[SYS_ERR] KHÔNG THỂ ĐỌC {DATA_FILE}: {e}", flush=True)
        return {"vip": [], "ban": [], "admin": []}


def save_data(data: dict) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


# ==========================================
# CHỐNG SPAM & PHÁ RỐI HỆ THỐNG
# ==========================================
class AntiSpamGuard:
    def __init__(self):
        self._lock = threading.Lock()
        self._timestamps: Dict[str, List[float]] = {}
        self._strikes: Dict[str, int] = {}
        self._locked_until: Dict[str, float] = {}

    def check(self, user_id: str) -> Tuple[bool, Optional[str]]:
        uid = str(user_id)
        now = time.time()
        with self._lock:
            locked_end = self._locked_until.get(uid, 0.0)
            if now < locked_end:
                remain = int(locked_end - now) + 1
                return False, (
                    f"🛡️⚡ [ANTI_SPAM // RATE_LIMIT_LOCK] ⚡🛡️\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ TARGET ID : {uid}\n"
                    f"║  ◈ COOLDOWN  : {remain}S\n"
                    f"║  ◈ STATUS    : TEMP_BLOCKED\n"
                    f"╚════════════════════════════════════╝\n"
                    f"🔥 SPAM ÍT THÔI BẠN TRẺ, HỆ THỐNG ĐANG KHÓA TẠM THỜI TRÁNH QUÁ TẢI!"
                )

            hist = [t for t in self._timestamps.get(uid, []) if now - t <= SPAM_WINDOW_SEC]
            hist.append(now)
            self._timestamps[uid] = hist

            if len(hist) > SPAM_MAX_CMDS:
                self._timestamps[uid] = []
                strikes = self._strikes.get(uid, 0) + 1
                self._strikes[uid] = strikes
                lock_sec = SPAM_TEMP_LOCK_SEC * strikes
                self._locked_until[uid] = now + lock_sec
                print(f"[ANTI_SPAM] LOCK USER {uid} FOR {lock_sec}S (STRIKE #{strikes})", flush=True)
                return False, (
                    f"🛡️⚡ [ANTI_SPAM // FLOOD_DETECTED] ⚡🛡️\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ TARGET ID : {uid}\n"
                    f"║  ◈ STRIKE    : #{strikes}\n"
                    f"║  ◈ PENALTY   : LOCK {lock_sec}S\n"
                    f"╚════════════════════════════════════╝\n"
                    f"⚡ PHÁT HIỆN SPAM LỆNH GÂY RỐI HỆ THỐNG — TẠM KHÓA {lock_sec}S!"
                )

            return True, None


# ==========================================
# QUẢN LÝ KEY TỰ ĐỘNG THEO NGÀY
# ==========================================
class DailyKeyManager:
    def __init__(self, secret: str):
        self.secret = secret
        self.current_date: str = ""
        self.current_key: str = ""
        self.key_requests: List[dict] = []
        self.refresh_if_needed(force_log=True)

    @staticmethod
    def _today_str() -> str:
        return datetime.datetime.now().strftime("%Y-%m-%d")

    @staticmethod
    def _now_time_str() -> str:
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _generate_key_for_date(self, date_str: str) -> str:
        raw = f"{self.secret}:{date_str}".encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest().upper()
        return f"ROOT-{date_str.replace('-', '')}-{digest[:8]}"

    def refresh_if_needed(self, force_log: bool = False) -> str:
        today = self._today_str()
        if today != self.current_date:
            self.current_date = today
            self.current_key = self._generate_key_for_date(today)
            print(f"[KEY_ROTATION] NGÀY MỚI ({today}) // KEY HÔM NAY: {self.current_key}", flush=True)
        elif force_log:
            print(f"[KEY_ACTIVE] NGÀY ({today}) // KEY HIỆN TẠI: {self.current_key}", flush=True)
        return self.current_key

    def get_key(self) -> str:
        return self.refresh_if_needed(force_log=False)

    def record_user_key_request(self, user_id: str) -> dict:
        today_key = self.get_key()
        entry = {
            "user_id": str(user_id),
            "time": self._now_time_str(),
            "date": self.current_date,
            "key": today_key,
        }
        self.key_requests.append(entry)
        print(
            f"[KEY_REQUEST] USER ID: {entry['user_id']} | TIME: {entry['time']} | KEY: {today_key}",
            flush=True,
        )
        return entry


# ==========================================
# TIỆN ÍCH AI KHÔN & NHANH (AUTO WEB + BÀI TẬP + HỘI THOẠI ĐA LƯỢT) & THỜI TIẾT
# ==========================================
WEATHER_CODE_MAP = {
    0: "Trời quang đãng",
    1: "Ít mây",
    2: "Mây rải rác",
    3: "Nhiều mây / u ám",
    45: "Có sương mù",
    48: "Sương mù đóng băng",
    51: "Mưa phùn nhẹ",
    53: "Mưa phùn vừa",
    55: "Mưa phùn dày",
    61: "Mưa nhỏ",
    63: "Mưa vừa",
    65: "Mưa to",
    71: "Tuyết rơi nhẹ",
    73: "Tuyết rơi vừa",
    75: "Tuyết rơi dày",
    80: "Mưa rào nhẹ",
    81: "Mưa rào vừa",
    82: "Mưa rào mạnh",
    95: "Dông bão",
    96: "Dông kèm mưa đá nhẹ",
    99: "Dông kèm mưa đá mạnh",
}

_SMART_AI_SYSTEM = (
    "Bạn là trợ lý AI hội thoại tự nhiên, thân thiện và có khả năng suy luận tốt. "
    "Hãy trò chuyện như một người thật đang lắng nghe, không phải máy đọc đáp án.\\n"
    "QUY TẮC PHONG CÁCH:\\n"
    "1. Trả lời đúng điều người dùng đang hỏi; không mở đầu bằng lời chào hoặc câu sáo rỗng.\\n"
    "2. Giọng tự nhiên, ấm áp, linh hoạt; có thể vui vẻ khi phù hợp nhưng không cố tỏ ra hài hước.\\n"
    "3. Nhớ ngữ cảnh các lượt trước, hiểu đại từ/câu hỏi nối tiếp và không hỏi lại điều người dùng đã nói.\\n"
    "4. Nếu thiếu dữ kiện thực sự quan trọng, hỏi đúng một câu ngắn; nếu có thể suy luận hợp lý thì nói rõ giả định và tiếp tục.\\n"
    "5. Giải thích theo mức độ người hỏi; câu đơn giản trả lời gọn, câu khó phân tích từng bước và có ví dụ thực tế.\\n"
    "6. Khi viết code, đưa code có thể áp dụng, chỉ rõ vị trí thay thế/cách chạy; không bịa rằng đã chạy thử.\\n"
    "7. Với thông tin thay đổi theo thời gian, ưu tiên dữ liệu tra cứu mới và phân biệt dữ kiện với suy luận.\\n"
    "8. Không lặp lại câu hỏi, không nhồi gạch đầu dòng nếu văn xuôi tự nhiên dễ đọc hơn.\\n"
    "9. Nếu người dùng đang bực hoặc gặp lỗi, bình tĩnh tập trung xử lý, không trách móc.\\n"
    "10. Dùng tiếng Việt tự nhiên, trừ khi người dùng yêu cầu ngôn ngữ khác."
)

_SMART_AI_CACHE: Dict[str, Tuple[float, str]] = {}
_WEB_SEARCH_CACHE: Dict[str, Tuple[float, str]] = {}
_USER_CHAT_HISTORY: Dict[str, Tuple[float, List[Tuple[str, str]]]] = {}
_SMART_AI_LOCK = threading.Lock()
_CHAT_HISTORY_TTL_SEC = 7200.0

_BAD_AI_MARKERS = (
    "<html",
    "<!doctype html",
    "cloudflare",
    "just a moment...",
    "rate limit",
    "too many requests",
    "quota exceeded",
    "api key not valid",
    "invalid api key",
    "model not found",
    "bad gateway",
    "service unavailable",
    "internal server error",
)

_FILLER_PREFIX_RE = re.compile(
    r"^(?:ê|ơi|alo|chào(?:\s+(?:bot|bạn|ai))?|hi|hello|cho mình hỏi(?:\s+(?:chút|xíu|tí))?|"
    r"hỏi(?:\s+(?:chút|xíu|tí|nhanh|thật))?|giúp mình(?:\s+(?:với|nha|nhé))?|"
    r"làm ơn|vui lòng|nói cho mình biết|bạn cho mình hỏi|cho hỏi)\s*[,:\-–—]?\s*",
    flags=re.IGNORECASE,
)

_FILLER_SUFFIX_RE = re.compile(
    r"\s*(?:giúp mình(?:\s+(?:với|nha|nhé))?|nhé|nha|ạ|vậy|sao vậy|là sao|thế nào vậy)\s*[?.!]*$",
    flags=re.IGNORECASE,
)

_VERBOSE_OPENERS_RE = re.compile(
    r"^(?:dạ\s*,?\s*|vâng\s*,?\s*|chào bạn[!,.\s]*|tất nhiên rồi[!,.\s]*|"
    r"đây là câu trả lời cho bạn[:\s]*|mình xin giải đáp như sau[:\s]*|"
    r"dưới đây là thông tin chi tiết[:\s]*)",
    flags=re.IGNORECASE,
)


def _http_raw_request(
    method: str,
    url: str,
    headers: Optional[Dict[str, str]] = None,
    body_bytes: Optional[bytes] = None,
    timeout_sec: float = 8.0,
) -> Optional[str]:
    hdrs = dict(headers or {})
    hdrs.setdefault("User-Agent", "Mozilla/5.0 (compatible; BotAnhDucPC/7.5)")
    if _HTTP_POOL is not None:
        resp = _HTTP_POOL.request(
            method.upper(),
            url,
            body=body_bytes,
            headers=hdrs,
            timeout=_urllib3.Timeout(connect=3.5, read=timeout_sec),
        )
        if resp.status >= 400:
            if resp.status in (400, 401, 403):
                raise error.HTTPError(url, resp.status, "HTTP Error", resp.headers, None)
            return None
        return resp.data.decode("utf-8", errors="ignore")

    req = request.Request(url, data=body_bytes, headers=hdrs, method=method.upper())
    with request.urlopen(req, timeout=timeout_sec) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _distill_core_question(raw_prompt: str) -> str:
    """Lọc bỏ lời chào/câu đệm rườm rà để giữ đúng ý chính câu hỏi."""
    s = " ".join((raw_prompt or "").strip().split())
    if not s:
        return ""
    prev = ""
    while s and s != prev:
        prev = s
        s = _FILLER_PREFIX_RE.sub("", s).strip()
        s = _FILLER_SUFFIX_RE.sub("", s).strip()
    return s or " ".join(raw_prompt.strip().split())


def _smart_cache_get(k: str) -> Optional[str]:
    try:
        now = time.time()
        with _SMART_AI_LOCK:
            item = _SMART_AI_CACHE.get(k)
            if not item:
                return None
            exp, val = item
            if now > exp:
                _SMART_AI_CACHE.pop(k, None)
                return None
            return val
    except Exception:
        return None


def _smart_cache_set(k: str, val: str) -> None:
    try:
        if len((val or "").strip()) < 15:
            return
        with _SMART_AI_LOCK:
            if len(_SMART_AI_CACHE) >= 500:
                oldest = next(iter(_SMART_AI_CACHE), None)
                if oldest is not None:
                    _SMART_AI_CACHE.pop(oldest, None)
            _SMART_AI_CACHE[k] = (time.time() + 600.0, val)
    except Exception:
        pass


def _web_cache_get(k: str) -> Optional[str]:
    try:
        now = time.time()
        with _SMART_AI_LOCK:
            item = _WEB_SEARCH_CACHE.get(k)
            if not item:
                return None
            exp, val = item
            if now > exp:
                _WEB_SEARCH_CACHE.pop(k, None)
                return None
            return val
    except Exception:
        return None


def _web_cache_set(k: str, val: str, ttl_sec: float = 300.0) -> None:
    try:
        if not (val or "").strip():
            return
        with _SMART_AI_LOCK:
            if len(_WEB_SEARCH_CACHE) >= 300:
                oldest = next(iter(_WEB_SEARCH_CACHE), None)
                if oldest is not None:
                    _WEB_SEARCH_CACHE.pop(oldest, None)
            _WEB_SEARCH_CACHE[k] = (time.time() + ttl_sec, val)
    except Exception:
        pass


def _get_user_turns(user_key: str) -> List[Tuple[str, str]]:
    now = time.time()
    with _SMART_AI_LOCK:
        entry = _USER_CHAT_HISTORY.get(user_key)
        if not entry:
            return []
        last_ts, turns = entry
        if now - last_ts > _CHAT_HISTORY_TTL_SEC:
            _USER_CHAT_HISTORY.pop(user_key, None)
            return []
        return list(turns)[-8:]


def _append_user_turn(user_key: str, user_msg: str, bot_msg: str) -> None:
    try:
        now = time.time()
        with _SMART_AI_LOCK:
            expired = [
                k for k, (ts, _) in _USER_CHAT_HISTORY.items() if now - ts > _CHAT_HISTORY_TTL_SEC
            ]
            for k in expired:
                _USER_CHAT_HISTORY.pop(k, None)
            _, hist = _USER_CHAT_HISTORY.get(user_key, (now, []))
            hist = list(hist)
            hist.append((user_msg[:600], bot_msg[:1400]))
            if len(hist) > 10:
                hist = hist[-10:]
            _USER_CHAT_HISTORY[user_key] = (now, hist)
    except Exception:
        pass


def _clear_user_turns(user_key: str) -> None:
    with _SMART_AI_LOCK:
        _USER_CHAT_HISTORY.pop(user_key, None)


def _clean_ai_text(txt: str) -> str:
    s = (txt or "").strip()
    if not s:
        return ""
    low = s.lower().strip()
    if any(marker in low for marker in _BAD_AI_MARKERS):
        return ""
    if (s.startswith('"') and s.endswith('"')) and len(s) > 4:
        try:
            unwrapped = json.loads(s)
            if isinstance(unwrapped, str) and unwrapped.strip():
                s = unwrapped.strip()
        except Exception:
            pass
    # Cắt bỏ phần mở đầu sáo rỗng để vào thẳng ý chính
    s = _VERBOSE_OPENERS_RE.sub("", s).strip()
    # Thu gọn quá nhiều dòng trống liên tiếp cho dễ đọc trên Zalo
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s


def _score_ai_answer(ans: str, prompt: str) -> int:
    s = (ans or "").strip()
    if not s:
        return -1
    score = min(len(s), 450)
    if len(s) >= 35:
        score += 130
    if "\n" in s or "-" in s or "•" in s:
        score += 50
    if len(prompt) >= 25 and len(s) < 20:
        score -= 120
    return score


def _should_auto_search_web(core_q: str) -> Tuple[bool, str]:
    """Tự nhận diện câu hỏi cần tra cứu tin tức, thời sự, sự kiện hoặc thông tin thực tế."""
    p = (core_q or "").strip()
    low = p.lower()
    if len(p) < 3:
        return False, ""

    pure_chat_greetings = ("chào", "hi", "hello", "alo", "ơi", "bot ơi", "mày là ai", "bạn là ai")
    if any(low == g or low.startswith(g + " ") for g in pure_chat_greetings) and len(low) < 25:
        return False, ""

    news_or_live_triggers = (
        "tin tức",
        "báo",
        "thời sự",
        "hôm nay",
        "mới nhất",
        "gần đây",
        "tin mới",
        "sự kiện",
        "giá vàng",
        "giá xăng",
        "tỷ giá",
        "tỉ giá",
        "chứng khoán",
        "bóng đá",
        "tỉ số",
        "tỷ số",
        "lịch thi đấu",
        "kết quả",
        "ai là",
        "là ai",
        "bao nhiêu",
        "khi nào",
        "ở đâu",
        "sự cố",
        "cháy",
        "bão",
        "lũ",
        "chính sách",
        "luật",
        "điểm chuẩn",
        "thi tốt nghiệp",
    )
    if any(kw in low for kw in news_or_live_triggers):
        return True, p

    if re.match(r"^(cho mình hỏi|hỏi chút|tra cứu|tìm hiểu|giải thích về|thông tin về)\b", low):
        cleaned = re.sub(
            r"^(cho mình hỏi|hỏi chút|tra cứu|tìm hiểu|giải thích về|thông tin về)\s+",
            "",
            low,
        ).strip()
        return True, (cleaned or p)

    return False, ""


def _search_google_news_rss(query: str, timeout_sec: float = 5.0) -> List[str]:
    out: List[str] = []
    try:
        q = parse.quote(query)
        url = f"https://news.google.com/rss/search?q={q}&hl=vi&gl=VN&ceid=VN:vi"
        raw = _http_raw_request("GET", url, timeout_sec=timeout_sec)
        if not raw:
            return out
        root = ET.fromstring(raw)
        for item in root.findall(".//item")[:5]:
            title = html.unescape((item.findtext("title") or "").strip())
            pub_date = (item.findtext("pubDate") or "").strip()
            source = html.unescape((item.findtext("source") or "").strip())
            if title:
                meta = " | ".join([x for x in (source, pub_date[:16]) if x])
                out.append(f"- {title}" + (f" ({meta})" if meta else ""))
    except Exception:
        pass
    return out


def _search_duckduckgo_web(query: str, timeout_sec: float = 5.0) -> List[str]:
    out: List[str] = []
    try:
        q = parse.quote(query)
        url = f"https://html.duckduckgo.com/html/?q={q}&kl=vn-vi"
        raw = _http_raw_request(
            "POST",
            "https://html.duckduckgo.com/html/",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            body_bytes=f"q={q}&kl=vn-vi".encode("utf-8"),
            timeout_sec=timeout_sec,
        )
        if not raw:
            raw = _http_raw_request("GET", url, timeout_sec=timeout_sec)
        if not raw:
            return out

        titles = re.findall(r'class="result__a"[^>]*>(.*?)</a>', raw, flags=re.S | re.I)
        snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</(?:a|div)>', raw, flags=re.S | re.I)
        count = min(4, max(len(titles), len(snippets)))
        for idx in range(count):
            t_raw = titles[idx] if idx < len(titles) else ""
            s_raw = snippets[idx] if idx < len(snippets) else ""
            t_clean = html.unescape(re.sub(r"<[^>]+>", " ", t_raw))
            s_clean = html.unescape(re.sub(r"<[^>]+>", " ", s_raw))
            t_clean = " ".join(t_clean.split())
            s_clean = " ".join(s_clean.split())
            if t_clean or s_clean:
                out.append(f"- {t_clean}: {s_clean}".strip(": "))
    except Exception:
        pass
    return out


def _search_wikipedia_vi(query: str, timeout_sec: float = 4.5) -> Optional[str]:
    try:
        q = parse.quote(query)
        url = f"https://vi.wikipedia.org/api/rest_v1/page/summary/{q}"
        raw = _http_raw_request("GET", url, timeout_sec=timeout_sec)
        if not raw:
            return None
        data = json.loads(raw)
        extract = (data.get("extract") or "").strip()
        title = (data.get("title") or "").strip()
        if extract and len(extract) >= 25:
            return f"- [Wikipedia] {title}: {extract[:550]}"
    except Exception:
        pass
    return None


def _fetch_web_grounding(core_q: str) -> str:
    need_web, search_q = _should_auto_search_web(core_q)
    if not need_web or not search_q:
        return ""

    cache_k = f"web:{search_q.lower()[:120]}"
    cached = _web_cache_get(cache_k)
    if cached is not None:
        return cached

    collected: List[str] = []
    lock = threading.Lock()

    def _run_news():
        items = _search_google_news_rss(search_q, timeout_sec=5.0)
        if items:
            with lock:
                collected.extend(items[:4])

    def _run_ddg():
        items = _search_duckduckgo_web(search_q, timeout_sec=5.0)
        if items:
            with lock:
                collected.extend(items[:3])

    def _run_wiki():
        w = _search_wikipedia_vi(search_q, timeout_sec=4.5)
        if w:
            with lock:
                collected.append(w)

    threads = [
        threading.Thread(target=_run_news, daemon=True),
        threading.Thread(target=_run_ddg, daemon=True),
        threading.Thread(target=_run_wiki, daemon=True),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.2)

    unique_lines: List[str] = []
    seen = set()
    for line in collected:
        norm = re.sub(r"\W+", "", line.lower())[:80]
        if norm and norm not in seen:
            seen.add(norm)
            unique_lines.append(line)

    result_block = "\n".join(unique_lines[:7])
    _web_cache_set(cache_k, result_block, ttl_sec=240.0)
    return result_block


def _extract_weather_city_if_any(prompt: str) -> Optional[str]:
    raw = " ".join((prompt or "").strip().split())
    low = raw.lower()
    weather_terms = (
        "thời tiết", "nhiệt độ", "bao nhiêu độ", "mưa không",
        "có mưa", "dự báo thời tiết",
    )
    if not any(term in low for term in weather_terms):
        return None

    patterns = (
        r"(?:thời tiết|dự báo thời tiết|nhiệt độ)\s+(?:ở|tại)\s+(.+?)(?:\s+(?:hôm nay|ngày mai|tuần này|7 ngày tới))?$",
        r"(?:thời tiết|dự báo thời tiết|nhiệt độ)\s+(.+?)(?:\s+(?:hôm nay|ngày mai|tuần này|7 ngày tới))?$",
        r"(?:ở|tại)\s+(.+?)\s+(?:hôm nay|ngày mai|bây giờ|hiện tại).*(?:thời tiết|mưa|nhiệt độ)",
    )
    for pattern in patterns:
        match = re.search(pattern, low, flags=re.I)
        if match:
            city = match.group(1).strip(" ,.-")
            if city and city not in ("hôm nay", "ngày mai", "bây giờ"):
                return city

    known = (
        "hà nội", "ha noi", "hanoi", "hồ chí minh", "ho chi minh",
        "sài gòn", "sai gon", "đà nẵng", "da nang", "hải phòng",
        "cần thơ", "huế", "nha trang", "đà lạt", "biên hòa",
    )
    for city in known:
        if city in low:
            return city
    return None


def _build_flat_context(
    core_question: str,
    turns: List[Tuple[str, str]],
    web_info: str = "",
) -> str:
    parts: List[str] = []
    now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    parts.append(f"Thời điểm hiện tại: {now_str}")
    if web_info:
        parts.append(f"[DỮ LIỆU TRA CỨU TỪ WEB]\n{web_info}")
    if turns:
        parts.append("Ngữ cảnh cuộc trò chuyện trước đó:")
        for u_txt, b_txt in turns:
            parts.append(f"Người dùng: {u_txt}")
            parts.append(f"Trợ lý: {b_txt}")
    parts.append(f"\nÝ chính câu hỏi: {core_question}")
    parts.append("Yêu cầu trả lời: Nêu thẳng ý chính trước, giải thích ngắn gọn/dễ hiểu, không vòng vo.")
    return "\n\n".join(parts)


def _try_gemini_api(
    api_key: str,
    model: str,
    enriched_prompt: str,
    turns: List[Tuple[str, str]],
    timeout_sec: float,
) -> Optional[str]:
    if not api_key:
        return None
    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{parse.quote(model)}:generateContent?key={parse.quote(api_key)}"
    )
    contents: List[dict] = []
    for u_txt, b_txt in turns:
        contents.append({"role": "user", "parts": [{"text": u_txt}]})
        contents.append({"role": "model", "parts": [{"text": b_txt}]})
    contents.append({"role": "user", "parts": [{"text": enriched_prompt}]})

    payload = {
        "systemInstruction": {"parts": [{"text": _SMART_AI_SYSTEM}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.55, "maxOutputTokens": 2400},
    }
    raw = _http_raw_request(
        "POST",
        endpoint,
        headers={"Content-Type": "application/json"},
        body_bytes=json.dumps(payload).encode("utf-8"),
        timeout_sec=timeout_sec,
    )
    if not raw:
        return None
    data = json.loads(raw)
    candidates = data.get("candidates") or []
    if candidates and isinstance(candidates[0], dict):
        parts = (candidates[0].get("content") or {}).get("parts") or []
        texts = [
            p.get("text", "").strip()
            for p in parts
            if isinstance(p, dict) and isinstance(p.get("text"), str) and p.get("text").strip()
        ]
        return _clean_ai_text("\n".join(texts))
    return None


def _try_openai_api(
    api_key: str,
    api_url: str,
    model: str,
    enriched_prompt: str,
    turns: List[Tuple[str, str]],
    timeout_sec: float,
) -> Optional[str]:
    if not api_key or not api_url:
        return None
    msgs: List[Dict[str, str]] = [{"role": "system", "content": _SMART_AI_SYSTEM}]
    for u_txt, b_txt in turns:
        msgs.append({"role": "user", "content": u_txt})
        msgs.append({"role": "assistant", "content": b_txt})
    msgs.append({"role": "user", "content": enriched_prompt})

    payload = {
        "model": model,
        "messages": msgs,
        "temperature": 0.55,
        "max_tokens": 2400,
    }
    raw = _http_raw_request(
        "POST",
        api_url,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        body_bytes=json.dumps(payload).encode("utf-8"),
        timeout_sec=timeout_sec,
    )
    if not raw:
        return None
    data = json.loads(raw)
    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        return _clean_ai_text(((choices[0].get("message") or {}).get("content") or ""))
    return None


def _try_pollinations_text(
    core_question: str,
    turns: List[Tuple[str, str]],
    model: str,
    timeout_sec: float,
    web_info: str = "",
) -> Optional[str]:
    enriched = _build_flat_context(core_question, turns, web_info=web_info)
    msgs: List[Dict[str, str]] = [
        {"role": "system", "content": _SMART_AI_SYSTEM},
        {"role": "user", "content": enriched},
    ]

    try:
        post_payload = {
            "model": model,
            "messages": msgs,
            "temperature": 0.55,
            "private": True,
        }
        raw_post = _http_raw_request(
            "POST",
            "https://text.pollinations.ai/",
            headers={"Content-Type": "application/json"},
            body_bytes=json.dumps(post_payload).encode("utf-8"),
            timeout_sec=timeout_sec,
        )
        cleaned_post = _clean_ai_text(raw_post or "")
        if cleaned_post:
            return cleaned_post
    except Exception:
        pass

    q = parse.quote(f"{_SMART_AI_SYSTEM}\n\n{enriched}"[:1800])
    url = f"https://text.pollinations.ai/{q}?model={parse.quote(model)}"
    raw_get = _http_raw_request("GET", url, timeout_sec=timeout_sec)
    if not raw_get:
        return None
    return _clean_ai_text(raw_get)


def _try_duckduckgo_instant(query_text: str, timeout_sec: float) -> Optional[str]:
    q = parse.quote(query_text)
    url = f"https://api.duckduckgo.com/?q={q}&format=json&no_html=1&skip_disambig=1"
    raw = _http_raw_request("GET", url, timeout_sec=timeout_sec)
    if not raw:
        return None
    data = json.loads(raw)
    for key in ("AbstractText", "Answer"):
        val = (data.get(key) or "").strip()
        if val:
            return _clean_ai_text(val)
    return None


def ask_free_ai(prompt: str, user_id: str = "default") -> str:
    clean_prompt = " ".join((prompt or "").strip().split())
    uid_key = str(user_id or "default")

    if not clean_prompt:
        return (
            "🤖 Nhắn thẳng câu hỏi sau /ai đi bạn — hỏi tin tức, giải bài tập, viết code hay "
            "giải thích ý chính mình đều trả lời ngắn gọn, dễ hiểu."
        )

    if clean_prompt.lower() in ("reset", "clear", "xoa lich su", "xóa lịch sử", "new", "mới"):
        _clear_user_turns(uid_key)
        return "🧹 Đã làm mới mạch trò chuyện. Bạn muốn hỏi ý chính nào tiếp?"

    core_question = _distill_core_question(clean_prompt)

    weather_city = _extract_weather_city_if_any(core_question)
    if weather_city:
        w_res = get_city_weather(weather_city)
        if not w_res.startswith("⚠️🌤️") and not w_res.startswith("❌🌤️"):
            _append_user_turn(uid_key, core_question, w_res[:500])
            return w_res

    turns = _get_user_turns(uid_key)
    web_info = _fetch_web_grounding(core_question)
    enriched_prompt = _build_flat_context(core_question, turns, web_info=web_info)

    cache_key = f"{uid_key}:{core_question.lower()}" if (not turns and not web_info) else ""
    if cache_key:
        cached = _smart_cache_get(cache_key)
        if cached:
            return cached

    per_req_timeout = max(7.0, min(AI_TIMEOUT_SEC, 16.0))
    custom_url = (os.getenv("AI_API_URL") or AI_API_URL or "").strip()
    custom_model = (os.getenv("AI_MODEL") or AI_MODEL or "").strip()
    any_key = (
        os.getenv("GEMINI_API_KEY")
        or os.getenv("AI_API_KEY")
        or GEMINI_API_KEY
        or AI_API_KEY
        or ""
    ).strip()

    runners = []
    if custom_url and any_key:
        m_name = custom_model or "gpt-4o-mini"
        runners.append(
            lambda: _try_openai_api(any_key, custom_url, m_name, enriched_prompt, turns, per_req_timeout)
        )

    if any_key and not custom_url:
        for m in ([custom_model] if custom_model else []) + ["gemini-2.5-flash", "gemini-2.0-flash"]:
            if m:
                runners.append(
                    lambda gm=m: _try_gemini_api(any_key, gm, enriched_prompt, turns, per_req_timeout)
                )

    runners.append(
        lambda: _try_pollinations_text(core_question, turns, "openai", per_req_timeout, web_info=web_info)
    )
    runners.append(
        lambda: _try_pollinations_text(core_question, turns, "openai-fast", per_req_timeout, web_info=web_info)
    )
    if web_info:
        runners.append(lambda: f"📌 Ý chính từ nguồn web:\n{web_info}")
    runners.append(lambda: _try_duckduckgo_instant(core_question, min(4.5, per_req_timeout)))

    candidates_found: List[Tuple[int, str]] = []
    good_enough = threading.Event()
    all_done = threading.Event()
    pending = [len(runners)]
    lock = threading.Lock()

    def _worker(fn):
        try:
            res = fn()
            if res and len(res.strip()) >= 2:
                txt = res.strip()
                sc = _score_ai_answer(txt, core_question)
                with lock:
                    candidates_found.append((sc, txt))
                    if sc >= 170:
                        good_enough.set()
        except Exception:
            pass
        finally:
            with lock:
                pending[0] -= 1
                if pending[0] <= 0:
                    good_enough.set()
                    all_done.set()

    for fn in runners:
        threading.Thread(target=_worker, args=(fn,), daemon=True).start()

    if good_enough.wait(timeout=per_req_timeout):
        all_done.wait(timeout=1.2)

    best_ans = ""
    with lock:
        if candidates_found:
            candidates_found.sort(key=lambda item: item[0], reverse=True)
            best_ans = candidates_found[0][1]

    if not best_ans:
        for m_fallback in ("openai", "openai-fast"):
            try:
                fb = _try_pollinations_text(core_question, turns, m_fallback, 8.0, web_info=web_info)
                if fb and len(fb.strip()) >= 2:
                    best_ans = fb.strip()
                    break
            except Exception:
                pass

    if best_ans:
        if len(best_ans) > 5000:
            best_ans = best_ans[:5000].rstrip() + "\n...(còn tiếp, nhắn 'viết tiếp' nếu cần)"
        _append_user_turn(uid_key, core_question, best_ans)
        if cache_key:
            _smart_cache_set(cache_key, best_ans)
        return best_ans

    fallback_reply = (
        f"Mình chưa lấy được phản hồi cho ý: \"{core_question[:180]}\". "
        f"Bạn gửi lại giúp mình nhé."
    )
    return fallback_reply


def get_city_weather(city_query: str) -> str:
    """Lấy thời tiết hiện tại, dự báo theo giờ và dự báo 7 ngày từ Open-Meteo."""
    city = (city_query or "").strip(" ,.-")
    if not city:
        return (
            "🌤️ Bạn muốn xem thời tiết ở đâu?\n"
            "Ví dụ: /thoitiet Hà Nội\n"
            "Có thể nhập tên thành phố hoặc tỉnh."
        )

    def fmt(value, suffix="", digits=0):
        if value is None:
            return "—"
        try:
            number = float(value)
            return f"{number:.{digits}f}{suffix}"
        except (TypeError, ValueError):
            return f"{value}{suffix}"

    def weather_desc(code):
        try:
            return WEATHER_CODE_MAP.get(int(code), "Chưa xác định")
        except (TypeError, ValueError):
            return "Chưa xác định"

    try:
        geo_url = (
            "https://geocoding-api.open-meteo.com/v1/search?"
            + parse.urlencode({
                "name": city, "count": 5, "language": "vi", "format": "json"
            })
        )
        geo_raw = _http_raw_request("GET", geo_url, timeout_sec=10.0)
        if not geo_raw:
            return "⚠️ Hiện chưa kết nối được máy chủ định vị thời tiết. Bạn thử lại sau nhé."

        results = (json.loads(geo_raw).get("results") or [])
        if not results:
            return (
                f"🔎 Mình chưa tìm thấy địa điểm “{city}”. "
                "Bạn thử ghi rõ tên tỉnh/thành phố hoặc thêm quốc gia nhé."
            )

        place = next(
            (item for item in results if (item.get("country_code") or "").upper() == "VN"),
            results[0],
        )
        lat, lon = place.get("latitude"), place.get("longitude")
        if lat is None or lon is None:
            return "⚠️ Địa điểm tìm được thiếu tọa độ nên chưa thể lấy dự báo."

        place_name = place.get("name") or city
        admin1 = place.get("admin1") or ""
        country = place.get("country") or ""
        location_str = ", ".join(x for x in (place_name, admin1, country) if x)

        params = {
            "latitude": lat,
            "longitude": lon,
            "timezone": "auto",
            "forecast_days": 7,
            "temperature_unit": "celsius",
            "wind_speed_unit": "kmh",
            "precipitation_unit": "mm",
            "current": (
                "temperature_2m,relative_humidity_2m,apparent_temperature,"
                "is_day,precipitation,rain,showers,snowfall,weather_code,"
                "cloud_cover,pressure_msl,surface_pressure,wind_speed_10m,"
                "wind_direction_10m,wind_gusts_10m"
            ),
            "hourly": (
                "temperature_2m,apparent_temperature,precipitation_probability,"
                "precipitation,rain,showers,weather_code,cloud_cover,"
                "wind_speed_10m,uv_index"
            ),
            "daily": (
                "weather_code,temperature_2m_max,temperature_2m_min,"
                "apparent_temperature_max,apparent_temperature_min,"
                "sunrise,sunset,daylight_duration,sunshine_duration,"
                "uv_index_max,precipitation_sum,rain_sum,precipitation_probability_max,"
                "wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant"
            ),
        }
        weather_url = "https://api.open-meteo.com/v1/forecast?" + parse.urlencode(params)
        w_raw = _http_raw_request("GET", weather_url, timeout_sec=12.0)
        if not w_raw:
            return "⚠️ Đã tìm thấy địa điểm nhưng máy chủ dự báo chưa phản hồi. Bạn thử lại sau nhé."

        data = json.loads(w_raw)
        current = data.get("current") or {}
        hourly = data.get("hourly") or {}
        daily = data.get("daily") or {}
        hourly_times = hourly.get("time") or []
        daily_times = daily.get("time") or []

        temp = current.get("temperature_2m")
        feels = current.get("apparent_temperature")
        humidity = current.get("relative_humidity_2m")
        wind = current.get("wind_speed_10m")
        gust = current.get("wind_gusts_10m")
        direction = current.get("wind_direction_10m")
        pressure = current.get("pressure_msl")
        cloud = current.get("cloud_cover")
        precip = current.get("precipitation")
        desc = weather_desc(current.get("weather_code"))
        obs_time = current.get("time") or "Không rõ"

        next_hours = []
        try:
            now_local = datetime.datetime.fromisoformat(obs_time)
            for idx, stamp in enumerate(hourly_times):
                if datetime.datetime.fromisoformat(stamp) >= now_local and len(next_hours) < 6:
                    next_hours.append(idx)
        except Exception:
            next_hours = list(range(min(6, len(hourly_times))))

        lines = [
            "🌤️ THỜI TIẾT CHI TIẾT",
            f"📍 {location_str}",
            f"🕒 Cập nhật: {obs_time.replace('T', ' ')} (giờ địa phương)",
            "",
            "━━ HIỆN TẠI ━━",
            f"🌡️ {fmt(temp, '°C')} · Cảm giác như {fmt(feels, '°C')}",
            f"⛅ {desc}",
            f"💧 Độ ẩm: {fmt(humidity, '%')} · Mây: {fmt(cloud, '%')}",
            f"🌧️ Lượng mưa lúc cập nhật: {fmt(precip, ' mm', 1)}",
            f"💨 Gió: {fmt(wind, ' km/h')} · Giật: {fmt(gust, ' km/h')}",
            f"🧭 Hướng gió: {fmt(direction, '°')} · Áp suất: {fmt(pressure, ' hPa')}",
        ]

        if next_hours:
            lines.extend(["", "━━ VÀI GIỜ TỚI ━━"])
            for idx in next_hours:
                stamp = hourly_times[idx]
                hour = stamp[11:16] if len(stamp) >= 16 else stamp
                def hval(key):
                    values = hourly.get(key) or []
                    return values[idx] if idx < len(values) else None
                lines.append(
                    f"• {hour}: {fmt(hval('temperature_2m'), '°C')} · "
                    f"{weather_desc(hval('weather_code'))} · "
                    f"Khả năng mưa {fmt(hval('precipitation_probability'), '%')} · "
                    f"{fmt(hval('precipitation'), ' mm', 1)} · "
                    f"gió {fmt(hval('wind_speed_10m'), ' km/h')}"
                )

        if daily_times:
            lines.extend(["", "━━ DỰ BÁO 7 NGÀY ━━"])
            for idx, day in enumerate(daily_times[:7]):
                def dval(key):
                    values = daily.get(key) or []
                    return values[idx] if idx < len(values) else None
                try:
                    date_label = datetime.date.fromisoformat(day).strftime("%d/%m")
                except Exception:
                    date_label = day
                lines.append(
                    f"• {date_label}: {weather_desc(dval('weather_code'))}; "
                    f"{fmt(dval('temperature_2m_min'), '°')}–"
                    f"{fmt(dval('temperature_2m_max'), '°')}C; "
                    f"mưa tối đa {fmt(dval('precipitation_probability_max'), '%')}; "
                    f"lượng mưa {fmt(dval('precipitation_sum'), ' mm', 1)}"
                )
                if idx == 0:
                    sunrise, sunset = dval("sunrise"), dval("sunset")
                    if sunrise and sunset:
                        lines.append(f"  🌅 Bình minh {sunrise[-5:]} · Hoàng hôn {sunset[-5:]}")
                    lines.append(
                        f"  ☀️ UV cao nhất: {fmt(dval('uv_index_max'))} · "
                        f"Gió mạnh nhất: {fmt(dval('wind_speed_10m_max'), ' km/h')}"
                    )

        tips = []
        try:
            if precip is not None and float(precip) > 0:
                tips.append("Đang có mưa/giáng thủy; nếu ra ngoài nên chuẩn bị áo mưa.")
            if humidity is not None and float(humidity) >= 85:
                tips.append("Độ ẩm khá cao, cảm giác có thể oi và bí.")
            if wind is not None and float(wind) >= 35:
                tips.append("Gió đang mạnh; chú ý khi đi xe hoặc hoạt động ngoài trời.")
            if temp is not None and float(temp) >= 35:
                tips.append("Trời nóng; nên uống đủ nước và hạn chế ở ngoài nắng lâu.")
            if temp is not None and float(temp) <= 10:
                tips.append("Trời lạnh; nên giữ ấm khi ra ngoài.")
            uv_values = hourly.get("uv_index") or []
            if next_hours and next_hours[0] < len(uv_values):
                if uv_values[next_hours[0]] is not None and float(uv_values[next_hours[0]]) >= 6:
                    tips.append("Chỉ số UV cao; nên che chắn khi ở ngoài trời.")
        except Exception:
            pass

        if tips:
            lines.extend(["", "💡 GỢI Ý"])
            lines.extend(f"• {tip}" for tip in tips)

        lines.extend(["", "Nguồn dữ liệu: Open-Meteo · Dự báo có thể thay đổi theo thực tế."])
        return "\n".join(lines)[:4900]

    except Exception as e:
        print(f"[WEATHER_ERROR] {type(e).__name__}: {e}", flush=True)
        return (
            f"⚠️ Chưa thể lấy thời tiết cho “{city}” lúc này. "
            "Bạn kiểm tra kết nối mạng rồi thử lại nhé."
        )


# ==========================================
# QUẢN LÝ TIẾN TRÌNH NỀN (python3 vip.py <so> <time>)
# ==========================================
class ProcessManager:
    def __init__(self):
        self._lock = threading.Lock()
        self.running: Dict[Tuple[str, str], dict] = {}

    def _cleanup_finished_locked(self) -> None:
        finished_keys = [
            k for k, info in self.running.items() if info["proc"].poll() is not None
        ]
        for k in finished_keys:
            del self.running[k]

    def start_job(self, user_id: str, phone: str, duration: str, is_admin: bool = False) -> Tuple[bool, str]:
        with self._lock:
            self._cleanup_finished_locked()
            masked = mask_phone(phone)
            job_key = (user_id, phone)

            if job_key in self.running:
                return (
                    False,
                    f"⚡⚠️ [DUPLICATE_JOB // ACTIVE_NODE]\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ TARGET  : {masked}\n"
                    f"║  ◈ TIME    : {self.running[job_key]['time']}\n"
                    f"╚════════════════════════════════════╝\n"
                    f"[DUPLICATE_JOB] SỐ {masked} ĐANG DC PHÁ RỒI. GÕ /stop {phone} ĐỂ DÙNG PHÁ TRƯỚC.",
                )

            if not is_admin:
                user_jobs = sum(1 for (uid, _) in self.running if uid == user_id)
                if user_jobs >= MAX_JOBS_PER_USER:
                    return (
                        False,
                        f"🛡️⚠️ [QUOTA_EXCEEDED // ANTI_FLOOD]\n"
                        f"◈ BẠN ĐANG CHẠY TỐI ĐA {MAX_JOBS_PER_USER} TIẾN TRÌNH. DÙNG /stop <SỐ> ĐỂ NGẮT BỚT TRƯỚC.",
                    )
                if len(self.running) >= MAX_TOTAL_JOBS:
                    return (
                        False,
                        f"🛡️⚠️ [SYSTEM_SATURATED // OVERLOAD_GUARD]\n"
                        f"◈ HỆ THỐNG ĐANG ĐẠT NGƯỠNG {MAX_TOTAL_JOBS} TIẾN TRÌNH ĐỂ CHỐNG SẬP. THỬ LẠI SAU ÍT PHÚT.",
                    )

            try:
                proc = subprocess.Popen(
                    [sys.executable, VIP_SCRIPT_PATH, phone, str(duration)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except Exception as e:
                return False, f"[SPAWN_FAIL] LỖI CHỜ ADMIN FIXX: {e}".upper()

            self.running[job_key] = {
                "proc": proc,
                "phone": phone,
                "masked": masked,
                "time": str(duration),
                "started_at": time.time(),
            }
            return True, (
                f"⚡☢️ [EXEC_SUCCESS // CYBER_STRIKE] ☢️⚡\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ TARGET  : {masked}\n"
                f"║  ◈ TIME    : {duration}\n"
                f"║  ◈ PID     : {proc.pid}\n"
                f"║  ◈ PAYLOAD : PYTHON3 {VIP_SCRIPT_PATH.upper()} {masked} {duration}\n"
                f"║  ◈ STATUS  : RUNNING_BACKGROUND\n"
                f"╚════════════════════════════════════╝\n"
                f"⚡ [EXEC_SUCCESS] ĐÃ PHÁ NÁT SỐ"
            )

    def stop_user_phone(self, user_id: str, phone: str) -> Tuple[bool, str]:
        with self._lock:
            self._cleanup_finished_locked()
            masked = mask_phone(phone)
            job_key = (user_id, phone)
            info = self.running.get(job_key)
            if not info:
                return (
                    False,
                    f"☠️⚠️ [NO_TARGET // NOT_FOUND]\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ TARGET  : {masked}\n"
                    f"║  ◈ OWNER   : {user_id}\n"
                    f"╚════════════════════════════════════╝\n"
                    f"[NO_TARGET] KHÔNG CÓ SỐ NÀO CỦA BẠN ĐANG CHẠY {masked}. CHỈ CHỦ NÀO ĐAG PHÁ ĐƯỢC DỪNG SỐ ĐÓ.",
                )

            proc = info["proc"]
            elapsed = int(time.time() - info.get("started_at", time.time()))
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            del self.running[job_key]
            return True, (
                f"☠️⚡ [KILL_SUCCESS // TARGET_TERMINATED]\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ TARGET  : {masked}\n"
                f"║  ◈ TIME    : {info['time']} (ĐÃ CHẠY ~{elapsed}S)\n"
                f"║  ◈ PID     : {proc.pid}\n"
                f"╚════════════════════════════════════╝\n"
                f"☠️ [KILL_SUCCESS] ĐÃ HỦY PHÁ SỐ {masked} CỦA BẠN."
            )

    def stop_all(self) -> int:
        with self._lock:
            stopped_count = 0
            for _, info in list(self.running.items()):
                proc = info["proc"]
                if proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=2)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass
                    stopped_count += 1
            self.running.clear()
            return stopped_count


# ==========================================
# CORE XỬ LÝ LỆNH BOT HACKER
# ==========================================
class ZaloBotCore:
    def __init__(self, notify_admin_cb=None):
        self.data = load_data()
        self.key_mgr = DailyKeyManager(KEY_SECRET)
        self.proc_mgr = ProcessManager()
        self.anti_spam = AntiSpamGuard()
        self.bot_active: bool = True
        self.verified_users: Dict[str, str] = {}
        self.notify_admin_cb = notify_admin_cb

        self._watcher_thread = threading.Thread(target=self._watch_daily_key, daemon=True)
        self._watcher_thread.start()

    def _watch_daily_key(self) -> None:
        while True:
            self.key_mgr.refresh_if_needed(force_log=False)
            time.sleep(15)

    def get_all_admin_ids(self) -> List[str]:
        all_admins = list(ADMIN_IDS)
        for aid in self.data.get("admin", []):
            if aid not in all_admins:
                all_admins.append(str(aid))
        return all_admins

    def is_admin(self, user_id: str) -> bool:
        uid = str(user_id)
        return uid in ADMIN_IDS or uid in self.data.get("admin", [])

    def is_root_admin(self, user_id: str) -> bool:
        return str(user_id) in ADMIN_IDS

    def is_banned(self, user_id: str) -> bool:
        return str(user_id) in self.data["ban"]

    def is_vip(self, user_id: str) -> bool:
        return str(user_id) in self.data["vip"]

    def has_valid_key_today(self, user_id: str) -> bool:
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        return self.verified_users.get(str(user_id)) == today

    def can_run_without_key(self, user_id: str) -> bool:
        return self.is_admin(user_id) or self.is_vip(user_id) or self.has_valid_key_today(user_id)

    @staticmethod
    def roast_unauthorized(uid: str, cmd: str) -> str:
        return (
            f"💀⚡ [ACCESS_DENIED // INTRUSION_DETECTED] ⚡💀\n"
            f"╔════════════════════════════════════╗\n"
            f"║  ◈ TARGET ID : {uid}\n"
            f"║  ◈ COMMAND   : {cmd.upper()}\n"
            f"║  ◈ SECURITY  : ROOT_SHIELD_ACTIVE\n"
            f"╚════════════════════════════════════╝\n"
            f"🔥 MÀY LÀ CÁI THÁ GÌ MÀ ĐÒI ĐỤNG VÀO LỆNH CỦA ADMIN {BOT_NAME}? BỚT NGÁO LẠI, QUAY VỀ ĐÚNG PHẬN QUYỀN CỦA MÀY ĐI!"
        )

    @staticmethod
    def menu_text() -> str:
        return (
            f"☢️🔥 [ CYBER_TERMINAL // {BOT_NAME} ] 🔥☢️\n"
            "╔════════════════════════════════════╗\n"
            "║  ⚡ ROOT SYSTEM ONLINE // v3.0.7 ⚡  ║\n"
            "║  🛡️ ANTI-SPAM & SHIELD : ENABLED  ║\n"
            "╚════════════════════════════════════╝\n"
            "🟣 ▸ [ USER_EXPLOIT_COMMANDS ]:\n"
            "  🟢 /lenh (HOẶC ?lenh) ──▶ MỞ BẢNG LỆNH\n"
            "  🟡 /gui <SỐ> <TIME> ───▶ PHÁ SỐ SMS\n"
            "  🟡 /sms <SỐ> <TIME> ───▶ PHÁ SỐ SMS\n"
            "  🔴 /stop <SỐ> ──────────▶ NGẮT PHÁ SỐ\n"
            "  🔵 /vip ────────────────▶ CHECK VIP\n"
            "  🟣 /laykey ─────────────▶ LẤY KEY (GỬI ADMIN)\n"
            "  🟢 /key <MÃ_KEY> ───────▶ KÍCH HOẠT KEY\n"
            "  🔵 /id ─────────────────▶ LẤY ZALO ID\n"
            "  🤖 /ai <NỘI DUNG> ──────▶ CHAT AI FREE NO KEY\n"
            "  🌤️ /thoitiet <TP> ──────▶ XEM THỜI TIẾT & GIỜ\n"
            "  📩 /admin <NỘI DUNG> ───▶ BÁO CÁO / HỖ TRỢ ADMIN\n\n"
            "🔴 ▸ [ ADMIN_ROOT_COMMANDS ]:\n"
            "  ☠️ /stop ───────────────▶ DỪNG HẾT MÕI LỆNH SMS\n"
            "  🔨 /ban <ID> ──────────▶ KHÓA MÕM USER\n"
            "  🔓 /unban <ID> ────────▶ MỞ KHÓA MÕM USER\n"
            "  👑 /vip <ID> ──────────▶ CẤP QUYỀN VIP CHO USER SẼ DÙNG KHÔNG CẦN KEY\n"
            "  🛡️ /admin <ID> ────────▶ CẤP ADMIN PHỤ\n"
            "  📉 /unadmin <ID> ──────▶ TƯỚC ADMIN PHỤ\n"
            "  🔑 /xemkey ────────────▶ XEM THÔNG TIN KEY VÀ NGƯỜI LẤY KEY\n"
            "  💤 /off ───────────────▶ BẢO TRÌ (OFF)\n"
            "  ⚡ /on ────────────────▶ KÍCH HOẠT (ON)\n"
            "╚════════════════════════════════════╝"
        )

    def handle_message(self, user_id: str, content: str) -> Optional[str]:
        uid = str(user_id).strip()
        text = (content or "").strip()
        if not text:
            return None

        # Không phải lệnh (/ hoặc ?) -> bot im lặng tuyệt đối, không trả lời
        if not (text.startswith("/") or text.startswith("?")):
            return None

        if text.startswith("?"):
            text = "/" + text[1:]

        parts = text.split()
        cmd = parts[0].lower()
        args = parts[1:]

        # 0. Chống spam / phá rối hệ thống (Admin miễn khóa)
        if not self.is_admin(uid):
            allowed, spam_msg = self.anti_spam.check(uid)
            if not allowed:
                return spam_msg

        # 1. Kiểm tra BAN (Admin không bị ban)
        if not self.is_admin(uid) and self.is_banned(uid):
            return (
                f"🚫⚡ [BANNED_ENTITY // BLACKLIST]\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ TARGET ID : {uid}\n"
                f"║  ◈ STATUS    : PERMANENT_BAN\n"
                f"╚════════════════════════════════════╝\n"
                f"◈ ID {uid} ĐÃ BỊ ĐƯA VÀO BLACKLIST. CÚT KHỎI HỆ THỐNG NGAY!"
            )

        # 2. Chặn & chửi thẳng mặt nếu non-admin cố tình dùng lệnh Admin hoặc /stop tổng
        # Lưu ý: /admin <nội dung hỗ trợ> cho non-admin được xử lý ở phần lệnh hỗ trợ bên dưới
        admin_only_cmds = {"/ban", "/unban", "/unadmin", "/off", "/on", "/xemkey"}
        is_admin_vip_grant = (cmd == "/vip" and len(args) >= 1)
        is_admin_stop_all = (cmd == "/stop" and len(args) == 0)
        is_admin_grant_cmd = (cmd == "/admin" and len(args) == 1 and self.is_admin(uid))

        if not self.is_admin(uid) and (
            cmd in admin_only_cmds or is_admin_vip_grant or is_admin_stop_all
        ):
            return self.roast_unauthorized(uid, cmd)

        # 3. Thực thi nhóm lệnh ADMIN
        if self.is_admin(uid):
            if cmd == "/xemkey":
                today_key = self.key_mgr.get_key()
                recent = self.key_mgr.key_requests[-10:]
                if not recent:
                    log_lines = "  • CHƯA CÓ USER NÀO XIN KEY HÔM NAY."
                else:
                    log_lines = "\n".join(
                        f"  • ID: {r['user_id']} | LÚC: {r['time']}" for r in recent
                    )
                return (
                    f"🔑🛡️ [ADMIN_KEY_VAULT // {self.key_mgr.current_date}] 🛡️🔑\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ KEY HÔM NAY : {today_key}\n"
                    f"╚════════════════════════════════════╝\n"
                    f"◈ DANH SÁCH USER ĐÃ XIN KEY (GẦN NHẤT):\n{log_lines}"
                )

            if cmd == "/off":
                self.bot_active = False
                return (
                    f"⏸️💤 [SYSTEM_STANDBY // OFF]\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ MODE      : MAINTENANCE_OFF\n"
                    f"║  ◈ EXEC_JOB  : BLOCKED\n"
                    f"╚════════════════════════════════════╝\n"
                    f"◈ BOT ĐÃ CHUYỂN SANG CHẾ ĐỘ OFF ĐG BẢO TRÌ QUAY LẠI SAU."
                )

            if cmd == "/on":
                self.bot_active = True
                return (
                    f"⚡🟢 [SYSTEM_ONLINE // ON]\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ MODE      : ACTIVE_ROOT\n"
                    f"║  ◈ EXEC_JOB  : READY\n"
                    f"╚════════════════════════════════════╝\n"
                    f"◈ BOT ĐÃ BẬT BẢO TRÌ XONG TOÀN BỘ LỆNH SẴN SÀNG HOẠT ĐỘNG."
                )

            if is_admin_stop_all:
                count = self.proc_mgr.stop_all()
                return (
                    f"☠️🔥 [ROOT_KILL_ALL // PURGE]\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ KILLED    : {count} PROCESS\n"
                    f"║  ◈ AUTHORITY : ROOT_ADMIN\n"
                    f"╚════════════════════════════════════╝\n"
                    f"◈ ADMIN ĐÃ DỪNG HẾT TOÀN LỆNH SMS ({count} [-_-])."
                )

            if cmd == "/ban":
                if len(args) < 1:
                    return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /ban <ID>"
                target_id = args[0].strip()
                if self.is_root_admin(target_id):
                    return "❌ [FORBIDDEN] KHÔNG THỂ BAN ADMIN."
                if target_id not in self.data["ban"]:
                    self.data["ban"].append(target_id)
                    save_data(self.data)
                return (
                    f"🔨🚫 [BANNED // TARGET_LOCKED]\n"
                    f"◈ ID {target_id} ĐÃ VÀO BLACKLIST.\n"
                    f"🔨 [BANNED] ĐÃ KHÓA MÕM USER: {target_id}"
                )

            if cmd == "/unban":
                if len(args) < 1:
                    return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /unban <ID>"
                target_id = args[0].strip()
                if target_id in self.data["ban"]:
                    self.data["ban"].remove(target_id)
                    save_data(self.data)
                return (
                    f"🔓🟢 [UNBANNED // ACCESS_RESTORED]\n"
                    f"🔓 [UNBANNED] ĐÃ MỞ KHÓA CHO USER: {target_id}"
                )

            if is_admin_vip_grant:
                target_id = args[0].strip()
                if target_id not in self.data["vip"]:
                    self.data["vip"].append(target_id)
                    save_data(self.data)
                return (
                    f"👑⚡ [VIP_GRANTED // PRIVILEGE_UP]\n"
                    f"👑 [VIP_GRANTED] ĐÃ TRAO QUYỀN VIP CHO USER: {target_id} (CHẠY LỆNH ĐÉO CẦN KEY)."
                )

            if is_admin_grant_cmd:
                target_id = args[0].strip()
                if target_id not in self.data["admin"] and not self.is_root_admin(target_id):
                    self.data["admin"].append(target_id)
                    save_data(self.data)
                return (
                    f"🛡️⚡ [ADMIN_GRANTED // ROOT_ELEVATION]\n"
                    f"🛡️ [ADMIN_GRANTED] ĐÃ CẤP QUYỀN ADMIN : {target_id}"
                )

            if cmd == "/unadmin":
                if len(args) < 1:
                    return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /unadmin <ID>"
                target_id = args[0].strip()
                if self.is_root_admin(target_id):
                    return "❌ [FORBIDDEN] KHÔNG THỂ TƯỚC QUYỀN ROOT ADMIN GỐC."
                if target_id in self.data["admin"]:
                    self.data["admin"].remove(target_id)
                    save_data(self.data)
                return (
                    f"📉⚠️ [ADMIN_REVOKED // PRIVILEGE_DOWN]\n"
                    f"📉 [ADMIN_REVOKED] ĐÃ TƯỚC QUYỀN ADMIN CỦA ID: {target_id}"
                )

        # 4. Nếu bot đang OFF -> vẫn phản hồi nhưng chỉ báo đang OFF
        if not self.bot_active:
            return (
                f"💤⏸️ [BOT_OFFLINE // STANDBY]\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ SYSTEM    : {BOT_NAME}\n"
                f"║  ◈ STATE     : OFF\n"
                f"╚════════════════════════════════════╝\n"
                f"◈ HỆ THỐNG ĐANG Ở TRẠNG THÁI OFF. KHÔNG THỰC THI. CHỜ ADMIN BẬT LẠI (/on)."
            )

        # 5. Nhóm lệnh KHÁCH (AI cũng dùng được, không cần key, không cần VIP)
        if cmd == "/lenh":
            return self.menu_text()

        if cmd in ("/ai", "/chat"):
            prompt_text = text[len(parts[0]) :].strip()
            return ask_free_ai(prompt_text, user_id=uid)

        if cmd == "/thoitiet":
            city_text = text[len(parts[0]) :].strip()
            return get_city_weather(city_text)

        if cmd == "/admin":
            report_text = text[len(parts[0]) :].strip()
            if not report_text:
                return (
                    "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /admin <NỘI DUNG BÁO CÁO / HỖ TRỢ>\n"
                    "VD: /admin bot lỗi không gửi được hoặc xin hỗ trợ"
                )
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            print(f"[USER_SUPPORT] FROM {uid} AT {now_str}: {report_text}", flush=True)
            if callable(self.notify_admin_cb):
                support_alert = (
                    f"📩⚡ [USER_SUPPORT // REPORT_HELP] ⚡📩\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ FROM ID : {uid}\n"
                    f"║  ◈ TIME    : {now_str}\n"
                    f"╚════════════════════════════════════╝\n"
                    f"◈ NỘI DUNG: {report_text}"
                )
                for aid in self.get_all_admin_ids():
                    try:
                        self.notify_admin_cb(aid, support_alert)
                    except Exception:
                        pass
            return (
                f"✅📩 [SUPPORT_SENT // NOTIFIED_ADMIN]\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ SENDER ID : {uid}\n"
                f"║  ◈ STATUS    : SENT_TO_ADMIN\n"
                f"╚════════════════════════════════════╝\n"
                f"◈ ĐÃ GỬI BÁO CÁO / YÊU CẦU HỖ TRỢ TỚI ADMIN. VUI LÒNG ĐỢI PHẢN HỒI!"
            )

        if cmd == "/id":
            return (
                f"🆔⚡ [USER_IDENTITY // NODE_INFO]\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ ZALO ID   : {uid}\n"
                f"╚════════════════════════════════════╝\n"
                f"◈ ZALO ID CỦA BẠN: {uid}"
            )

        if cmd == "/vip":
            if self.is_admin(uid):
                return (
                    f"👑⚡ [ROOT_STATUS // GOD_MODE]\n"
                    f"◈ ID {uid} LÀ ADMIN HỆ THỐNG, QUYỀN TỐI CAO."
                )
            if self.is_vip(uid):
                return (
                    f"👑🟢 [VIP_STATUS // BYPASS_KEY]\n"
                    f"◈ ID {uid} ĐANG SỞ HỮU VIP. CHẠY LỆNH ĐÉO CẦN KEY."
                )
            return (
                f"❌🔴 [NO_VIP // STANDARD_USER]\n"
                f"◈ ID {uid} CHƯA CÓ VIP. DÙNG /laykey ĐỂ XIN KEY TỪ ADMIN HOẶC GỬI /id CHO ADMIN."
            )

        if cmd == "/laykey":
            entry = self.key_mgr.record_user_key_request(uid)
            if callable(self.notify_admin_cb):
                admin_alert = (
                    f"🚨⚡ [KEY_ALERT // USER_REQUEST] ⚡🚨\n"
                    f"╔════════════════════════════════════╗\n"
                    f"║  ◈ USER ID : {entry['user_id']}\n"
                    f"║  ◈ TIME    : {entry['time']}\n"
                    f"║  ◈ KEY DAY : {entry['key']}\n"
                    f"╚════════════════════════════════════╝"
                )
                for aid in self.get_all_admin_ids():
                    try:
                        self.notify_admin_cb(aid, admin_alert)
                    except Exception:
                        pass

            return (
                f"🔒🛡️ [KEY_LOCKED // ADMIN_ONLY]\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ REQUESTER : {uid}\n"
                f"║  ◈ KEY VIEW  : HIDDEN_TO_USER\n"
                f"╚════════════════════════════════════╝\n"
                f"◈ KEY KHÔNG HIỂN THỊ CHO USER.\n"
                f"◈ HỆ THỐNG ĐÃ BÁO ID {uid} LÊN ADMIN.\n"
                f"◈ CHỈ ADMIN MỚI CÓ KEY VÀ BIẾT AI LẤY KEY. LIÊN HỆ ADMIN ĐỂ NHẬN KEY."
            )

        if cmd == "/key":
            if len(args) < 1:
                return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /key <MÃ_KEY>"
            input_key = args[0].strip()
            today_key = self.key_mgr.get_key()
            if input_key == today_key:
                self.verified_users[uid] = self.key_mgr.current_date
                return (
                    f"✅🟢 [AUTH_OK // SESSION_UNLOCKED]\n"
                    f"✅ [AUTH_OK] KÍCH HOẠT KEY THÀNH CÔNG. BẠN CÓ THỂ CHẠY LỆNH TRONG HÔM NAY."
                )
            return (
                f"❌🔴 [AUTH_FAIL // INVALID_KEY]\n"
                f"❌ [AUTH_FAIL] KEY SAI HOẶC ĐÃ ĐỔI."
            )

        if cmd == "/stop":
            if len(args) < 1:
                return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /stop <SỐ>"
            phone = args[0].strip()
            _, msg = self.proc_mgr.stop_user_phone(uid, phone)
            return msg

        if cmd in ("/gui", "/sms"):
            if len(args) < 2:
                return f"⚠️ [SYNTAX_ERR] NHẬP ĐÚNG CÚ PHÁP: {cmd} <SỐ> <TIME> (VD: {cmd} 0123456789 10)"

            phone = args[0].strip()
            duration = args[1].strip()

            if not phone or not duration:
                return f"⚠️ [SYNTAX_ERR] THIẾU SỐ HOẶC TIME. CÚ PHÁP: {cmd} <SỐ> <TIME>"

            if not self.can_run_without_key(uid):
                return (
                    "🔒⚠️ [KEY_REQUIRED // ACCESS_GATED]\n"
                    "╔════════════════════════════════════╗\n"
                    "║  ◈ TARGET  : " + mask_phone(phone) + "\n"
                    "║  ◈ TIME    : " + duration + "\n"
                    "║  ◈ AUTH    : UNAUTHORIZED\n"
                    "╚════════════════════════════════════╝\n"
                    "◈ BẠN CHƯA CÓ VIP VÀ CHƯA NHẬP KEY HỢP LỆ HÔM NAY.\n"
                    "◈ DÙNG /laykey ĐỂ BÁO ADMIN LẤY KEY -> NHẬP /key <MÃ_KEY> HOẶC LÊN VIP."
                )

            _, msg = self.proc_mgr.start_job(uid, phone, duration, is_admin=self.is_admin(uid))
            return msg

        return f"❓ [UNKNOWN_CMD] LỆNH '{cmd.upper()}' KHÔNG TỒN TẠI. GÕ /lenh ĐỂ XEM MENU."


# ==========================================
# KẾT NỐI ZALO BOT HTTP API
# ==========================================
class ZaloHttpClient:
    def __init__(self, api_base: str):
        self.api_base = api_base.rstrip("/")

    def _post(self, method: str, payload: dict, timeout: int = 35) -> Optional[dict]:
        url = f"{self.api_base}/{method}"
        body = json.dumps(payload).encode("utf-8")
        try:
            raw = _http_raw_request(
                "POST",
                url,
                headers={"Content-Type": "application/json"},
                body_bytes=body,
                timeout_sec=float(timeout),
            )
            return json.loads(raw) if raw else None
        except error.HTTPError as e:
            print(f"[ZALO_HTTP_{e.code}] {method}", flush=True)
        except Exception as e:
            print(f"[ZALO_API_ERR] {method}: {e}", flush=True)
        return None

    def send_message(self, chat_id: str, text: str) -> None:
        for i in range(0, len(text), 2000):
            chunk = text[i : i + 2000]
            self._post("sendMessage", {"chat_id": str(chat_id), "text": chunk}, timeout=15)

    def get_updates(self, timeout: int = 30) -> Optional[dict]:
        return self._post("getUpdates", {"timeout": str(timeout)}, timeout=timeout + 10)


def extract_sender_and_chat(update_obj: dict) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    if not isinstance(update_obj, dict):
        return None, None, None

    msg = update_obj.get("message") or update_obj.get("data") or update_obj
    if not isinstance(msg, dict):
        return None, None, None

    text = msg.get("text") or msg.get("message") or msg.get("content")
    if not isinstance(text, str):
        return None, None, None

    sender = msg.get("from") or msg.get("sender") or {}
    chat = msg.get("chat") or {}

    sender_id = (
        sender.get("id")
        if isinstance(sender, dict)
        else (msg.get("sender_id") or msg.get("from_id") or msg.get("user_id"))
    )
    chat_id = (
        chat.get("id")
        if isinstance(chat, dict)
        else (msg.get("chat_id") or msg.get("thread_id") or sender_id)
    )

    if sender_id is None:
        return None, None, None
    return str(sender_id), str(chat_id or sender_id), text


def run_polling(core: ZaloBotCore, client: ZaloHttpClient) -> None:
    print(f"[BOOT_OK] {BOT_NAME} ĐANG CHẠY CHẾ ĐỘ POLLING (getUpdates)...", flush=True)
    while True:
        res = client.get_updates(timeout=30)
        if not res:
            time.sleep(2)
            continue

        result_data = res.get("result")
        updates = []
        if isinstance(result_data, list):
            updates = result_data
        elif isinstance(result_data, dict):
            updates = result_data.get("updates") or result_data.get("messages") or [result_data]

        for item in updates:
            sender_id, chat_id, text = extract_sender_and_chat(item)
            if sender_id and chat_id and text:
                reply = core.handle_message(sender_id, text)
                if reply:
                    client.send_message(chat_id, reply)


def run_webhook(core: ZaloBotCore, client: ZaloHttpClient) -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class WebhookHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            if WEBHOOK_SECRET_TOKEN:
                header_secret = self.headers.get("X-Bot-Api-Secret-Token", "")
                if header_secret != WEBHOOK_SECRET_TOKEN:
                    self.send_response(403)
                    self.end_headers()
                    return

            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(raw_body.decode("utf-8"))
            except Exception:
                self.send_response(400)
                self.end_headers()
                return

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

            def _process_async(data_obj: dict):
                sender_id, chat_id, text = extract_sender_and_chat(data_obj)
                if sender_id and chat_id and text:
                    reply = core.handle_message(sender_id, text)
                    if reply:
                        client.send_message(chat_id, reply)

            threading.Thread(target=_process_async, args=(payload,), daemon=True).start()

        def log_message(self, format, *args):
            return

    server = ThreadingHTTPServer((WEBHOOK_HOST, WEBHOOK_PORT), WebhookHandler)
    print(f"[BOOT_OK] {BOT_NAME} ĐANG CHẠY CHẾ ĐỘ WEBHOOK TẠI {WEBHOOK_HOST}:{WEBHOOK_PORT}...", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    if not ZALO_BOT_TOKEN or "PASTE_YOUR_FULL_BOT_TOKEN_HERE" in ZALO_BOT_TOKEN:
        print("⚠️ [CONFIG_ERR] CHƯA ĐIỀN ZALO_BOT_TOKEN ĐẦY ĐỦ VÀO CODE.", flush=True)
        sys.exit(1)

    zalo_client = ZaloHttpClient(ZALO_API_BASE)
    bot_core = ZaloBotCore(notify_admin_cb=zalo_client.send_message)

    if MODE == "webhook":
        run_webhook(bot_core, zalo_client)
    else:
        run_polling(bot_core, zalo_client)
