from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import socket
import sys
import time
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

CHROMIUM = "/usr/bin/chromium"
MAX_ITEMS = 50
MAX_TEXT = 500
MAX_FULL_PAGE_HEIGHT = 8000
SETTLE_MS = 500
READY_POLL_MS = 100
CAPTURE_RESERVE_S = 1.5
READY_MARKER_JS = "() => window.__agnesReady === true || document.querySelector('meta[name=\"agnes-ready\"]') !== null"
NETWORK_IDLE_MS = 3000
SCREENSHOT_MS = 10000
MIN_SCREENSHOT_MS = 500
DATA_POLL_MS = 250
EVALUATE_LIMIT_S = 2.0
SAFETY_S = 1.0
DEFAULT_CAPTURE_RESERVE_S = 10.0
SETTLED_JS = "() => (window.Agnes && typeof window.Agnes.settled === 'function') ? window.Agnes.settled() : null"
METRICS_JS = (
    "() => ({horizontal_overflow: document.documentElement.scrollWidth > window.innerWidth + 1,"
    " text_chars: (document.body ? document.body.innerText.length : 0),"
    " document_height: document.documentElement.scrollHeight})"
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
_RESERVE_SHARE = 0.5
DATA_PROBE_S = 1.0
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


def scrub(text: str, secrets: tuple[str, ...] = ()) -> str:
    out = str(text)
    for secret in secrets:
        if secret:
            out = out.replace(secret, "REDACTED")
    return out


def _clip(text: str, secrets: tuple[str, ...] = ()) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f]", " ", redact_text(scrub(str(text), secrets)))[:MAX_TEXT]


def _now() -> float:
    return time.monotonic()


def _wall_ms() -> float:
    return time.time() * 1000


def _push(bucket: list, item) -> None:
    if len(bucket) < MAX_ITEMS:
        bucket.append(item)


def _wait_for_proxy(proxy: str, deadline: float) -> bool:
    parts = urlsplit(proxy)
    while _now() < deadline:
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


async def _wait_for_ready_marker(page, until: float) -> bool:
    while True:
        remaining_ms = int((until - _now()) * 1000)
        if remaining_ms <= 0:
            return False
        try:
            await asyncio.wait_for(
                page.wait_for_function(READY_MARKER_JS, timeout=remaining_ms, polling=READY_POLL_MS),
                timeout=remaining_ms / 1000 + 0.5,
            )
            return True
        except Exception as exc:  # noqa: BLE001
            if "Timeout" in type(exc).__name__:
                return False
            try:
                await page.wait_for_timeout(READY_POLL_MS)
            except Exception:  # noqa: BLE001
                return False


def job_deadline(spec: dict) -> float:
    now = _now()
    deadline = now + float(spec.get("deadline_s") or 60)
    at = spec.get("deadline_at")
    if isinstance(at, (int, float)) and not isinstance(at, bool):
        deadline = min(deadline, now + float(at) - time.time() - SAFETY_S)
    return deadline


def _left_ms(deadline: float, keep_s: float = 0.0) -> int:
    return int((deadline - keep_s - _now()) * 1000)


class _Unanswered(Exception):
    pass


async def _evaluate(page, script: str, deadline: float, page_errors: list) -> object:
    limit = min(EVALUATE_LIMIT_S, deadline - SAFETY_S - CAPTURE_RESERVE_S - _now())
    if limit <= 0:
        raise _Unanswered
    try:
        return await asyncio.wait_for(page.evaluate(script), timeout=limit)
    except asyncio.TimeoutError:
        _push(page_errors, "page did not answer: script evaluation timed out")
        raise _Unanswered from None


async def _observe(page, deadline: float, page_errors: list) -> dict | None:
    try:
        value = await _evaluate(page, SETTLED_JS, deadline, page_errors)
    except Exception:  # noqa: BLE001
        return None
    return value if isinstance(value, dict) else None


def _bounded(observed: dict) -> dict:
    queries = observed.get("queries")
    return {**observed, "queries": queries[:MAX_ITEMS] if isinstance(queries, list) else []}


async def wait_for_data(page, until: float, deadline: float, page_errors: list) -> dict:
    observed = await _observe(page, deadline, page_errors)
    if observed is None:
        return {"runtime": False}
    steady = None
    while True:
        settled = bool(observed.get("settled"))
        if settled and steady is not None and steady == observed.get("generation"):
            return {"runtime": True, "observed": _bounded(observed), "timed_out": False}
        steady = observed.get("generation") if settled else None
        left_ms = int((until - _now()) * 1000)
        if left_ms <= 0:
            result = {"runtime": True, "observed": _bounded(observed), "timed_out": not settled}
            if settled:
                result["unstable"] = True
            return result
        await page.wait_for_timeout(min(DATA_POLL_MS, left_ms))
        observed = await _observe(page, deadline, page_errors) or observed


async def _shoot(page, shot_args: dict, deadline: float, page_errors: list) -> bytes:
    timeout = max(MIN_SCREENSHOT_MS, min(SCREENSHOT_MS, _left_ms(deadline, SAFETY_S)))
    try:
        return await asyncio.wait_for(
            page.screenshot(**{**shot_args, "timeout": timeout}), timeout=timeout / 1000 + 0.5
        )
    except Exception as exc:  # noqa: BLE001
        _push(page_errors, _clip(f"screenshot failed: {type(exc).__name__}"))
        return b""


async def _generation(page, deadline: float, page_errors: list) -> object:
    observed = await _observe(page, deadline, page_errors)
    return None if observed is None else observed.get("generation")


async def capture(
    page, shot_args: dict, deadline: float, until: float, live: dict, page_errors: list
) -> tuple[bytes, dict]:
    if not live.get("runtime"):
        return await _shoot(page, shot_args, deadline, page_errors), live
    png = b""
    for attempt in range(2):
        before = await _generation(page, deadline, page_errors)
        png = await _shoot(page, shot_args, deadline, page_errors)
        after = await _generation(page, deadline, page_errors)
        expected = (live.get("observed") or {}).get("generation")
        if not png or before is None or after is None:
            return png, live
        if before == after == expected:
            return png, {k: v for k, v in live.items() if k != "unstable"}
        if attempt == 0:
            live = await wait_for_data(page, until, deadline, page_errors)
            if not live.get("runtime"):
                return png, live
    return png, {**live, "unstable": True}


async def _refusal_code(resp, deadline: float) -> str | None:
    limit = min(EVALUATE_LIMIT_S, deadline - SAFETY_S - _now())
    if limit <= 0:
        return None
    try:
        body = await asyncio.wait_for(resp.json(), timeout=limit)
    except Exception:  # noqa: BLE001
        return None
    code = body.get("error") if isinstance(body, dict) else None
    return code if isinstance(code, str) else None


async def _recovered_reads(held: list, live: dict, deadline: float, page_errors: list) -> set[str]:
    done = {
        str(q.get("name")): q
        for q in (live.get("observed") or {}).get("queries") or []
        if isinstance(q, dict) and q.get("state") == "ready"
    }
    recovered: set[str] = set()
    for query, entry, resp, at in held:
        landed = done.get(query)
        done_at = landed.get("done_at") if landed else None
        if not isinstance(done_at, (int, float)) or done_at < at:
            continue
        if await _refusal_code(resp, deadline) == "refresh_required":
            recovered.add(entry["url"])
    return recovered


async def render_one(browser, target: dict, spec: dict, deadline: float, remaining: int = 1) -> dict:
    secrets = tuple(str(c.get("value") or "") for c in spec.get("cookies") or [])
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed: list[dict] = []
    own_host = (urlsplit(str(target["url"])).hostname or "").lower()
    own_host_server_error = False
    target_parts = urlsplit(str(target["url"]))
    own_origin = (target_parts.scheme.lower(), target_parts.netloc.lower())
    segments = target_parts.path.split("/")
    data_base = f"/p/{segments[2]}/data/" if len(segments) > 2 and segments[1] == "p" and segments[2] else None
    held_responses: list[tuple[str, dict, object, float]] = []
    held_console: list[tuple[str, str]] = []
    skipped = {"label": target["label"], "width": target["width"], "height": target["height"], "skipped": "deadline"}
    viewport_floor = SAFETY_S + CAPTURE_RESERVE_S + DATA_PROBE_S
    left_s = max(0.0, deadline - _now())
    if left_s < viewport_floor:
        return skipped
    count = max(1, min(int(remaining), int(left_s // viewport_floor)))
    share = left_s / count
    reserve = min(float(spec.get("capture_reserve_s") or DEFAULT_CAPTURE_RESERVE_S), share * _RESERVE_SHARE)
    later = max(reserve, viewport_floor) * (count - 1)

    def refresh_request(url: object, status: int, method: str = "GET") -> str | None:
        if status != 409 or method != "GET" or data_base is None:
            return None
        parts = urlsplit(str(url))
        if (parts.scheme.lower(), parts.netloc.lower()) != own_origin or not parts.path.startswith(data_base):
            return None
        rest = parts.path[len(data_base) :]
        name = unquote(rest) if rest and "/" not in rest else None
        return name

    context = await browser.new_context(
        viewport={"width": int(target["width"]), "height": int(target["height"])},
        color_scheme=spec.get("color_scheme") or "light",
        accept_downloads=False,
        java_script_enabled=True,
    )
    try:
        await context.add_init_script(script=_BLOCK_SERVICE_WORKERS)
        cookies = _browser_cookies(spec)
        if cookies:
            await context.add_cookies(cookies)
        page = await context.new_page()

        def on_console(msg) -> None:
            if msg.type != "error":
                return
            location = getattr(msg, "location", None)
            url = location.get("url") if isinstance(location, dict) else None
            query = refresh_request(url, 409) if url and "409" in str(msg.text) else None
            if query is not None:
                held_console.append((str(url), _clip(msg.text, secrets)))
                return
            _push(console_errors, _clip(msg.text, secrets))

        def on_response(resp) -> None:
            nonlocal own_host_server_error
            if resp.status >= 500 and (urlsplit(str(resp.url)).hostname or "").lower() == own_host:
                own_host_server_error = True
            method = str(getattr(getattr(resp, "request", None), "method", "") or "GET")
            query = refresh_request(resp.url, int(resp.status), method)
            entry = {"url": scrub(redact(resp.url), secrets), "status": int(resp.status)}
            if query is not None:
                held_responses.append((query, entry, resp, _wall_ms()))
            elif resp.status >= 400:
                _push(failed, entry)

        def on_failed(req) -> None:
            _push(failed, {"url": scrub(redact(req.url), secrets), "error": _clip(req.failure or "failed", secrets)})

        def on_page_error(exc) -> None:
            _push(page_errors, _clip(exc, secrets))

        page.on("console", on_console)
        page.on("pageerror", on_page_error)
        page.on("requestfailed", on_failed)
        page.on("response", on_response)
        wait_ms = 15000 if spec.get("wait_ms") is None else int(spec["wait_ms"])
        budget_ms = min(max(1000, wait_ms), _left_ms(deadline, later + viewport_floor))
        ready, timed_out, status = False, False, None
        if budget_ms < MIN_SCREENSHOT_MS:
            return skipped
        try:
            response = await page.goto(target["url"], wait_until="load", timeout=budget_ms)
            status = response.status if response is not None else None
            ready = True
        except Exception as exc:  # noqa: BLE001
            timed_out = "Timeout" in type(exc).__name__
            if not timed_out:
                _push(page_errors, _clip(f"navigation failed: {exc}", secrets))
        marker = None
        if ready:
            if spec.get("ready_marker"):
                marker_until = min(_now() + wait_ms / 1000, deadline - later - CAPTURE_RESERVE_S)
                marker = "seen" if await _wait_for_ready_marker(page, marker_until) else "absent"
            idle_ms = min(NETWORK_IDLE_MS, _left_ms(deadline, later + reserve))
            if marker != "seen" and idle_ms > 0:
                try:
                    await page.wait_for_load_state("networkidle", timeout=idle_ms)
                except Exception:  # noqa: BLE001
                    pass
            settle_ms = min(SETTLE_MS, _left_ms(deadline, later + reserve))
            if settle_ms > 0:
                await page.wait_for_timeout(settle_ms)
        until = deadline - later - reserve
        live: dict = {"runtime": False}
        if ready:
            live = await wait_for_data(page, until, deadline, page_errors)
        metrics: dict = {"horizontal_overflow": False, "text_chars": 0, "document_height": 0}
        try:
            measured = await _evaluate(page, METRICS_JS, deadline, page_errors)
            if isinstance(measured, dict):
                metrics = measured
        except Exception:  # noqa: BLE001
            pass
        shot_args: dict = {"type": "png"}
        if spec.get("full_page"):
            height = min(int(metrics.get("document_height") or target["height"]), MAX_FULL_PAGE_HEIGHT)
            shot_args.update({"full_page": True, "clip": {"x": 0, "y": 0, "width": target["width"], "height": height}})
        png, live = await capture(page, shot_args, deadline, until, live, page_errors)
        recovered = await _recovered_reads(held_responses, live, deadline, page_errors)
        for query, entry, _resp, _at in held_responses:
            if entry["url"] not in recovered:
                _push(failed, entry)
        for url, text in held_console:
            if scrub(redact(url), secrets) not in recovered:
                _push(console_errors, text)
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
            "live_data": live,
            "png_b64": base64.b64encode(png).decode() if png else "",
        }
    finally:
        try:
            await asyncio.wait_for(context.close(), timeout=max(0.1, min(2.0, deadline - _now())))
        except Exception:  # noqa: BLE001
            pass


async def render_all(browser, spec: dict, deadline: float, results: list) -> list:
    targets = list(spec["targets"])
    for index, target in enumerate(targets):
        if _now() > deadline - 2:
            results.append(
                {
                    "label": target["label"],
                    "width": target["width"],
                    "height": target["height"],
                    "skipped": "deadline",
                }
            )
            continue
        results.append(await render_one(browser, target, spec, deadline, remaining=len(targets) - index))
    return results


async def _run_browser(spec: dict, deadline: float, results: list) -> None:
    from playwright.async_api import async_playwright

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=CHROMIUM, headless=True, args=_ARGS, proxy={"server": spec["proxy"]}
        )
        try:
            await render_all(browser, spec, deadline, results)
        finally:
            await browser.close()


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
    if not _wait_for_proxy(spec["proxy"], min(deadline, _now() + 15)):
        print(json.dumps({"ok": False, "error": "proxy_unreachable"}))
        return 3
    results: list = []
    try:
        asyncio.run(_run_browser(spec, deadline, results))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": "browser_failed", "detail": type(exc).__name__, "results": results}))
        return 4
    print(json.dumps({"ok": True, "results": results}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
