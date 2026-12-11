import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bot


class UptimeHandler(BaseHTTPRequestHandler):
    def _respond(self, send_body: bool) -> None:
        clean_path = self.path.split("?", 1)[0]
        if clean_path not in ("/", "/health", "/ping"):
            self.send_error(404)
            return

        body = b"OK - BOT IS RUNNING"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def do_GET(self) -> None:
        self._respond(send_body=True)

    def do_HEAD(self) -> None:
        self._respond(send_body=False)

    def log_message(self, fmt, *args) -> None:
        return


def main() -> None:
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
    server = ThreadingHTTPServer(("0.0.0.0", port), UptimeHandler)
    print(f"[WEB_UPTIME] LISTENING ON 0.0.0.0:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
