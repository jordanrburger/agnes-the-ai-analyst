"""Drive the browser.sh Chrome with Playwright over CDP.

Reads an async snippet on stdin; `page` is the most recent non-internal tab
(`page.context.pages` has all of them). `return` a value to print it.

  .venv/bin/python .claude/skills/sharepoint-test-tenant/scripts/cdp.py <<'PY'
  await page.goto("https://admin.cloud.microsoft")
  return (await page.inner_text("body"))[:800]
  PY

Never read back or print password fields; fill secrets from a file inside the snippet.
"""

import asyncio
import os
import sys
from typing import Any

from playwright.async_api import async_playwright


async def main(code: str) -> None:
    async with async_playwright() as p:
        port = os.environ.get("M365_CDP_PORT", "9333")
        browser = await p.chromium.connect_over_cdp(f"http://localhost:{port}")
        context = browser.contexts[0]
        pages = [pg for pg in context.pages if not pg.url.startswith(("chrome", "devtools"))]
        page = pages[-1] if pages else await context.new_page()
        ns: dict[str, Any] = {"page": page}
        # the snippet is the operator's own stdin on their own machine; running it is the tool's purpose
        exec("async def _f():\n" + "\n".join("    " + line for line in code.splitlines()), ns)  # noqa: S102
        result = await ns["_f"]()
        if result is not None:
            print(result)


asyncio.run(main(sys.stdin.read()))
