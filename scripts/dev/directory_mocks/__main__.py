from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from scripts.dev.directory_mocks.common import VENDORS
from scripts.dev.directory_mocks.personio_webhooks import http_sender
from scripts.dev.directory_mocks.state import Mock

MAX_BODY = 1_000_000


def make_handler(mock: Mock) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:
            return None

        def _respond(self, status: int, headers: dict[str, str], body: bytes) -> None:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _dispatch(self) -> None:
            parts = urlsplit(self.path)
            query = dict(parse_qsl(parts.query, keep_blank_values=True))
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(min(length, MAX_BODY)) if length else b""
            headers = {key: value for key, value in self.headers.items()}
            path = parts.path
            if path == "/healthz":
                self._respond(200, {"Content-Type": "application/json"}, b'{"ok":true}')
                return
            if path.startswith("/_control/"):
                self._respond(*mock.control(self.command, path, query, headers, body))
                return
            segment, _, rest = path.lstrip("/").partition("/")
            if segment not in VENDORS:
                self._respond(
                    404,
                    {"Content-Type": "application/json"},
                    json.dumps({"error": "unknown_vendor", "vendors": list(VENDORS)}).encode(),
                )
                return
            proto = self.headers.get("X-Forwarded-Proto", "http").split(",")[0].strip()
            headers["x-mock-base"] = f"{proto}://{self.headers.get('Host', '')}/{segment}"
            self._respond(*mock.handle(segment, self.command, "/" + rest, query, headers, body))

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _dispatch

    return Handler


def read_secret(args: argparse.Namespace) -> str:
    if args.control_secret_file:
        return Path(args.control_secret_file).read_text(encoding="utf-8").strip()
    return args.control_secret or ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.dev.directory_mocks")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--control-secret", default=None)
    parser.add_argument("--control-secret-file", default=None)
    args = parser.parse_args(argv)
    secret = read_secret(args)
    if not secret:
        print("a control secret is required: --control-secret or --control-secret-file", file=sys.stderr)
        return 2
    mock = Mock(control_secret=secret)
    mock.webhooks.sender = http_sender
    mock.webhooks.background = True
    server = ThreadingHTTPServer((args.host, args.port), make_handler(mock))
    print(f"directory mocks listening on {args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
