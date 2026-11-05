#!/usr/bin/env python3
from __future__ import annotations

import argparse
import http.client
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
REQUEST_SKIPPED = HOP_BY_HOP | {"content-length", "host"}
SIGN_IN_URL = "https://team.cloudflareaccess.example/cdn-cgi/access/login"


def forwarded(headers, skipped: frozenset[str]) -> list[tuple[str, str]]:
    nominated = {token.strip().lower() for value in headers.get_all("Connection", []) for token in value.split(",")}
    return [(k, v) for k, v in headers.items() if k.lower() not in skipped | nominated]


def logged_path(target: str) -> str:
    parts = urlsplit(target)
    return f"{parts.path}?..." if parts.query else parts.path


def make_handler(upstream: tuple[str, int], host: str, allow: list[str], required: list[str]):
    class EdgeHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args) -> None:
            return None

        def start(self, status: int, headers: list[tuple[str, str]]) -> None:
            print(f"{self.command} {logged_path(self.path)} -> {status}", file=sys.stderr, flush=True)
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

        def refuse(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
            self.start(status, [*headers, ("Content-Length", str(len(body)))])
            if self.command != "HEAD":
                self.wfile.write(body)

        def forward(self) -> None:
            if any(not self.headers.get(name) for name in required):
                return self.refuse(302, [("Location", SIGN_IN_URL)], b"")
            if allow and not any(self.path.startswith(prefix) for prefix in allow):
                return self.refuse(403, [("Content-Type", "text/plain")], b"blocked by the edge path allowlist")
            headers = dict(forwarded(self.headers, REQUEST_SKIPPED))
            headers["Host"] = host
            headers["X-Forwarded-Proto"] = "https"
            chunked = "chunked" in (self.headers.get("Transfer-Encoding") or "").lower()
            if chunked:
                headers["Transfer-Encoding"] = "chunked"
                body = self.request_chunks()
            else:
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else None
            connection = http.client.HTTPConnection(*upstream, timeout=120)
            try:
                try:
                    connection.request(self.command, self.path, body=body, headers=headers, encode_chunked=chunked)
                    response = connection.getresponse()
                except (OSError, http.client.HTTPException) as error:
                    return self.refuse(502, [("Content-Type", "text/plain")], f"upstream unavailable: {error}".encode())
                self.start(response.status, forwarded(response.msg, HOP_BY_HOP))
                if self.command == "HEAD":
                    return
                while chunk := response.read1(65536):
                    self.wfile.write(chunk)
                    self.wfile.flush()
            except (OSError, http.client.HTTPException) as error:
                print(f"{self.command} {logged_path(self.path)} !! {error}", file=sys.stderr, flush=True)
            finally:
                connection.close()

        def request_chunks(self):
            while size := int(self.rfile.readline().split(b";")[0], 16):
                yield self.rfile.read(size)
                self.rfile.readline()
            while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                pass

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = forward

    return EdgeHandler


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Stand in for a network edge in front of a local Agnes: rewrite the Host header, allow only some "
            "path prefixes, and optionally answer 302 to an access sign-in page unless named headers are sent. "
            "Every request and its status goes to stderr, so the paths a CLI command needs can be read off. "
            "Responses are streamed, so server-sent events pass through."
        )
    )
    parser.add_argument("--listen-port", type=int, default=9101)
    parser.add_argument("--upstream", default="127.0.0.1:9100", help="host:port of the local Agnes")
    parser.add_argument("--host", default="agnes.edge.example", help="Host header sent to Agnes")
    parser.add_argument("--allow", action="append", default=[], help="path prefix to let through (repeatable)")
    parser.add_argument(
        "--require-header", action="append", default=[], help="header the client must send (repeatable)"
    )
    args = parser.parse_args()
    upstream_host, _, upstream_port = args.upstream.partition(":")
    handler = make_handler((upstream_host, int(upstream_port)), args.host, args.allow, args.require_header)
    ThreadingHTTPServer(("127.0.0.1", args.listen_port), handler).serve_forever()


if __name__ == "__main__":
    main()
