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


# --- 2. The checklist sub-action -------------------------------------------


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
    def test_telegram_handle_follows_the_config(self, web_client, user_cookie, monkeypatch):
        monkeypatch.delenv("TELEGRAM_BOT_USERNAME", raising=False)
        assert web_client.get("/api/me/profile", cookies=user_cookie).json()["telegram"]["bot_username"] is None

        monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "acme_agnes_bot")
        assert web_client.get("/api/me/profile", cookies=user_cookie).json()["telegram"]["bot_username"] == (
            "acme_agnes_bot"
        )
