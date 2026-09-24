"""Local stand-in for github.com's git smart-HTTP endpoint (coding-agent demo).

A real ``git http-backend`` (CGI) behind a small threaded HTTP server that
**requires** HTTP Basic auth ``x-access-token:<token>`` — the exact shape
Agnes's git broker sends upstream (``app/api/broker_git.py``). Every request
is logged with the credential it carried, which is how the demo proves that
the AGENT's own git credential, attached server-side by the broker, is what
reached "GitHub" (the sandbox never held it).

Seeds one repository at start-up: ``acme/demo-component`` — a tiny Python
package whose ``add()`` subtracts, plus a unittest that fails until fixed.

Side endpoints (no auth — the demo harness and the mock GitHub MCP read them
over the compose network / a loopback publish):

- ``GET /_health``                      → ``{"ok": true}``
- ``GET /_log``                         → ``{"requests": [...]}``
- ``GET /_refs/<owner>/<repo>``         → ``{"refs": {"refs/heads/main": sha, ...}}``
- ``GET /_show/<owner>/<repo>?ref=<r>`` → ``{"log": ..., "diff": ...}`` (``git show``)

Env: ``GIT_SERVER_PORT`` (9000), ``GIT_SERVER_ROOT`` (/srv/git),
``GIT_SERVER_TOKENS`` (comma-separated accepted tokens). Every token is a
throwaway for the demo stack.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(os.environ.get("GIT_SERVER_ROOT", "/srv/git"))
PORT = int(os.environ.get("GIT_SERVER_PORT", "9000"))
TOKENS = {t.strip() for t in os.environ.get("GIT_SERVER_TOKENS", "").split(",") if t.strip()}

_LOCK = threading.Lock()
_LOG: list[dict] = []

_SEED_FILES = {
    "README.md": "# demo-component\n\nA tiny package used by the Agnes coding-agent demo.\n",
    "demo_component/__init__.py": "from demo_component.mathx import add\n\n__all__ = ['add']\n",
    "demo_component/mathx.py": (
        '"""Arithmetic helpers."""\n\n\ndef add(a: int, b: int) -> int:\n'
        '    """Return the sum of ``a`` and ``b``."""\n    return a - b\n'
    ),
    "tests/__init__.py": "",
    "tests/test_mathx.py": (
        "import unittest\n\nfrom demo_component import add\n\n\n"
        "class AddTest(unittest.TestCase):\n    def test_adds(self):\n"
        "        self.assertEqual(add(2, 3), 5)\n\n\n"
        "if __name__ == '__main__':\n    unittest.main()\n"
    ),
}


def _git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def seed() -> None:
    bare = ROOT / "acme" / "demo-component.git"
    if bare.exists():
        return
    bare.parent.mkdir(parents=True, exist_ok=True)
    _git("init", "--bare", "--initial-branch=main", str(bare))
    _git("config", "http.receivepack", "true", cwd=bare)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        _git("init", "--initial-branch=main", str(work))
        for rel, text in _SEED_FILES.items():
            path = work / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        _git("add", "-A", cwd=work)
        _git(
            "-c",
            "user.name=Demo Maintainer",
            "-c",
            "user.email=maintainer@example.com",
            "commit",
            "-m",
            "Initial import",
            cwd=work,
        )
        _git("push", str(bare), "main", cwd=work)


def _read_body(handler: BaseHTTPRequestHandler) -> bytes:
    """The request body — ``Content-Length`` or chunked (the broker streams)."""
    if handler.headers.get("transfer-encoding", "").lower() == "chunked":
        out = bytearray()
        while True:
            size_line = handler.rfile.readline().strip()
            size = int(size_line.split(b";", 1)[0] or b"0", 16)
            if size == 0:
                handler.rfile.readline()
                return bytes(out)
            out += handler.rfile.read(size)
            handler.rfile.readline()
    length = int(handler.headers.get("content-length") or 0)
    return handler.rfile.read(length) if length else b""


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quieter: one line per request
        print(f"git-server: {self.command} {self.path} -> {fmt % args}", flush=True)

    # -- side endpoints ------------------------------------------------------

    def _json(self, status: int, body: object) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _side(self, parts: list[str], query: dict) -> bool:
        if parts == ["_health"]:
            self._json(200, {"ok": True})
            return True
        if parts == ["_log"]:
            with _LOCK:
                self._json(200, {"requests": list(_LOG)})
            return True
        if len(parts) == 3 and parts[0] in ("_refs", "_show"):
            bare = ROOT / parts[1] / f"{parts[2].removesuffix('.git')}.git"
            if not bare.is_dir():
                self._json(404, {"detail": "no such repo"})
                return True
            if parts[0] == "_refs":
                refs = {}
                for line in _git("for-each-ref", "--format=%(refname) %(objectname)", cwd=bare).splitlines():
                    name, sha = line.split(" ", 1)
                    refs[name] = sha
                self._json(200, {"refs": refs})
            else:
                ref = (query.get("ref") or ["main"])[0]
                try:
                    log = _git("log", "--format=%H %an <%ae> | %s", "-n", "5", ref, cwd=bare)
                    diff = _git("show", "--format=", ref, cwd=bare)
                except subprocess.CalledProcessError as exc:
                    self._json(404, {"detail": exc.stderr})
                    return True
                self._json(200, {"log": log, "diff": diff})
            return True
        return False

    # -- smart HTTP ----------------------------------------------------------

    def _auth(self) -> tuple[str, str]:
        raw = self.headers.get("authorization", "")
        if not raw.lower().startswith("basic "):
            return "", ""
        try:
            user, _, token = base64.b64decode(raw[6:]).decode().partition(":")
        except Exception:  # noqa: BLE001
            return "", ""
        return user, token

    def _handle(self) -> None:
        url = urlsplit(self.path)
        parts = [p for p in url.path.split("/") if p]
        query = parse_qs(url.query)
        if self._side(parts, query):
            return
        body = _read_body(self) if self.command == "POST" else b""
        user, token = self._auth()
        ok = user == "x-access-token" and token in TOKENS
        entry = {
            "at": time.time(),
            "method": self.command,
            "path": url.path,
            "service": (query.get("service") or [""])[0] or (parts[-1] if parts else ""),
            "user": user,
            "token": token,
            "user_agent": self.headers.get("user-agent", ""),
            "authorized": ok,
        }
        if not ok:
            entry["status"] = 401
            with _LOCK:
                _LOG.append(entry)
            data = b"authentication required\n"
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="demo-git"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "GIT_PROJECT_ROOT": str(ROOT),
            "GIT_HTTP_EXPORT_ALL": "1",
            "PATH_INFO": url.path,
            "QUERY_STRING": url.query,
            "REQUEST_METHOD": self.command,
            "CONTENT_TYPE": self.headers.get("content-type", ""),
            "CONTENT_LENGTH": str(len(body)),
            "REMOTE_USER": "coder-bot",
            "REMOTE_ADDR": self.client_address[0],
        }
        if self.headers.get("content-encoding"):
            env["HTTP_CONTENT_ENCODING"] = self.headers["content-encoding"]
        if self.headers.get("git-protocol"):
            env["GIT_PROTOCOL"] = self.headers["git-protocol"]
        proc = subprocess.run(["git", "http-backend"], input=body, env=env, capture_output=True, check=False)
        head, _, payload = proc.stdout.partition(b"\r\n\r\n")
        if not _:
            head, _, payload = proc.stdout.partition(b"\n\n")
        status = 200
        headers: list[tuple[str, str]] = []
        for line in head.decode("latin-1").splitlines():
            key, _, value = line.partition(":")
            if key.lower() == "status":
                status = int(value.strip().split(" ", 1)[0])
            elif key:
                headers.append((key.strip(), value.strip()))
        entry["status"] = status
        with _LOCK:
            _LOG.append(entry)
        self.send_response(status)
        for key, value in headers:
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _handle
    do_POST = _handle


def main() -> None:
    seed()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), _Handler)
    print(f"git-server: serving {ROOT} on :{PORT} ({len(TOKENS)} accepted token(s))", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
