#!/usr/bin/env python3

from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

OPENAPI_PATH = "/openapi.json"
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def has_get_operation(spec: object) -> bool:
    if not isinstance(spec, dict) or not isinstance(spec.get("openapi"), str):
        return False
    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return False
    return any(isinstance(item, dict) and isinstance(item.get("get"), dict) for item in paths.values())


def safe_origin(base_url: str) -> bool:
    parsed = urllib.parse.urlsplit(base_url)
    return parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS)


class RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def warm(base_url: str, token: str, *, attempts: int, timeout_s: float) -> str | None:
    url = base_url.rstrip("/") + OPENAPI_PATH
    handlers: list[urllib.request.BaseHandler] = [RefuseRedirect()]
    if urllib.parse.urlsplit(base_url).scheme == "http":
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    failure = "not attempted"
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
        )
        started = time.monotonic()
        try:
            with opener.open(request, timeout=timeout_s) as response:
                body = response.read()
            spec = json.loads(body)
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError) as exc:
            failure = f"attempt {attempt}: {type(exc).__name__}"
            continue
        if not has_get_operation(spec):
            failure = f"attempt {attempt}: the answer is not an OpenAPI schema with a GET operation"
            continue
        size = len(body)
        print(f"{OPENAPI_PATH}: {size} bytes in {time.monotonic() - started:.1f}s (attempt {attempt})")
        return None
    return failure


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch /openapi.json once so the instance builds its schema before the shards start."
    )
    parser.add_argument("--attempts", type=int, required=True)
    parser.add_argument("--timeout-s", type=float, required=True)
    args = parser.parse_args(argv)
    base_url = os.environ.get("AGNES_RC_URL", "").strip()
    token = os.environ.get("AGNES_RC_TOKEN", "").strip()
    if not base_url or not token:
        print("AGNES_RC_URL and AGNES_RC_TOKEN must be set", file=sys.stderr)
        return 2
    if not safe_origin(base_url):
        print("AGNES_RC_URL must be https, or http on a loopback host", file=sys.stderr)
        return 2
    failure = warm(base_url, token, attempts=args.attempts, timeout_s=args.timeout_s)
    if failure:
        print(f"::warning::{OPENAPI_PATH} was not built ahead of the shards ({failure})")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
