from __future__ import annotations

import argparse
from pathlib import Path

from playwright.sync_api import sync_playwright

BOXES = """() => {
  const box = (s) => {
    const e = document.querySelector(s)
    if (!e) return null
    const r = e.getBoundingClientRect()
    return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]
  }
  return {
    list: box('.split-view__column--list'),
    listTitle: box('.list-pane-header__title'),
    hero: box('.agents-simple__agnes .list-row'),
    firstRow: box('.agents-simple__list .list-row'),
    pane: box('.split-view__column--pane'),
    header: box('.chat-thread-header'),
    title: box('.chat-thread-header__title'),
    composer: box('.agents-skeleton__composer') || box('.composer-shell'),
    firstCard: box('.agents-skeleton__card') || box('.agent-panel-compact > *'),
    aside: box('.agents-skeleton__aside') || box('.agents-pane__aside'),
  }
}"""


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Box of every landmark in the three loading stages: server skeleton, React with no data, loaded."
    )
    parser.add_argument("url")
    parser.add_argument("out", type=Path)
    parser.add_argument("--w", type=int, default=1440)
    parser.add_argument("--h", type=int, default=900)
    parser.add_argument("--device", default="", help='a Playwright device name, e.g. "iPhone 15 Pro"; runs in WebKit')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = (pw.webkit if args.device else pw.chromium).launch()

        def context():
            if args.device:
                return browser.new_context(**pw.devices[args.device])
            return browser.new_context(viewport={"width": args.w, "height": args.h})

        stages = (
            ("1_server", lambda page: page.route("**/static/spa/assets/*.js", lambda route: route.abort())),
            ("2_react", lambda page: page.route("**/api/**", lambda route: None)),
            ("3_loaded", None),
        )
        for name, block in stages:
            ctx = context()
            page = ctx.new_page()
            if block:
                block(page)
                page.goto(args.url, wait_until="commit")
                page.wait_for_timeout(2500)
            else:
                page.goto(args.url)
                page.wait_for_load_state("networkidle")
                page.wait_for_timeout(2500)
            print(f"{name:9} {page.evaluate(BOXES)}")
            page.screenshot(path=str(args.out / f"{name}.png"))
            ctx.close()
        browser.close()


if __name__ == "__main__":
    main()
