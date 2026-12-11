import datetime
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple
from urllib import error, parse, request

# ==========================================
# CẤU HÌNH BOT ANH ĐỨC PC (ZALO BOT API)
# ==========================================
BOT_NAME = "BOT ANH ĐỨC PC"
BOT_CREATOR_URL = "https://zalo.me/s/botcreator/"
BOT_DOCS_URL = "https://bot.zaloplatforms.com/docs/build-your-bot/"

# Dán Bot Token đầy đủ (hoặc đặt biến môi trường ZALO_BOT_TOKEN)
ZALO_BOT_TOKEN = os.getenv(
    "ZALO_BOT_TOKEN",
    "3537354686555609745:RmpPquQJpGLmqshqrxJHWBQnlqBKtvmoeQyEDgzeTnFUpKDwmzIONLjHlkbDzFMg",
)
ZALO_API_BASE = f"https://bot-api.zaloplatforms.com/bot{ZALO_BOT_TOKEN}"

# Chế độ chạy: "polling" hoặc "webhook"
MODE = os.getenv("ZALO_BOT_MODE", "polling").lower()
WEBHOOK_HOST = "0.0.0.0"
WEBHOOK_PORT = int(os.getenv("ZALO_WEBHOOK_PORT", "8443"))
# Secret Token (8 - 256 ký tự) khớp với ô Secret Token trong Thiết lập chung
WEBHOOK_SECRET_TOKEN = os.getenv("ZALO_WEBHOOK_SECRET", "")

# Danh sách ID Zalo của ADMIN gốc (dạng chuỗi)
ADMIN_IDS = {
    "e62b86563408dd568419",
}

VIP_SCRIPT_PATH = "vip.py"
DATA_FILE = "bot_data.json"
KEY_SECRET = "ANH_DUC_PC_ZALO_DAILY_SECRET_2026"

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
# TIỆN ÍCH AI MIỄN PHÍ & THỜI TIẾT (NO KEY)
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

_AI_CACHE: Dict[str, Tuple[float, str]] = {}
_AI_CACHE_TTL_SEC = 300.0
_AI_CACHE_MAX = 250
_AI_LOCK = threading.Lock()

_AI_SYSTEM_PROMPT = (
    "Bạn là trợ lý AI thông minh, chính xác và thân thiện của BOT ANH ĐỨC PC. "
    "Luôn trả lời bằng tiếng Việt tự nhiên, rõ ràng, có logic và đi thẳng vào trọng tâm. "
    "Với câu hỏi kiến thức, lập trình, toán học hoặc giải thích: trình bày ngắn gọn, dễ hiểu, "
    "ưu tiên ý chính và ví dụ sát thực tế; không lan man, không bịa đặt thông tin."
)


def _ai_cache_get(key: str) -> Optional[str]:
    try:
        now = time.time()
        with _AI_LOCK:
            item = _AI_CACHE.get(key)
            if not item:
                return None
            exp_at, val = item
            if now > exp_at:
                _AI_CACHE.pop(key, None)
                return None
            return val
    except Exception:
        return None


def _ai_cache_set(key: str, val: str) -> None:
    try:
        with _AI_LOCK:
            if len(_AI_CACHE) >= _AI_CACHE_MAX:
                first_k = next(iter(_AI_CACHE), None)
                if first_k is not None:
                    _AI_CACHE.pop(first_k, None)
            _AI_CACHE[key] = (time.time() + _AI_CACHE_TTL_SEC, val)
    except Exception:
        pass


def _is_valid_ai_reply(text: str) -> bool:
    s = (text or "").strip()
    if len(s) < 2:
        return False
    low = s.lower()
    bad_markers = (
        "<html",
        "<!doctype html",
        "cloudflare",
        "rate limit exceeded",
        "too many requests",
        "invalid api key",
        "unauthorized",
    )
    return not any(m in low for m in bad_markers)


def _extract_text_from_raw(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    if s.startswith("{") or s.startswith("["):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                # OpenAI-compatible chat completion response
                choices = obj.get("choices")
                if isinstance(choices, list) and choices:
                    msg = choices[0].get("message") if isinstance(choices[0], dict) else {}
                    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                        return msg["content"].strip()
                for k in ("response", "text", "content", "answer", "output", "message"):
                    v = obj.get(k)
                    if isinstance(v, str) and v.strip():
                        return v.strip()
        except Exception:
            pass
    return s


def _call_get_ai(url: str, timeout: float = 6.5) -> str:
    try:
        req = request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (BotAnhDucPC)",
                "Accept": "text/plain, application/json, */*",
            },
            method="GET",
        )
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            out = _extract_text_from_raw(raw)
            return out if _is_valid_ai_reply(out) else ""
    except Exception:
        return ""


def _call_post_openai_compat(url: str, model: str, user_prompt: str, timeout: float = 7.0) -> str:
    try:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": _AI_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.5,
        }
        body = json.dumps(payload).encode("utf-8")
        req = request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (BotAnhDucPC)",
            },
            method="POST",
        )
        with request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            out = _extract_text_from_raw(raw)
            return out if _is_valid_ai_reply(out) else ""
    except Exception:
        return ""


def ask_free_ai(prompt: str) -> str:
    try:
        clean_prompt = " ".join((prompt or "").strip().split())
        if not clean_prompt:
            return "⚠️ [SYNTAX_ERR] NHẬP NỘI DUNG CẦN HỎI AI. VD: /ai giải thích python là gì"

        cache_key = clean_prompt.lower()
        cached = _ai_cache_get(cache_key)
        if cached:
            return (
                f"⚡🤖 [AI_SMART // INSTANT_CACHE]\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ PROMPT  : {clean_prompt[:24]}\n"
                f"║  ◈ SPEED   : INSTANT_0.01S\n"
                f"╚════════════════════════════════════╝\n"
                f"{cached}"
            )

        encoded_sys = parse.quote(_AI_SYSTEM_PROMPT)
        encoded_user = parse.quote(clean_prompt)

        tasks = [
            lambda: _call_get_ai(
                f"https://text.pollinations.ai/{encoded_user}?system={encoded_sys}&model=openai",
                timeout=6.5,
            ),
            lambda: _call_get_ai(
                f"https://text.pollinations.ai/{encoded_user}?system={encoded_sys}&model=openai-fast",
                timeout=6.0,
            ),
            lambda: _call_post_openai_compat(
                "https://text.pollinations.ai/openai",
                "openai",
                clean_prompt,
                timeout=7.0,
            ),
            lambda: _call_get_ai(
                f"https://text.pollinations.ai/{parse.quote(_AI_SYSTEM_PROMPT + ' Câu hỏi: ' + clean_prompt)}",
                timeout=6.5,
            ),
        ]

        winner: List[str] = []
        done = threading.Event()
        remaining = [len(tasks)]
        rem_lock = threading.Lock()

        def _run_task(fn):
            try:
                ans = fn()
                if ans and not done.is_set():
                    with rem_lock:
                        if not winner:
                            winner.append(ans.strip())
                            done.set()
            except Exception:
                pass
            finally:
                with rem_lock:
                    remaining[0] -= 1
                    if remaining[0] <= 0 and not done.is_set():
                        done.set()

        for task_fn in tasks:
            threading.Thread(target=_run_task, args=(task_fn,), daemon=True).start()

        done.wait(timeout=7.5)

        if winner:
            answer = winner[0]
            if len(answer) > 1600:
                answer = answer[:1600].rstrip() + "..."
            _ai_cache_set(cache_key, answer)
            return (
                f"🤖⚡ [AI_SMART // TURBO_FREE]\n"
                f"╔════════════════════════════════════╗\n"
                f"║  ◈ PROMPT  : {clean_prompt[:24]}\n"
                f"║  ◈ STATUS  : ONLINE_NO_KEY\n"
                f"╚════════════════════════════════════╝\n"
                f"{answer}"
            )

        # Fallback dự phòng cục bộ nếu toàn bộ API ngoài đang nghẽn -> tuyệt đối không lỗi
        return (
            f"🤖🛡️ [AI_SMART // FALLBACK_READY]\n"
            f"╔════════════════════════════════════╗\n"
            f"║  ◈ PROMPT  : {clean_prompt[:24]}\n"
            f"║  ◈ STATUS  : RETRY_SAFE_MODE\n"
            f"╚════════════════════════════════════╝\n"
            f"◈ Máy chủ AI miễn phí đang hơi nghẽn nhẹ nên chưa kịp trả lời ngay. "
            f"Bạn gửi lại câu hỏi ngắn hơn hoặc thử lại sau vài giây nhé!"
        )
    except Exception:
        return (
            f"🤖🛡️ [AI_SMART // SAFE_GUARD]\n"
            f"◈ Đã chặn lỗi an toàn. Bạn thử gửi lại câu hỏi giúp mình nhé!"
        )


def get_city_weather(city_query: str) -> str:
    city = city_query.strip()
    if not city:
        return "⚠️ [SYNTAX_ERR] NHẬP TÊN THÀNH PHỐ. VD: /thoitiet hanoi"

    try:
        geo_url = (
            "https://geocoding-api.open-meteo.com/v1/search?"
            f"name={parse.quote(city)}&count=1&language=vi&format=json"
        )
        geo_req = request.Request(geo_url, headers={"User-Agent": "BotAnhDucPC"}, method="GET")
        with request.urlopen(geo_req, timeout=12) as resp:
            geo_data = json.loads(resp.read().decode("utf-8"))

        results = geo_data.get("results") or []
        if not results:
            return f"❌🌤️ [WEATHER_NOT_FOUND] KHÔNG TÌM THẤY THÔNG TIN THÀNH PHỐ: '{city}'."

        place = results[0]
        lat = place.get("latitude")
        lon = place.get("longitude")
        place_name = place.get("name") or city
        country = place.get("country") or ""
        admin1 = place.get("admin1") or ""

        weather_url = (
            "https://api.open-meteo.com/v1/forecast?"
            f"latitude={lat}&longitude={lon}"
            "&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m"
            "&timezone=auto"
        )
        w_req = request.Request(weather_url, headers={"User-Agent": "BotAnhDucPC"}, method="GET")
        with request.urlopen(w_req, timeout=12) as resp:
            w_data = json.loads(resp.read().decode("utf-8"))

        current = w_data.get("current") or {}
        temp = current.get("temperature_2m", "N/A")
        feels_like = current.get("apparent_temperature", "N/A")
        humidity = current.get("relative_humidity_2m", "N/A")
        wind = current.get("wind_speed_10m", "N/A")
        code = current.get("weather_code", -1)
        desc = WEATHER_CODE_MAP.get(code, f"Mã thời tiết {code}")
        obs_time = current.get("time") or datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

        location_str = ", ".join([x for x in [place_name, admin1, country] if x])
        return (
            f"🌤️⚡ [WEATHER_REPORT // LIVE]\n"
            f"╔════════════════════════════════════╗\n"
            f"║  ◈ ĐỊA ĐIỂM : {location_str[:22]}\n"
            f"║  ◈ NHIỆT ĐỘ : {temp}°C (CẢM GIÁC {feels_like}°C)\n"
            f"║  ◈ TRẠNG THÁI: {desc[:22]}\n"
            f"║  ◈ ĐỘ ẨM    : {humidity}% | GIÓ {wind} KM/H\n"
            f"║  ◈ THỜI GIAN : {obs_time}\n"
            f"╚════════════════════════════════════╝"
        )
    except Exception as e:
        return f"⚠️🌤️ [WEATHER_ERR] KHÔNG LẤY ĐƯỢC DỮ LIỆU THỜI TIẾT CHO '{city}': {e}"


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
            return ask_free_ai(prompt_text)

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
        req = request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw)
        except error.HTTPError as e:
            print(f"[ZALO_HTTP_{e.code}] {method}: {e.read().decode('utf-8', errors='ignore')}", flush=True)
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
