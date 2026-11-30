"""CKEY.VN control panel: local web UI for batch registration and key management.

Run:  python ckey_reg/webui.py         (then open http://127.0.0.1:8765)
Env:  CKEY_WEB_PORT (default 8765), CKEY_WEB_HOST (default 127.0.0.1)
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from queue import Queue
from urllib.parse import urlparse, parse_qs

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import reg  # noqa: E402
import batch  # noqa: E402
import key as keymod  # noqa: E402

WEB_DIR = HERE / "web"
ACCOUNTS = reg.ACCOUNTS_OUT
KEYS = reg.KEYS_OUT
PORT = int(os.environ.get("CKEY_WEB_PORT", "8765"))
HOST = os.environ.get("CKEY_WEB_HOST", "127.0.0.1")

LOOP: asyncio.AbstractEventLoop | None = None
STATE = batch.BatchState()
TASK: asyncio.Task | None = None
LOG_BUF: deque[str] = deque(maxlen=800)
SUBSCRIBERS: list[Queue] = []
SUB_LOCK = threading.Lock()
LOG_DIR = HERE / "logs"
LOG_DIR.mkdir(exist_ok=True)
LOG_FILE = LOG_DIR / f"panel_{time.strftime('%Y%m%d')}.log"
FILE_LOCK = threading.Lock()


def log(msg: str) -> None:
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    LOG_BUF.append(line)
    try:
        with FILE_LOCK:
            with LOG_FILE.open("a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%Y-%m-%d ')}{line}\n")
    except OSError:
        pass
    with SUB_LOCK:
        for q in list(SUBSCRIBERS):
            try:
                q.put_nowait(line)
            except Exception:
                pass


def mask(k: str) -> str:
    return f"{k[:7]}...{k[-4:]}" if len(k) > 12 else "****"


def read_accounts() -> list[dict]:
    out = []
    try:
        for ln in ACCOUNTS.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            parts = (ln.split("\t") + ["", "", "", ""])[:4]
            out.append({"email": parts[0], "username": parts[1],
                        "password": parts[2], "created": parts[3]})
    except OSError:
        pass
    return out


def read_keys(reveal: bool = False) -> list[dict]:
    out = []
    try:
        for i, ln in enumerate(ACCOUNTS_LINES(KEYS)):
            parts = (ln.split("\t") + ["", ""])[:2]
            out.append({"idx": i, "key": parts[0] if reveal else mask(parts[0]),
                        "email": parts[1]})
    except OSError:
        pass
    return out


def ACCOUNTS_LINES(path: Path) -> list[str]:
    try:
        return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        return []


def save_lines(path: Path, lines: list[str]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    os.replace(tmp, path)


LOG_CSS = """
body{background:#0a0c0f;color:#c3ccd8;font:12.5px/1.65 ui-monospace,Consolas,monospace;margin:0;padding:18px}
a{color:#5eead4}
h1{font:600 14px/1.3 system-ui,sans-serif;color:#8b95a5;letter-spacing:.12em;
   text-transform:uppercase;margin:0 0 12px}
.ln{white-space:pre-wrap;word-break:break-word}
.ok{color:#4ade80}.bad{color:#f87171}.warn{color:#fbbf24}.t{color:#5d6675}
.ts{color:#3f4a59}
.bar{margin-bottom:12px;display:flex;gap:12px;align-items:center}
"""


def _cls(line: str) -> str:
    s = line[9:]
    if "account created" in line or "key=" in line or "] OK " in s:
        return "ok"
    low = s.lower()
    if any(w in low for w in ("error", "failed", "rejected", "timeout", "not solved",
                              "refused", "yielded 0", "exhausted")):
        return "bad"
    if any(w in low for w in ("rotate", "not ready", "waiting", "click turnstile",
                              "stop requested")):
        return "warn"
    if "[web]" in s or "[vpn]" in s:
        return "t"
    return ""


def logs_page() -> str:
    import html as _h
    rows = []
    for line in list(LOG_BUF):
        i = line.find(" ")
        ts, rest = (line[:i], line[i:]) if i > 0 else ("", line)
        rows.append(f'<div class="ln {_cls(line)}"><span class="ts">{_h.escape(ts)}</span>'
                    f'{_h.escape(rest)}</div>')
    return (f'<!DOCTYPE html><html lang="vi"><head><meta charset="utf-8">'
            f'<meta http-equiv="refresh" content="3">'
            f'<title>CKEY logs</title><style>{LOG_CSS}</style></head><body>'
            f'<h1>CKEY console log</h1>'
            f'<div class="bar"><a href="/">← panel</a>'
            f'<a href="/api/logs/raw">raw .txt</a>'
            f'<span style="color:#5d6675">{_h.escape(str(LOG_FILE.name))}</span></div>'
            + "".join(rows) + '</body></html>')


def snapshot() -> dict:
    return {
        "batch": STATE.as_dict(),
        "accounts": read_accounts(),
        "keys": read_keys(),
        "config": {"port": PORT},
        "logs": list(LOG_BUF)[-200:],
    }


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/" or u.path == "/index.html":
            f = WEB_DIR / "index.html"
            if not f.exists():
                return self._send(404, b"missing web/index.html", "text/plain")
            return self._send(200, f.read_bytes(), "text/html; charset=utf-8")
        if u.path == "/api/state":
            return self._json(snapshot())
        if u.path == "/api/stream":
            return self._sse()
        if u.path == "/api/logs":
            return self._send(200, logs_page().encode("utf-8"), "text/html; charset=utf-8")
        if u.path == "/api/logs/raw":
            try:
                data = LOG_FILE.read_bytes()
            except OSError:
                data = b""
            return self._send(200, data, "text/plain; charset=utf-8")
        if u.path == "/api/keys/reveal":
            q = parse_qs(u.query)
            try:
                idx = int((q.get("idx") or ["-1"])[0])
            except ValueError:
                idx = -1
            lines = ACCOUNTS_LINES(KEYS)
            if 0 <= idx < len(lines):
                return self._json({"key": lines[idx].split("\t")[0]})
            return self._json({"error": "not found"}, 404)
        return self._send(404, b"not found", "text/plain")

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/start":
            return self._start(self._body())
        if u.path == "/api/stop":
            STATE.stop = True
            log("[web] stop requested")
            return self._json({"ok": True})
        if u.path == "/api/key":
            return self._make_key()
        if u.path == "/api/keys/delete":
            return self._delete_key(self._body())
        return self._send(404, b"not found", "text/plain")

    def _start(self, body: dict):
        global TASK
        if STATE.running:
            return self._json({"error": "already running"}, 409)
        cfg = batch.Config(
            count=body.get("count", 1),
            concurrent=body.get("concurrent", 1),
            accs_per_ip=body.get("accs_per_ip", 1),
            headless=body.get("headless", True),
            ts_timeout=body.get("ts_timeout", 45),
            otp_timeout=body.get("otp_timeout", 180),
            regions=body.get("regions") or [],
        )
        log(f"[web] start {cfg.as_dict()}")

        async def runner():
            try:
                await batch.run_batch(cfg, STATE, log)
            except Exception as e:
                log(f"[web] batch error: {type(e).__name__}: {e}")
                STATE.running = False

        TASK = asyncio.run_coroutine_threadsafe(runner(), LOOP)
        return self._json({"ok": True, "config": cfg.as_dict()})

    def _make_key(self):
        async def runner():
            try:
                rc = await keymod.main()
                log(f"[web] key job rc={rc}")
            except Exception as e:
                log(f"[web] key error: {type(e).__name__}: {e}")
        asyncio.run_coroutine_threadsafe(runner(), LOOP)
        return self._json({"ok": True})

    def _delete_key(self, body: dict):
        try:
            idx = int(body.get("idx", -1))
        except (TypeError, ValueError):
            idx = -1
        lines = ACCOUNTS_LINES(KEYS)
        if 0 <= idx < len(lines):
            removed = lines.pop(idx)
            save_lines(KEYS, lines)
            log(f"[web] deleted key {mask(removed.split(chr(9))[0])}")
            return self._json({"ok": True})
        return self._json({"error": "not found"}, 404)

    def _sse(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q: Queue = Queue()
        with SUB_LOCK:
            SUBSCRIBERS.append(q)
        try:
            for line in list(LOG_BUF)[-200:]:
                self.wfile.write(f"data: {json.dumps(line, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    line = q.get(timeout=15)
                    payload = json.dumps(line, ensure_ascii=False)
                except Exception:
                    payload = json.dumps({"ping": True})
                self.wfile.write(f"data: {payload}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with SUB_LOCK:
                if q in SUBSCRIBERS:
                    SUBSCRIBERS.remove(q)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError,
                            BrokenPipeError, TimeoutError, OSError)):
            return
        super().handle_error(request, client_address)


def loop_thread():
    global LOOP
    LOOP = asyncio.new_event_loop()
    asyncio.set_event_loop(LOOP)
    LOOP.run_forever()


def main():
    threading.Thread(target=loop_thread, daemon=True).start()
    time.sleep(0.3)
    srv = Server((HOST, PORT), Handler)
    log(f"[web] panel on http://{HOST}:{PORT}")
    print(f"[web] http://{HOST}:{PORT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()