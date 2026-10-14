"""Notification-channel discovery: the in-chat long-run nudge, the checklist
sub-action, and the configuration gate.

Notifications were reachable ONLY from /me/profile — the page a user visits to
look a setting up *after* they know it exists. Nobody goes looking for
notifications before a run has finished while they were in another tab, so
discovery was effectively zero. Three changes, none of which adds a journey
step:

1. Agnes offers the channel herself, in-thread, once a turn passes
   LONG_RUN_MS — the only moment its value is legible.
2. The existing `use_anywhere` step carries a secondary "Choose where Agnes
   reaches you" link. Deliberately NOT a sixth step: a new journey column
   defaults FALSE, which would un-retire the completed rail card for every
   already-onboarded user and re-nag exactly the people who finished.
3. Both affordances — and the profile row itself — are gated on
   TELEGRAM_BOT_USERNAME. Ungated, the link instructions read "message
   @your-bot", and Agnes would be actively offering that dead end.

The JS assertions are static-source guards (no headless browser in CI), the
same contract style as test_rail_journey_chrome.py; the gate is asserted
against a real render.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ONBOARDING_JS = Path("app/web/static/js/chat_onboarding.js")
CHAT_JS = Path("app/web/static/js/chat.js")


def _onboarding_js() -> str:
    return ONBOARDING_JS.read_text(encoding="utf-8")


def _chat_js() -> str:
    return CHAT_JS.read_text(encoding="utf-8")


# --- 1. The in-chat nudge ---------------------------------------------------


def test_every_terminal_path_disarms_the_nudge():
    """done / error / cancelled are the terminal frames; the two pre-send bails
    (runner never ready, socket dropped) receive no frame at all, so they need
    their own disarm or the offer fires 45 s after a turn died at the door."""
    js = _chat_js()
    assert js.count("onboardingNoteTurnEnded()") >= 5
    for frame in ('case "done":', 'case "error":', 'case "cancelled":'):
        block = js.split(frame, 1)[1].split("break;", 1)[0]
        assert "onboardingNoteTurnEnded()" in block, f"{frame} must disarm the nudge"
    for bail in ("Runner did not become ready", "WebSocket dropped before runner"):
        block = js.split(bail, 1)[1].split("return;", 1)[0]
        assert "onboardingNoteTurnEnded()" in block, f"{bail!r} must disarm the nudge"


def test_bot_handle_is_escaped_into_the_card():
    """`window._agTelegramBot` is operator-controlled config interpolated into
    innerHTML — it goes through escapeHtml like every other value in this file."""
    js = _onboarding_js()
    assert "@${escapeHtml(bot)}" in js


# --- 2. The checklist sub-action -------------------------------------------


def test_the_journey_is_three_finishable_steps():
    """Cut from six, and "Create your first agent" is the one that had to go.

    The history is worth keeping because it is a warning. This guard once said
    "no sixth step", on the reasoning that a new column defaults FALSE and would
    drop every onboarded user from Complete back to 5/6. v116 answered that with
    a backfill and added the step anyway — and the step it added was authoring an
    agent, which most analysts never do. So the card stopped being finishable at
    all: not 5/6 for a while, 5/6 forever.

    Three steps, all of which an ordinary analyst completes by using the product.
    The retired flags are still written and still readable (see
    tests/test_journey_milestones.py) — they are simply not counted, which is
    what makes this reversible in one line.
    """
    js = _onboarding_js()
    keys = js.split("const STEP_KEYS = [", 1)[1].split("]", 1)[0]
    assert keys.count('"') == 6, "STEP_KEYS must hold three entries"
    assert "agent_created" not in keys


# --- 3. The configuration gate --------------------------------------------


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    from src.db import close_system_db

    close_system_db()

    app = shared_app
    yield TestClient(app)
    close_system_db()


@pytest.fixture
def user_cookie(web_client):
    from argon2 import PasswordHasher

    from src.db import get_system_db
    from src.repositories.users import UserRepository

    password = "NotifPass1!"
    conn = get_system_db()
    UserRepository(conn).create(
        id="notif1",
        email="notif@test.com",
        name="Notif",
        password_hash=PasswordHasher().hash(password),
    )
    conn.close()
    resp = web_client.post("/auth/token", json={"email": "notif@test.com", "password": password})
    assert resp.status_code == 200, f"token failed: {resp.text}"
    return {"access_token": resp.json()["access_token"]}


class TestProfileGate:
    @pytest.fixture(autouse=True)
    def _rail_profile(self, monkeypatch):
        """The notification-channels panel lives on the REDESIGNED profile
        (#896 moved it there off the retired rail dashboard); the default
        chrome serves the frozen pre-redesign profile, where Telegram linking
        stays on /dashboard exactly as before the redesign (spec 2026-08-07
        wave 2). The deep-link source (chat_onboarding.js) is rail-gated, so
        the anchor is only ever linked where it exists."""
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")

    def test_unconfigured_instance_offers_no_telegram_link(self, web_client, user_cookie, monkeypatch):
        monkeypatch.delenv("TELEGRAM_BOT_USERNAME", raising=False)
        resp = web_client.get("/_legacy/me/profile", cookies=user_cookie)
        assert resp.status_code == 200
        body = resp.text
        # The panel stays (the macOS row lives there) and says why it's empty,
        # but there is no Link button and no verify block to dead-end into.
        assert 'id="notifications"' in body
        # The handler function stays in the page's inline script (harmless, and
        # shared with the linked case) — what must be gone is anything that can
        # CALL it, plus the verify block it would reveal.
        assert 'onclick="showTelegramVerify()"' not in body
        assert 'id="telegramVerify"' not in body
        assert "Telegram isn't configured on this instance yet" in body

    def test_stamped_handle_follows_the_same_config(self, web_client, user_cookie, monkeypatch):
        """The chat nudge reads the stamp, so it has to track the env var — an
        empty stamp is what makes the nudge stay silent."""
        monkeypatch.delenv("TELEGRAM_BOT_USERNAME", raising=False)
        body = web_client.get("/me/profile", cookies=user_cookie).text
        assert 'window._agTelegramBot = ""' in body

        monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "acme_agnes_bot")
        body = web_client.get("/me/profile", cookies=user_cookie).text
        assert 'window._agTelegramBot = "acme_agnes_bot"' in body
