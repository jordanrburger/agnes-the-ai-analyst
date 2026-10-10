import asyncio
import os
import sys
from pathlib import Path
from typing import Any

from playwright.async_api import async_playwright


def listening_socket_inodes(port: int) -> set[str]:
    inodes = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            rows = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            fields = row.split()
            if fields[3] == "0A" and int(fields[1].rsplit(":", 1)[1], 16) == port:
                inodes.add(f"socket:[{fields[9]}]")
    return inodes


def listener_pids(port: int) -> set[str]:
    sockets = listening_socket_inodes(port)
    pids = set()
    for fd in Path("/proc").glob("[0-9]*/fd/*"):
        try:
            if os.readlink(fd) in sockets:
                pids.add(fd.parts[2])
        except OSError:
            continue
    return pids


def require_isolated_profile(port: str, profile: str) -> None:
    pids = listener_pids(int(port))
    expected = f"--user-data-dir={profile}".encode()
    for pid in pids:
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except OSError:
            args = []
        if expected not in args:
            pids = set()
            break
    if not pids:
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
