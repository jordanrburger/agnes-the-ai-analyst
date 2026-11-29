from __future__ import annotations

import argparse
import time
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def main() -> None:
    parser = argparse.ArgumentParser(description="Screenshots of one throttled page load, every N ms.")
    parser.add_argument("url")
    parser.add_argument("out", type=Path)
    parser.add_argument("--w", type=int, default=1440)
    parser.add_argument("--h", type=int, default=900)
    parser.add_argument("--every", type=int, default=120, help="ms between frames")
    parser.add_argument("--total", type=int, default=4000, help="ms to record")
    parser.add_argument("--fast", action="store_true", help="no network and CPU throttling")
    parser.add_argument("--device", default="", help='a Playwright device name, e.g. "iPhone 15 Pro"')
    parser.add_argument("--dark", action="store_true")
    parser.add_argument(
        "--warm", action="store_true", help="load the target once and let it settle, then record a reload"
    )
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    origin = "{0.scheme}://{0.netloc}".format(urlsplit(args.url))
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        options = dict(pw.devices[args.device]) if args.device else {"viewport": {"width": args.w, "height": args.h}}
        options.pop("default_browser_type", None)
        ctx = browser.new_context(**options, color_scheme="dark" if args.dark else "light")
        page = ctx.new_page()
        page.goto(args.url if args.warm else f"{origin}/dashboard")
        page.wait_for_load_state("networkidle")
        if args.warm:
            page.wait_for_timeout(3000)
        cdp = ctx.new_cdp_session(page)
        cdp.send("Network.enable")
        cdp.send("Network.clearBrowserCache")
        if not args.fast:
            cdp.send(
                "Network.emulateNetworkConditions",
                {"offline": False, "latency": 150, "downloadThroughput": 1_500_000, "uploadThroughput": 750_000},
            )
            cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
        page.goto(args.url, wait_until="commit")
        start = time.monotonic()
        frame = 0
        while (elapsed := int((time.monotonic() - start) * 1000)) < args.total:
            page.screenshot(path=str(args.out / f"f{frame:03d}_{elapsed:05d}ms.png"))
            frame += 1
            time.sleep(args.every / 1000)
        page.wait_for_load_state("networkidle")
        page.screenshot(path=str(args.out / "final.png"))
        browser.close()
    print(f"{frame} frames in {args.out}")


if __name__ == "__main__":
    main()
