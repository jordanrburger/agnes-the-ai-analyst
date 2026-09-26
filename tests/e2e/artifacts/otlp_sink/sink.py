"""Tiny OTLP/HTTP receiver for the Artifacts E2E stack.

Stores every POST (path, headers, JSON body) in memory and serves them back:

    GET    /received   -> {"requests": [{"path", "headers", "body"}, ...]}
    DELETE /received   -> clears the store
    POST   <any path>  -> 200 {} (what an OTLP collector answers)

    PUT    /mode       -> {"fail": true} makes every POST answer 503 (not
                          stored), to exercise retry and pause;
                          {"fail": false} restores normal answers

Standard library only, so it runs on a stock ``python:3-alpine`` image.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_LOCK = threading.Lock()
_RECEIVED: list[dict] = []
_MODE = {"fail": False}


class Handler(BaseHTTPRequestHandler):
    def _reply(self, status: int, payload: object) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("content-length") or 0))

    def do_GET(self):
        if self.path.startswith("/received"):
            with _LOCK:
                self._reply(200, {"requests": list(_RECEIVED), "mode": dict(_MODE)})
            return
        self._reply(200, {"ok": True})

    def do_DELETE(self):
        with _LOCK:
            _RECEIVED.clear()
        self._reply(200, {"cleared": True})

    def do_PUT(self):
        if self.path.startswith("/mode"):
            with _LOCK:
                _MODE["fail"] = bool(json.loads(self._body() or b"{}").get("fail"))
            self._reply(200, dict(_MODE))
            return
        self._reply(404, {})

    def do_POST(self):
        raw = self._body()
        try:
            body: object = json.loads(raw)
        except ValueError:
            body = raw.decode(errors="replace")
        with _LOCK:
            fail = _MODE["fail"]
            if not fail:
                _RECEIVED.append({"path": self.path, "headers": dict(self.headers), "body": body})
        if fail:
            self._reply(503, {"error": "sink in fail mode"})
        else:
            self._reply(200, {})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print("otlp sink listening on :4318", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 4318), Handler).serve_forever()
