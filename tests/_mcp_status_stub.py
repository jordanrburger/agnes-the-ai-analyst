from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OUTPUT_SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
ROWS = {"n": 1, "items": [{"id": 1}]}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: object) -> None:
        return None

    def _send(self, status: int, body: dict | None = None) -> None:
        payload = json.dumps(body).encode() if body is not None else b""
        self.send_response(status)
        if body is not None:
            self.send_header("Content-Type", "application/json")
            self.send_header("mcp-session-id", "stub-session")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self) -> None:
        self._send(405)

    def do_DELETE(self) -> None:
        self._send(200)

    def do_POST(self) -> None:
        mode = self.path.strip("/").split("/")[0]
        length = int(self.headers.get("Content-Length") or 0)
        msg = json.loads(self.rfile.read(length) or b"{}")
        method, msg_id = msg.get("method"), msg.get("id")
        if mode == "hang":
            time.sleep(30)
            return
        if mode == "status500":
            self._send(500, {"error": "boom"})
            return
        if mode == "status401":
            self._send(401, {"error": "unauthorized"})
            return
        if msg_id is None:
            self._send(202)
            return
        if method == "initialize":
            result = {
                "protocolVersion": msg["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "stub", "version": "0"},
            }
        elif method == "tools/list":
            tool = {"name": "probe", "description": "stub", "inputSchema": {"type": "object", "properties": {}}}
            if mode == "badshape":
                tool["outputSchema"] = OUTPUT_SCHEMA
            if mode == "rows":
                tool = {**tool, "name": "search", "outputSchema": OUTPUT_SCHEMA}
            result = {"tools": [tool]}
        elif method == "tools/call":
            if mode == "rpcerror":
                echoed = self.headers.get("Authorization") or ""
                self._send(
                    200,
                    {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": f"rejected {echoed}"}},
                )
                return
            if mode == "rows":
                self._send(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": msg_id,
                        "result": {"content": [{"type": "text", "text": json.dumps(ROWS)}], "structuredContent": ROWS},
                    },
                )
                return
            text = "tool says no"
            if mode == "iserror":
                text = f"tool says no to {self.headers.get('Authorization') or 'anonymous'}"
            result = {"content": [{"type": "text", "text": text}], "isError": mode == "iserror"}
        else:
            result = {}
        self._send(200, {"jsonrpc": "2.0", "id": msg_id, "result": result})


@contextmanager
def stub_server() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


def refused_url() -> str:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return f"http://127.0.0.1:{port}/mcp"
