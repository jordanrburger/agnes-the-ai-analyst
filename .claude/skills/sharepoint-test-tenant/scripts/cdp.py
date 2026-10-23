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


def socket_owners(sockets: set[str]) -> dict[str, set[str]]:
    owners: dict[str, set[str]] = {socket: set() for socket in sockets}
    for fd in Path("/proc").glob("[0-9]*/fd/*"):
        try:
            target = os.readlink(fd)
        except OSError:
            continue
        if target in owners:
            owners[target].add(fd.parts[2])
    return owners


def started_with(pid: str, flag: bytes) -> bool:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    if flag in raw.split(b"\0"):
        return True
    joined = b" " + raw.replace(b"\0", b" ").strip() + b" "
    return b" " + flag + b" --" in joined or joined.endswith(b" " + flag + b" ")


def require_isolated_profile(port: str, profile: str) -> None:
    owners = socket_owners(listening_socket_inodes(int(port)))
    expected = f"--user-data-dir={profile}".encode()
    isolated = bool(owners) and all(
        pids and all(started_with(pid, expected) for pid in pids) for pids in owners.values()
    )
    if not isolated:
        sys.exit(f"CDP port {port} is not held only by the isolated Chrome profile {profile}; start it with browser.sh")


async def main(code: str) -> None:
    port = os.environ.get("M365_CDP_PORT", "9333")
    profile = os.environ.get("M365_PROFILE", str(Path.home() / ".chrome-profiles/m365-test-tenant"))
    require_isolated_profile(port, profile)
    async with async_playwright() as p:
        browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
        context = browser.contexts[0]
        pages = [pg for pg in context.pages if not pg.url.startswith(("chrome", "devtools"))]
        page = pages[-1] if pages else await context.new_page()
        ns: dict[str, Any] = {"page": page}
        exec("async def _f():\n" + "\n".join("    " + line for line in code.splitlines()), ns)  # noqa: S102
        result = await ns["_f"]()
        if result is not None:
            print(result)


if __name__ == "__main__":
    asyncio.run(main(sys.stdin.read()))
