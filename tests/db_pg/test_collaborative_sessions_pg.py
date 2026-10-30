from __future__ import annotations

import pytest

from tests.db_pg import test_chat_channels_pg as channels

_call = channels._call
world = channels.world

READ_ONLY_SKILLS = {"connections": [], "data": False, "skills": True}


@pytest.fixture
def channels_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    on = ("agent_conversations", "chat_channels", "channel_shared_context")
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")
    monkeypatch.setenv("KAI_BROKER_MCP_ENABLED", "true")


def _session_with_bob(world) -> dict:
    body = {
        "title": "Q3 report",
        "invitees": [world.people["bob"].email],
        "guard_rails": "My things only for the Q3 report.",
        "consent": True,
        "scope": READ_ONLY_SKILLS,
    }
    refused = _call(world, "POST", "/api/v1/collaborative-sessions", json=body)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "agent_not_allowed_in_channels"
    slug = refused.json()["detail"]["agent_slug"]
    allowed = _call(world, "PUT", f"/api/v1/agents/{slug}/allow-in-channels", json={"allowed": True})
    assert allowed.status_code == 200, allowed.text
    promoted = _call(world, "POST", "/api/v1/collaborative-sessions", json=body)
    assert promoted.status_code == 201, promoted.text
    return promoted.json()


def _accept(world, session: dict):
    invitation = session["invitations"][0]["id"]
    return _call(
        world,
        "POST",
        f"/api/v1/collaborative-sessions/{session['id']}/invitations/{invitation}/accept",
        "bob",
        json={"consent": True, "guard_rails": "Mine only for the Q3 report.", "scope": READ_ONLY_SKILLS},
    )


def test_a_session_is_promoted_joined_once_lent_read_only_and_left_on_postgres(world):
    session = _session_with_bob(world)
    sid = session["id"]

    joined = _accept(world, session)
    assert joined.status_code == 200, joined.text
    again = _accept(world, session)
    assert again.status_code == 409
    assert again.json()["detail"] == {"code": "invitation_not_pending", "current_status": "accepted"}

    rails = _call(world, "GET", f"/api/v1/collaborative-sessions/{sid}/guard-rails/me", "bob")
    assert rails.status_code == 200, rails.text
    assert rails.json()["scope"] == READ_ONLY_SKILLS
    detail = _call(world, "GET", f"/api/v1/collaborative-sessions/{sid}", "alice").json()
    lent = {h["contribution_id"] for m in detail["members"] for h in [m.get("harness") or {}] if h}
    assert len(lent) == 2
    uses = _call(world, "GET", f"/api/v1/collaborative-sessions/{sid}/harness-uses", "bob")
    assert uses.status_code == 200 and uses.json()["data"] == []

    bob_id = world.people["bob"].id
    left = _call(world, "DELETE", f"/api/v1/chat-channels/{sid}/members/{bob_id}", "bob")
    assert left.status_code == 204, left.text
    after = _call(world, "GET", f"/api/v1/collaborative-sessions/{sid}", "alice").json()
    assert [m["user_id"] for m in after["members"]] == [world.people["alice"].id]


def test_a_member_session_is_private_to_its_member(world):
    session = _session_with_bob(world)
    assert _accept(world, session).status_code == 200
    bob_detail = _call(world, "GET", f"/api/v1/collaborative-sessions/{session['id']}", "bob").json()
    bob_thread = bob_detail["my_member_session_thread_id"]
    posted = _call(
        world, "POST", f"/api/v1/chat-channel-threads/{bob_thread}/messages", "bob", json={"text": "my notes"}
    )
    assert posted.status_code == 201, posted.text

    for method, path in (
        ("GET", f"/api/v1/chat-channel-threads/{bob_thread}"),
        ("GET", f"/api/v1/chat-channel-threads/{bob_thread}/messages"),
        ("GET", f"/api/v1/chat-channel-threads/{bob_thread}/state"),
        ("POST", f"/api/v1/chat-channel-threads/{bob_thread}/messages"),
    ):
        refused = _call(world, method, path, "alice", json={"text": "hi"} if method == "POST" else None)
        assert refused.status_code == 404, (method, path, refused.text)

    listed = _call(world, "GET", f"/api/v1/chat-channels/{session['id']}/threads", "alice").json()["data"]
    assert bob_thread not in {t["id"] for t in listed}
    alice_view = _call(world, "GET", f"/api/v1/collaborative-sessions/{session['id']}", "alice").json()
    assert all(
        m["member_session_thread_id"] is None for m in alice_view["members"] if m["user_id"] == world.people["bob"].id
    )
    own = _call(world, "GET", f"/api/v1/chat-channel-threads/{bob_thread}/messages", "bob")
    assert own.status_code == 200 and own.json()["data"][0]["body"] == "my notes"
