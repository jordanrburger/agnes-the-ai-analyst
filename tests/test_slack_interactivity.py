"""Tests for Slack Block Kit interactivity (Phase 3)."""
import asyncio

import pytest

from tests._slack_vault import slack_vault_fixture  # noqa: F401
from tests._system_db import migrated_system_db


@pytest.fixture(autouse=True)
def _clear_share_answers():
    """Isolate the in-memory share-answer TTL map between tests so test order
    can't leak a stored token (no longer relies on per-helper .clear() calls)."""
    from services.slack_bot import interactivity as inter
    inter._SHARE_ANSWERS.clear()
    yield
    inter._SHARE_ANSWERS.clear()


def test_is_channel_allowlisted_default_deny_and_grant(tmp_path, monkeypatch):
    from services.slack_bot.binding import is_channel_allowlisted
    from src.repositories.resource_grants import ResourceGrantsRepository

    # is_channel_allowlisted resolves the grant through the repo factory
    # (resource_grants_repo()/user_groups_repo()), not the raw conn passed
    # in — so the seed must land where the factory's DuckDB provider
    # (get_system_db()) reads from, exactly like the real schema (the
    # "Everyone" system group is seeded by _ensure_schema).
    conn = migrated_system_db(str(tmp_path / "system.duckdb"))
    monkeypatch.setattr("src.repositories.get_system_db", lambda: conn)

    everyone_id = conn.execute("SELECT id FROM user_groups WHERE name = 'Everyone'").fetchone()[0]

    # default-deny
    assert is_channel_allowlisted(conn, "C1") is False
    # Everyone grant flips it on
    ResourceGrantsRepository(conn).create(
        group_id=everyone_id, resource_type="slack_channel", resource_id="C1",
    )
    assert is_channel_allowlisted(conn, "C1") is True
    # other channels stay denied
    assert is_channel_allowlisted(conn, "C2") is False


def test_soft_archive_dm_for_button_owner_match_kills_and_archives():
    from types import SimpleNamespace
    from services.slack_bot import commands as cmd

    killed, archived = [], []
    async def kill(sid, reason=None): killed.append(sid)
    mgr = SimpleNamespace(kill=kill)
    repo = SimpleNamespace(
        get_slack_dm_session=lambda channel: SimpleNamespace(id="s1", user_email="a@example.com"),
        archive_session=lambda sid: archived.append(sid),
    )
    app = SimpleNamespace(state=SimpleNamespace(chat_manager=mgr, chat_repo=repo))
    asyncio.run(cmd._soft_archive_dm_for_button(app, "a@example.com", "D1"))
    assert killed == ["s1"]
    assert archived == ["s1"]


def test_soft_archive_dm_for_button_owner_mismatch_is_noop():
    from types import SimpleNamespace
    from services.slack_bot import commands as cmd

    killed, archived = [], []
    async def kill(sid, reason=None): killed.append(sid)
    mgr = SimpleNamespace(kill=kill)
    # Resolved session is owned by someone else — must NOT be touched.
    repo = SimpleNamespace(
        get_slack_dm_session=lambda channel: SimpleNamespace(id="s1", user_email="owner@example.com"),
        archive_session=lambda sid: archived.append(sid),
    )
    app = SimpleNamespace(state=SimpleNamespace(chat_manager=mgr, chat_repo=repo))
    asyncio.run(cmd._soft_archive_dm_for_button(app, "intruder@example.com", "D1"))
    assert killed == []
    assert archived == []


def _stop_app(monkeypatch, *, bound_email):
    from types import SimpleNamespace
    import services.slack_bot.interactivity as inter_mod
    monkeypatch.setattr(inter_mod, "lookup_user_email", lambda repo, uid: bound_email)
    cancelled = []
    async def cancel(chat_id): cancelled.append(chat_id)
    mgr = SimpleNamespace(cancel=cancel, _cancelled=cancelled)
    repo = SimpleNamespace(_conn=object())
    app = SimpleNamespace(state=SimpleNamespace(chat_repo=repo, chat_manager=mgr))
    return app, mgr


def test_on_stop_owner_cancels(monkeypatch):
    from services.slack_bot import interactivity as inter
    eph = []
    async def fake_eph(url, text, blocks=None): eph.append(text)
    monkeypatch.setattr(inter.sender, "send_ephemeral", fake_eph)
    app, mgr = _stop_app(monkeypatch, bound_email="a@example.com")
    it = inter.Interaction(action_id=inter.blocks.ACTION_STOP, slack_user_id="U1",
                           channel_id="D1", response_url="https://r",
                           value={"chat_id": "s1", "owner": "a@example.com"})
    asyncio.run(inter._on_stop(app, it))
    assert mgr._cancelled == ["s1"]
    assert eph == []


def test_on_stop_non_owner_denied(monkeypatch):
    from services.slack_bot import interactivity as inter
    eph = []
    async def fake_eph(url, text, blocks=None): eph.append(text)
    monkeypatch.setattr(inter.sender, "send_ephemeral", fake_eph)
    app, mgr = _stop_app(monkeypatch, bound_email="intruder@example.com")
    it = inter.Interaction(action_id=inter.blocks.ACTION_STOP, slack_user_id="U2",
                           channel_id="C1", response_url="https://r",
                           value={"chat_id": "s1", "owner": "a@example.com"})
    asyncio.run(inter._on_stop(app, it))
    assert mgr._cancelled == []
    assert any("owner" in t for t in eph)
    # The denial must NOT leak the clicker's Slack id (incoherent reference).
    assert not any("<@" in t for t in eph)


def test_on_stop_unbound_clicker_denied(monkeypatch):
    from services.slack_bot import interactivity as inter
    eph = []
    async def fake_eph(url, text, blocks=None): eph.append(text)
    monkeypatch.setattr(inter.sender, "send_ephemeral", fake_eph)
    app, mgr = _stop_app(monkeypatch, bound_email=None)
    it = inter.Interaction(action_id=inter.blocks.ACTION_STOP, slack_user_id="U9",
                           channel_id="C1", response_url="https://r",
                           value={"chat_id": "s1", "owner": "a@example.com"})
    asyncio.run(inter._on_stop(app, it))
    assert mgr._cancelled == []
    assert eph  # some denial ephemeral


def test_share_token_expires(monkeypatch):
    from services.slack_bot import interactivity as inter
    inter._SHARE_ANSWERS.clear()
    monkeypatch.setattr(inter, "_SHARE_TTL_SECONDS", -1)
    tok = inter.store_share_answer("body")
    assert inter.get_share_answer(tok) is None


def _share_app(monkeypatch, *, bound_email, allowlisted, body="shared body"):
    from types import SimpleNamespace
    import services.slack_bot.interactivity as inter_mod
    monkeypatch.setattr(inter_mod, "lookup_user_email", lambda repo, uid: bound_email)
    monkeypatch.setattr(inter_mod, "is_channel_allowlisted", lambda conn, ch: allowlisted)
    audits = []
    monkeypatch.setattr(inter_mod, "write_audit", lambda **kw: audits.append(kw))
    posts, clears = [], []
    async def fake_post(ch, text): posts.append((ch, text))
    async def fake_resp(url, b): clears.append((url, b))
    monkeypatch.setattr(inter_mod.sender, "post_channel_message", fake_post)
    monkeypatch.setattr(inter_mod.sender, "respond_via_response_url", fake_resp)
    eph = []
    async def fake_eph(url, text, blocks=None): eph.append(text)
    monkeypatch.setattr(inter_mod.sender, "send_ephemeral", fake_eph)
    inter_mod._SHARE_ANSWERS.clear()
    tok = inter_mod.store_share_answer(body)
    repo = SimpleNamespace(_conn=object())
    app = SimpleNamespace(state=SimpleNamespace(chat_repo=repo))
    return app, tok, SimpleNamespace(posts=posts, clears=clears, audits=audits, eph=eph)


def test_on_share_allowlisted_posts_clears_and_audits(monkeypatch):
    from services.slack_bot import interactivity as inter
    app, tok, rec = _share_app(monkeypatch, bound_email="a@example.com", allowlisted=True)
    it = inter.Interaction(action_id=inter.blocks.ACTION_SHARE_CHANNEL, slack_user_id="U1",
                           channel_id="C1", response_url="https://r",
                           value={"channel_id": "C1", "token": tok})
    asyncio.run(inter._on_share(app, it))
    assert rec.posts == [("C1", "shared body")]
    assert rec.clears and rec.clears[0][1].get("delete_original") is True
    assert len(rec.audits) == 1 and rec.audits[0]["action"] == "slack_share"
    assert rec.audits[0]["user_email"] == "a@example.com"


def test_on_share_not_allowlisted_never_posts(monkeypatch):
    from services.slack_bot import interactivity as inter
    app, tok, rec = _share_app(monkeypatch, bound_email="a@example.com", allowlisted=False)
    it = inter.Interaction(action_id=inter.blocks.ACTION_SHARE_CHANNEL, slack_user_id="U1",
                           channel_id="C1", response_url="https://r",
                           value={"channel_id": "C1", "token": tok})
    asyncio.run(inter._on_share(app, it))
    assert rec.posts == []
    assert rec.audits == []
    assert rec.eph  # denial ephemeral


def test_on_share_unbound_never_posts(monkeypatch):
    from services.slack_bot import interactivity as inter
    app, tok, rec = _share_app(monkeypatch, bound_email=None, allowlisted=True)
    it = inter.Interaction(action_id=inter.blocks.ACTION_SHARE_CHANNEL, slack_user_id="U9",
                           channel_id="C1", response_url="https://r",
                           value={"channel_id": "C1", "token": tok})
    asyncio.run(inter._on_share(app, it))
    assert rec.posts == [] and rec.audits == [] and rec.eph


def test_on_share_expired_token_no_post(monkeypatch):
    from services.slack_bot import interactivity as inter
    app, _tok, rec = _share_app(monkeypatch, bound_email="a@example.com", allowlisted=True)
    it = inter.Interaction(action_id=inter.blocks.ACTION_SHARE_CHANNEL, slack_user_id="U1",
                           channel_id="C1", response_url="https://r",
                           value={"channel_id": "C1", "token": "missing"})
    asyncio.run(inter._on_share(app, it))
    assert rec.posts == [] and rec.audits == []
    assert rec.eph  # "expired" ephemeral


def test_on_new_session_owner_archives(monkeypatch):
    from types import SimpleNamespace
    from services.slack_bot import interactivity as inter
    monkeypatch.setattr(inter, "lookup_user_email", lambda repo, uid: "a@example.com")
    archived = []
    async def fake_archive(app, owner, ch): archived.append((owner, ch))
    monkeypatch.setattr(inter, "_soft_archive_dm", fake_archive)
    eph = []
    async def fake_eph(url, text, blocks=None): eph.append(text)
    monkeypatch.setattr(inter.sender, "send_ephemeral", fake_eph)
    app = SimpleNamespace(state=SimpleNamespace(chat_repo=SimpleNamespace(_conn=object())))
    it = inter.Interaction(action_id=inter.blocks.ACTION_NEW_SESSION, slack_user_id="U1",
                           channel_id="D1", response_url="https://r",
                           value={"channel_id": "D1", "owner": "a@example.com"})
    asyncio.run(inter._on_new_session(app, it))
    assert archived == [("a@example.com", "D1")]
    assert eph  # confirmation ephemeral


def test_on_new_session_non_owner_denied(monkeypatch):
    from types import SimpleNamespace
    from services.slack_bot import interactivity as inter
    monkeypatch.setattr(inter, "lookup_user_email", lambda repo, uid: "intruder@example.com")
    archived = []
    async def fake_archive(app, owner, ch): archived.append((owner, ch))
    monkeypatch.setattr(inter, "_soft_archive_dm", fake_archive)
    eph = []
    async def fake_eph(url, text, blocks=None): eph.append(text)
    monkeypatch.setattr(inter.sender, "send_ephemeral", fake_eph)
    app = SimpleNamespace(state=SimpleNamespace(chat_repo=SimpleNamespace(_conn=object())))
    it = inter.Interaction(action_id=inter.blocks.ACTION_NEW_SESSION, slack_user_id="U2",
                           channel_id="D1", response_url="https://r",
                           value={"channel_id": "D1", "owner": "a@example.com"})
    asyncio.run(inter._on_new_session(app, it))
    assert archived == []
    assert any("belongs to" in t or "only" in t.lower() for t in eph)


def _signed_form_request(slack_vault, payload_json, *, good_sig=True):
    """Build a signed urlencoded interactivity (body, ts, sig)."""
    import hashlib, hmac, time
    from urllib.parse import urlencode
    slack_vault(SLACK_SIGNING_SECRET="shh")
    body = urlencode({"payload": payload_json}).encode()
    ts = str(int(time.time()))
    base = b"v0:" + ts.encode() + b":" + body
    sig = "v0=" + hmac.new(b"shh", base, hashlib.sha256).hexdigest()
    if not good_sig:
        sig = "v0=deadbeef"
    return body, ts, sig


def test_interactivity_endpoint_bad_signature_401(monkeypatch, slack_vault):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.api.slack import router
    app = FastAPI()
    app.include_router(router)
    body, ts, sig = _signed_form_request(slack_vault, "{}", good_sig=False)
    client = TestClient(app)
    r = client.post("/api/slack/interactivity", content=body,
                    headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig,
                             "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 401


def test_interactivity_endpoint_does_not_block_on_slow_handler(monkeypatch, slack_vault):
    import json
    import threading
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import app.api.slack as slack_api
    from tests._wait import wait_until

    handled: list = []
    release = threading.Event()

    async def slow_dispatch(app, interaction):
        await asyncio.to_thread(release.wait, 5)
        handled.append(interaction)
    monkeypatch.setattr(slack_api, "dispatch_interaction", slow_dispatch)

    app = FastAPI()
    app.include_router(slack_api.router)
    from services.slack_bot import blocks
    payload = json.dumps({
        "type": "block_actions", "user": {"id": "U1"}, "channel": {"id": "C1"},
        "response_url": "https://r",
        "actions": [{"action_id": blocks.ACTION_STOP, "value": "{}"}],
    })
    body, ts, sig = _signed_form_request(slack_vault, payload, good_sig=True)
    with TestClient(app) as client:
        try:
            r = client.post("/api/slack/interactivity", content=body,
                            headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig,
                                     "Content-Type": "application/x-www-form-urlencoded"})
            answered_before_handler_finished = handled == []
        finally:
            release.set()
        wait_until(lambda: handled)
    assert r.status_code == 200
    assert answered_before_handler_finished
    assert [(h.action_id, h.slack_user_id) for h in handled] == [(blocks.ACTION_STOP, "U1")]


def test_interactivity_endpoint_acks_and_schedules(monkeypatch, slack_vault):
    import json
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import app.api.slack as slack_api

    scheduled = []
    # Drain the scheduled wrapper coroutine to completion.
    # asyncio.new_event_loop().run_until_complete fails when TestClient already
    # runs an event loop (anyio backend). Instead run it in a background thread
    # with its own loop so neither coroutine leaks a 'never awaited' warning.
    import threading
    def _drain(coro):
        scheduled.append(coro)
        done = threading.Event()
        def _run():
            asyncio.new_event_loop().run_until_complete(coro)
            done.set()
        threading.Thread(target=_run, daemon=True).start()
        done.wait(timeout=5)
    monkeypatch.setattr(slack_api, "_schedule", _drain)
    dispatched = []
    async def fake_dispatch(app, interaction):
        dispatched.append(interaction.action_id)
    monkeypatch.setattr(slack_api, "dispatch_interaction", fake_dispatch)

    app = FastAPI()
    app.include_router(slack_api.router)
    from services.slack_bot import blocks
    payload = json.dumps({
        "type": "block_actions", "user": {"id": "U1"}, "channel": {"id": "C1"},
        "response_url": "https://r",
        "actions": [{"action_id": blocks.ACTION_STOP, "value": blocks.encode_value({"chat_id": "s1"})}],
    })
    body, ts, sig = _signed_form_request(slack_vault, payload, good_sig=True)
    r = TestClient(app).post("/api/slack/interactivity", content=body,
                             headers={"X-Slack-Request-Timestamp": ts, "X-Slack-Signature": sig,
                                      "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 200
    assert r.content in (b"", b"null")  # empty 200 ack
    assert len(scheduled) == 1          # exactly one dispatch scheduled
    assert dispatched == [blocks.ACTION_STOP]  # inner coroutine ran to completion


def test_on_prompt_owner_sends_the_suggestion_and_retires_the_buttons(monkeypatch):
    from types import SimpleNamespace

    from services.slack_bot import events as events_mod
    from services.slack_bot import interactivity as inter

    app, _ = _stop_app(monkeypatch, bound_email="a@example.com")
    sessions = {"D1": SimpleNamespace(id="s1")}
    app.state.chat_repo.get_slack_dm_session = lambda channel: sessions.get(channel)
    updated, dispatched = [], []

    async def fake_update(channel, ts, text, blocks):
        updated.append(blocks)
        return True

    async def fake_dispatch(app, event):
        dispatched.append(event)

    async def fake_eph(url, text, blocks=None):
        pass

    monkeypatch.setattr(inter.sender, "update_message", fake_update)
    monkeypatch.setattr(inter.sender, "send_ephemeral", fake_eph)
    monkeypatch.setattr(events_mod, "dispatch_event", fake_dispatch)
    it = inter.Interaction(
        action_id=f"{inter.blocks.ACTION_PROMPT}:0",
        slack_user_id="U1",
        channel_id="D1",
        response_url="https://r",
        value={"chat_id": "s1", "owner": "a@example.com", "text": "Split by product", "dm": 1},
        action_ts="5.5",
        message_ts="2.2",
        thread_ts="1.1",
        message_blocks=[{"type": "section"}, {"type": "actions", "block_id": "agnes_prompts", "elements": []}],
    )
    asyncio.run(inter.dispatch_interaction(app, it))
    assert not any(b.get("block_id") == "agnes_prompts" for b in updated[0])
    assert [(e["type"], e["channel"], e["text"], e["thread_ts"]) for e in dispatched] == [
        ("message", "D1", "Split by product", "1.1")
    ]

    sessions["D1"] = SimpleNamespace(id="s2")
    asyncio.run(inter.dispatch_interaction(app, it))
    assert len(dispatched) == 1


def test_on_prompt_non_owner_is_refused(monkeypatch):
    from services.slack_bot import events as events_mod
    from services.slack_bot import interactivity as inter

    app, _ = _stop_app(monkeypatch, bound_email="b@example.com")
    eph, dispatched = [], []

    async def fake_eph(url, text, blocks=None):
        eph.append(text)

    async def fake_dispatch(app, event):
        dispatched.append(event)

    posted, delivered = [], [True]

    async def fake_post_eph(channel, user, text, *, thread_ts=""):
        posted.append((channel, user, thread_ts, text))
        return delivered[0]

    monkeypatch.setattr(inter.sender, "send_ephemeral", fake_eph)
    monkeypatch.setattr(inter.sender, "send_ephemeral_to_user", fake_post_eph)
    monkeypatch.setattr(events_mod, "dispatch_event", fake_dispatch)
    it = inter.Interaction(
        action_id=f"{inter.blocks.ACTION_PROMPT}:0",
        slack_user_id="U2",
        channel_id="C1",
        response_url="https://r",
        value={"chat_id": "s1", "owner": "a@example.com", "text": "Split by product", "dm": 0},
        message_ts="2.2",
        thread_ts="1.1",
    )
    asyncio.run(inter.dispatch_interaction(app, it))
    assert dispatched == []
    assert [p[:3] for p in posted] == [("C1", "U2", "1.1")] and "someone else" in posted[0][3]
    assert eph == []

    delivered[0] = False
    asyncio.run(inter.dispatch_interaction(app, it))
    assert eph and "someone else" in eph[0]
