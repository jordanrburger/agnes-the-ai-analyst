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
NETWORK_IDLE_MS = 3000
SCREENSHOT_MS = 10000
MIN_SCREENSHOT_MS = 500
DATA_POLL_MS = 250
PROBE_LIMIT_MS = 1000
SAFETY_S = 1.0
DEFAULT_CAPTURE_RESERVE_S = 10.0
RENDER_PROBE_JS = (
    "(() => { let probe = null; try { Object.defineProperty(window, '__agnesRenderProbe', {"
    " configurable: false, enumerable: false, get() { return probe; }, set(fn) {"
    " if (probe || typeof fn !== 'function') { return; } let path = '';"
    " try { const s = document.currentScript; path = s && s.src ? new URL(s.src).pathname : ''; } catch (e) {}"
    " if (path === '/_static/agnes-artifact.js') { probe = fn; } } }); } catch (e) {} })();"
)
SETTLED_JS = (
    "() => { const probe = window.__agnesRenderProbe; if (typeof probe !== 'function') { return null; }"
    f" return Promise.race([Promise.resolve().then(() => probe()), new Promise(r => setTimeout(() => r(null), {PROBE_LIMIT_MS}))]); }}"
)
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
_JWT = re.compile(r"eyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*")
_BEARER = re.compile(r"(bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)


def _scrub(text: str) -> str:
    return _JWT.sub("REDACTED", _BEARER.sub(r"\1REDACTED", text))


def redact(url: str) -> str:
    try:
        parts = urlsplit(url)
    except ValueError:
        return "[unparseable url]"
    if not parts.query:
        return _scrub(url)[:MAX_TEXT]
    pairs = [
        (k, "REDACTED" if k.lower() in _SECRET_PARAMS else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
    ]
    return _scrub(urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(pairs), "")))[:MAX_TEXT]


_SECRET_IN_TEXT = re.compile(r"([?&;](?:" + "|".join(sorted(_SECRET_PARAMS)) + r")=)[^&#\s\"'<>]+", re.IGNORECASE)


def redact_text(text: str) -> str:
    return _scrub(_SECRET_IN_TEXT.sub(r"\1REDACTED", str(text)))


def _clip(text: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f]", " ", redact_text(str(text)))[:MAX_TEXT]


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


def job_deadline(spec: dict) -> float:
    now = time.monotonic()
    deadline = now + float(spec.get("deadline_s") or 60)
    at = spec.get("deadline_at")
    if isinstance(at, (int, float)) and not isinstance(at, bool):
        deadline = min(deadline, now + float(at) - time.time() - SAFETY_S)
    return deadline


def _left_ms(deadline: float, keep_s: float = 0.0) -> int:
    return int((deadline - keep_s - time.monotonic()) * 1000)


def _observe(page) -> dict | None:
    try:
        value = page.evaluate(SETTLED_JS)
    except Exception:  # noqa: BLE001
        return None
    return value if isinstance(value, dict) else None


def _bounded(observed: dict) -> dict:
    queries = observed.get("queries")
    return {**observed, "queries": queries[:MAX_ITEMS] if isinstance(queries, list) else []}


def wait_for_data(page, until: float) -> dict:
    observed = _observe(page)
    if observed is None:
        return {"runtime": False}
    steady = None
    while True:
        settled = bool(observed.get("settled"))
        if settled and steady is not None and steady == observed.get("generation"):
            return {"runtime": True, "observed": _bounded(observed), "timed_out": False}
        steady = observed.get("generation") if settled else None
        left_ms = int((until - time.monotonic()) * 1000)
        if left_ms <= 0:
            result = {"runtime": True, "observed": _bounded(observed), "timed_out": not settled}
            if settled:
                result["unstable"] = True
            return result
        page.wait_for_timeout(min(DATA_POLL_MS, left_ms))
        observed = _observe(page) or observed


def _shoot(page, shot_args: dict, deadline: float, page_errors: list) -> bytes:
    timeout = min(SCREENSHOT_MS, _left_ms(deadline, SAFETY_S))
    if timeout < MIN_SCREENSHOT_MS:
        _push(page_errors, "screenshot skipped: render deadline")
        return b""
    try:
        return page.screenshot(**{**shot_args, "timeout": timeout})
    except Exception as exc:  # noqa: BLE001
        _push(page_errors, _clip(f"screenshot failed: {type(exc).__name__}"))
        return b""


def _generation(page) -> object:
    observed = _observe(page)
    return None if observed is None else observed.get("generation")


def capture(page, shot_args: dict, deadline: float, until: float, live: dict, page_errors: list) -> tuple[bytes, dict]:
    if not live.get("runtime"):
        return _shoot(page, shot_args, deadline, page_errors), live
    png = b""
    for attempt in range(2):
        before = _generation(page)
        png = _shoot(page, shot_args, deadline, page_errors)
        after = _generation(page)
        expected = (live.get("observed") or {}).get("generation")
        if not png or before is None or after is None or before == after == expected:
            return png, live
        if attempt == 0:
            live = wait_for_data(page, until)
            if not live.get("runtime"):
                return png, live
    return png, {**live, "unstable": True}


def render_one(browser, target: dict, spec: dict, deadline: float, remaining: int = 1) -> dict:
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed: list[dict] = []
    reserve = float(spec.get("capture_reserve_s") or DEFAULT_CAPTURE_RESERVE_S)
    later = reserve * max(0, int(remaining) - 1)
    context = browser.new_context(
        viewport={"width": int(target["width"]), "height": int(target["height"])},
        color_scheme=spec.get("color_scheme") or "light",
        accept_downloads=False,
        java_script_enabled=True,
    )
    try:
        context.add_init_script(script=_BLOCK_SERVICE_WORKERS)
        context.add_init_script(script=RENDER_PROBE_JS)
        page = context.new_page()

        def on_console(msg) -> None:
            if msg.type == "error":
                _push(console_errors, _clip(msg.text))

        def on_response(resp) -> None:
            if resp.status >= 400:
                _push(failed, {"url": redact(resp.url), "status": int(resp.status)})

        def on_failed(req) -> None:
            _push(failed, {"url": redact(req.url), "error": _clip(req.failure or "failed")})

        def on_page_error(exc) -> None:
            _push(page_errors, _clip(exc))

        page.on("console", on_console)
        page.on("pageerror", on_page_error)
        page.on("requestfailed", on_failed)
        page.on("response", on_response)
        wait_ms = 15000 if spec.get("wait_ms") is None else int(spec["wait_ms"])
        budget_ms = min(max(1000, wait_ms), _left_ms(deadline, later + SAFETY_S + MIN_SCREENSHOT_MS / 1000))
        ready, timed_out, status = False, False, None
        if budget_ms < MIN_SCREENSHOT_MS:
            timed_out = True
        else:
            try:
                response = page.goto(target["url"], wait_until="load", timeout=budget_ms)
                status = response.status if response is not None else None
                ready = True
            except Exception as exc:  # noqa: BLE001
                timed_out = "Timeout" in type(exc).__name__
                if not timed_out:
                    _push(page_errors, _clip(f"navigation failed: {exc}"))
        if ready:
            idle_ms = min(NETWORK_IDLE_MS, _left_ms(deadline, later + reserve))
            if idle_ms > 0:
                try:
                    page.wait_for_load_state("networkidle", timeout=idle_ms)
                except Exception:  # noqa: BLE001
                    pass
            settle_ms = min(SETTLE_MS, _left_ms(deadline, later + reserve))
            if settle_ms > 0:
                page.wait_for_timeout(settle_ms)
        until = deadline - reserve * max(1, int(remaining))
        live: dict = {"runtime": False}
        if ready:
            live = wait_for_data(page, until)
        metrics = {"horizontal_overflow": False, "text_chars": 0, "document_height": 0}
        try:
            metrics = page.evaluate(
                "() => ({horizontal_overflow: document.documentElement.scrollWidth > window.innerWidth + 1,"
                " text_chars: (document.body ? document.body.innerText.length : 0),"
                " document_height: document.documentElement.scrollHeight})"
            )
        except Exception:  # noqa: BLE001
            pass
        shot_args: dict = {"type": "png"}
        if spec.get("full_page"):
            height = min(int(metrics.get("document_height") or target["height"]), MAX_FULL_PAGE_HEIGHT)
            shot_args.update({"full_page": True, "clip": {"x": 0, "y": 0, "width": target["width"], "height": height}})
        png, live = capture(page, shot_args, deadline, until, live, page_errors)
        return {
            "label": target["label"],
            "width": target["width"],
            "height": target["height"],
            "final_url": redact(page.url),
            "http_status": status,
            "ready": ready,
            "timed_out": timed_out,
            "console_errors": console_errors,
            "page_errors": page_errors,
            "failed_requests": failed,
            "horizontal_overflow": bool(metrics.get("horizontal_overflow")),
            "text_chars": int(metrics.get("text_chars") or 0),
            "live_data": live,
            "png_b64": base64.b64encode(png).decode() if png else "",
        }
    finally:
        context.close()


def render_all(browser, spec: dict, deadline: float, results: list) -> list:
    targets = list(spec["targets"])
    for index, target in enumerate(targets):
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
        results.append(render_one(browser, target, spec, deadline, remaining=len(targets) - index))
    return results


def main() -> int:
    try:
        spec = json.loads(base64.urlsafe_b64decode(sys.argv[1]))
    except Exception:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": "bad_spec"}))
        return 2
    deadline = job_deadline(spec)
    if not os.path.exists(CHROMIUM):
        print(json.dumps({"ok": False, "error": "browser_missing"}))
        return 5
    if not _wait_for_proxy(spec["proxy"], min(deadline, time.monotonic() + 15)):
        print(json.dumps({"ok": False, "error": "proxy_unreachable"}))
        return 3
    from playwright.sync_api import sync_playwright

    results: list = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=CHROMIUM, headless=True, args=_ARGS, proxy={"server": spec["proxy"]}
            )
            try:
                render_all(browser, spec, deadline, results)
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": "browser_failed", "detail": type(exc).__name__, "results": results}))
        return 4
    print(json.dumps({"ok": True, "results": results}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
