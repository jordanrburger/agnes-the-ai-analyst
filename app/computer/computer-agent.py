#!/usr/bin/env python3
import json
import os
import re
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

DISPLAY = ":99"
PORT = 8900
SCREEN_COUNT = 8
SCREEN_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
OWNER_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
SCREEN_SIZE = "1280x800x24"
SCREEN_READY_SECONDS = 10
REAP_SECONDS = 5
WALLPAPER = "/run/agnes-computer/wallpaper.png"


class ScreenError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


class Screens:
    def __init__(self):
        self.lock = threading.Lock()
        self.items = {}

    def _free_index(self):
        used = {item["index"] for item in self.items.values()}
        for index in range(1, SCREEN_COUNT + 1):
            if index not in used:
                return index
        return None

    def _launch(self, index):
        display = f":{99 + index}"
        env = dict(os.environ, DISPLAY=display)
        token = os.environ.get("COMPUTER_ACCESS_TOKEN", "")
        if not token:
            raise ScreenError(503, "screen_token_missing")
        for stale in (f"/tmp/.X{99 + index}-lock", f"/tmp/.X11-unix/X{99 + index}"):
            try:
                os.remove(stale)
            except OSError:
                pass
        procs = []

        def spawn(cmd):
            proc = subprocess.Popen(
                cmd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            procs.append(proc)

        try:
            spawn(["Xvfb", display, "-screen", "0", SCREEN_SIZE, "-nolisten", "tcp", "-ac"])
            deadline = time.monotonic() + SCREEN_READY_SECONDS
            while not display_ready(display):
                if time.monotonic() > deadline or procs[0].poll() is not None:
                    raise ScreenError(503, "screen_display_failed")
                time.sleep(0.1)
            spawn(["openbox"])
            set_wallpaper(env)
            spawn(
                ["x11vnc", "-display", display, "-forever", "-shared", "-nopw", "-localhost"]
                + ["-rfbport", str(5900 + index), "-quiet", "-noxdamage"]
            )
            spawn(
                ["websockify", "--web", "/usr/share/novnc", "--web-auth", "--auth-plugin", "BasicHTTPAuth"]
                + ["--auth-source", f"agnes:{token}", f"0.0.0.0:{6080 + index}", f"127.0.0.1:{5900 + index}"]
            )
        except (OSError, ScreenError):
            self._stop(procs, index)
            raise
        return display, procs

    def _stop(self, procs, index):
        for proc in reversed(procs):
            try:
                proc.terminate()
            except OSError:
                pass
        for proc in procs:
            try:
                proc.wait(timeout=3)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    proc.kill()
                except OSError:
                    pass
        for stale in (f"/tmp/.X{99 + index}-lock", f"/tmp/.X11-unix/X{99 + index}"):
            try:
                os.remove(stale)
            except OSError:
                pass

    def allocate(self, key, owner, pid, agent_id, session_id):
        if not SCREEN_KEY_RE.match(key or "") or not OWNER_RE.match(owner or "") or not isinstance(pid, int):
            raise ScreenError(400, "bad_screen_request")
        with self.lock:
            item = self.items.get(key)
            if item is None:
                index = self._free_index()
                if index is None:
                    raise ScreenError(409, "no_free_screen")
                display, procs = self._launch(index)
                item = {
                    "key": key,
                    "index": index,
                    "display": display,
                    "port": 6080 + index,
                    "procs": procs,
                    "owners": {},
                }
                self.items[key] = item
            item["owners"][owner] = pid
            item["agent_id"] = agent_id if isinstance(agent_id, str) else None
            item["session_id"] = session_id if isinstance(session_id, str) else owner
            return self.public(item)

    def release(self, key, owner):
        with self.lock:
            item = self.items.get(key)
            if item is None:
                return False
            item["owners"].pop(owner, None)
            if not item["owners"]:
                self._drop(key)
            return True

    def _drop(self, key):
        item = self.items.pop(key)
        self._stop(item["procs"], item["index"])

    def reap(self):
        with self.lock:
            for key in list(self.items):
                item = self.items[key]
                for owner, pid in list(item["owners"].items()):
                    if not os.path.exists(f"/proc/{pid}"):
                        del item["owners"][owner]
                if not item["owners"] or any(proc.poll() is not None for proc in item["procs"]):
                    self._drop(key)

    def reap_forever(self):
        while True:
            time.sleep(REAP_SECONDS)
            self.reap()

    def public(self, item):
        return {
            "key": item["key"],
            "index": item["index"],
            "display": item["display"],
            "port": item["port"],
            "agent_id": item.get("agent_id"),
            "session_id": item.get("session_id"),
        }

    def listing(self):
        with self.lock:
            return [self.public(item) for item in sorted(self.items.values(), key=lambda item: item["index"])]


SCREENS = Screens()


def set_wallpaper(env) -> None:
    try:
        subprocess.run(
            ["feh", "--no-fehbg", "--bg-fill", WALLPAPER],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def docker_ready() -> bool:
    try:
        result = subprocess.run(
            ["docker", "info"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def display_ready(display: str = DISPLAY) -> bool:
    try:
        result = subprocess.run(
            ["xdpyinfo", "-display", display],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def screen_ready() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 6080), timeout=2):
            return True
    except OSError:
        return False


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def answer(self, status, payload):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/screens":
            self.answer(200, SCREENS.listing())
            return
        if self.path != "/health":
            self.send_error(404)
            return
        ok = display_ready() and screen_ready()
        self.answer(200, {"ok": ok, "display": DISPLAY, "docker": docker_ready()})

    def do_POST(self):
        if self.path != "/screens":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 4096:
                raise ScreenError(413, "body_too_large")
            body = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(body, dict):
                raise ScreenError(400, "bad_screen_request")
            screen = SCREENS.allocate(
                body.get("key"), body.get("owner"), body.get("pid"), body.get("agent_id"), body.get("session_id")
            )
        except ScreenError as exc:
            self.answer(exc.status, {"error": exc.code})
            return
        except ValueError:
            self.answer(400, {"error": "bad_screen_request"})
            return
        self.answer(200, screen)

    def do_DELETE(self):
        parts = urlsplit(self.path)
        match = re.fullmatch(r"/screens/([A-Za-z0-9_-]{1,64})", parts.path)
        owner = (parse_qs(parts.query).get("owner") or [""])[0]
        if not match or not OWNER_RE.match(owner):
            self.send_error(404)
            return
        self.answer(200, {"released": SCREENS.release(match.group(1), owner)})

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    threading.Thread(target=SCREENS.reap_forever, daemon=True).start()
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
