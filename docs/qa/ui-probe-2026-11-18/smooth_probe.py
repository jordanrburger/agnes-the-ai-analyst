import json
import statistics
import sys

from playwright.sync_api import sync_playwright

BASE = sys.argv[1]
OUT = sys.argv[2]
PAGES = sys.argv[3].split(",")
RUNS = int(sys.argv[4]) if len(sys.argv) > 4 else 3
WIDTHS = {1440: 900, 768: 1024, 375: 812}

INIT = r"""
(() => {
  window.__m = { commits: [], busy: [], mut: [], t0: performance.now() };
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    supportsFiber: true, renderers: new Map(), isDisabled: false,
    inject(r) { const id = this.renderers.size + 1; this.renderers.set(id, r); return id; },
    onCommitFiberRoot() { window.__m.commits.push(performance.now()); },
    onCommitFiberUnmount() {}, onPostCommitFiberRoot() {}, onScheduleFiberRoot() {}, checkDCE() {},
    sub() { return () => {}; }, on() {}, off() {}, emit() {}
  };
  const SEL = '[aria-busy="true"],[role="progressbar"],[class*="skeleton" i],[class*="spinner" i],[class*="animate-pulse"],[class*="animate-spin"],[data-skeleton]';
  let wasBusy = false, since = 0;
  const tick = () => {
    const b = document.querySelector(SEL) !== null;
    const t = performance.now();
    if (b && !wasBusy) since = t;
    if (!b && wasBusy) window.__m.busy.push([Math.round(since), Math.round(t)]);
    wasBusy = b;
    setTimeout(tick, 25);
  };
  setTimeout(tick, 0);
  new MutationObserver((recs) => { window.__m.mut.push([performance.now(), recs.length]); })
    .observe(document, { subtree: true, childList: true, attributes: true, characterData: true });
  window.__vitals = { lcp: 0, lcpEl: null, cls: 0, shifts: 0, lt: [], loaf: [], ev: [] };
  const po = (type, fn, extra) => { try { new PerformanceObserver((l) => l.getEntries().forEach(fn)).observe(Object.assign({ type, buffered: true }, extra || {})); } catch (e) {} };
  let win = 0, prev = 0, start = 0;
  po('largest-contentful-paint', (e) => { window.__vitals.lcp = e.startTime; window.__vitals.lcpEl = e.element ? (e.element.tagName + ':' + (e.element.textContent || '').trim().slice(0, 50)) : null; });
  po('layout-shift', (e) => { if (e.hadRecentInput) return; window.__vitals.shifts++; if (e.startTime - prev > 1000 || e.startTime - start > 5000) { win = 0; start = e.startTime; } win += e.value; prev = e.startTime; window.__vitals.cls = Math.max(window.__vitals.cls, win); });
  po('longtask', (e) => window.__vitals.lt.push([e.startTime, e.duration]));
  po('long-animation-frame', (e) => window.__vitals.loaf.push([e.startTime, e.duration]));
  po('event', (e) => window.__vitals.ev.push([e.name, e.startTime, e.duration]), { durationThreshold: 16 });
})();
"""

COLLECT = r"""
() => {
  const m = window.__m, v = window.__vitals;
  const nav = performance.getEntriesByType('navigation')[0] || {};
  const fcp = (performance.getEntriesByName('first-contentful-paint')[0] || {}).startTime || null;
  const res = performance.getEntriesByType('resource');
  const api = res.filter(r => /\/api\//.test(r.name));
  const js = res.filter(r => /\.js(\?|$)/.test(r.name));
  const css = res.filter(r => /\.css(\?|$)/.test(r.name));
  return {
    ttfb: nav.responseStart, dcl: nav.domContentLoadedEventEnd, fcp, lcp: v.lcp, lcpEl: v.lcpEl,
    cls: v.cls, shifts: v.shifts,
    tbt: v.lt.reduce((s, x) => s + Math.max(0, x[1] - 50), 0), longtasks: v.lt.length,
    loafMax: v.loaf.reduce((s, x) => Math.max(s, x[1]), 0), loafN: v.loaf.length,
    commits: m.commits.slice(), mut: m.mut.slice(), busy: m.busy.slice(),
    api: api.map(r => [new URL(r.name).pathname, r.startTime, r.responseEnd]),
    jsN: js.length, jsKB: js.reduce((s, r) => s + (r.transferSize || 0), 0) / 1024,
    cssKB: css.reduce((s, r) => s + (r.transferSize || 0), 0) / 1024,
    totalKB: res.reduce((s, r) => s + (r.transferSize || 0), 0) / 1024,
    overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    dom: document.getElementsByTagName('*').length, path: location.pathname,
    title: document.title, h1: (document.querySelector('h1') || {}).textContent || null,
    errorText: /something went wrong|not built|failed to load/i.test(document.body.innerText)
  };
}
"""


def settle_time(d, quiet=1000):
    events = sorted([t for t, _ in d["mut"]] + [x[2] for x in d["api"]] + d["commits"])
    last = 0
    for t in events:
        if t - last > quiet and last > 0:
            break
        last = t
    return last


def summarize(d, horizon):
    st = settle_time(d)
    idle_commits = len([t for t in d["commits"] if t > st])
    flashes = [b for b in d["busy"] if b[1] - b[0] < 300]
    return {
        "ttfb": round(d["ttfb"] or 0),
        "fcp": round(d["fcp"] or 0),
        "lcp": round(d["lcp"] or 0),
        "lcpEl": d["lcpEl"],
        "settle": round(st),
        "cls": round(d["cls"], 3),
        "shifts": d["shifts"],
        "tbt": round(d["tbt"]),
        "longtasks": d["longtasks"],
        "loafMax": round(d["loafMax"]),
        "commitsToSettle": len([t for t in d["commits"] if t <= st]),
        "commitsIdle": idle_commits,
        "mutBatches": len(d["mut"]),
        "busyPeriods": len(d["busy"]),
        "busyFlashes": len(flashes),
        "busyTotal": round(sum(b[1] - b[0] for b in d["busy"])),
        "apiCalls": len(d["api"]),
        "apiDone": round(max([x[2] for x in d["api"]] or [0])),
        "jsN": d["jsN"],
        "jsKB": round(d["jsKB"]),
        "cssKB": round(d["cssKB"]),
        "totalKB": round(d["totalKB"]),
        "overflowX": d["overflowX"],
        "dom": d["dom"],
        "path": d["path"],
        "h1": (d["h1"] or "")[:60],
        "errorText": d["errorText"],
    }


def run_one(browser, url, width, cpu=1):
    ctx = browser.new_context(
        viewport={"width": width, "height": WIDTHS[width]}, device_scale_factor=1, reduced_motion="no-preference"
    )
    ctx.add_init_script(INIT)
    page = ctx.new_page()
    if cpu > 1:
        cdp = ctx.new_cdp_session(page)
        cdp.send("Emulation.setCPUThrottlingRate", {"rate": cpu})
    page.goto(url, wait_until="load", timeout=60000)
    page.wait_for_load_state("networkidle", timeout=60000)
    horizon = 6000
    page.wait_for_function(f"performance.now() > {horizon}", timeout=60000)
    d = page.evaluate(COLLECT)
    ctx.close()
    return summarize(d, horizon)


def med(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(statistics.median(xs), 3) if xs else None


def main():
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        warm = browser.new_context()
        wp = warm.new_page()
        wp.goto(BASE + "/home", wait_until="networkidle")
        warm.close()
        for path in PAGES:
            for width in WIDTHS:
                runs = [run_one(browser, BASE + path, width) for _ in range(RUNS)]
                agg = {
                    k: med([r[k] for r in runs])
                    for k in runs[0]
                    if isinstance(runs[0][k], (int, float)) and not isinstance(runs[0][k], bool)
                }
                agg.update(
                    {
                        "page": path,
                        "width": width,
                        "cpu": 1,
                        "lcpEl": runs[-1]["lcpEl"],
                        "h1": runs[-1]["h1"],
                        "path": runs[-1]["path"],
                        "errorText": any(r["errorText"] for r in runs),
                        "runs": runs,
                    }
                )
                results.append(agg)
                print(
                    json.dumps(
                        {
                            k: agg[k]
                            for k in (
                                "page",
                                "width",
                                "fcp",
                                "lcp",
                                "settle",
                                "cls",
                                "tbt",
                                "commitsToSettle",
                                "commitsIdle",
                                "busyFlashes",
                                "apiCalls",
                                "overflowX",
                                "path",
                            )
                        }
                    ),
                    flush=True,
                )
            r4 = run_one(browser, BASE + path, 1440, cpu=4)
            r4.update({"page": path, "width": 1440, "cpu": 4})
            results.append(r4)
            print(
                json.dumps({k: r4[k] for k in ("page", "width", "cpu", "fcp", "lcp", "settle", "cls", "tbt")}),
                flush=True,
            )
        browser.close()
    with open(OUT, "w") as f:
        json.dump(results, f, indent=1)


if __name__ == "__main__":
    main()
