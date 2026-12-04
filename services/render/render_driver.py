from __future__ import annotations

import asyncio
import base64
import json
import os
import posixpath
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
NETWORK_IDLE_MS = 3000
UNMARKED_IDLE_RESERVE_S = 8.0
SCREENSHOT_MS = 10000
MIN_SCREENSHOT_MS = 500
DATA_POLL_MS = 250
EVALUATE_LIMIT_S = 2.0
SAFETY_S = 1.0
DEFAULT_CAPTURE_RESERVE_S = 10.0
SETTLED_JS = "() => (window.Agnes && typeof window.Agnes.settled === 'function') ? window.Agnes.settled() : null"
TRACE_DOM_JS = """function (o) {
  var FORMATS = {number: 1, percent: 1, currency: 1, text: 1};
  var RESULT = /^[A-Za-z0-9_-]{1,64}$/;
  var view = o.clip || {x: window.scrollX, y: window.scrollY, width: window.innerWidth, height: window.innerHeight};
  function name(v) { v = typeof v === "string" ? v.trim() : ""; return v && v.length <= 200 ? v : null; }
  function selectorOf(el) {
    var parts = [];
    for (var n = el; n && n.nodeType === 1; n = n.parentElement) {
      if (n.id) { parts.unshift("#" + CSS.escape(n.id)); break; }
      var i = 1;
      for (var s = n.previousElementSibling; s; s = s.previousElementSibling) { if (s.tagName === n.tagName) { i += 1; } }
      parts.unshift(n.tagName.toLowerCase() + (n.parentElement ? ":nth-of-type(" + i + ")" : ""));
    }
    var joined = parts.join(" > ");
    return joined.length <= 300 ? joined : "";
  }
  function near(el, root, attr) { var h = el.closest("[" + attr + "]"); return h && root.contains(h) ? h : null; }
  function transparent(color) {
    if (color === "transparent") { return true; }
    var m = /^rgba?[(]([^)]*)[)]$/.exec(color || "");
    if (!m) { return false; }
    var parts = m[1].split("/").join(",").split(" ").join(",").split(",").filter(Boolean);
    return parts.length === 4 && parseFloat(parts[3]) === 0;
  }
  function flattened(transform) {
    var m = /^matrix(3d)?[(]([^)]*)[)]$/.exec(transform || "");
    if (!m) { return false; }
    var v = m[2].split(",").map(Number);
    var det = m[1] ? det4(v) : v[0] * v[3] - v[1] * v[2];
    return !(Math.abs(det) > 1e-12);
  }
  function det4(v) {
    var rows = [v.slice(0, 4), v.slice(4, 8), v.slice(8, 12), v.slice(12, 16)];
    var det = 1;
    for (var c = 0; c < 4; c++) {
      var pivot = c;
      for (var r = c + 1; r < 4; r++) { if (Math.abs(rows[r][c]) > Math.abs(rows[pivot][c])) { pivot = r; } }
      if (!(Math.abs(rows[pivot][c]) > 1e-12)) { return 0; }
      if (pivot !== c) { var swap = rows[pivot]; rows[pivot] = rows[c]; rows[c] = swap; det = -det; }
      det *= rows[c][c];
      for (var below = c + 1; below < 4; below++) {
        var factor = rows[below][c] / rows[c][c];
        for (var k = c; k < 4; k++) { rows[below][k] -= factor * rows[c][k]; }
      }
    }
    return det;
  }
  function set(value) { return !!value && value !== "none"; }
  function decorated(content) { return !!content && content !== "none" && content !== "normal" && content !== '""' && content !== "''"; }
  function pseudo(n) { return decorated(getComputedStyle(n, "::before").content) || decorated(getComputedStyle(n, "::after").content); }
  var REPLACED = {IMG: 1, SVG: 1, CANVAS: 1, VIDEO: 1, IFRAME: 1, INPUT: 1, OBJECT: 1, EMBED: 1};
  function risk(el, root) {
    var inner = Array.prototype.slice.call(el.querySelectorAll("*"));
    for (var i = 0; i < inner.length; i++) {
      if (REPLACED[String(inner[i].tagName).toUpperCase()] === 1 || pseudo(inner[i])) { return "styled_content"; }
    }
    var local = true;
    for (var n = el; n; n = n.parentElement) {
      var st = getComputedStyle(n);
      if (local && pseudo(n)) { return "styled_content"; }
      if (local && overflows(n, st)) { return "truncated_text"; }
      if (set(st.clipPath) || set(st.maskImage) || set(st.webkitMaskImage) || flattened(st.transform)) {
        return "obscured";
      }
      if (local && (set(st.filter) || (n === el && transparent(st.color)))) { return "obscured"; }
      if (n === root) { local = false; }
    }
    return null;
  }
  function overflows(n, st) {
    var acrossX = st.overflowX === "hidden" || st.overflowX === "clip" || st.textOverflow === "ellipsis";
    var acrossY = st.overflowY === "hidden" || st.overflowY === "clip";
    return (acrossX && n.scrollWidth > n.clientWidth) || (acrossY && n.scrollHeight > n.clientHeight);
  }
  function rowOf(holder) {
    var text = holder ? holder.getAttribute("data-agnes-row") : null;
    return text !== null && /^[0-9]{1,7}$/.test(text) ? Number(text) : null;
  }
  function shown(el) {
    if (!el.getClientRects().length || getComputedStyle(el).visibility !== "visible") { return false; }
    for (var n = el; n; n = n.parentElement) {
      var style = getComputedStyle(n);
      if (style.display === "none" || parseFloat(style.opacity) === 0) { return false; }
    }
    var r = el.getBoundingClientRect();
    var x = r.left + window.scrollX, y = r.top + window.scrollY;
    return r.width > 0 && r.height > 0 && x < view.x + view.width && x + r.width > view.x &&
      y < view.y + view.height && y + r.height > view.y;
  }
  var seps = ",.";
  new Intl.NumberFormat().formatToParts(12345.6).forEach(function (p) {
    if (p.type === "group") { seps = p.value + seps.charAt(1); }
    if (p.type === "decimal") { seps = seps.charAt(0) + p.value; }
  });
  function typedKey(holder) {
    if (!holder) { return null; }
    var key = holder.getAttribute("data-agnes-key");
    var type = holder.getAttribute("data-agnes-key-type");
    if (type === "number" && key.trim() !== "" && isFinite(Number(key))) { return Number(key); }
    if (type === "boolean" && (key === "true" || key === "false")) { return key === "true"; }
    return key.slice(0, 200);
  }
  function entry(el) {
    var root = el.closest("[data-agnes-query],[data-agnes-dataset]");
    if (!root) { return null; }
    var dataset = root.getAttribute("data-agnes-dataset");
    var query = name(dataset !== null ? dataset : root.getAttribute("data-agnes-query"));
    var column = name(el.getAttribute("data-agnes-column"));
    if (!query || query.length > 64 || !column) { return null; }
    var keyField = near(el, root, "data-agnes-key-field");
    var format = near(el, root, "data-agnes-format");
    var source = near(el, root, "data-agnes-source");
    var result = near(el, root, "data-agnes-result");
    var origin = dataset !== null ? "static" : source && source.getAttribute("data-agnes-source") === "component" ? "component" : "author";
    var resultId = result ? result.getAttribute("data-agnes-result") : "";
    var formatName = format ? format.getAttribute("data-agnes-format") : "";
    return {
      selector: selectorOf(el), query: query,
      result: origin !== "static" && RESULT.test(resultId) ? resultId : null,
      key_field: keyField ? name(keyField.getAttribute("data-agnes-key-field")) : null,
      key: typedKey(near(el, root, "data-agnes-key")), field: column,
      format: FORMATS[formatName] === 1 ? formatName : null, source: origin,
      text: String(el.innerText || "").replace(/\\s+/g, " ").trim().slice(0, 200), separators: seps,
      unverifiable: risk(el, root),
      row: rowOf(near(el, root, "data-agnes-row"))
    };
  }
  var scopes = [document];
  if (o.selector) {
    var found = [];
    try { found = Array.prototype.slice.call(document.querySelectorAll(o.selector)); } catch (err) { found = []; }
    scopes = found.filter(function (s) { return !found.some(function (other) { return other !== s && other.contains(s); }); });
    if (!scopes.length) { return {scope_found: false, elements: [], hidden: 0, untraced: 0, total: 0, truncated: false}; }
  }
  function within(selector) {
    var out = [];
    scopes.forEach(function (scope) {
      if (scope !== document && scope.matches(selector)) { out.push(scope); }
      Array.prototype.slice.call(scope.querySelectorAll(selector)).forEach(function (el) { out.push(el); });
    });
    return out;
  }
  var cells = within("[data-agnes-column]");
  var elements = [], hidden = 0, total = 0;
  cells.forEach(function (el) {
    var item = entry(el);
    if (!item) { return; }
    if (!shown(el)) { hidden += 1; return; }
    total += 1;
    if (elements.length < o.max_elements) { elements.push(item); }
  });
  var untraced = 0;
  within("[data-agnes-query]").forEach(function (el) {
    if (!el.hasAttribute("data-agnes-column") && !el.querySelector("[data-agnes-column]") && shown(el)) { untraced += 1; }
  });
  return {scope_found: true, elements: elements, hidden: hidden, untraced: untraced, total: total, truncated: total > elements.length};
}"""
TRACE_WORLD = "agnes-render-trace"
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
ADMISSION_S = 3.0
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
    if _left_ms(deadline, SAFETY_S + CAPTURE_RESERVE_S) <= 0:
        return {"runtime": False, "no_time": True}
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


async def _isolated(page, script: str, arg: dict) -> object:
    session = await page.context.new_cdp_session(page)
    try:
        tree = await session.send("Page.getFrameTree")
        world = await session.send(
            "Page.createIsolatedWorld", {"frameId": tree["frameTree"]["frame"]["id"], "worldName": TRACE_WORLD}
        )
        answer = await session.send(
            "Runtime.evaluate",
            {
                "expression": f"({script})({json.dumps(arg)})",
                "contextId": world["executionContextId"],
                "returnByValue": True,
            },
        )
    finally:
        try:
            await session.detach()
        except Exception:  # noqa: BLE001
            pass
    if answer.get("exceptionDetails"):
        raise RuntimeError("trace script failed")
    return (answer.get("result") or {}).get("value")


async def observe_dom(page, options: dict, deadline: float, page_errors: list) -> dict:
    limit = min(EVALUATE_LIMIT_S, deadline - SAFETY_S - CAPTURE_RESERVE_S - _now())
    if limit <= 0:
        return {"state": "unobservable", "reason": "no_time_to_check"}
    try:
        value = await asyncio.wait_for(_isolated(page, TRACE_DOM_JS, options), timeout=limit)
    except asyncio.TimeoutError:
        _push(page_errors, "page did not answer: trace timed out")
        return {"state": "unobservable", "reason": "page_did_not_answer"}
    except Exception:  # noqa: BLE001
        return {"state": "unobservable", "reason": "trace_failed"}
    if not isinstance(value, dict):
        return {"state": "unobservable", "reason": "trace_failed"}
    elements = value.get("elements")
    return {**value, "elements": elements if isinstance(elements, list) else [], "state": "observed"}


def _with_trace(live: dict, taken: dict | None, state: str, before: object, after: object) -> dict:
    if taken is None:
        return live
    if taken.get("state") == "unobservable":
        return {**live, "trace": taken}
    return {
        **live,
        "trace": {**taken, "state": state, "generation_at_trace": before, "generation_at_screenshot": after},
    }


async def capture(
    page, shot_args: dict, deadline: float, until: float, live: dict, page_errors: list, trace: dict | None = None
) -> tuple[bytes, dict]:
    if not live.get("runtime"):
        png = await _shoot(page, shot_args, deadline, page_errors)
        if trace is None:
            return png, live
        return png, {**live, "trace": {"state": "unobservable", "reason": "no_live_data_runtime"}}
    png = b""
    taken: dict | None = None
    before: object = None
    after: object = None
    measured = False
    for attempt in range(2):
        before = await _generation(page, deadline, page_errors)
        taken = await observe_dom(page, trace, deadline, page_errors) if trace is not None else None
        png = await _shoot(page, shot_args, deadline, page_errors)
        after = await _generation(page, deadline, page_errors)
        expected = (live.get("observed") or {}).get("generation")
        measured = before is not None and after is not None
        if not png:
            lost = {"state": "unobservable", "reason": "no_screenshot"} if taken is not None else None
            return png, _with_trace(live, lost, "", before, after)
        if not measured and trace is None:
            return png, live
        if measured and before == after == expected:
            return png, _with_trace(
                {k: v for k, v in live.items() if k != "unstable"}, taken, "collected", before, after
            )
        if attempt == 0:
            live = await wait_for_data(page, until, deadline, page_errors)
            if not live.get("runtime"):
                lost = {"state": "unobservable", "reason": "no_live_data_runtime"} if taken is not None else None
                return png, _with_trace(live, lost, "", before, after)
    return png, _with_trace({**live, "unstable": True} if measured else live, taken, "unstable", before, after)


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
    data_root = f"/p/{segments[2]}/data" if len(segments) > 2 and segments[1] == "p" and segments[2] else None
    count = max(1, int(remaining))
    share = max(0.0, deadline - _now()) / count
    reserve = min(float(spec.get("capture_reserve_s") or DEFAULT_CAPTURE_RESERVE_S), share * _RESERVE_SHARE)

    runtime_urls: set[str] = set()
    other_urls: set[str] = set()
    held_console: list[tuple[str, str]] = []

    def runtime_request(request: object) -> bool:
        headers = getattr(request, "headers", None)
        marked = isinstance(headers, dict) and headers.get("x-agnes-runtime") == "1"
        return spec.get("live_data") is True and marked and live_data_route(getattr(request, "url", None))

    def live_data_route(url: object) -> bool:
        if data_root is None or not url:
            return False
        parts = urlsplit(str(url))
        if (parts.scheme.lower(), parts.netloc.lower()) != own_origin:
            return False
        path = posixpath.normpath(parts.path or "/")
        return path == data_root or path.startswith(data_root + "/")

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
            if live_data_route(url) and str(msg.text).startswith("Failed to load resource"):
                held_console.append((str(url), _clip(msg.text, secrets)))
                return
            _push(console_errors, _clip(msg.text, secrets))

        def on_response(resp) -> None:
            nonlocal own_host_server_error
            if resp.status >= 500 and (urlsplit(str(resp.url)).hostname or "").lower() == own_host:
                own_host_server_error = True
            if resp.status < 400:
                return
            if runtime_request(getattr(resp, "request", None)):
                runtime_urls.add(str(resp.url))
                return
            other_urls.add(str(resp.url))
            _push(failed, {"url": scrub(redact(resp.url), secrets), "status": int(resp.status)})

        def on_failed(req) -> None:
            if runtime_request(req):
                runtime_urls.add(str(req.url))
                return
            other_urls.add(str(req.url))
            _push(failed, {"url": scrub(redact(req.url), secrets), "error": _clip(req.failure or "failed", secrets)})

        def on_page_error(exc) -> None:
            _push(page_errors, _clip(exc, secrets))

        page.on("console", on_console)
        page.on("pageerror", on_page_error)
        page.on("requestfailed", on_failed)
        page.on("response", on_response)
        wait_ms = 15000 if spec.get("wait_ms") is None else int(spec["wait_ms"])
        budget_ms = max(1000, min(wait_ms, _left_ms(deadline) - 3000))
        ready, timed_out, status = False, False, None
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
                marker_until = min(_now() + wait_ms / 1000, deadline - CAPTURE_RESERVE_S)
                marker = "seen" if await _wait_for_ready_marker(page, marker_until) else "absent"
            idle_cap = min(NETWORK_IDLE_MS, budget_ms)
            if marker == "absent":
                idle_cap = max(idle_cap, _left_ms(deadline, UNMARKED_IDLE_RESERVE_S))
            idle_ms = min(idle_cap, _left_ms(deadline, CAPTURE_RESERVE_S))
            if marker != "seen" and idle_ms > 0:
                try:
                    await page.wait_for_load_state("networkidle", timeout=idle_ms)
                except Exception:  # noqa: BLE001
                    pass
            await page.wait_for_timeout(SETTLE_MS)
        until = min(
            deadline - reserve * count,
            _now() + (deadline - _now()) / count - reserve,
            deadline - reserve - (count - 1) * (ADMISSION_S + reserve),
        )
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
        trace_options = None
        if spec.get("trace") is True:
            trace_options = {"max_elements": int(spec.get("trace_max_elements") or 500), "clip": shot_args.get("clip")}
            if isinstance(spec.get("trace_selector"), str) and spec["trace_selector"]:
                trace_options["selector"] = spec["trace_selector"]
        png, live = await capture(page, shot_args, deadline, until, live, page_errors, trace_options)
        traced = live.pop("trace", None) if isinstance(live, dict) else None
        for url, text in held_console:
            if url not in runtime_urls or url in other_urls:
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
            **({"trace": traced} if trace_options is not None else {}),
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
        if _now() > deadline - ADMISSION_S:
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
