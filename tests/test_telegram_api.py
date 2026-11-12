"""Tests for /api/telegram/* endpoints — verify, unlink, status."""

import pytest


class TestTelegramStatus:
    """GET /api/telegram/status"""

    def test_status_unlinked(self, seeded_app):
        client = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}

        resp = client.get("/api/telegram/status", headers=headers)

        assert resp.status_code == 200
        data = resp.json()
        assert data["linked"] is False

    def test_status_requires_auth(self, seeded_app):
        resp = seeded_app["client"].get("/api/telegram/status")
        assert resp.status_code == 401


class TestTelegramVerify:
    """POST /api/telegram/verify"""

    def test_verify_invalid_code(self, seeded_app):
        client = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}

        resp = client.post(
            "/api/telegram/verify",
            json={"code": "000000"},
            headers=headers,
        )

        assert resp.status_code == 400
        assert "invalid" in resp.json()["detail"].lower() or "expired" in resp.json()["detail"].lower()

    def test_verify_requires_auth(self, seeded_app):
        resp = seeded_app["client"].post("/api/telegram/verify", json={"code": "123"})
        assert resp.status_code == 401

    def test_verify_missing_code(self, seeded_app):
        client = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}

        resp = client.post("/api/telegram/verify", json={}, headers=headers)

        assert resp.status_code == 422


class TestTelegramUnlink:
    """POST /api/telegram/unlink"""

    def test_unlink_when_not_linked(self, seeded_app):
        client = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}

        resp = client.post("/api/telegram/unlink", headers=headers)

        # Should succeed even if not linked (idempotent)
        assert resp.status_code == 200
        assert resp.json()["status"] == "unlinked"

    def test_unlink_requires_auth(self, seeded_app):
        resp = seeded_app["client"].post("/api/telegram/unlink")
        assert resp.status_code == 401


@pytest.fixture
def fresh_coordination():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    yield
    reset_coordination_for_tests()


class TestTelegramPairing:
    def test_bot_issued_code_links_account_and_bot_resolves_it(self, seeded_app, fresh_coordination):
        from services.telegram_bot.storage import (
            create_verification_code,
            get_chat_id,
            get_username_by_chat_id,
        )

        client = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
        first = create_verification_code(chat_id=4242)
        code = create_verification_code(chat_id=4242)
        while code == first:
            code = create_verification_code(chat_id=4242)

        assert client.post("/api/telegram/verify", json={"code": first}, headers=headers).status_code == 400
        resp = client.post("/api/telegram/verify", json={"code": code}, headers=headers)
        assert resp.status_code == 200
        assert resp.json() == {"status": "linked", "chat_id": 4242}
        assert client.post("/api/telegram/verify", json={"code": code}, headers=headers).status_code == 400
        assert get_username_by_chat_id(4242, "test.com") == "analyst"
        assert get_chat_id("analyst", "test.com") == 4242
        assert get_username_by_chat_id(4242, "other.com") == "analyst@test.com"
        assert get_chat_id("analyst@test.com", "other.com") == 4242

        viewer = {"Authorization": f"Bearer {seeded_app['viewer_token']}"}
        relink = create_verification_code(chat_id=4242)
        assert client.post("/api/telegram/verify", json={"code": relink}, headers=viewer).status_code == 409
        assert client.get("/api/telegram/status", headers=headers).json()["linked"] is True
        assert client.post("/api/telegram/unlink", headers=headers).status_code == 200
        assert client.post("/api/telegram/verify", json={"code": relink}, headers=viewer).status_code == 400
        fresh = create_verification_code(chat_id=4242)
        assert client.post("/api/telegram/verify", json={"code": fresh}, headers=viewer).status_code == 200
        assert get_username_by_chat_id(4242, "test.com") == "viewer"

    def test_group_chats_act_as_no_account(self, seeded_app, monkeypatch):
        import asyncio
        import json

        import httpx

        from services.telegram_bot import bot, sender
        from services.telegram_bot.storage import get_chat_id, get_username_by_chat_id
        from src.repositories import notifications_telegram_repo

        notifications_telegram_repo().link_user("analyst1", chat_id=-100)
        replies = []

        def telegram_api(request):
            replies.append(json.loads(request.content))
            return httpx.Response(200, json={"ok": True, "result": {}})

        real_client = httpx.AsyncClient
        monkeypatch.setattr(
            sender.httpx,
            "AsyncClient",
            lambda **kw: real_client(transport=httpx.MockTransport(telegram_api), **kw),
        )

        for text in ("/start", "/whoami", "/status"):
            asyncio.run(bot.handle_message({"chat": {"id": -100, "type": "group"}, "text": text}))
        asyncio.run(
            bot.handle_callback_query(
                {"id": "cb", "message": {"chat": {"id": -100, "type": "supergroup"}}, "data": "run:x.py"}
            )
        )

        assert len(replies) == 4
        assert all("reply_markup" not in r for r in replies)
        from src.db import get_system_db

        conn = get_system_db()
        try:
            assert conn.execute("SELECT count(*) FROM pending_codes WHERE chat_id = -100").fetchone()[0] == 0
        finally:
            conn.close()
        assert get_chat_id("analyst", "test.com") is None
        assert get_username_by_chat_id(-100, "test.com") is None

    def test_expired_code_is_refused(self, seeded_app, fresh_coordination, monkeypatch):
        import services.telegram_bot.config as cfg
        from services.telegram_bot.storage import create_verification_code

        code = create_verification_code(chat_id=4343)
        monkeypatch.setattr(cfg, "CODE_TTL_SECONDS", -1)
        resp = seeded_app["client"].post(
            "/api/telegram/verify",
            json={"code": code},
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert resp.status_code == 400

    def test_failed_attempts_are_throttled_even_for_a_valid_code(self, seeded_app, fresh_coordination):
        import services.telegram_bot.config as cfg
        from services.telegram_bot.storage import create_verification_code

        client = seeded_app["client"]
        headers = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
        code = create_verification_code(chat_id=4444)
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(cfg.MAX_REDEEM_ATTEMPTS):
            assert client.post("/api/telegram/verify", json={"code": wrong}, headers=headers).status_code == 400
        assert client.post("/api/telegram/verify", json={"code": code}, headers=headers).status_code == 429

        viewer = {"Authorization": f"Bearer {seeded_app['viewer_token']}"}
        assert client.post("/api/telegram/verify", json={"code": code}, headers=viewer).status_code == 200
