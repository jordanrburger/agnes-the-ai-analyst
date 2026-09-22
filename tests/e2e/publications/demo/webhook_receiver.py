#!/usr/bin/env python3
"""Tiny local receiver for artifact change webhooks: prints every event.

    python webhook_receiver.py [--port 8765]

Agnes only delivers to a public https URL (SSRF guard), so put an HTTPS
tunnel of your choice in front of this port and register the tunnel URL -
see README.md -> Webhooks. If DEMO_WEBHOOK_SECRET holds the secret the seed
printed, each delivery's `x-agnes-signature` is verified: the HMAC-SHA256
key is sha256(secret) as hex, over the raw body.
"""

import argparse
import hashlib
import hmac
import json
import os
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer

SECRET = os.environ.get("DEMO_WEBHOOK_SECRET", "")


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        verdict = "unchecked (DEMO_WEBHOOK_SECRET not set)"
        if SECRET:
            key = hashlib.sha256(SECRET.encode()).hexdigest().encode()
            expected = "sha256=" + hmac.new(key, body, hashlib.sha256).hexdigest()
            ok = hmac.compare_digest(expected, self.headers.get("x-agnes-signature", ""))
            verdict = "valid" if ok else "INVALID"
        try:
            event = json.dumps(json.loads(body), indent=2)
        except ValueError:
            event = body.decode(errors="replace")
        print(f"\n[{datetime.now().astimezone():%H:%M:%S}] {self.path}  signature: {verdict}\n{event}", flush=True)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):  # keep the console to the events themselves
        pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    port = parser.parse_args().port
    print(f"listening on http://0.0.0.0:{port} - Ctrl+C to stop", flush=True)
    HTTPServer(("0.0.0.0", port), Handler).serve_forever()
