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
MAX_BLOCK_ITEMS = 20_000
SETTLE_MS = 500
_BLOCK_SERVICE_WORKERS = (
    "try { if (navigator.serviceWorker) { navigator.serviceWorker.register = async () => undefined; } } catch (e) {}"
)
_EXTRACT_BLOCKS = r"""
() => {
  const SKIP = new Set(["SCRIPT","STYLE","NOSCRIPT","TEMPLATE","SVG","HEAD","TITLE","IFRAME","OBJECT","CANVAS",
                        "BUTTON","SELECT","PRE","MATH","INPUT","TEXTAREA"]);
  const BLOCK = new Set(["P","DIV","SECTION","ARTICLE","HEADER","FOOTER","MAIN","ASIDE","LI","UL","OL","DL","DT","DD",
                         "H1","H2","H3","H4","H5","H6","BLOCKQUOTE","FIGURE","FIGCAPTION","BR","HR","DETAILS",
                         "SUMMARY","NAV","FORM","FIELDSET","LEGEND","CAPTION"]);
  const out = [];
  let current = [];
  const flush = () => { const t = current.join("").replace(/\s+/g, " ").trim(); current = []; if (t) out.push({text: t}); };
  const hidden = (el) => {
    if (el.hasAttribute("hidden") || el.getAttribute("aria-hidden") === "true") return true;
    const s = getComputedStyle(el);
    if (s.display === "none" || s.visibility === "hidden" || s.visibility === "collapse") return true;
    return s.display !== "contents" && typeof el.checkVisibility === "function" && !el.checkVisibility();
  };
  const shown = (n) => n.tagName === "DETAILS" && !n.open
    ? Array.from(n.children).filter((c) => c.tagName === "SUMMARY").slice(0, 1)
    : n.childNodes;
  const cellText = (el) => {
    const parts = [];
    const walk = (n) => {
      if (n.nodeType === 3) { parts.push(n.nodeValue); return; }
      if (n.nodeType !== 1 || SKIP.has(n.tagName) || hidden(n)) return;
      if (n.tagName === "IMG" && n.alt) { parts.push(" " + n.alt + " "); return; }
      for (const c of shown(n)) walk(c);
      if (BLOCK.has(n.tagName)) parts.push(" ");
    };
    walk(el);
    return parts.join("").replace(/\s+/g, " ").trim();
  };
  const table = (el) => {
    flush();
    const cap = el.querySelector(":scope > caption");
    if (cap && !hidden(cap)) { const t = cellText(cap); if (t) out.push({text: t}); }
    const rows = [];
    for (const tr of el.querySelectorAll(":scope > tr, :scope > thead > tr, :scope > tbody > tr, :scope > tfoot > tr")) {
      if (hidden(tr) || (tr.parentElement !== el && hidden(tr.parentElement))) continue;
      const row = [];
      for (const cell of tr.children) {
        if (!["TD","TH"].includes(cell.tagName) || hidden(cell)) continue;
        row.push([cellText(cell), cell.tagName === "TH"]);
      }
      if (row.some(([t]) => t)) rows.push(row);
    }
    out.push({table: rows});
  };
  const walk = (n) => {
    if (n.nodeType === 3) { current.push(n.nodeValue); return; }
    if (n.nodeType !== 1) return;
    if (SKIP.has(n.tagName) || hidden(n)) return;
    if (n.tagName === "TABLE") { table(n); return; }
    if (n.tagName === "IMG") { if (n.alt) current.push(" " + n.alt + " "); return; }
    const block = BLOCK.has(n.tagName);
    if (block) flush();
    for (const c of shown(n)) walk(c);
    if (block) flush();
  };
  if (document.body) walk(document.body);
  flush();
  return out;
}
"""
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


def render_one(browser, target: dict, spec: dict, deadline: float) -> dict:
    console_errors: list[str] = []
    page_errors: list[str] = []
    failed: list[dict] = []
    context = browser.new_context(
        viewport={"width": int(target["width"]), "height": int(target["height"])},
        color_scheme=spec.get("color_scheme") or "light",
        accept_downloads=False,
        java_script_enabled=True,
    )
    try:
        context.add_init_script(script=_BLOCK_SERVICE_WORKERS)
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
                _push(page_errors, _clip(f"navigation failed: {exc}"))
        if ready:
            try:
                page.wait_for_load_state("networkidle", timeout=min(3000, budget_ms))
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
        blocks = None
        blocks_truncated = False
        if ready and spec.get("extract") == "blocks":
            try:
                found = page.evaluate(_EXTRACT_BLOCKS)
                if isinstance(found, list):
                    blocks = found[:MAX_BLOCK_ITEMS]
                    blocks_truncated = len(found) > MAX_BLOCK_ITEMS
            except Exception as exc:  # noqa: BLE001
                _push(page_errors, _clip(f"text extraction failed: {type(exc).__name__}"))
        png = b""
        if spec.get("screenshot", True):
            shot_args: dict = {"type": "png", "timeout": 10000}
            if spec.get("full_page"):
                height = min(int(metrics.get("document_height") or target["height"]), MAX_FULL_PAGE_HEIGHT)
                shot_args.update(
                    {"full_page": True, "clip": {"x": 0, "y": 0, "width": target["width"], "height": height}}
                )
            try:
                png = page.screenshot(**shot_args)
            except Exception as exc:  # noqa: BLE001
                _push(page_errors, _clip(f"screenshot failed: {type(exc).__name__}"))
        item = {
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
            "png_b64": base64.b64encode(png).decode() if png else "",
        }
        if blocks is not None:
            item["blocks"] = blocks
            item["blocks_truncated"] = blocks_truncated
        return item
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
