from __future__ import annotations

import base64
import json
import os
import re
import socket
import sys
import time
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

CHROMIUM = "/usr/bin/chromium"
MAX_ITEMS = 50
MAX_TEXT = 500
MAX_FULL_PAGE_HEIGHT = 8000
SETTLE_MS = 500
READY_POLL_MS = 100
CAPTURE_RESERVE_S = 1.5
READY_MARKER_JS = "() => window.__agnesReady === true || document.querySelector('meta[name=\"agnes-ready\"]') !== null"
_BLOCK_SERVICE_WORKERS = (
    "try { if (navigator.serviceWorker) { navigator.serviceWorker.register = async () => undefined; } } catch (e) {}"
)
_SECRET_PARAMS = frozenset({"g", "c", "t", "token", "access_token", "code", "key", "sig", "signature"})
_ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--proxy-bypass-list=<-loopback>",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--disable-background-networking",
    "--disable-sync",
    "--disable-extensions",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-features=DnsOverHttps,MediaRouter,OptimizationHints",
]


def redact(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return "[unparseable url]"
    if not parts.query:
        return url[:MAX_TEXT]
    pairs = [
        (k, "REDACTED" if k.lower() in _SECRET_PARAMS else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), ""))[:MAX_TEXT]


_SECRET_IN_TEXT = re.compile(r"([?&;](?:" + "|".join(sorted(_SECRET_PARAMS)) + r")=)[^&#\s\"'<>]+", re.IGNORECASE)


def redact_text(text: str) -> str:
    return _SECRET_IN_TEXT.sub(r"\1REDACTED", str(text))


def scrub(text: str, secrets: tuple[str, ...] = ()) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "REDACTED")
    return out


def _clip(text: str, secrets: tuple[str, ...] = ()) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f]", " ", redact_text(scrub(str(text), secrets)))[:MAX_TEXT]


def _push(bucket: list, item) -> None:
    if len(bucket) < MAX_ITEMS:
        bucket.append(item)


def _wait_for_proxy(proxy: str, deadline: float) -> bool:
    parts = urlsplit(proxy)
    while time.monotonic() < deadline:
        try:
            socket.create_connection((parts.hostname, parts.port or 3128), timeout=1).close()
            return True
        except OSError:
            time.sleep(0.2)
    return False


def _browser_cookies(spec: dict) -> list[dict]:
    return [
        {
            "name": str(c["name"]),
            "value": str(c["value"]),
            "url": f"https://{c['domain']}/",
            "httpOnly": True,
            "secure": True,
            "sameSite": "Strict",
        }
        for c in spec.get("cookies") or []
    ]


def _wait_for_ready_marker(page, until: float) -> bool:
    while True:
        remaining_ms = int((until - time.monotonic()) * 1000)
        if remaining_ms <= 0:
            return False
        try:
            page.wait_for_function(READY_MARKER_JS, timeout=remaining_ms, polling=READY_POLL_MS)
            return True
        except Exception as exc:  # noqa: BLE001
            if "Timeout" in type(exc).__name__:
                return False
            try:
                page.wait_for_timeout(READY_POLL_MS)
            except Exception:  # noqa: BLE001
                return False


def render_one(browser, target: dict, spec: dict, deadline: float) -> dict:
    secrets = tuple(str(c.get("value") or "") for c in spec.get("cookies") or [])
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed: list[dict] = []
    own_host = (urlsplit(str(target["url"])).hostname or "").lower()
    own_host_server_error = False
    context = browser.new_context(
        viewport={"width": int(target["width"]), "height": int(target["height"])},
        color_scheme=spec.get("color_scheme") or "light",
        accept_downloads=False,
        java_script_enabled=True,
    )
    try:
        context.add_init_script(script=_BLOCK_SERVICE_WORKERS)
        cookies = _browser_cookies(spec)
        if cookies:
            context.add_cookies(cookies)
        page = context.new_page()

        def on_console(msg) -> None:
            if msg.type == "error":
                _push(console_errors, _clip(msg.text, secrets))

        def on_response(resp) -> None:
            nonlocal own_host_server_error
            if resp.status >= 500 and (urlsplit(str(resp.url)).hostname or "").lower() == own_host:
                own_host_server_error = True
            if resp.status >= 400:
                _push(failed, {"url": scrub(redact(resp.url), secrets), "status": int(resp.status)})

        def on_failed(req) -> None:
            _push(failed, {"url": scrub(redact(req.url), secrets), "error": _clip(req.failure or "failed", secrets)})

        def on_page_error(exc) -> None:
            _push(page_errors, _clip(exc, secrets))

        page.on("console", on_console)
        page.on("pageerror", on_page_error)
        page.on("requestfailed", on_failed)
        page.on("response", on_response)
        budget_ms = max(
            1000,
            min(
                15000 if spec.get("wait_ms") is None else int(spec["wait_ms"]),
                int((deadline - time.monotonic()) * 1000) - 3000,
            ),
        )
        ready, timed_out, status = False, False, None
        try:
            response = page.goto(target["url"], wait_until="load", timeout=budget_ms)
            status = response.status if response is not None else None
            ready = True
        except Exception as exc:  # noqa: BLE001
            timed_out = "Timeout" in type(exc).__name__
            if not timed_out:
                _push(page_errors, _clip(f"navigation failed: {exc}", secrets))
        marker = None
        if ready:
            if spec.get("ready_marker"):
                wait_s = (15000 if spec.get("wait_ms") is None else int(spec["wait_ms"])) / 1000
                until = min(time.monotonic() + wait_s, deadline - CAPTURE_RESERVE_S)
                marker = "seen" if _wait_for_ready_marker(page, until) else "absent"
            idle_ms = min(3000, budget_ms, int((deadline - CAPTURE_RESERVE_S - time.monotonic()) * 1000))
            if marker != "seen" and idle_ms > 0:
                try:
                    page.wait_for_load_state("networkidle", timeout=idle_ms)
                except Exception:  # noqa: BLE001
                    pass
            page.wait_for_timeout(SETTLE_MS)
        metrics = {"horizontal_overflow": False, "text_chars": 0, "document_height": 0}
        try:
            metrics = page.evaluate(
                "() => ({horizontal_overflow: document.documentElement.scrollWidth > window.innerWidth + 1,"
                " text_chars: (document.body ? document.body.innerText.length : 0),"
                " document_height: document.documentElement.scrollHeight})"
            )
        except Exception:  # noqa: BLE001
            pass
        shot_args: dict = {"type": "png", "timeout": 10000}
        if spec.get("full_page"):
            height = min(int(metrics.get("document_height") or target["height"]), MAX_FULL_PAGE_HEIGHT)
            shot_args.update({"full_page": True, "clip": {"x": 0, "y": 0, "width": target["width"], "height": height}})
        png = b""
        try:
            png = page.screenshot(**shot_args)
        except Exception as exc:  # noqa: BLE001
            _push(page_errors, _clip(f"screenshot failed: {type(exc).__name__}"))
        return {
            "label": target["label"],
            "width": target["width"],
            "height": target["height"],
            "final_url": scrub(redact(page.url), secrets),
            "http_status": status,
            "ready": ready,
            "timed_out": timed_out,
            "ready_marker": marker,
            "console_errors": console_errors,
            "page_errors": page_errors,
            "failed_requests": failed,
            "own_host_server_error": own_host_server_error,
            "horizontal_overflow": bool(metrics.get("horizontal_overflow")),
            "text_chars": int(metrics.get("text_chars") or 0),
            "png_b64": base64.b64encode(png).decode() if png else "",
        }
    finally:
        context.close()


def main() -> int:
    try:
        spec = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
    except Exception:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": "bad_spec"}))
        return 2
    deadline = time.monotonic() + float(spec.get("deadline_s") or 60)
    if not os.path.exists(CHROMIUM):
        print(json.dumps({"ok": False, "error": "browser_missing"}))
        return 5
    if not _wait_for_proxy(spec["proxy"], min(deadline, time.monotonic() + 15)):
        print(json.dumps({"ok": False, "error": "proxy_unreachable"}))
        return 3
    from playwright.sync_api import sync_playwright

    results = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=CHROMIUM, headless=True, args=_ARGS, proxy={"server": spec["proxy"]}
            )
            try:
                for target in spec["targets"]:
                    if time.monotonic() > deadline - 3:
                        results.append(
                            {
                                "label": target["label"],
                                "width": target["width"],
                                "height": target["height"],
                                "skipped": "deadline",
                            }
                        )
                        continue
                    results.append(render_one(browser, target, spec, deadline))
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": "browser_failed", "detail": type(exc).__name__, "results": results}))
        return 4
    print(json.dumps({"ok": True, "results": results}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
