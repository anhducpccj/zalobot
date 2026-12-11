"""
Render Web Service bridge for bot.py.

- Starts the Zalo polling loop in a background thread.
- Exposes GET / and GET /health for Render health checks.
- Safely disables launching external SMS/job scripts via ProcessManager.start_job.
- Does not modify bot.py.
"""

import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bot


def disabled_start_job(self, user_id: str, phone: str, duration: str):
    return False, "Chức năng tác vụ ngoài đang tắt trong bản thử nghiệm."


# Prevent bot.py from launching vip.py or any other external process.
bot.ProcessManager.start_job = disabled_start_job


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ("/", "/health"):
            self.send_error(404)
            return

        body = b"OK - Zalo bot service is running"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        print("[HTTP]", fmt % args, flush=True)


def main():
    core = bot.ZaloBotCore()
    client = bot.ZaloHttpClient(bot.ZALO_API_BASE)

    polling_thread = threading.Thread(
        target=bot.run_polling,
        args=(core, client),
        daemon=True,
        name="zalo-polling",
    )
    polling_thread.start()

    port = int(os.environ.get("PORT", "10000"))
    server = ThreadingHTTPServer(("0.0.0.0", port), HealthHandler)
    print(f"[WEB] Health endpoint listening on port {port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
