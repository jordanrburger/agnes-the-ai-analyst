import asyncio
import os
import sys
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright


def require_isolated_profile(port: str, profile: str) -> None:
    owners = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if (proc / "comm").read_text().strip() != "chrome":
                continue
            args = (proc / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if f"--remote-debugging-port={port}".encode() in args:
            owners.append(args)
    if not owners or any(f"--user-data-dir={profile}".encode() not in args for args in owners):
        sys.exit(f"CDP port {port} is not held by the isolated Chrome profile {profile}; start it with browser.sh")


async def main(code: str) -> None:
    port = os.environ.get("M365_CDP_PORT", "9333")
    profile = os.environ.get("M365_PROFILE", str(Path.home() / ".chrome-profiles/m365-test-tenant"))
    require_isolated_profile(port, profile)
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(f"http://localhost:{port}")
        context = browser.contexts[0]
        pages = [pg for pg in context.pages if not pg.url.startswith(("chrome", "devtools"))]
        page = pages[-1] if pages else await context.new_page()
        ns: dict[str, Any] = {"page": page}
        exec("async def _f():\n" + "\n".join("    " + line for line in code.splitlines()), ns)  # noqa: S102
        result = await ns["_f"]()
        if result is not None:
            print(result)


asyncio.run(main(sys.stdin.read()))
