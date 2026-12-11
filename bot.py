import datetime
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple
from urllib import error, request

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

    def start_job(self, user_id: str, phone: str, duration: str) -> Tuple[bool, str]:
        with self._lock:
            self._cleanup_finished_locked()
            job_key = (user_id, phone)
            if job_key in self.running:
                return (
                    False,
                    f"[DUPLICATE_JOB] SỐ {phone} ĐANG DC PHÁ RỒI. GÕ /stop {phone} ĐỂ DÙNG PHÁ TRƯỚC.",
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
                "time": str(duration),
                "started_at": time.time(),
            }
            return True, (
                f"⚡ [EXEC_SUCCESS] ĐÃ PHÁ NÁT SỐ\n"
                f"◈ PAYLOAD : PYTHON3 {VIP_SCRIPT_PATH.upper()} {phone} {duration}\n"
                f"◈ PID     : {proc.pid}\n"
                f"◈ STATUS  : RUNNING_BACKGROUND"
            )

    def stop_user_phone(self, user_id: str, phone: str) -> Tuple[bool, str]:
        with self._lock:
            self._cleanup_finished_locked()
            job_key = (user_id, phone)
            info = self.running.get(job_key)
            if not info:
                return (
                    False,
                    f"[NO_TARGET] KHÔNG CÓ SỐ NÀO CỦA BẠN ĐANG CHẠY {phone}. CHỈ CHỦ NÀO ĐAG PHÁ ĐƯỢC DỪNG SỐ ĐÓ.",
                )

            proc = info["proc"]
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            del self.running[job_key]
            return True, f"☠️ [KILL_SUCCESS] ĐÃ HỦY PHÁ SỐ {phone} CỦA BẠN."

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
            f"💀 [ACCESS_DENIED // INTRUSION_DETECTED] 💀\n"
            f"╔══════════════════════════════╗\n"
            f"║ ◈ TARGET ID : {uid}\n"
            f"║ ◈ COMMAND : {cmd.upper()}\n"
            f"╚══════════════════════════════╝\n"
            f"🔥 MÀY LÀ CÁI THÁ GÌ MÀ ĐÒI ĐỤNG VÀO LỆNH CỦA ADMIN {BOT_NAME}? BỚT NGÁO LẠI, QUAY VỀ ĐÚNG PHẬN QUYỀN CỦA MÀY ĐI!"
        )

    @staticmethod
    def menu_text() -> str:
        return (
            f"☢️🔥 [ CYBER_TERMINAL // {BOT_NAME} ] 🔥☢️\n"
            "╔════════════════════════════════════╗\n"
            "║  ⚡ ROOT SYSTEM ONLINE // v3.0.7 ⚡  ║\n"
            "╚════════════════════════════════════╝\n"
            "🟣 ▸ [ USER_EXPLOIT_COMMANDS ]:\n"
            "  🟢 /lenh (HOẶC ?lenh) ──▶ MỞ BẢNG LỆNH\n"
            "  🟡 /gui <SỐ> <TIME> ───▶ PHÁ SỐ NỀN\n"
            "  🟡 /sms <SỐ> <TIME> ───▶ PHÁ SỐ NỀN\n"
            "  🔴 /stop <SỐ> ──────────▶ NGẮT PHÁ SỐ\n"
            "  🔵 /vip ────────────────▶ CHECK VIP\n"
            "  🟣 /laykey ─────────────▶ XIN KEY (GỬI ADMIN)\n"
            "  🟢 /key <MÃ_KEY> ───────▶ KÍCH HOẠT KEY\n"
            "  🔵 /id ─────────────────▶ LẤY ZALO ID\n\n"
            "🔴 ▸ [ ADMIN_ROOT_COMMANDS ]:\n"
            "  ☠️ /stop ───────────────▶ KILL ALL JOB\n"
            "  🔨 /ban <ID> ──────────▶ KHÓA MÕM ID\n"
            "  🔓 /unban <ID> ────────▶ MỞ KHÓA ID\n"
            "  👑 /vip <ID> ──────────▶ CẤP QUYỀN VIP\n"
            "  🛡️ /admin <ID> ────────▶ CẤP ADMIN\n"
            "  📉 /unadmin <ID> ──────▶ TƯỚC ADMIN\n"
            "  🔑 /xemkey ────────────▶ XEM KEY & LOG LẤY KEY\n"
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

        # 1. Kiểm tra BAN (Admin không bị ban)
        if not self.is_admin(uid) and self.is_banned(uid):
            return (
                f"🚫 [BANNED_ENTITY]\n"
                f"◈ ID {uid} ĐÃ BỊ ĐƯA VÀO BLACKLIST. CÚT KHỎI HỆ THỐNG NGAY!"
            )

        # 2. Chặn & chửi thẳng mặt nếu non-admin cố tình dùng lệnh Admin hoặc /stop tổng
        admin_only_cmds = {"/ban", "/unban", "/admin", "/unadmin", "/off", "/on", "/xemkey"}
        is_admin_vip_grant = (cmd == "/vip" and len(args) >= 1)
        is_admin_stop_all = (cmd == "/stop" and len(args) == 0)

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
                    f"◈ KEY HÔM NAY : {today_key}\n"
                    f"◈ DANH SÁCH USER ĐÃ XIN KEY (GẦN NHẤT):\n{log_lines}"
                )

            if cmd == "/off":
                self.bot_active = False
                return (
                    f"⏸️ [SYSTEM_STANDBY // OFF]\n"
                    f"◈ BOT ĐÃ CHUYỂN SANG CHẾ ĐỘ OFF ĐG BẢO TRÌ QUAY LẠI SAU."
                )

            if cmd == "/on":
                self.bot_active = True
                return (
                    f"⚡ [SYSTEM_ONLINE // ON]\n"
                    f"◈ BOT ĐÃ BẬT TOÀN BỘ LỆNH SẴN SÀNG HOẠT ĐỘNG."
                )

            if is_admin_stop_all:
                count = self.proc_mgr.stop_all()
                return (
                    f"☠️ [ROOT_KILL_ALL]\n"
                    f"◈ ADMIN DỪNG HẾT CÁC HOẠT ĐỘNG ĐANG CHẠY RỒI ({count} [-_-])."
                )

            if cmd == "/ban":
                if len(args) < 1:
                    return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /ban <ID>"
                target_id = args[0].strip()
                if self.is_root_admin(target_id):
                    return "❌ [FORBIDDEN] KHÔNG THỂ BAN ROOT ADMIN."
                if target_id not in self.data["ban"]:
                    self.data["ban"].append(target_id)
                    save_data(self.data)
                return f"🔨 [BANNED] ĐÃ KHÓA MÕM ID: {target_id}"

            if cmd == "/unban":
                if len(args) < 1:
                    return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /unban <ID>"
                target_id = args[0].strip()
                if target_id in self.data["ban"]:
                    self.data["ban"].remove(target_id)
                    save_data(self.data)
                return f"🔓 [UNBANNED] ĐÃ MỞ KHÓA CHO ID: {target_id}"

            if is_admin_vip_grant:
                target_id = args[0].strip()
                if target_id not in self.data["vip"]:
                    self.data["vip"].append(target_id)
                    save_data(self.data)
                return f"👑 [VIP_GRANTED] ĐÃ TRAO QUYỀN VIP CHO ID: {target_id} (CHẠY LỆNH ĐÉO CẦN KEY)."

            if cmd == "/admin":
                if len(args) < 1:
                    return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /admin <ID>"
                target_id = args[0].strip()
                if target_id not in self.data["admin"] and not self.is_root_admin(target_id):
                    self.data["admin"].append(target_id)
                    save_data(self.data)
                return f"🛡️ [ADMIN_GRANTED] ĐÃ NÂNG CẤP QUYỀN ADMIN CHO ID: {target_id}"

            if cmd == "/unadmin":
                if len(args) < 1:
                    return "⚠️ [SYNTAX_ERR] DÙNG ĐÚNG CÚ PHÁP: /unadmin <ID>"
                target_id = args[0].strip()
                if self.is_root_admin(target_id):
                    return "❌ [FORBIDDEN] KHÔNG THỂ TƯỚC QUYỀN ROOT ADMIN GỐC."
                if target_id in self.data["admin"]:
                    self.data["admin"].remove(target_id)
                    save_data(self.data)
                return f"📉 [ADMIN_REVOKED] ĐÃ TƯỚC QUYỀN ADMIN CỦA ID: {target_id}"

        # 4. Nếu bot đang OFF -> vẫn phản hồi nhưng chỉ báo đang OFF
        if not self.bot_active:
            return (
                f"💤 [BOT_OFFLINE]\n"
                f"◈ HỆ THỐNG ĐANG Ở TRẠNG THÁI OFF. KHÔNG THỰC THI. CHỜ ADMIN BẬT LẠI (/on)."
            )

        # 5. Nhóm lệnh KHÁCH
        if cmd == "/lenh":
            return self.menu_text()

        if cmd == "/id":
            return f"🆔 [USER_IDENTITY]\n◈ ZALO ID CỦA BẠN: {uid}"

        if cmd == "/vip":
            if self.is_admin(uid):
                return f"👑 [ROOT_STATUS]\n◈ ID {uid} LÀ ADMIN HỆ THỐNG, QUYỀN TỐI CAO."
            if self.is_vip(uid):
                return f"👑 [VIP_STATUS]\n◈ ID {uid} ĐANG SỞ HỮU VIP. CHẠY LỆNH ĐÉO CẦN KEY."
            return (
                f"❌ [NO_VIP]\n"
                f"◈ ID {uid} CHƯA CÓ VIP. DÙNG /laykey ĐỂ XIN KEY TỪ ADMIN HOẶC GỬI /id CHO ADMIN."
            )

        if cmd == "/laykey":
            entry = self.key_mgr.record_user_key_request(uid)
            if callable(self.notify_admin_cb):
                admin_alert = (
                    f"🚨 [KEY_ALERT // USER_REQUEST]\n"
                    f"◈ USER ID : {entry['user_id']}\n"
                    f"◈ TIME    : {entry['time']}\n"
                    f"◈ KEY DAY : {entry['key']}"
                )
                for aid in self.get_all_admin_ids():
                    try:
                        self.notify_admin_cb(aid, admin_alert)
                    except Exception:
                        pass

            # Không hiện key cho khách — chỉ Admin mới có key và biết ai lấy key
            return (
                f"🔒 [KEY_LOCKED // ADMIN_ONLY]\n"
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
                return "✅ [AUTH_OK] KÍCH HOẠT KEY THÀNH CÔNG. BẠN CÓ THỂ CHẠY LỆNH TRONG HÔM NAY."
            return "❌ [AUTH_FAIL] KEY SAI HOẶC ĐÃ ĐỔI."

        if cmd == "/stop":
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
                    "🔒 [KEY_REQUIRED]\n"
                    "◈ BẠN CHƯA CÓ VIP VÀ CHƯA NHẬP KEY HỢP LỆ HÔM NAY.\n"
                    "◈ DÙNG /laykey ĐỂ BÁO ADMIN LẤY KEY -> NHẬP /key <MÃ_KEY> HOẶC LÊN VIP."
                )

            _, msg = self.proc_mgr.start_job(uid, phone, duration)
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
