"""Workspace usage telemetry — every hook emits exactly one event, and a
failing hook never breaks its request (spec 2026-09-26 §2, Task 5).

Real Postgres, real repos, real routes (``seeded_app_both``, skipped on
DuckDB — the outbox is Postgres-only). Telemetry is switched on by patching
``usage_telemetry._telemetry_config``; everything else is the real path.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

UT = "src.artifacts.usage_telemetry"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("the usage-telemetry outbox is Postgres-only (A3 ratchet)")
    config = {"enabled": True, "endpoint": "", "scope": "all", "include_identity": True, "events": True}
    monkeypatch.setattr(f"{UT}._telemetry_config", lambda: dict(config))
    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    return {"c": c, "tok": tok, "config": config}


def _events(event_name: str | None = None) -> list[dict]:
    from src.repositories import artifacts_repo

    sql = "SELECT event_name, artifact_id, attributes FROM artifact_usage_events"
    params: dict = {}
    if event_name:
        sql += " WHERE event_name = :n"
        params["n"] = event_name
    with artifacts_repo().engine.connect() as conn:
        rows = conn.execute(sa.text(sql + " ORDER BY occurred_at, id"), params).mappings().all()
    return [{**dict(r), "attributes": dict(r["attributes"] or {})} for r in rows]


def _clear() -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_usage_events"))


def _actions(event_name: str, key: str) -> list[str]:
    return [e["attributes"][key] for e in _events(event_name)]


def test_version_hooks_publish_head_delete(env):
    c, tok = env["c"], env["tok"]
    pub = c.post("/api/artifacts", json={"markdown": "# v1\n\nhello"}, headers=tok).json()
    assert _actions("agnes.artifact.version", "agnes.version.action") == ["publish"]
    _clear()

    r = c.post(f"/api/artifacts/{pub['id']}/versions", json={"markdown": "# v2", "base_version": 1}, headers=tok)
    assert r.status_code == 201, r.text
    assert _actions("agnes.artifact.version", "agnes.version.action") == ["publish"]
    (ev,) = _events()
    assert ev["attributes"]["agnes.artifact.version"] == 2
    assert ev["attributes"]["user.email"]  # identity on, signed-in person
    _clear()

    r = c.put(f"/api/artifacts/{pub['id']}/head", json={"mode": "pinned", "number": 2}, headers=tok)
    assert r.status_code == 200, r.text
    assert _actions("agnes.artifact.version", "agnes.version.action") == ["head.pinned"]
    _clear()

    c.put(f"/api/artifacts/{pub['id']}/head", json={"mode": "latest"}, headers=tok)
    _clear()
    r = c.delete(f"/api/artifacts/{pub['id']}/versions/1", headers=tok)
    assert r.status_code == 204, r.text
    assert _actions("agnes.artifact.version", "agnes.version.action") == ["delete"]
    assert len(_events()) == 1


def test_comment_hooks_create_reply_status(env):
    c, tok = env["c"], env["tok"]
    pub = c.post("/api/artifacts", json={"html": "<p>Revenue grew 12%</p>"}, headers=tok).json()
    _clear()
    thread = c.post(
        f"/api/artifacts/{pub['id']}/comments",
        json={"version": 1, "selector": {"exact": "grew 12%"}, "body": "a private remark"},
        headers=tok,
    )
    assert thread.status_code == 201, thread.text
    tid = thread.json()["id"]
    c.post(f"/api/artifacts/{pub['id']}/comments/{tid}/replies", json={"body": "a reply"}, headers=tok)
    c.patch(
        f"/api/artifacts/{pub['id']}/comments/{tid}",
        json={"status": "addressed", "addressed_in_version": 1},
        headers=tok,
    )
    assert _actions("agnes.artifact.comment", "agnes.comment.action") == ["create", "reply", "status.addressed"]
    assert len(_events()) == 3
    dump = str(_events())
    assert "private remark" not in dump and "a reply" not in dump and "grew 12%" not in dump


def test_lifecycle_hooks_status_expiry_trash_restore(env):
    c, tok = env["c"], env["tok"]
    pub = c.post("/api/artifacts", json={"markdown": "# L"}, headers=tok).json()
    _clear()
    expiry = (datetime.now(UTC) + timedelta(days=30)).date().isoformat()
    r = c.patch(f"/api/artifacts/{pub['id']}", json={"status": "final", "expires_at": expiry}, headers=tok)
    assert r.status_code == 200, r.text
    r = c.patch(f"/api/artifacts/{pub['id']}", json={"expires_at": None}, headers=tok)
    assert r.status_code == 200, r.text
    r = c.patch(f"/api/artifacts/{pub['id']}", json={"title": "Renamed"}, headers=tok)  # not lifecycle
    assert c.delete(f"/api/artifacts/{pub['id']}", headers=tok).status_code == 204
    assert c.post(f"/api/artifacts/{pub['id']}/restore", headers=tok).status_code == 200
    assert _actions("agnes.artifact.lifecycle", "agnes.lifecycle.action") == [
        "status.final",
        "expiry.cleared",
        "status.trashed",
        "status.draft",
    ]
    assert len(_events()) == 4
    # Every lifecycle event names the human who caused it (identity on) —
    # the settings path included, not only restore.
    assert all(e["attributes"].get("user.email") for e in _events())


def test_sharing_put_emits_counts_and_added_emails(env):
    from src.repositories import users_repo

    c, tok = env["c"], env["tok"]
    users_repo().create(id="bob1", email="bob@test.com", name="Bob")
    pub = c.post("/api/artifacts", json={"markdown": "# S"}, headers=tok).json()
    _clear()
    r = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"users": [{"email": "bob@test.com", "level": "read"}]},
        headers=tok,
    )
    assert r.status_code == 200, r.text
    (ev,) = _events()
    assert ev["event_name"] == "agnes.artifact.sharing"
    attrs = ev["attributes"]
    assert (attrs["agnes.sharing.groups_count"], attrs["agnes.sharing.people_count"]) == (0, 1)
    assert attrs["agnes.sharing.added_user_emails"] == ["bob@test.com"]

    env["config"]["include_identity"] = False
    _clear()
    c.put(f"/api/sharing/artifact/{pub['id']}", json={"users": []}, headers=tok)
    (ev,) = _events()
    assert "agnes.sharing.added_user_emails" not in ev["attributes"]
    assert not any(k.startswith("user.") for k in ev["attributes"])


def test_sharing_put_that_changes_nothing_emits_nothing(env):
    from src.repositories import users_repo

    c, tok = env["c"], env["tok"]
    users_repo().create(id="bob2", email="bob2@test.com", name="Bob")
    pub = c.post("/api/artifacts", json={"markdown": "# N"}, headers=tok).json()
    body = {"users": [{"email": "bob2@test.com", "level": "read"}]}
    assert c.put(f"/api/sharing/artifact/{pub['id']}", json=body, headers=tok).status_code == 200
    _clear()
    # The same PUT again: nothing added, removed or re-levelled.
    r = c.put(f"/api/sharing/artifact/{pub['id']}", json=body, headers=tok)
    assert r.status_code == 200, r.text
    assert _events("agnes.artifact.sharing") == []
    # A level change IS a change.
    r = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"users": [{"email": "bob2@test.com", "level": "contribute"}]},
        headers=tok,
    )
    assert r.status_code == 200, r.text
    assert len(_events("agnes.artifact.sharing")) == 1


def test_a_failing_outbox_never_breaks_the_request(env, monkeypatch):
    c, tok = env["c"], env["tok"]

    def boom(*_a, **_k):
        raise RuntimeError("outbox down")

    monkeypatch.setattr(f"{UT}._repo", boom)
    pub = c.post("/api/artifacts", json={"markdown": "# F"}, headers=tok)
    assert pub.status_code == 201, pub.text
    r = c.patch(f"/api/artifacts/{pub.json()['id']}", json={"status": "final"}, headers=tok)
    assert r.status_code == 200, r.text
    r = c.put(f"/api/sharing/artifact/{pub.json()['id']}", json={"users": []}, headers=tok)
    assert r.status_code == 200, r.text


def test_nothing_is_written_while_disabled(env):
    c, tok = env["c"], env["tok"]
    env["config"]["enabled"] = False
    pub = c.post("/api/artifacts", json={"markdown": "# Off"}, headers=tok).json()
    c.patch(f"/api/artifacts/{pub['id']}", json={"status": "final"}, headers=tok)
    assert _events() == []
