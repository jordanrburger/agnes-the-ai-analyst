"""Manual end-to-end check: a conversation must never leave its owner's history.

Two browser tabs against a REAL server, so every scenario travels the whole
production path — Chromium → ``POST /api/chat/sessions`` → ``ChatManager`` →
WebSocket attach → the empty-session GC → ``GET /api/chat/sessions``. Nothing
is faked in-process, which is the point: the defect this reproduces is a race
between one tab's create and another tab's live session, and no in-process test
sees the browser's half of it (the repo has no headless browser in CI).

Not a pytest: it needs a running server, a browser, and ~40 s. The durable
guards for the same behaviour are ``tests/test_chat_manager.py`` (the GC spares
what is live), ``tests/db_pg/test_chat_sessions_contract.py`` (both backends)
and the ``chat.js`` source guards in ``tests/test_chat_session_as_agent.py``;
this script is what proves they describe the real product.

    # 1. the stub engine — a scripted stand-in for the kai-agent turn engine,
    #    so a turn is answered with no model and no API key
    KAI_HOST_JWT_SECRET=local-dev-secret KAI_STUB_HOST=127.0.0.1 \
        .venv/bin/python -m services.kai_engine_stub

    # 2. the server under test
    LOCAL_DEV_MODE=1 TESTING=1 AGNES_CHAT_ENABLED=true \
        AGNES_CHAT_PROVIDER=kai-agent \
        AGNES_CHAT_KAI_AGENT_URL=http://127.0.0.1:3000 \
        KAI_HOST_JWT_SECRET=local-dev-secret DATA_DIR=/tmp/agnes-e2e \
        .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 9000

    # 3. this check
    .venv/bin/python scripts/dev/chat_history_e2e_check.py 9000

Exit 0 = every scenario behaved as it should.

**Run it against the change AND against the commit before it.** A scenario that
passes on both proves nothing; the five checks below were written because they
FAIL on the code that shipped the defect. Start a second server from a worktree
of the older commit on another port (``--app-dir <worktree>``, its own
``DATA_DIR``) and confirm which code each one is really running — e.g.
``GET /api/admin/server-config`` → ``known_fields.chat`` tells you whether the
process knows ``concurrency_per_user``, since a non-editable install can
otherwise serve site-packages instead of the worktree.

Requires ``playwright`` in the venv (not a project dependency) and a Chromium
it can find — ``PLAYWRIGHT_BROWSERS_PATH`` or a local ``playwright install``.
"""

from __future__ import annotations

import glob
import os
import sys
import time

import httpx

try:
    from playwright.sync_api import sync_playwright
except ModuleNotFoundError:  # pragma: no cover - developer tool
    sys.exit("playwright is not installed in this venv: uv pip install playwright")

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
BASE = f"http://127.0.0.1:{PORT}"

#: Live states — what "somebody is holding this session" means to the
#: concurrency cap and to the empty-session GC alike.
HELD = ("NEW", "ACTIVE", "IDLE")

results: list[tuple[str, bool]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""), flush=True)


def history() -> list[dict]:
    """The owner's history rail — non-archived sessions only."""
    r = httpx.get(f"{BASE}/api/chat/sessions", timeout=30)
    r.raise_for_status()
    return r.json()


def held_sessions() -> list[dict]:
    """What the manager holds live, from the chat-runners view. That path is
    content-negotiated with the HTML dashboard, so the Accept header is what
    picks the JSON."""
    r = httpx.get(f"{BASE}/admin/chat", headers={"Accept": "application/json"}, timeout=30)
    r.raise_for_status()
    return [s for s in r.json().get("sessions", []) if s.get("state") in HELD]


def messages(chat_id: str) -> list[dict]:
    r = httpx.get(f"{BASE}/api/chat/sessions/{chat_id}/messages", timeout=30)
    r.raise_for_status()
    return r.json()


def wait_for(predicate, timeout: float = 30.0, interval: float = 0.4):
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    return None


def in_history(chat_id: str) -> bool:
    return any(s["id"] == chat_id for s in history())


def new_chat(page, known: set[str]) -> str | None:
    """Click the rail's "New chat" and return the id of the session it made."""
    page.click("#new-chat")
    return wait_for(lambda: next((s["id"] for s in history() if s["id"] not in known), None))


def open_chat_page(ctx):
    page = ctx.new_page()
    page.goto(f"{BASE}/chat", wait_until="domcontentloaded")
    page.wait_for_selector("#new-chat", timeout=30_000)
    return page


def set_cap(value: int) -> int:
    r = httpx.post(
        f"{BASE}/api/admin/server-config",
        json={"sections": {"chat": {"concurrency_per_user": value}}},
        timeout=60,
    )
    return r.status_code


def create_via_api() -> int:
    return httpx.post(f"{BASE}/api/chat/sessions", json={"surface": "web"}, timeout=60).status_code


def _chromium_path() -> str | None:
    root = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if not root:
        return None  # let playwright resolve its own download
    for pattern in ("chromium-*/chrome-linux/chrome", "chromium/chrome-linux/chrome"):
        found = sorted(glob.glob(os.path.join(root, pattern)))
        if found:
            return found[-1]
    return None


def main() -> int:
    try:
        httpx.get(f"{BASE}/api/version", timeout=10).raise_for_status()
    except httpx.HTTPError as exc:
        sys.exit(f"no server on {BASE}: {exc}\nStart one as shown in this file's docstring.")

    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=_chromium_path(), args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1400, "height": 900})

        print("\nS1 — a second tab's '+ New chat' must not archive the empty session tab 1 holds")
        known = {s["id"] for s in history()}
        tab_a = open_chat_page(ctx)
        chat_a = new_chat(tab_a, known)
        if not chat_a:
            record("S1 setup: tab 1 created a session", False, "no new session appeared")
            return 1
        record("S1 setup: tab 1 created a session", True, chat_a)
        record(
            "S1 setup: tab 1's session is held by the manager",
            bool(wait_for(lambda: any(s["id"] == chat_a for s in held_sessions()))),
        )

        known.add(chat_a)
        tab_b = open_chat_page(ctx)
        chat_b = new_chat(tab_b, known)
        record("S1 setup: tab 2 created a second session", bool(chat_b), chat_b or "none")
        record(
            "S1: tab 1's session is still in the owner's history after tab 2's create",
            in_history(chat_a),
            "" if in_history(chat_a) else "it was archived out of the rail",
        )

        print("\nS2 — that session fills with a real turn and stays visible")
        tab_a.bring_to_front()
        tab_a.fill("#chat-input", "hello from the history e2e check")
        tab_a.press("#chat-input", "Enter")
        persisted = wait_for(lambda: messages(chat_a) or None, timeout=60)
        record("S2: the user's message persisted", bool(persisted), f"{len(persisted or [])} message(s)")
        record(
            "S2: the engine's answer persisted (the turn went the whole path)",
            bool(wait_for(lambda: any(m["role"] == "assistant" for m in messages(chat_a)) or None, timeout=60)),
        )
        record(
            "S2: a conversation with real turns is in its owner's history",
            in_history(chat_a),
            "" if in_history(chat_a) else "IN THE TRANSCRIPT, MISSING FROM THE RAIL — the reported defect",
        )

        print("\nS3 — '+ New chat' after a FAILED history load must not archive the conversation")
        tab_c = ctx.new_page()
        tab_c.route(
            "**/api/chat/sessions/*/messages",
            lambda route: route.fulfill(status=500, content_type="application/json", body="{}"),
        )
        tab_c.goto(f"{BASE}/chat?session={chat_a}", wait_until="domcontentloaded")
        tab_c.wait_for_selector("#new-chat", timeout=30_000)
        time.sleep(3)  # let the failed history fetch settle
        tab_c.click("#new-chat")
        time.sleep(3)  # and let any archive request land
        record(
            "S3: the conversation whose history failed to load is still in the history",
            in_history(chat_a),
            "" if in_history(chat_a) else "the browser archived a real conversation",
        )

        print("\nS4 — saving chat.concurrency_per_user applies with no restart")
        record("S4 setup: sessions the browser holds", len(held_sessions()) >= 1, f"{len(held_sessions())} held")
        record("S4 setup: the admin save was accepted", set_cap(1) == 200)
        refused = create_via_api()
        record(
            "S4: a create past the JUST-SAVED cap of 1 is refused",
            refused == 429,
            f"HTTP {refused} — a 2xx means the save needs a restart",
        )
        set_cap(5)
        allowed = create_via_api()
        record("S4: raising the cap hands out the next slot immediately", allowed in (200, 201), f"HTTP {allowed}")
        zero = set_cap(0)
        record("S4: a cap of 0 is refused rather than stored", zero == 422, f"HTTP {zero}")

        browser.close()

    failed = [name for name, ok in results if not ok]
    print("\n" + "=" * 72)
    print(f"{len(results) - len(failed)}/{len(results)} checks behaved as they should")
    for name in failed:
        print(f"  NOT as it should: {name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
