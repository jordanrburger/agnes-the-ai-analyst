from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _token(uid: str) -> dict:
    from app.auth.jwt import create_access_token

    return _auth(create_access_token(uid, f"{uid}@test.com"))


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def env(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Comment reactions are Postgres-only (A3 ratchet)")
    from src.repositories import users_repo

    for uid, name in (("bob1", "Bob Reader"), ("carol1", "Carol Editor")):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=name)
    c = seeded_app_both["client"]
    owner = _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Doc\n\nBody."}, headers=owner).json()
    shared = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={
            "users": [
                {"email": "bob1@test.com", "level": "read"},
                {"email": "carol1@test.com", "level": "manage"},
            ]
        },
        headers=owner,
    )
    assert shared.status_code == 200, shared.text
    thread = c.post(f"/api/artifacts/{pub['id']}/comments", json={"body": "hello"}, headers=owner).json()
    reply = c.post(
        f"/api/artifacts/{pub['id']}/comments/{thread['id']}/replies", json={"body": "me too"}, headers=_token("bob1")
    ).json()
    return {"c": c, "owner": owner, "id": pub["id"], "thread": thread["id"], "reply": reply["id"]}


def _react(env, who: dict, comment_id: str, reaction: str | None):
    return env["c"].put(
        f"/api/artifacts/{env['id']}/comments/{env['thread']}/reactions",
        json={"comment_id": comment_id, "reaction": reaction},
        headers=who,
    )


def _reaction_rows() -> int:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return int(conn.execute(sa.text("SELECT count(*) FROM artifact_comment_reactions")).scalar() or 0)


def test_one_reaction_per_person_set_switch_and_take_back(env):
    bob = _token("bob1")
    up = _react(env, bob, env["thread"], "up")
    assert up.status_code == 200, up.text
    assert up.json()["reactions"] == {
        "counts": {"up": 1, "down": 0, "heart": 0},
        "names": {"up": ["Bob Reader"], "down": [], "heart": []},
        "mine": "up",
    }

    assert _react(env, _token("carol1"), env["thread"], "up").status_code == 200
    switched = _react(env, bob, env["thread"], "heart").json()["reactions"]
    assert switched["counts"] == {"up": 1, "down": 0, "heart": 1}
    assert switched["names"]["up"] == ["Carol Editor"] and switched["mine"] == "heart"

    listed = env["c"].get(f"/api/artifacts/{env['id']}/comments", headers=env["owner"]).json()["data"][0]
    assert listed["reactions"]["counts"] == {"up": 1, "down": 0, "heart": 1}
    assert listed["reactions"]["mine"] is None
    assert listed["replies"][0]["reactions"]["counts"] == {"up": 0, "down": 0, "heart": 0}

    cleared = _react(env, bob, env["thread"], None).json()["reactions"]
    assert cleared["counts"] == {"up": 1, "down": 0, "heart": 0} and cleared["mine"] is None


def test_a_reply_takes_its_own_reaction_but_never_its_authors(env):
    owner_on_reply = _react(env, env["owner"], env["reply"], "down")
    assert owner_on_reply.status_code == 200, owner_on_reply.text
    reply = owner_on_reply.json()["replies"][0]
    assert reply["reactions"]["counts"]["down"] == 1 and reply["mine"] is False
    assert owner_on_reply.json()["reactions"]["counts"]["down"] == 0

    assert _react(env, _token("bob1"), env["reply"], "up").status_code == 403
    assert _react(env, env["owner"], env["thread"], "up").status_code == 403
    assert _react(env, env["owner"], env["thread"], None).status_code == 200
    assert _react(env, env["owner"], "pcr_missing", "up").status_code == 404
    other = (
        env["c"]
        .post(f"/api/artifacts/{env['id']}/comments", json={"body": "elsewhere"}, headers=_token("carol1"))
        .json()["id"]
    )
    foreign = env["c"].put(
        f"/api/artifacts/{env['id']}/comments/{other}/reactions",
        json={"comment_id": env["reply"], "reaction": "up"},
        headers=env["owner"],
    )
    assert foreign.status_code == 404, foreign.text
    assert _react(env, env["owner"], env["reply"], "star").status_code == 422


def test_reacting_needs_the_right_to_reply_but_taking_back_does_not(env):
    bob = _token("bob1")
    assert _react(env, bob, env["thread"], "heart").status_code == 200
    closed = env["c"].patch(f"/api/artifacts/{env['id']}", json={"comments_open": False}, headers=env["owner"])
    assert closed.status_code == 200, closed.text
    assert _react(env, bob, env["thread"], "up").status_code == 403
    taken_back = _react(env, bob, env["thread"], None)
    assert taken_back.status_code == 200, taken_back.text
    assert taken_back.json()["reactions"]["mine"] is None
    assert _react(env, bob, env["thread"], None).status_code == 403
    assert _reaction_rows() == 0


def test_deleting_a_thread_removes_its_reactions(env):
    assert _react(env, _token("bob1"), env["thread"], "up").status_code == 200
    assert _react(env, env["owner"], env["reply"], "heart").status_code == 200
    assert _reaction_rows() == 2
    gone = env["c"].delete(f"/api/artifacts/{env['id']}/comments/{env['thread']}", headers=env["owner"])
    assert gone.status_code == 204, gone.text
    assert _reaction_rows() == 0


def test_a_hidden_thread_answers_404(env):
    hidden = env["c"].patch(f"/api/artifacts/{env['id']}", json={"comments_visible": False}, headers=env["owner"])
    assert hidden.status_code == 200, hidden.text
    assert _react(env, _token("bob1"), env["thread"], "up").status_code == 404
    assert _reaction_rows() == 0


def test_an_agent_credential_cannot_react_in_its_persons_name(env):
    from app.auth.dependencies import get_current_user

    app = env["c"].app
    app.dependency_overrides[get_current_user] = lambda: {
        "id": "bob1",
        "email": "bob1@test.com",
        "pat_kind": "agent_pat",
    }
    try:
        refused = env["c"].put(
            f"/api/artifacts/{env['id']}/comments/{env['thread']}/reactions",
            json={"comment_id": env["thread"], "reaction": "up"},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert refused.status_code == 403, refused.text
    assert "agent" in refused.json()["detail"]["message"]
    assert _reaction_rows() == 0


def test_a_chat_credential_cannot_react_in_its_persons_name(env):
    from app.auth.jwt import create_access_token

    chat = _auth(
        create_access_token("bob1", "bob1@test.com", extra_claims={"scope": "chat", "chat_session_id": "cs_any"})
    )
    assert _react(env, chat, env["thread"], "up").status_code == 403
    assert _reaction_rows() == 0
