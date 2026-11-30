#!/usr/bin/env python3
"""Page-quality probe: layout shift, overflow, skeleton flashes, JS bytes and timings.

Opens the key page set in headless Chrome through Playwright at three widths,
repeats each cell, and writes JSON plus a Markdown report stamped with the
commit and the instance version. Report only: the exit code is 0 unless the
probe itself cannot run.
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]

SCHEMA_VERSION = 1

WIDTHS: tuple[int, ...] = (1440, 768, 375)
VIEWPORT_HEIGHT = 900

DEFAULT_RUNS = 3
DEFAULT_TBT_RUNS = 1
DEFAULT_CPU_THROTTLE = 4

NAVIGATION_TIMEOUT_MS = 30_000
IDLE_TIMEOUT_MS = 15_000
QUIET_MS = 500
QUIET_TIMEOUT_MS = 15_000
LAYOUT_SETTLE_FRAMES = 2

BUDGET_CLS = 0.1
BUDGET_OVERFLOW_PX = 2
BUDGET_TBT_MS = 200
BUDGET_SKELETON_FLASH_MS = 500

LOADING_PLACEHOLDERS = "[data-skeleton], [data-page-skeleton]"
SHIFT_SOURCES_PER_RUN = 3
SHIFT_NOTE_MIN_CLS = 0.05
SHIFT_SELECTOR_LIMIT = 80


@dataclass(frozen=True)
class Page:
    key: str
    path: str
    label: str


PAGES: tuple[Page, ...] = (
    Page("home", "/home", "Home"),
    Page("chat", "/chat", "Chat"),
    Page("chats", "/chats", "Chats"),
    Page("library", "/library", "Library"),
    Page("library_available", "/library?scope=available", "Library ?scope=available"),
    Page("agents", "/agents", "Agents"),
    Page("artifacts", "/artifacts", "Artifacts"),
    Page("inbox", "/inbox", "Inbox"),
    Page("admin_people", "/admin/access/people", "Admin People"),
    Page("settings", "/settings", "Settings"),
)

INIT_SCRIPT = """
(() => {
  const placeholders = %(placeholders)s;
  const state = {
    shifts: [],
    lcp: null,
    fcp: null,
    longTasks: [],
    skeletonEpisodes: [],
    commits: 0,
    lastMutation: 0,
    inflight: 0,
  };
  window.__uiProbe = state;

  const describe = (node) => {
    if (!node || node.nodeType !== 1) return node && node.nodeName ? node.nodeName.toLowerCase() : '?';
    let text = node.tagName.toLowerCase();
    if (node.id) text += '#' + node.id;
    const cls = typeof node.className === 'string' ? node.className.trim().split(/\\s+/).filter(Boolean) : [];
    if (cls.length) text += '.' + cls.slice(0, 3).join('.');
    return text.slice(0, %(selectorLimit)d);
  };

  const observe = (type, handler, extra) => {
    try {
      new PerformanceObserver((list) => list.getEntries().forEach(handler)).observe(
        Object.assign({type, buffered: true}, extra || {}));
    } catch (e) {}
  };

  observe('layout-shift', (entry) => {
    if (entry.hadRecentInput) return;
    state.shifts.push({
      t: entry.startTime,
      value: entry.value,
      sources: (entry.sources || []).map((s) => ({
        node: describe(s.node),
        prev: [s.previousRect.x, s.previousRect.y, s.previousRect.width, s.previousRect.height].map(Math.round),
        curr: [s.currentRect.x, s.currentRect.y, s.currentRect.width, s.currentRect.height].map(Math.round),
      })),
    });
  });
  observe('largest-contentful-paint', (entry) => { state.lcp = entry.startTime; });
  observe('paint', (entry) => { if (entry.name === 'first-contentful-paint') state.fcp = entry.startTime; });
  observe('longtask', (entry) => { state.longTasks.push({t: entry.startTime, d: entry.duration}); });

  const hook = {
    supportsFiber: true,
    renderers: new Map(),
    inject(renderer) { const id = this.renderers.size + 1; this.renderers.set(id, renderer); return id; },
    onCommitFiberRoot() { state.commits += 1; },
    onCommitFiberUnmount() {},
    onPostCommitFiberRoot() {},
    checkDCE() {},
  };
  if (!window.__REACT_DEVTOOLS_GLOBAL_HOOK__) window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = hook;

  const nativeFetch = window.fetch;
  if (nativeFetch) {
    window.fetch = function (...args) {
      state.inflight += 1;
      const done = () => { state.inflight -= 1; state.lastMutation = Math.max(state.lastMutation, performance.now()); };
      const promise = nativeFetch.apply(this, args);
      promise.then(done, done);
      return promise;
    };
  }
  const nativeSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function (...args) {
    state.inflight += 1;
    this.addEventListener('loadend', () => {
      state.inflight -= 1;
      state.lastMutation = Math.max(state.lastMutation, performance.now());
    }, {once: true});
    return nativeSend.apply(this, args);
  };

  let open = null;
  let previous = new Set();
  const sample = () => {
    const now = performance.now();
    const visible = new Set(Array.from(document.querySelectorAll(placeholders)).filter((el) =>
      el.checkVisibility ? el.checkVisibility({visibilityProperty: true}) : el.getClientRects().length > 0));
    const carried = Array.from(visible).some((el) => previous.has(el));
    if (visible.size && open && !carried) {
      open.end = now;
      open = null;
    }
    if (visible.size && !open) {
      open = {start: now, end: null};
      state.skeletonEpisodes.push(open);
    } else if (!visible.size && open) {
      open.end = now;
      open = null;
    }
    previous = visible;
  };
  const start = () => {
    new MutationObserver(() => { state.lastMutation = performance.now(); sample(); }).observe(
      document.documentElement, {subtree: true, childList: true, attributes: true, characterData: true});
    sample();
    const tick = () => { sample(); requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
  };
  if (document.documentElement) start();
  else document.addEventListener('readystatechange', start, {once: true});
})();
""" % {"placeholders": json.dumps(LOADING_PLACEHOLDERS), "selectorLimit": SHIFT_SELECTOR_LIMIT}

QUIET_JS = """async (args) => {
  const state = window.__uiProbe;
  const deadline = performance.now() + args.timeoutMs;
  while (performance.now() < deadline) {
    const last = Math.max(state.lastMutation, ...performance.getEntriesByType('resource').map((e) => e.responseEnd));
    if (state.inflight === 0 && performance.now() - last >= args.quietMs) return {settled: true, last};
    await new Promise((resolve) => requestAnimationFrame(() => resolve()));
  }
  const last = Math.max(state.lastMutation, ...performance.getEntriesByType('resource').map((e) => e.responseEnd));
  return {settled: false, last};
}"""

COLLECT_JS = """() => {
  const state = window.__uiProbe;
  const nav = performance.getEntriesByType('navigation')[0];
  const resources = performance.getEntriesByType('resource').map((e) => ({
    name: e.name,
    type: e.initiatorType,
    start: e.startTime,
    end: e.responseEnd,
    transfer: e.transferSize,
    encoded: e.encodedBodySize,
    decoded: e.decodedBodySize,
  }));
  const root = document.documentElement;
  const widest = Array.from(document.body ? document.body.querySelectorAll('*') : [])
    .map((el) => ({el, right: el.getBoundingClientRect().right}))
    .filter((r) => r.right > window.innerWidth + 1)
    .sort((a, b) => b.right - a.right)
    .slice(0, 3)
    .map((r) => {
      const el = r.el;
      const cls = typeof el.className === 'string' ? el.className.trim().split(/\\s+/).filter(Boolean) : [];
      return {
        node: (el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (cls.length ? '.' + cls.slice(0, 3).join('.') : '')).slice(0, 80),
        right: Math.round(r.right),
      };
    });
  return {
    shifts: state.shifts,
    lcp: state.lcp,
    fcp: state.fcp,
    longTasks: state.longTasks,
    skeletonEpisodes: state.skeletonEpisodes,
    commits: state.commits,
    ttfb: nav ? nav.responseStart : null,
    domContentLoaded: nav ? nav.domContentLoadedEventEnd : null,
    load: nav ? nav.loadEventEnd : null,
    resources,
    scrollWidth: root.scrollWidth,
    clientWidth: root.clientWidth,
    innerWidth: window.innerWidth,
    overflowOffenders: widest,
    finalPath: location.pathname + location.search,
  };
}"""


class ProbeError(Exception):
    pass


def median(values: list[float]) -> float | None:
    clean = [v for v in values if v is not None]
    return statistics.median(clean) if clean else None


def session_window_cls(shifts: list[dict[str, Any]]) -> float:
    best = 0.0
    current = 0.0
    window_start = None
    last = None
    for shift in sorted(shifts, key=lambda s: s["t"]):
        t = shift["t"]
        if window_start is None or t - last > 1000 or t - window_start > 5000:
            current = 0.0
            window_start = t
        current += shift["value"]
        last = t
        best = max(best, current)
    return best


def is_script(resource: dict[str, Any]) -> bool:
    path = resource["name"].split("?", 1)[0].split("#", 1)[0]
    return resource["type"] == "script" or path.endswith(".js") or path.endswith(".mjs")


def is_api(resource: dict[str, Any]) -> bool:
    return resource["type"] in ("fetch", "xmlhttprequest") and "/api/" in resource["name"]


def union_ms(intervals: list[tuple[float, float]]) -> float:
    total = 0.0
    merged: list[list[float]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    for start, end in merged:
        total += end - start
    return total


def tbt_ms(long_tasks: list[dict[str, Any]], fcp: float | None) -> float:
    floor = fcp or 0.0
    return sum(max(0.0, t["d"] - 50) for t in long_tasks if t["t"] >= floor)


def reduce_run(raw: dict[str, Any], quiet: dict[str, Any], status: int | None) -> dict[str, Any]:
    scripts = [r for r in raw["resources"] if is_script(r)]
    api = [r for r in raw["resources"] if is_api(r)]
    episodes = raw["skeletonEpisodes"]
    closed = [e for e in episodes if e["end"] is not None]
    shifts = sorted(raw["shifts"], key=lambda s: s["value"], reverse=True)
    sources: dict[str, float] = {}
    for shift in shifts:
        for src in shift["sources"] or [{"node": "(unattributed)"}]:
            sources[src["node"]] = sources.get(src["node"], 0.0) + shift["value"]
    top = sorted(sources.items(), key=lambda kv: kv[1], reverse=True)[:SHIFT_SOURCES_PER_RUN]
    return {
        "status": status,
        "final_path": raw["finalPath"],
        "settled": quiet["settled"],
        "cls": session_window_cls(raw["shifts"]),
        "cls_total": sum(s["value"] for s in raw["shifts"]),
        "shift_count": len(raw["shifts"]),
        "shift_sources": [{"node": n, "value": round(v, 4)} for n, v in top],
        "overflow_px": max(0, raw["scrollWidth"] - raw["clientWidth"]),
        "overflow_offenders": raw["overflowOffenders"],
        "skeleton_episodes": len(episodes),
        "second_skeleton": max(0, len(episodes) - 1),
        "skeleton_flash_ms": [round(e["end"] - e["start"], 1) for e in closed[1:]],
        "react_commits": raw["commits"],
        "js_requests": len(scripts),
        "js_transfer_bytes": sum(r["transfer"] for r in scripts),
        "js_encoded_bytes": sum(r["encoded"] for r in scripts),
        "js_decoded_bytes": sum(r["decoded"] for r in scripts),
        "ttfb_ms": raw["ttfb"],
        "fcp_ms": raw["fcp"],
        "lcp_ms": raw["lcp"],
        "settle_ms": quiet["last"],
        "load_ms": raw["load"],
        "api_requests": len(api),
        "api_wait_ms": union_ms([(r["start"], r["end"]) for r in api]),
        "tbt_ms": tbt_ms(raw["longTasks"], raw["fcp"]),
    }


def load_page(
    browser: Any, base_url: str, page_def: Page, width: int, storage_state: str | None, cpu_throttle: int
) -> dict[str, Any]:
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    kwargs: dict[str, Any] = {"viewport": {"width": width, "height": VIEWPORT_HEIGHT}}
    if storage_state:
        kwargs["storage_state"] = storage_state
    context = browser.new_context(**kwargs)
    try:
        context.add_init_script(INIT_SCRIPT)
        page = context.new_page()
        if cpu_throttle > 1:
            cdp = context.new_cdp_session(page)
            cdp.send("Emulation.setCPUThrottlingRate", {"rate": cpu_throttle})
        try:
            response = page.goto(base_url + page_def.path, wait_until="load", timeout=NAVIGATION_TIMEOUT_MS)
            status = response.status if response else None
            try:
                page.wait_for_load_state("networkidle", timeout=IDLE_TIMEOUT_MS)
            except PlaywrightTimeout:
                pass
            landed = urlsplit(page.url).path
            if landed.startswith("/login"):
                return {"error": f"redirected to {landed}: the session is not signed in"}
            if status is not None and status >= 400:
                return {"error": f"HTTP {status} on {landed}"}
            quiet = page.evaluate(QUIET_JS, {"quietMs": QUIET_MS, "timeoutMs": QUIET_TIMEOUT_MS})
            page.evaluate(
                "async (n) => { for (let i = 0; i < n; i++) await new Promise((r) => requestAnimationFrame(() => r())); }",
                LAYOUT_SETTLE_FRAMES,
            )
            raw = page.evaluate(COLLECT_JS)
        except PlaywrightError as exc:
            return {"error": f"{type(exc).__name__}: {str(exc).splitlines()[0]}"}
        return reduce_run(raw, quiet, status)
    finally:
        context.close()


NUMERIC_KEYS = (
    "cls",
    "cls_total",
    "overflow_px",
    "second_skeleton",
    "react_commits",
    "js_requests",
    "js_transfer_bytes",
    "js_encoded_bytes",
    "js_decoded_bytes",
    "ttfb_ms",
    "fcp_ms",
    "lcp_ms",
    "settle_ms",
    "load_ms",
    "api_requests",
    "api_wait_ms",
)


def aggregate_cell(
    page_def: Page, width: int, runs: list[dict[str, Any]], tbt_runs: list[dict[str, Any]]
) -> dict[str, Any]:
    good = [r for r in runs if "error" not in r]
    cell: dict[str, Any] = {
        "page": page_def.key,
        "label": page_def.label,
        "path": page_def.path,
        "width": width,
        "runs": len(runs),
        "failed_runs": len(runs) - len(good),
    }
    if not good:
        cell["error"] = runs[0].get("error", "no run completed") if runs else "no run completed"
        cell["within_budget"] = None
        return cell
    cell["status"] = good[0]["status"]
    cell["final_path"] = good[0]["final_path"]
    cell["settled_runs"] = sum(1 for r in good if r["settled"])
    for key in NUMERIC_KEYS:
        values = [r[key] for r in good]
        cell[key] = median(values)
        cell[f"{key}_runs"] = values
    sources: dict[str, float] = {}
    for r in good:
        for src in r["shift_sources"]:
            sources[src["node"]] = max(sources.get(src["node"], 0.0), src["value"])
    cell["shift_sources"] = [
        {"node": n, "value": v}
        for n, v in sorted(sources.items(), key=lambda kv: kv[1], reverse=True)[:SHIFT_SOURCES_PER_RUN]
    ]
    cell["overflow_offenders"] = next((r["overflow_offenders"] for r in good if r["overflow_offenders"]), [])
    cell["skeleton_flash_ms"] = sorted({ms for r in good for ms in r["skeleton_flash_ms"]})
    tbt_good = [r["tbt_ms"] for r in tbt_runs if "error" not in r]
    cell["tbt_ms"] = median(tbt_good)
    cell["tbt_ms_runs"] = tbt_good
    cell["within_budget"] = cell["cls"] <= BUDGET_CLS and cell["overflow_px"] <= BUDGET_OVERFLOW_PX
    cell["warnings"] = warnings_for(cell)
    return cell


def warnings_for(cell: dict[str, Any]) -> list[str]:
    out = []
    if cell["second_skeleton"] and cell["second_skeleton"] >= 1:
        out.append("extra skeleton")
    if cell.get("tbt_ms") is not None and cell["tbt_ms"] > BUDGET_TBT_MS:
        out.append("TBT over budget")
    if cell["failed_runs"]:
        out.append(f"{cell['runs'] - cell['failed_runs']}/{cell['runs']} loads")
    if cell["settled_runs"] < len(cell["cls_runs"]):
        out.append("not settled")
    if cell["status"] is not None and cell["status"] >= 400:
        out.append(f"status {cell['status']}")
    return out


def git_commit() -> dict[str, Any]:
    def run(*args: str) -> str | None:
        try:
            result = subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        return result.stdout.strip() if result.returncode == 0 else None

    sha = run("rev-parse", "HEAD")
    dirty = bool(run("status", "--porcelain", "--untracked-files=no"))
    return {
        "sha": sha,
        "short": sha[:10] if sha else None,
        "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": dirty,
    }


def instance_version(base_url: str) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(base_url + "/api/version", timeout=10) as resp:
            return json.loads(resp.read().decode())
    except (urllib.error.URLError, OSError, ValueError):
        return None


def check_reachable(base_url: str) -> None:
    try:
        urllib.request.urlopen(base_url + "/api/health", timeout=10).close()
    except urllib.error.HTTPError:
        return
    except (urllib.error.URLError, OSError) as exc:
        raise ProbeError(f"{base_url} is not reachable: {exc}") from exc


def launch_browser(playwright: Any, channel: str) -> tuple[Any, str]:
    from playwright.sync_api import Error as PlaywrightError

    if channel != "chromium":
        try:
            return playwright.chromium.launch(channel=channel), channel
        except PlaywrightError as exc:
            print(
                f"ui_probe: Chrome channel {channel!r} unavailable ({str(exc).splitlines()[0]}); using bundled Chromium",
                file=sys.stderr,
            )
    try:
        return playwright.chromium.launch(), "chromium"
    except PlaywrightError as exc:
        raise ProbeError(f"no browser could be started: {str(exc).splitlines()[0]}") from exc


def run_probe(args: argparse.Namespace) -> dict[str, Any]:
    from playwright.sync_api import sync_playwright

    base_url = args.base_url.rstrip("/")
    if args.storage_state and not Path(args.storage_state).is_file():
        raise ProbeError(f"storage state file {args.storage_state} does not exist")
    check_reachable(base_url)
    pages = select_pages(args.pages)
    widths = [int(w) for w in args.widths.split(",")]
    started = datetime.now(UTC)
    clock = time.monotonic()
    cells: list[dict[str, Any]] = []
    with sync_playwright() as pw:
        browser, browser_channel = launch_browser(pw, args.browser_channel)
        try:
            browser_version = browser.version
            for page_def in pages:
                for width in widths:
                    runs = [
                        load_page(browser, base_url, page_def, width, args.storage_state, 1) for _ in range(args.runs)
                    ]
                    tbt_runs = [
                        load_page(browser, base_url, page_def, width, args.storage_state, args.cpu_throttle)
                        for _ in range(args.tbt_runs)
                    ]
                    cell = aggregate_cell(page_def, width, runs, tbt_runs)
                    cells.append(cell)
                    print(progress_line(cell), file=sys.stderr)
        finally:
            browser.close()
    measured = [c for c in cells if c["within_budget"] is not None]
    within = sum(1 for c in measured if c["within_budget"])
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": started.isoformat(timespec="seconds"),
        "duration_s": round(time.monotonic() - clock, 1),
        "commit": git_commit(),
        "instance": {"base_url": base_url, "version": instance_version(base_url)},
        "browser": {"channel": browser_channel, "requested_channel": args.browser_channel, "version": browser_version},
        "config": {
            "widths": widths,
            "viewport_height": VIEWPORT_HEIGHT,
            "runs": args.runs,
            "tbt_runs": args.tbt_runs,
            "cpu_throttle": args.cpu_throttle,
            "storage_state": bool(args.storage_state),
        },
        "budgets": {
            "cls_max": BUDGET_CLS,
            "overflow_px_max": BUDGET_OVERFLOW_PX,
            "tbt_ms_max": BUDGET_TBT_MS,
            "skeleton_flash_ms_max": BUDGET_SKELETON_FLASH_MS,
        },
        "summary": {
            "cells": len(cells),
            "measured": len(measured),
            "errored": len(cells) - len(measured),
            "partial": sum(1 for c in measured if c["failed_runs"]),
            "within_budget": within,
            "share_within_budget": round(within / len(measured), 3) if measured else None,
            "share_of_all_cells": round(within / len(cells), 3) if cells else None,
        },
        "cells": cells,
    }


def select_pages(spec: str | None) -> list[Page]:
    if not spec:
        return list(PAGES)
    by_key = {p.key: p for p in PAGES}
    chosen = []
    for key in spec.split(","):
        key = key.strip()
        if key not in by_key:
            raise ProbeError(f"unknown page {key!r}; known: {', '.join(by_key)}")
        chosen.append(by_key[key])
    return chosen


def fmt(value: float | None, digits: int = 0) -> str:
    return "-" if value is None else f"{value:.{digits}f}"


def progress_line(cell: dict[str, Any]) -> str:
    if "error" in cell:
        return f"{cell['page']} @{cell['width']}: ERROR {cell['error']}"
    return f"{cell['page']} @{cell['width']}: cls={cell['cls']:.3f} overflow={cell['overflow_px']:.0f}px settle={fmt(cell['settle_ms'])}ms"


def kb(value: float | None) -> str:
    return "-" if value is None else f"{value / 1024:.0f}"


def render_markdown(report: dict[str, Any]) -> str:
    commit = report["commit"]
    version = (report["instance"]["version"] or {}).get("version") or "unknown"
    summary = report["summary"]
    cfg = report["config"]
    budgets = report["budgets"]
    lines = [
        "# UI page-quality probe",
        "",
        f"- Commit: `{commit['short']}`{' (working tree dirty)' if commit['dirty'] else ''} on `{commit['branch']}`",
        f"- Instance: `{report['instance']['base_url']}`, version `{version}`",
        f"- Browser: {report['browser']['channel']} {report['browser']['version']}",
        f"- Generated: {report['generated_at']}, {report['duration_s']} s",
        f"- Runs per cell: {cfg['runs']} (median); TBT: {cfg['tbt_runs']} run(s) at {cfg['cpu_throttle']}x CPU slowdown",
        f"- Budget: median CLS <= {budgets['cls_max']} and overflow <= {budgets['overflow_px_max']} px",
        "",
        f"**Cells within budget: {summary['within_budget']} of {summary['cells']}"
        f" ({summary['measured']} measured, {summary['errored']} errored, {summary['partial']} with failed loads)**",
        "",
        "| Page | Width | Budget | CLS | Overflow px | Extra skeletons | JS KB (transfer / decoded) | TTFB ms | LCP ms | Settle ms | API wait ms | TBT ms | Commits | Notes |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for cell in report["cells"]:
        if "error" in cell:
            lines.append(f"| {cell['label']} | {cell['width']} | ERROR | | | | | | | | | | | {cell['error']} |")
            continue
        notes = list(cell["warnings"])
        if cell["shift_sources"] and cell["cls"] > SHIFT_NOTE_MIN_CLS:
            notes.append("shift: " + ", ".join(f"`{s['node']}` {s['value']:.3f}" for s in cell["shift_sources"][:2]))
        if cell["overflow_px"] > budgets["overflow_px_max"] and cell["overflow_offenders"]:
            notes.append("wide: " + ", ".join(f"`{o['node']}`" for o in cell["overflow_offenders"][:2]))
        if cell["final_path"] != cell["path"]:
            notes.append(f"-> {cell['final_path']}")
        lines.append(
            "| {label} | {width} | {budget} | {cls} | {ov} | {sk} | {js_t} / {js_d} | {ttfb} | {lcp} | {settle} | {api} | {tbt} | {commits} | {notes} |".format(
                label=cell["label"],
                width=cell["width"],
                budget="ok" if cell["within_budget"] else "OVER",
                cls=fmt(cell["cls"], 3),
                ov=fmt(cell["overflow_px"]),
                sk=fmt(cell["second_skeleton"]),
                js_t=kb(cell["js_transfer_bytes"]),
                js_d=kb(cell["js_decoded_bytes"]),
                ttfb=fmt(cell["ttfb_ms"]),
                lcp=fmt(cell["lcp_ms"]),
                settle=fmt(cell["settle_ms"]),
                api=fmt(cell["api_wait_ms"]),
                tbt=fmt(cell["tbt_ms"]),
                commits=fmt(cell["react_commits"]),
                notes="; ".join(notes),
            )
        )
    lines.append("")
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True, help="instance to measure, for example http://127.0.0.1:9100")
    parser.add_argument(
        "--out-dir", type=Path, default=Path("ui-probe"), help="directory for ui-probe-<commit>.json and .md"
    )
    parser.add_argument("--pages", help=f"comma-separated keys, default all: {','.join(p.key for p in PAGES)}")
    parser.add_argument("--widths", default=",".join(str(w) for w in WIDTHS), help="comma-separated viewport widths")
    parser.add_argument("--runs", type=int, default=DEFAULT_RUNS, help="loads per cell; the report shows the median")
    parser.add_argument(
        "--tbt-runs", type=int, default=DEFAULT_TBT_RUNS, help="extra CPU-throttled loads per cell for TBT"
    )
    parser.add_argument(
        "--cpu-throttle", type=int, default=DEFAULT_CPU_THROTTLE, help="CPU slowdown factor for the TBT loads"
    )
    parser.add_argument("--browser-channel", default="chrome", help="chrome (system Chrome) or chromium (bundled)")
    parser.add_argument(
        "--storage-state", help="Playwright storage state JSON of a signed-in session; omit for LOCAL_DEV_MODE"
    )
    args = parser.parse_args(argv)
    if args.runs < 1:
        parser.error("--runs must be at least 1")
    return args


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    try:
        report = run_probe(args)
    except ProbeError as exc:
        print(f"ui_probe: cannot run: {exc}", file=sys.stderr)
        return 2
    except ImportError as exc:
        print(f"ui_probe: cannot run: {exc}", file=sys.stderr)
        return 2
    stamp = report["commit"]["short"] or "nocommit"
    args.out_dir.mkdir(parents=True, exist_ok=True)
    json_path = args.out_dir / f"ui-probe-{stamp}.json"
    md_path = args.out_dir / f"ui-probe-{stamp}.md"
    json_path.write_text(json.dumps(report, indent=2) + "\n")
    markdown = render_markdown(report)
    md_path.write_text(markdown)
    print(markdown)
    print(f"ui_probe: wrote {json_path} and {md_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
