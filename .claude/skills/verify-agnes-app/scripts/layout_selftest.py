from __future__ import annotations

import sys
from typing import Any

PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{{margin:0;font:14px/1.4 system-ui,sans-serif}}
main{{padding:24px;max-width:640px}}
button{{min-width:32px;min-height:32px}}
{css}
</style></head><body>{body}</body></html>"""

CLEAN_BODY = """<a href="#m" style="position:absolute;left:-999px">Skip to main content</a>
<header style="position:sticky;top:0;height:48px;background:#fff;border-bottom:1px solid #999">Agnes</header>
<div style="height:1400px;padding:24px"><button type="button">First</button></div>
<main id="m"><h1>Agents</h1><p>Three agents wait for you.</p>
<form style="padding:16px"><label>Name <input type="text" style="margin:8px"></label>
<button type="button">Save</button></form>
<div style="margin:16px 0">Read the <a href="#m">docs</a> first.</div>
<form style="margin:16px 0"><input type="search" aria-label="Search agents"></form>
<div style="position:fixed;inset:0;opacity:0;pointer-events:none"><div style="height:100%">Faded menu</div></div>
</main>"""

FIXTURES: dict[str, tuple[str, str]] = {
    "page-taller-than-window": (
        ".bar{height:40px;background:#111}.app{height:100vh;background:#eee}",
        '<div class="bar"></div><div class="app"><main><h1>Chat</h1></main></div>',
    ),
    "page-wider-than-window": (
        ".wide{width:1900px;height:40px;background:#ddd}",
        '<main><h1>Report</h1></main><div class="wide">A row that is wider than any window</div>',
    ),
    "content-cut-off": (
        ".sheet{width:320px;overflow-x:hidden;margin:24px}.row{width:560px;white-space:nowrap}",
        '<div class="sheet"><div class="row"><span>Net revenue</span> <span>Gross margin</span> '
        "<span>Variance against the budget for the whole year</span></div></div>",
    ),
    "covered-by-floating-element": (
        ".list{padding:24px}.item{height:300px}.dock{position:fixed;left:0;right:0;bottom:0;height:72px;background:#fff;"
        "border-top:1px solid #999}",
        '<div class="list"><div class="item">One</div><div class="item">Two</div><div class="item">Three</div>'
        '<div class="item">Four</div><button type="button">Open the last run</button></div>'
        '<div class="dock"><span style="margin:24px;display:inline-block">Ask anything</span></div>',
    ),
    "glued-to-edge": (
        ".panel{position:fixed;right:24px;top:24px;bottom:0;width:360px;border:1px solid #999}"
        ".panel textarea{position:absolute;left:16px;right:16px;bottom:0;height:48px}",
        '<main><h1>Artifacts</h1></main><aside class="panel"><p style="padding:16px">Thread</p>'
        '<textarea aria-label="Message"></textarea></aside>',
    ),
    "small-click-target": (
        ".tiny{min-width:0;min-height:0;width:14px;height:14px;padding:0;margin:24px}",
        '<main><h1>Statement</h1></main><button type="button" class="tiny" aria-label="Expand row"></button>',
    ),
    "cut-text-not-readable": (
        ".name{width:120px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin:24px}",
        '<main><h1>Owners</h1></main><div class="name">A very long owner name that does not fit here</div>',
    ),
}


def kinds_on(page: Any, checks: Any, css: str, body: str) -> list[str]:
    page.set_content(PAGE.format(css=css, body=body), wait_until="load")
    return sorted({str(item["kind"]) for item in checks(page)})


def run_selftest(launch_browser: Any, checks: Any, kinds: tuple[str, ...], browser_choice: str) -> int:
    from playwright.sync_api import sync_playwright

    problems: list[str] = []
    with sync_playwright() as pw:
        browser, name = launch_browser(pw, browser_choice)
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            found = kinds_on(page, checks, "", CLEAN_BODY)
            print(f"selftest: clean page -> {found or 'no findings'}")
            if found:
                problems.append(f"the clean page reports {found}")
            for kind in kinds:
                css, body = FIXTURES[kind]
                found = kinds_on(page, checks, css, body)
                print(f"selftest: planted {kind} -> {found or 'no findings'}")
                if found != [kind]:
                    problems.append(f"planted {kind} but the checks report {found or 'nothing'}")
        finally:
            browser.close()
    if problems:
        for problem in problems:
            print(f"look: FAILED selftest: {problem}", file=sys.stderr)
        return 1
    print(f"selftest: OK, {len(kinds)} planted defects each found alone and the clean page is quiet (browser {name})")
    return 0
