"""Time every Brain page and the API calls behind it on a live instance, in a real browser."""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any

OBSERVER = """
window.__perf = {lcp: 0, longtasks: [], cls: 0};
new PerformanceObserver(l => { for (const e of l.getEntries()) window.__perf.lcp = e.startTime; })
  .observe({type: 'largest-contentful-paint', buffered: true});
new PerformanceObserver(l => { for (const e of l.getEntries()) window.__perf.longtasks.push([e.startTime, e.duration]); })
  .observe({type: 'longtask', buffered: true});
new PerformanceObserver(l => { for (const e of l.getEntries()) if (!e.hadRecentInput) window.__perf.cls += e.value; })
  .observe({type: 'layout-shift', buffered: true});
"""

COLLECT = """
() => {
  const nav = performance.getEntriesByType('navigation')[0];
  const res = performance.getEntriesByType('resource').map(r => ({
    url: r.name, type: r.initiatorType, start: r.startTime, end: r.responseEnd,
    ttfb: r.responseStart ? r.responseStart - r.requestStart : null,
    transfer: r.transferSize, body: r.decodedBodySize,
    server_timing: (r.serverTiming || []).map(s => [s.name, s.duration]),
  }));
  return {
    nav: nav ? {ttfb: nav.responseStart, dcl: nav.domContentLoadedEventEnd, load: nav.loadEventEnd,
                transfer: nav.transferSize, body: nav.decodedBodySize,
                server_timing: (nav.serverTiming || []).map(s => [s.name, s.duration])} : null,
    perf: window.__perf, resources: res,
    busy: document.querySelectorAll('[aria-busy="true"], .skeleton, [data-state="loading"]').length,
  };
}
"""

NAV_LINKS = """
() => [...document.querySelectorAll('a[href]')]
  .filter(a => a.querySelector('.knav-ico'))
  .map(a => a.getAttribute('href'))
"""

DETAIL_PATTERNS = (
    r"^/knowledge/topics/[^/?#]+$",
    r"^/knowledge/subjects/[^/?#]+$",
    r"^/knowledge/definitions/.+",
    r"^/knowledge/score/[^/?#]+$",
    r"^/memory/d/.+",
)

ID_SEGMENT = re.compile(r"^(?:\d+|[0-9a-f]{8,}|[0-9a-f-]{32,36}|[A-Za-z0-9_-]{20,})$")


def load_profile(profile: str) -> tuple[str, str]:
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
    from cli.profile import profile_config_dir

    base = profile_config_dir(profile)
    data = json.loads((base / "token.json").read_text())
    server = data.get("server") or ""
    if not server:
        for line in (base / "config.yaml").read_text().splitlines():
            if line.startswith("server:"):
                server = line.split(":", 1)[1].strip()
                break
    origin = server.rstrip("/")
    parts = urllib.parse.urlsplit(origin)
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise SystemExit(f"refusing to send the token over {parts.scheme}: {origin}")
    return origin, data["access_token"]


def template_of(url: str) -> str:
    path = urllib.parse.urlsplit(url).path
    return "/".join(":id" if ID_SEGMENT.match(seg) else seg for seg in path.split("/"))


def page_key(path: str) -> str:
    return path.split("#")[0]


def summarize_load(raw: dict[str, Any], origin: str, wall_ms: float) -> dict[str, Any]:
    resources = raw["resources"]
    api = [r for r in resources if r["url"].startswith(origin + "/api/")]
    js = [r for r in resources if r["url"].endswith(".js") or r["type"] == "script"]
    css = [r for r in resources if r["url"].endswith(".css") or r["type"] == "css"]
    fonts = [r for r in resources if re.search(r"\.(woff2?|ttf|otf)(\?|$)", r["url"])]
    settled = max([r["end"] for r in api] + [raw["nav"]["load"] if raw["nav"] else 0])
    tbt = sum(max(0.0, d - 50) for _, d in raw["perf"]["longtasks"])
    waves = []
    for r in sorted(api, key=lambda r: r["start"]):
        if waves and r["start"] < max(x["end"] for x in waves[-1]):
            waves[-1].append(r)
        else:
            waves.append([r])
    return {
        "wall_ms": round(wall_ms),
        "ttfb_ms": round(raw["nav"]["ttfb"]) if raw["nav"] else None,
        "dcl_ms": round(raw["nav"]["dcl"]) if raw["nav"] else None,
        "load_ms": round(raw["nav"]["load"]) if raw["nav"] else None,
        "lcp_ms": round(raw["perf"]["lcp"]),
        "settled_ms": round(settled),
        "tbt_ms": round(tbt),
        "cls": round(raw["perf"]["cls"], 3),
        "html_kb": round((raw["nav"]["body"] if raw["nav"] else 0) / 1024, 1),
        "requests": len(resources) + 1,
        "js_kb_transfer": round(sum(r["transfer"] for r in js) / 1024, 1),
        "js_kb_body": round(sum(r["body"] for r in js) / 1024, 1),
        "css_kb_body": round(sum(r["body"] for r in css) / 1024, 1),
        "font_kb_transfer": round(sum(r["transfer"] for r in fonts) / 1024, 1),
        "api_calls": len(api),
        "api_waves": len(waves),
        "still_loading_marks": raw["busy"],
        "server_timing": raw["nav"]["server_timing"] if raw["nav"] else [],
        "api": [
            {
                "url": r["url"][len(origin) :],
                "template": template_of(r["url"]),
                "start_ms": round(r["start"]),
                "duration_ms": round(r["end"] - r["start"]),
                "ttfb_ms": round(r["ttfb"]) if r["ttfb"] is not None else None,
                "kb_transfer": round(r["transfer"] / 1024, 1),
                "kb_body": round(r["body"] / 1024, 1),
                "server_timing": r["server_timing"],
            }
            for r in sorted(api, key=lambda r: r["start"])
        ],
    }


class Quiet:
    def __init__(self, page: Any, origin: str) -> None:
        self.open: dict[Any, float] = {}
        self.long_lived: set[str] = set()
        self.not_get: set[str] = set()
        self.origin = origin
        page.on("request", self._start)
        page.on("requestfinished", self._end)
        page.on("requestfailed", self._end)

    def _start(self, request: Any) -> None:
        if request.resource_type in ("eventsource", "websocket"):
            self.long_lived.add(template_of(request.url))
        elif request.url.startswith(self.origin):
            self.open[request] = time.perf_counter()
            if request.method != "GET":
                self.not_get.add(request.url[len(self.origin) :])

    def _end(self, request: Any) -> None:
        self.open.pop(request, None)

    def wait(self, page: Any, quiet_ms: int, max_ms: int, stuck_ms: int = 20_000) -> bool:
        deadline = time.perf_counter() + max_ms / 1000
        quiet_since = time.perf_counter()
        while time.perf_counter() < deadline:
            now = time.perf_counter()
            for request, opened in list(self.open.items()):
                if (now - opened) * 1000 > stuck_ms:
                    self.long_lived.add(template_of(request.url))
                    self.open.pop(request, None)
            if self.open:
                quiet_since = now
            elif (now - quiet_since) * 1000 >= quiet_ms:
                return True
            page.wait_for_timeout(100)
        return False


def measure_page(context: Any, url: str, origin: str, settle_ms: int) -> dict[str, Any]:
    page = context.new_page()
    quiet = Quiet(page, origin)
    errors: list[str] = []
    page.on("console", lambda m: errors.append(m.text[:300]) if m.type == "error" else None)
    failed: list[str] = []
    page.on(
        "response",
        lambda r: failed.append(f"{r.status} {r.url[len(origin) :]}") if r.status >= 400 else None,
    )
    started = time.perf_counter()
    response = page.goto(url, wait_until="load", timeout=120_000)
    if not quiet.wait(page, settle_ms, 60_000):
        errors.append("requests still open after 60 s")
    wall = (time.perf_counter() - started) * 1000 - settle_ms
    raw = page.evaluate(COLLECT)
    final_url = page.url
    page.close()
    result = summarize_load(raw, origin, wall)
    result["status"] = response.status if response else None
    result["final_path"] = final_url[len(origin) :]
    if urllib.parse.urlsplit(final_url).path.startswith(("/login", "/auth")):
        errors.append(f"redirected to {result['final_path']}")
    result["console_errors"] = errors
    result["failed_requests"] = failed
    result["long_lived_requests"] = sorted(quiet.long_lived)
    result["not_get_requests"] = sorted(quiet.not_get)
    return result


def discover(context: Any, origin: str, start: str, settle_ms: int) -> list[str]:
    page = context.new_page()
    quiet = Quiet(page, origin)
    page.goto(origin + start, wait_until="load", timeout=120_000)
    quiet.wait(page, settle_ms, 60_000)
    landed = urllib.parse.urlsplit(page.url).path
    if landed.startswith(("/login", "/auth")):
        raise SystemExit(f"{start} redirected to {landed}: sign in again with `agnes --profile <name> auth login`")
    details: dict[str, str] = {}

    def sample(hrefs: list[str]) -> list[str]:
        rest = []
        for href in hrefs:
            pattern = next((p for p in DETAIL_PATTERNS if re.match(p, href)), None)
            if pattern is None:
                rest.append(href)
            elif pattern not in details:
                details[pattern] = href
        return rest

    hrefs = [page_key(h) for h in page.evaluate(NAV_LINKS) if h.startswith("/")]
    if not hrefs:
        raise SystemExit(f"no Brain side menu on {start}: is the knowledge switch on and the token valid?")
    pages = list(dict.fromkeys([start, *sample(hrefs)]))
    for path in pages:
        print(f"  discovering {path}", file=sys.stderr)
        page.goto(origin + path, wait_until="load", timeout=120_000)
        quiet.wait(page, settle_ms, 60_000)
        links = page.evaluate("() => [...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))")
        sample([page_key(h or "") for h in links])
    page.close()
    return pages + [d for d in details.values() if d not in pages]


def probe_api(origin: str, token: str, path: str, repeats: int) -> dict[str, Any]:
    timings, sizes, status, server_timing = [], [], None, ""
    for _ in range(repeats):
        request = urllib.request.Request(
            origin + path,
            headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "gzip"},
        )
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                first = time.perf_counter()
                body = response.read()
                status = response.status
                server_timing = response.headers.get("Server-Timing", "")
        except urllib.error.HTTPError as error:
            first = time.perf_counter()
            body = b""
            status = error.code
        timings.append(((first - started) * 1000, (time.perf_counter() - started) * 1000))
        sizes.append(len(body))
    ttfb = [t[0] for t in timings]
    return {
        "path": path,
        "template": template_of(origin + path),
        "status": status,
        "ttfb_ms_median": round(statistics.median(ttfb)),
        "ttfb_ms_max": round(max(ttfb)),
        "ttfb_ms_all": [round(t) for t in ttfb],
        "kb_gzip": round(statistics.median(sizes) / 1024, 1),
        "server_timing": server_timing,
    }


def median_of(loads: list[dict[str, Any]], key: str) -> float | None:
    values = [load[key] for load in loads if load.get(key) is not None]
    return round(statistics.median(values)) if values else None


def build_markdown(report: dict[str, Any], previous: dict[str, Any] | None) -> str:
    prev_pages = {p["path"]: p for p in (previous or {}).get("pages", [])}
    prev_api = {a["path"]: a for a in (previous or {}).get("api_probes", [])}

    def delta(now: float | None, before: float | None) -> str:
        if now is None or before is None or before == 0:
            return ""
        change = (now - before) / before * 100
        return f" ({change:+.0f}%)" if abs(change) >= 10 else ""

    lines = [
        f"# Brain pages on {report['meta']['server']}",
        "",
        f"Measured {report['meta']['measured_at']}, {report['meta']['runs']} loads per page "
        f"(first cold, rest warm), commit `{report['meta']['server_version']}`.",
        "",
        "| Page | Cold settled ms | Warm settled ms | LCP ms | TBT ms | JS KB | API calls | API waves | Slowest API (ms) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for page in sorted(report["pages"], key=lambda p: -(p["warm"]["settled_ms"] or 0)):
        before = prev_pages.get(page["path"])
        slowest = max(page["loads"][-1]["api"], key=lambda a: a["duration_ms"], default=None)
        lines.append(
            f"| `{page['path']}` | {page['cold']['settled_ms']}"
            f"{delta(page['cold']['settled_ms'], before and before['cold']['settled_ms'])} "
            f"| {page['warm']['settled_ms']}{delta(page['warm']['settled_ms'], before and before['warm']['settled_ms'])} "
            f"| {page['warm']['lcp_ms']} | {page['warm']['tbt_ms']} | {page['loads'][0]['js_kb_transfer']} "
            f"| {page['loads'][-1]['api_calls']} | {page['loads'][-1]['api_waves']} "
            f"| {slowest['template'] + ' ' + str(slowest['duration_ms']) if slowest else ''} |"
        )
    lines += [
        "",
        "## API calls, timed alone (server time to first byte)",
        "",
        "| Endpoint | Median ms | Max ms | KB gzip | Status |",
        "|---|---|---|---|---|",
    ]
    for probe in sorted(report["api_probes"], key=lambda a: -a["ttfb_ms_median"]):
        before = prev_api.get(probe["path"])
        lines.append(
            f"| `{probe.get('label', probe['path'])}` | {probe['ttfb_ms_median']}"
            f"{delta(probe['ttfb_ms_median'], before and before['ttfb_ms_median'])} "
            f"| {probe['ttfb_ms_max']} | {probe['kb_gzip']} | {probe['status']} |"
        )
    problems = [f"- `{p['path']}`: {', '.join(p['problems'])}" for p in report["pages"] if p["problems"]]
    if problems:
        lines += ["", "## Errors seen while loading", "", *problems]
    return "\n".join(lines) + "\n"


def server_version(origin: str, token: str) -> str:
    for path in ("/api/version", "/api/health"):
        try:
            request = urllib.request.Request(origin + path, headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.loads(response.read())
                for key in ("version", "commit", "git_sha", "release"):
                    if isinstance(data, dict) and data.get(key):
                        return str(data[key])
        except Exception:
            continue
    return "unknown"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="prod", help="agnes CLI profile to sign in with")
    parser.add_argument("--start", default="/knowledge", help="page whose side menu lists the Brain pages")
    parser.add_argument("--page", action="append", default=[], help="extra path to measure (repeatable)")
    parser.add_argument("--runs", type=int, default=3, help="loads per page; the first is cold")
    parser.add_argument("--api-repeats", type=int, default=3)
    parser.add_argument("--settle-ms", type=int, default=750)
    parser.add_argument("--headed", action="store_true", help="open a visible browser window instead of headless")
    parser.add_argument("--out", type=pathlib.Path, required=True, help="folder for <timestamp>.json and .md")
    parser.add_argument("--previous", type=pathlib.Path, help="earlier JSON to compare against")
    args = parser.parse_args()

    from playwright.sync_api import sync_playwright

    origin, token = load_profile(args.profile)
    host = urllib.parse.urlsplit(origin).hostname or ""
    cookie = {"name": "access_token", "value": token, "domain": host, "path": "/", "secure": True, "httpOnly": True}
    pages_out: list[dict[str, Any]] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.headed, channel="chromium")
        scout = browser.new_context()
        scout.add_cookies([cookie])
        paths = discover(scout, origin, args.start, args.settle_ms) + args.page
        scout.close()
        print(f"measuring {len(paths)} pages: {', '.join(paths)}", file=sys.stderr)
        for path in dict.fromkeys(paths):
            context = browser.new_context()
            context.add_cookies([cookie])
            context.add_init_script(OBSERVER)
            loads = [measure_page(context, origin + path, origin, args.settle_ms) for _ in range(args.runs)]
            context.close()
            warm = loads[1:] or loads
            problems = sorted({e for load in loads for e in load["console_errors"] + load["failed_requests"]})
            pages_out.append(
                {
                    "path": path,
                    "cold": {k: loads[0][k] for k in ("settled_ms", "lcp_ms", "ttfb_ms", "tbt_ms", "wall_ms")},
                    "warm": {k: median_of(warm, k) for k in ("settled_ms", "lcp_ms", "ttfb_ms", "tbt_ms", "wall_ms")},
                    "problems": problems[:20],
                    "loads": loads,
                }
            )
            print(
                f"  {path}: cold {loads[0]['settled_ms']} ms, warm {pages_out[-1]['warm']['settled_ms']} ms",
                file=sys.stderr,
            )
        browser.close()

    not_get = {u for p in pages_out for load in p["loads"] for u in load["not_get_requests"]}
    api_paths = sorted({a["url"] for p in pages_out for a in p["loads"][-1]["api"]} - not_get)
    probes = [probe_api(origin, token, path, args.api_repeats) for path in api_paths]
    probes.append(probe_api(origin, token, args.start, args.api_repeats) | {"label": f"{args.start} (HTML)"})

    stamp = datetime.now(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    report = {
        "meta": {
            "server": origin,
            "measured_at": stamp,
            "runs": args.runs,
            "headed": args.headed,
            "server_version": server_version(origin, token),
            "client_git_sha": subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False
            ).stdout.strip(),
        },
        "pages": pages_out,
        "api_probes": probes,
    }
    previous = json.loads(args.previous.read_text()) if args.previous else None
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{stamp}.json").write_text(json.dumps(report, indent=1))
    markdown = build_markdown(report, previous)
    (args.out / f"{stamp}.md").write_text(markdown)
    print(markdown)
    print(f"wrote {args.out / (stamp + '.json')}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
