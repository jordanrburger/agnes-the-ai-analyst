"""Artifacts main-origin REST API — real Postgres, real repos, real gating.

PG-side by necessity: every ``artifacts*`` / ``design_system*`` table is
Postgres-only (A3 PG-first ratchet), so this is the only backend any of this
can run against end-to-end. Pattern follows ``tests/db_pg/test_issues_api_pg.py``:
``state_backend``/``seeded_app_both`` parametrize both backends and every
test skips on ``duckdb`` — the DuckDB side's fail-clean (typed 501) contract
is pinned in ``tests/test_artifacts_api.py``.

The object store is a :class:`tests.artifacts.fakes.FakeObjectStore`
patched in for ``src.artifacts.store.artifacts_object_store`` — the
blob layer is not what this file tests (that is
``tests/artifacts/test_service.py``); ONE fake instance per test so
blobs written by one request are still there for the next.
"""

from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore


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


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")


def _other_user(state_backend):
    from src.repositories import users_repo

    users_repo().create(id="other1", email="other@test.com", name="Other")
    from app.auth.jwt import create_access_token

    return create_access_token("other1", "other@test.com")


@pytest.mark.pg_only
def test_create_and_read_roundtrip(state_backend, seeded_app_both, fake_store):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    r = c.post("/api/artifacts", json={"markdown": "# Q3\n\nbody text"}, headers=tok)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["head_version"] == 1
    assert body["title"] == "Q3"
    assert body["url"] == f"https://hub.agnes.example.com/p/{body['share_id']}"
    assert "password_hash" not in body and body["has_password"] is False
    assert fake_store.objects  # the built HTML actually landed in the store

    r2 = c.get(f"/api/artifacts/{body['id']}", headers=tok)
    assert r2.status_code == 200 and r2.json()["title"] == "Q3"


@pytest.mark.pg_only
def test_non_visible_artifact_is_404_not_403(state_backend, seeded_app_both):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other_tok = _auth(_other_user(state_backend))

    pub = c.post("/api/artifacts", json={"markdown": "# Private"}, headers=tok).json()

    r = c.get(f"/api/artifacts/{pub['id']}", headers=other_tok)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "artifact_not_found"

    # An unknown id gets the same shape — no existence leak either way.
    unknown = c.get("/api/artifacts/does-not-exist", headers=tok)
    assert unknown.status_code == 404 and unknown.json()["detail"]["error"] == "artifact_not_found"


@pytest.mark.pg_only
def test_visibility_public_refused_when_external_access_denied(state_backend, seeded_app_both, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "deny")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()

    r = c.put(f"/api/artifacts/{pub['id']}/visibility", json={"visibility": "public"}, headers=tok)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "external_access_denied"


@pytest.mark.pg_only
def test_going_public_with_a_password_never_leaves_the_link_open(state_backend, seeded_app_both):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Locked"}, headers=tok).json()
    url = f"/api/artifacts/{pub['id']}/visibility"

    refused = c.put(url, json={"visibility": "public", "password": "   "}, headers=tok)
    assert refused.status_code == 400
    unchanged = c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()
    assert unchanged["visibility"] == "instance" and unchanged["has_password"] is False

    wrong_reach = c.put(url, json={"visibility": "instance", "password": "hunter22"}, headers=tok)
    assert wrong_reach.status_code == 409
    assert wrong_reach.json()["detail"]["error"] == "password_requires_public_link"

    locked = c.put(url, json={"visibility": "public", "password": "hunter22"}, headers=tok)
    assert locked.status_code == 200, locked.text
    body = locked.json()
    assert body["visibility"] == "public" and body["has_password"] is True and body["password_active"] is True


@pytest.mark.pg_only
def test_a_saved_daily_version_limit_is_used_by_the_next_publish(state_backend, seeded_app_both, monkeypatch):
    monkeypatch.delenv("STATE_DIR", raising=False)
    monkeypatch.setattr(
        "src.artifacts.code_review.probe_model",
        lambda model: {"ok": True, "provider": "anthropic", "model": model, "latency_ms": 1, "detail": "ok"},
    )
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    admin = _auth(seeded_app_both["admin_token"])

    def save(cap):
        patch = {"sections": {"artifacts": {"limits": {"max_versions_per_day": cap}}}}
        r = c.post("/api/admin/server-config", json=patch, headers=admin)
        assert r.status_code == 200, r.text

    save(1)
    pub = c.post("/api/artifacts", json={"markdown": "# v1\n\nhello"}, headers=tok).json()
    body = {"markdown": "# v1\n\nhello world", "base_version": 1}
    refused = c.post(f"/api/artifacts/{pub['id']}/versions", json=body, headers=tok)
    assert refused.status_code == 429, refused.text
    assert refused.json()["detail"]["error"] == "quota_exceeded"
    save(5)
    accepted = c.post(f"/api/artifacts/{pub['id']}/versions", json=body, headers=tok)
    assert accepted.status_code == 201, accepted.text


@pytest.mark.pg_only
def test_version_submit_promote_and_diff(state_backend, seeded_app_both):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# v1\n\nhello"}, headers=tok).json()

    v2 = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# v1\n\nhello world", "base_version": 1},
        headers=tok,
    )
    assert v2.status_code == 201, v2.text
    assert v2.json()["number"] == 2 and v2.json()["state"] == "live"  # owner submit is live immediately

    versions = c.get(f"/api/artifacts/{pub['id']}/versions", headers=tok).json()
    assert {v["number"] for v in versions["data"]} == {1, 2}

    diff = c.get(f"/api/artifacts/{pub['id']}/diff/1..2", headers=tok)
    assert diff.status_code == 200 and "world" in diff.text

    bad_spec = c.get(f"/api/artifacts/{pub['id']}/diff/nope", headers=tok)
    assert bad_spec.status_code == 400


@pytest.mark.pg_only
def test_comment_lifecycle(state_backend, seeded_app_both):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": "<p>Revenue grew 12%</p>"}, headers=tok).json()

    bad_anchor = c.post(
        f"/api/artifacts/{pub['id']}/comments",
        json={"version": 1, "selector": {"exact": "fell"}, "body": "?"},
        headers=tok,
    )
    assert bad_anchor.status_code == 422 and bad_anchor.json()["detail"]["error"] == "anchor_not_found"

    thread = c.post(
        f"/api/artifacts/{pub['id']}/comments",
        json={"version": 1, "selector": {"exact": "grew 12%"}, "body": "source?"},
        headers=tok,
    )
    assert thread.status_code == 201, thread.text
    tid = thread.json()["id"]

    reply = c.post(f"/api/artifacts/{pub['id']}/comments/{tid}/replies", json={"body": "here"}, headers=tok)
    assert reply.status_code == 201

    listed = c.get(f"/api/artifacts/{pub['id']}/comments", headers=tok).json()
    assert listed["data"][0]["id"] == tid and len(listed["data"][0]["replies"]) == 1

    addressed = c.patch(
        f"/api/artifacts/{pub['id']}/comments/{tid}",
        json={"status": "addressed", "addressed_in_version": 1},
        headers=tok,
    )
    assert addressed.status_code == 200, addressed.text
    assert addressed.json()["status"] == "addressed" and addressed.json()["addressed_in_version"] == 1

    doc = c.post(f"/api/artifacts/{pub['id']}/comments", json={"body": "# Whole-document notes"}, headers=tok)
    assert doc.status_code == 201, doc.text and doc.json()["kind"] == "document"
    one = c.get(f"/api/artifacts/{pub['id']}/comments/{doc.json()['id']}", headers=tok)
    assert one.status_code == 200 and one.json()["body"] == "# Whole-document notes"
    listed = c.get(f"/api/artifacts/{pub['id']}/comments?status=open", headers=tok).json()
    assert [t["id"] for t in listed["data"]] == [doc.json()["id"]]

    deleted = c.delete(f"/api/artifacts/{pub['id']}/comments/{tid}", headers=tok)
    assert deleted.status_code == 204


@pytest.mark.pg_only
def test_trash_restore_purge_cycle(state_backend, seeded_app_both):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()

    purge_before_trash = c.delete(f"/api/artifacts/{pub['id']}/purge", headers=tok)
    assert purge_before_trash.status_code == 409 and purge_before_trash.json()["detail"]["error"] == "invalid_state"

    trashed = c.delete(f"/api/artifacts/{pub['id']}", headers=tok)
    assert trashed.status_code == 204
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["status"] == "trashed"

    restored = c.post(f"/api/artifacts/{pub['id']}/restore", headers=tok)
    assert restored.status_code == 200 and restored.json()["status"] == "draft"

    trashed_again = c.delete(f"/api/artifacts/{pub['id']}", headers=tok)
    assert trashed_again.status_code == 204

    purged = c.delete(f"/api/artifacts/{pub['id']}/purge", headers=tok)
    assert purged.status_code == 204
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).status_code == 404


@pytest.mark.pg_only
def test_api_null_clears_omitted_keeps(state_backend, seeded_app_both):
    """Task 10: PATCH ``expires_at: null`` clears it, an omitted key keeps it."""
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"

    refused = c.patch(base, json={"expires_at": "2026-12-31"}, headers=tok)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "expiry_requires_final"

    finalized = c.patch(base, json={"status": "final", "expires_at": "2026-12-31"}, headers=tok)
    assert finalized.status_code == 200 and finalized.json()["status"] == "final"
    assert finalized.json()["expires_at"] is not None

    kept = c.patch(base, json={"title": "Still final"}, headers=tok)
    assert kept.status_code == 200 and kept.json()["expires_at"] is not None

    cleared = c.patch(base, json={"expires_at": None}, headers=tok)
    assert cleared.status_code == 200
    assert cleared.json()["expires_at"] is None and cleared.json()["status"] == "final"


@pytest.mark.pg_only
def test_api_unparseable_expiry_is_422_not_500(state_backend, seeded_app_both):
    """An expiry string ``parse_expiry`` cannot parse (e.g. ``2026/12/31``,
    ``tomorrow``) must be a typed 422, not an unhandled 500 from a bare
    ``ValueError`` (final-review finding B3)."""
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"

    # 2026-02-30 matches the YYYY-MM-DD shape but is no calendar day
    # (ValueError); 9999-12-31 is one, but its next-day boundary overflows
    # (OverflowError) — both used to escape as a 500 (PR #2961 review).
    for bad in ("2026/12/31", "tomorrow", "2026-02-30", "9999-12-31", "9999-12-31T23:00:00-05:00"):
        r = c.patch(base, json={"status": "final", "expires_at": bad}, headers=tok)
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["error"] == "invalid_expiry"


@pytest.mark.pg_only
def test_api_presentation_defaults_and_set_each_value(state_backend, seeded_app_both):
    """Fix round 2: ``presentation`` defaults to ``available`` (today's
    behaviour), an Editor can set each value, and it persists."""
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"
    assert pub["presentation"] == "available"

    for mode in ("off", "start", "available"):
        updated = c.patch(base, json={"presentation": mode}, headers=tok)
        assert updated.status_code == 200, updated.text
        assert updated.json()["presentation"] == mode
        fetched = c.get(base, headers=tok)
        assert fetched.json()["presentation"] == mode


@pytest.mark.pg_only
def test_api_invalid_presentation_is_422(state_backend, seeded_app_both):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"

    r = c.patch(base, json={"presentation": "weird"}, headers=tok)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invalid_presentation"


def _viewer(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: on if name == "artifact_viewer" else real(name))


@pytest.mark.pg_only
def test_api_open_as_defaults_to_viewer_and_round_trips(state_backend, seeded_app_both, monkeypatch):
    _viewer(monkeypatch, True)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"
    assert pub["open_as"] == "viewer"

    for mode in ("full_page", "viewer"):
        updated = c.patch(base, json={"open_as": mode}, headers=tok)
        assert updated.status_code == 200, updated.text
        assert updated.json()["open_as"] == mode
        assert c.get(base, headers=tok).json()["open_as"] == mode


@pytest.mark.pg_only
def test_api_open_as_is_refused_while_the_viewer_is_off(state_backend, seeded_app_both, monkeypatch):
    _viewer(monkeypatch, False)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()

    r = c.patch(f"/api/artifacts/{pub['id']}", json={"open_as": "full_page"}, headers=tok)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "artifact_viewer_disabled"
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["open_as"] == "viewer"


@pytest.mark.pg_only
def test_api_invalid_open_as_is_422(state_backend, seeded_app_both, monkeypatch):
    _viewer(monkeypatch, True)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()

    r = c.patch(f"/api/artifacts/{pub['id']}", json={"open_as": "sideways"}, headers=tok)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invalid_open_as"


# -- Task 2: expiry-reminder settings (migration 0168, spec §1 Settings) --


@pytest.mark.pg_only
def test_api_expiry_reminder_settings_round_trip(state_backend, seeded_app_both):
    """``expiry_reminder_days``/``expiry_remind_editors``/
    ``expiry_reminder_agent_id`` write, read back, and the two computed
    fields track the instance config."""
    from src.repositories import agents_repo

    agents_repo().create(id="agt_reminder", owner_user_id="analyst1", name="Reminder Bot", slug="reminder-bot")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"
    # The instance default (14) applies with nothing set yet.
    assert pub["expiry_reminder_days"] is None
    assert pub["effective_expiry_reminder_days"] == 14
    assert pub["expiry_reminder_enforced"] is False

    updated = c.patch(
        base,
        json={
            "expiry_reminder_days": 5,
            "expiry_remind_editors": True,
            "expiry_reminder_agent_id": "reminder-bot",
        },
        headers=tok,
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["expiry_reminder_days"] == 5
    assert body["effective_expiry_reminder_days"] == 5
    assert body["expiry_remind_editors"] is True
    assert body["expiry_reminder_agent_id"] == "agt_reminder"

    # Resetting the day count to the instance default is an explicit null,
    # same convention as expires_at; the agent and editor flag stay.
    reset = c.patch(base, json={"expiry_reminder_days": None}, headers=tok)
    assert reset.status_code == 200, reset.text
    assert reset.json()["expiry_reminder_days"] is None
    assert reset.json()["effective_expiry_reminder_days"] == 14
    assert reset.json()["expiry_remind_editors"] is True
    assert reset.json()["expiry_reminder_agent_id"] == "agt_reminder"

    cleared_agent = c.patch(base, json={"expiry_reminder_agent_id": None}, headers=tok)
    assert cleared_agent.status_code == 200, cleared_agent.text
    assert cleared_agent.json()["expiry_reminder_agent_id"] is None


@pytest.mark.pg_only
def test_api_expiry_reminder_recipients_are_manager_only(state_backend, seeded_app_both):
    """The reminder agent and the "remind editors" flag are the managers'
    business: a Reader sees neither, on the detail or in the list."""
    from src.repositories import agents_repo

    agents_repo().create(id="agt_reminder2", owner_user_id="analyst1", name="Reminder Bot", slug="reminder-bot2")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader_tok = _auth(_other_user(state_backend))
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"
    assert (
        c.patch(
            base, json={"expiry_remind_editors": True, "expiry_reminder_agent_id": "reminder-bot2"}, headers=tok
        ).status_code
        == 200
    )
    shared = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"users": [{"email": "other@test.com", "level": "read"}]},
        headers=tok,
    )
    assert shared.status_code == 200, shared.text

    owner_view = c.get(base, headers=tok).json()
    assert owner_view["expiry_reminder_agent_id"] == "agt_reminder2"
    assert owner_view["expiry_remind_editors"] is True

    reader_view = c.get(base, headers=reader_tok)
    assert reader_view.status_code == 200, reader_view.text
    assert "expiry_reminder_agent_id" not in reader_view.json()
    assert "expiry_remind_editors" not in reader_view.json()

    rows = c.get("/api/artifacts?view=shared", headers=reader_tok).json()["data"]
    (row,) = [r for r in rows if r["id"] == pub["id"]]
    assert "expiry_reminder_agent_id" not in row and "expiry_remind_editors" not in row
    (own_row,) = [r for r in c.get("/api/artifacts?view=mine", headers=tok).json()["data"] if r["id"] == pub["id"]]
    assert own_row["expiry_reminder_agent_id"] == "agt_reminder2"


@pytest.mark.pg_only
def test_api_expiry_reminder_recipients_same_on_list_and_detail_for_every_role(state_backend, seeded_app_both):
    """Devin 4113353046: list and detail agree for every role — owner, a
    direct Editor and an Admin see both manager-only fields; a Reader sees
    neither. (Restricted principals are pinned in
    ``tests/test_artifacts_principal_gate.py``.)"""
    from app.auth.jwt import create_access_token
    from src.repositories import agents_repo, users_repo

    agents_repo().create(id="agt_reminder3", owner_user_id="analyst1", name="Reminder Bot", slug="reminder-bot3")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader_tok = _auth(_other_user(state_backend))
    users_repo().create(id="editor1", email="editor@test.com", name="Editor")
    editor_tok = _auth(create_access_token("editor1", "editor@test.com"))
    admin_tok = _auth(seeded_app_both["admin_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Y"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"
    patched = c.patch(
        base, json={"expiry_remind_editors": True, "expiry_reminder_agent_id": "reminder-bot3"}, headers=tok
    )
    assert patched.status_code == 200, patched.text
    shared = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"users": [{"email": "other@test.com", "level": "read"}, {"email": "editor@test.com", "level": "manage"}]},
        headers=tok,
    )
    assert shared.status_code == 200, shared.text

    for who, headers, view, sees in (
        ("owner", tok, "mine", True),
        ("editor", editor_tok, "shared", True),
        ("admin", admin_tok, "instance", True),
        ("reader", reader_tok, "shared", False),
    ):
        detail = c.get(base, headers=headers)
        assert detail.status_code == 200, (who, detail.text)
        rows = c.get(f"/api/artifacts?view={view}", headers=headers).json()["data"]
        (row,) = [r for r in rows if r["id"] == pub["id"]]
        for body in (detail.json(), row):
            assert ("expiry_reminder_agent_id" in body) is sees, who
            assert ("expiry_remind_editors" in body) is sees, who
            assert "caller_edits" not in body, who
            if sees:
                assert body["expiry_reminder_agent_id"] == "agt_reminder3", who
                assert body["expiry_remind_editors"] is True, who


@pytest.mark.pg_only
def test_api_expiry_reminder_agent_is_owner_only(state_backend, seeded_app_both):
    """Devin 4112546592: the reminder agent runs as the OWNER, so only the
    owner (or an admin) may choose or change it — an Editor gets
    ``403 agent_owner_only``, while re-sending the current value and every
    other field stay open to them."""
    from src.repositories import agents_repo

    agents_repo().create(id="agt_reminder3", owner_user_id="analyst1", name="Reminder Bot", slug="reminder-bot3")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    editor_tok = _auth(_other_user(state_backend))
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"
    shared = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"users": [{"email": "other@test.com", "level": "manage"}]},
        headers=tok,
    )
    assert shared.status_code == 200, shared.text

    refused = c.patch(base, json={"expiry_reminder_agent_id": "reminder-bot3"}, headers=editor_tok)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["error"] == "agent_owner_only"
    assert c.get(base, headers=tok).json()["expiry_reminder_agent_id"] is None

    assert c.patch(base, json={"expiry_reminder_agent_id": "reminder-bot3"}, headers=tok).status_code == 200
    # The Editor can neither clear it nor swap it, but may re-send it as is.
    cleared = c.patch(base, json={"expiry_reminder_agent_id": None}, headers=editor_tok)
    assert cleared.status_code == 403 and cleared.json()["detail"]["error"] == "agent_owner_only"
    same = c.patch(
        base, json={"expiry_reminder_agent_id": "reminder-bot3", "expiry_remind_editors": True}, headers=editor_tok
    )
    assert same.status_code == 200, same.text
    assert same.json()["expiry_remind_editors"] is True

    admin = c.patch(base, json={"expiry_reminder_agent_id": None}, headers=_auth(seeded_app_both["admin_token"]))
    assert admin.status_code == 200, admin.text
    assert admin.json()["expiry_reminder_agent_id"] is None


@pytest.mark.pg_only
def test_api_expiry_reminder_days_out_of_range_is_422(state_backend, seeded_app_both):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"

    for bad in (-1, 366):
        r = c.patch(base, json={"expiry_reminder_days": bad}, headers=tok)
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["error"] == "invalid_reminder_days"


@pytest.mark.pg_only
def test_api_expiry_reminder_days_fraction_is_422(state_backend, seeded_app_both):
    """Devin 4113437190: a fractional day count (e.g. from a client that
    forgot to validate) is rejected outright rather than silently truncated."""
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"

    r = c.patch(base, json={"expiry_reminder_days": 1.5}, headers=tok)
    assert r.status_code == 422, r.text


@pytest.mark.pg_only
def test_api_expiry_reminder_agent_must_be_runnable_by_the_owner(state_backend, seeded_app_both):
    """``422 invalid_reminder_agent`` for a slug the owner does not own and
    was not granted (spec §1: "an agent the owner may run")."""
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"

    r = c.patch(base, json={"expiry_reminder_agent_id": "no-such-agent"}, headers=tok)
    assert r.status_code == 422, r.text
    assert r.json()["detail"]["error"] == "invalid_reminder_agent"


@pytest.mark.pg_only
def test_api_expiry_reminder_days_locked_when_enforced(state_backend, seeded_app_both, monkeypatch):
    """With ``artifacts.expiry_reminders.enforce`` on, a day-count write
    (including a reset to null) answers ``409 expiry_reminder_enforced``;
    the editor checkbox and agent stay editable."""
    from src.repositories import agents_repo

    agents_repo().create(id="agt_enforced", owner_user_id="analyst1", name="Bot", slug="enforced-bot")
    import app.instance_config as ic

    original = ic.artifacts_config
    monkeypatch.setattr(ic, "artifacts_config", lambda: {**original(), "expiry_reminders_enforce": True})
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"
    assert pub["expiry_reminder_enforced"] is True
    assert pub["effective_expiry_reminder_days"] == 14

    for bad in ({"expiry_reminder_days": 5}, {"expiry_reminder_days": 0}, {"expiry_reminder_days": None}):
        r = c.patch(base, json=bad, headers=tok)
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "expiry_reminder_enforced"

    still_open = c.patch(
        base, json={"expiry_remind_editors": True, "expiry_reminder_agent_id": "enforced-bot"}, headers=tok
    )
    assert still_open.status_code == 200, still_open.text
    assert still_open.json()["expiry_remind_editors"] is True
    assert still_open.json()["expiry_reminder_agent_id"] == "agt_enforced"


@pytest.mark.pg_only
def test_admin_usage_and_transfer_ownership(state_backend, seeded_app_both):
    c = seeded_app_both["client"]
    tok, admin_tok = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    other_tok = _auth(_other_user(state_backend))

    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()

    forbidden = c.get("/api/admin/artifacts/usage", headers=tok)
    assert forbidden.status_code == 403

    usage = c.get("/api/admin/artifacts/usage", headers=admin_tok)
    assert usage.status_code == 200
    body = usage.json()
    assert body["instance"]["artifacts"] >= 1
    owner_ids = {o["owner_user_id"] for o in body["owners"]}
    assert "analyst1" in owner_ids

    transfer = c.post(
        f"/api/admin/artifacts/{pub['id']}/transfer-ownership",
        json={"new_owner_user_id": "other1"},
        headers=admin_tok,
    )
    assert transfer.status_code == 200 and transfer.json()["owner_user_id"] == "other1"
    # The route answers the raw repository row; its response model is what
    # keeps the stored password hash (NULL here, a real hash on a protected
    # artifact) from ever leaving the process.
    assert "password_hash" not in transfer.json()

    # Ownership actually moved: the old owner loses access, the new one gets it.
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).status_code == 404
    assert c.get(f"/api/artifacts/{pub['id']}", headers=other_tok).status_code == 200


@pytest.mark.pg_only
def test_design_system_lifecycle(state_backend, seeded_app_both, fake_store):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    created = c.post("/api/design-systems", json={"slug": "house", "name": "House style"}, headers=tok)
    assert created.status_code == 201, created.text
    ds = created.json()
    assert ds["id"].startswith("ds_") and ds["head_version"] is None

    bundle = {
        "tokens": {"color": {"$type": "color", "bg": {"$value": "#ffffff"}}},
        "roles": {},
        "guidance": "# Corp\n\nUse bars.",
        "components": [],
    }
    version = c.post(f"/api/design-systems/{ds['slug']}/versions", json={"bundle": bundle}, headers=tok)
    assert version.status_code == 201, version.text
    assert version.json()["number"] == 1
    assert fake_store.objects  # the bundle landed in the object store

    fetched = c.get(f"/api/design-systems/{ds['id']}", headers=tok)
    assert fetched.status_code == 200
    assert fetched.json()["head_version"] is None or len(fetched.json()["versions"]) == 1

    executable = {**bundle, "components": [{"name": "bad", "html": "<script>alert(1)</script>"}]}
    refused = c.post(f"/api/design-systems/{ds['slug']}/versions", json={"bundle": executable}, headers=tok)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "component_executable"

    other_tok = _auth(_other_user(state_backend))
    forbidden_update = c.put(f"/api/design-systems/{ds['slug']}", json={"name": "Nope"}, headers=other_tok)
    assert forbidden_update.status_code == 403

    for taken in (
        c.post("/api/design-systems", json={"slug": "house", "name": "Again"}, headers=other_tok),
        c.post("/api/design-systems/house/fork", json={"slug": "house", "name": "Dup"}, headers=other_tok),
    ):
        assert taken.status_code == 409, taken.text
        assert taken.json()["detail"]["error"] == "slug_taken"
        assert "design_systems" not in taken.json()["detail"]["message"]

    deleted = c.delete(f"/api/design-systems/{ds['slug']}", headers=tok)
    assert deleted.status_code == 204
    assert c.get(f"/api/design-systems/{ds['slug']}", headers=tok).status_code == 404


@pytest.mark.pg_only
def test_list_design_systems_includes_owner_email_and_guide_url(state_backend, seeded_app_both, fake_store):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    for slug in ("with-guide", "unpublished"):
        created = c.post("/api/design-systems", json={"slug": slug, "name": slug}, headers=tok)
        assert created.status_code == 201, created.text
    bundle = {
        "tokens": {"color": {"$type": "color", "bg": {"$value": "#ffffff"}}},
        "roles": {},
        "guidance": "# Guide",
        "components": [],
    }
    published = c.post("/api/design-systems/with-guide/versions", json={"bundle": bundle}, headers=tok)
    assert published.status_code == 201, published.text

    listed = c.get("/api/design-systems", headers=tok)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["reader_host_configured"] is True
    rows = {r["slug"]: r for r in body["data"]}
    assert rows["with-guide"]["owner_email"] == "analyst@test.com"
    assert rows["with-guide"]["guide_url"] == "https://hub.agnes.example.com/ds/with-guide"
    assert rows["unpublished"]["owner_email"] == "analyst@test.com"
    assert rows["unpublished"]["guide_url"] is None


@pytest.mark.pg_only
def test_list_design_systems_guide_url_is_null_without_a_reader_host(state_backend, seeded_app_both, monkeypatch):
    import app.instance_config as ic

    original = ic.artifacts_config
    monkeypatch.setattr(ic, "artifacts_config", lambda: {**original(), "host": None})
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    created = c.post("/api/design-systems", json={"slug": "no-guide", "name": "No guide"}, headers=tok)
    assert created.status_code == 201, created.text

    listed = c.get("/api/design-systems", headers=tok)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["reader_host_configured"] is False
    row = next(r for r in body["data"] if r["slug"] == "no-guide")
    assert row["guide_url"] is None


@pytest.mark.pg_only
def test_routes_no_other_test_reaches_answer_through_their_response_models(state_backend, seeded_app_both):
    """Every artifact route declares a response model (the typing ratchet),
    and a model that disagrees with the payload is a 500 at runtime, not a
    lint error. These routes had no API test of their own, so each is hit
    once here against real Postgres rows."""
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    pub = c.post("/api/artifacts", json={"markdown": "# Typed"}, headers=tok).json()
    base = f"/api/artifacts/{pub['id']}"

    by_share = c.get(f"/api/artifacts/by-share/{pub['share_id']}", headers=tok)
    assert by_share.status_code == 200, by_share.text
    assert by_share.json() == {
        "id": pub["id"],
        "share_id": pub["share_id"],
        "title": "Typed",
        "status": pub["status"],
        "head_version": 1,
        "url": pub["url"],
        "share_url": pub["share_url"],
    }

    visibility = c.put(f"{base}/visibility", json={"visibility": "public"}, headers=tok)
    assert visibility.status_code == 200, visibility.text
    assert visibility.json()["visibility"] == "public" and "password_hash" not in visibility.json()

    rotated = c.post(f"{base}/rotate-link", headers=tok)
    assert rotated.status_code == 200, rotated.text
    assert rotated.json()["share_id"] != pub["share_id"]
    assert rotated.json()["created_at"] == pub["created_at"]  # timestamps keep their isoformat() shape

    pinned = c.put(f"{base}/head", json={"mode": "pinned", "number": 1}, headers=tok)
    assert pinned.status_code == 200, pinned.text
    assert pinned.json()["head_mode"] == "pinned"

    assert c.patch(base, json={"readership_enabled": True}, headers=tok).status_code == 200
    from src.artifacts.service import service

    assert service().record_read(artifact_id=pub["id"], version_number=1, user_id="analyst1") is True
    reads = c.get(f"{base}/reads", headers=tok)
    assert reads.status_code == 200, reads.text
    body = reads.json()
    assert body["summary"]["total"] == 1 and body["summary"]["by_version"] == {"1": 1}
    assert body["recent"][0]["user_id"] == "analyst1" and body["recent"][0]["source"] == "page"
    assert body["readers"][0]["kind"] == "user" and body["readers"][0]["opens"] == 1
    visits = c.get(f"{base}/visits", headers=tok)
    assert visits.status_code == 200, visits.text
    assert visits.json() == {"visits": [], "total": 0, "limit": 50, "offset": 0}

    ds = c.post("/api/design-systems", json={"slug": "typed", "name": "Typed"}, headers=tok).json()
    renamed = c.put(f"/api/design-systems/{ds['slug']}", json={"name": "Renamed"}, headers=tok)
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Renamed" and renamed.json()["created_at"] == ds["created_at"]
    bundle = {
        "tokens": {"color": {"$type": "color", "bg": {"$value": "#ffffff"}}},
        "roles": {},
        "guidance": "# Typed",
        "components": [],
    }
    assert c.post(f"/api/design-systems/{ds['slug']}/versions", json={"bundle": bundle}, headers=tok).status_code == 201
    fork = c.post(f"/api/design-systems/{ds['slug']}/fork", json={"slug": "typed-fork", "name": "Fork"}, headers=tok)
    assert fork.status_code == 201, fork.text
    assert fork.json()["slug"] == "typed-fork" and fork.json()["forked_from"]


# -- Ask Agnes phase 2 groundwork: chat settings (migration 0170, spec §5.2) --


@pytest.mark.pg_only
def test_api_chat_settings_round_trip_with_the_agent_name_and_manager_only_pin(
    state_backend, seeded_app_both, monkeypatch
):
    """The surfaces release (spec §5.2): PATCH writes both settings, the
    response resolves the pinned agent's name server-side, ``chat_available``
    joins the switch and the opt-in, and a plain Reader sees the opt-in and
    availability but never whose agent is pinned."""
    from src.repositories import agents_repo, artifacts_repo

    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    agents_repo().create(id="agt_chat", owner_user_id="analyst1", name="Chat Bot", slug="chat-bot")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    viewer = _auth(_other_user(state_backend))
    pub = c.post(
        "/api/artifacts",
        json={"markdown": "# X", "visibility": "instance", "instance_audience": "everyone"},
        headers=tok,
    ).json()
    base = f"/api/artifacts/{pub['id']}"

    r = c.patch(base, json={"title": "T2", "chat_enabled": True, "chat_agent_id": "chat-bot"}, headers=tok)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "T2" and body["chat_enabled"] is True and body["chat_available"] is True
    assert body["chat_agent_id"] == "agt_chat" and body["chat_agent_name"] == "Chat Bot"
    row = artifacts_repo().get(pub["id"])
    assert row["chat_enabled"] is True and row["chat_agent_id"] == "agt_chat"

    detail = c.get(base, headers=tok).json()
    (listed,) = c.get("/api/artifacts", headers=tok).json()["data"]
    for body in (detail, listed):
        assert body["chat_agent_id"] == "agt_chat" and body["chat_agent_name"] == "Chat Bot"
        assert body["chat_enabled"] is True and body["chat_available"] is True

    reader_detail = c.get(base, headers=viewer).json()
    (reader_listed,) = c.get("/api/artifacts", headers=viewer).json()["data"]
    for body in (reader_detail, reader_listed):
        assert body["chat_enabled"] is True and body["chat_available"] is True
        assert "chat_agent_id" not in body and "chat_agent_name" not in body

    # A Reader cannot change them (manage level, like every setting).
    assert c.patch(base, json={"chat_enabled": False}, headers=viewer).status_code in (403, 404)

    # Explicit null clears the pin; an omitted key leaves it alone.
    r = c.patch(base, json={"chat_enabled": True}, headers=tok)
    assert r.status_code == 200 and r.json()["chat_agent_id"] == "agt_chat"
    r = c.patch(base, json={"chat_agent_id": None}, headers=tok)
    assert r.status_code == 200, r.text
    assert r.json()["chat_agent_id"] is None and r.json()["chat_agent_name"] is None
    assert artifacts_repo().get(pub["id"])["chat_agent_id"] is None


@pytest.mark.pg_only
@pytest.mark.parametrize(
    ("body", "status", "error"),
    [
        ({"chat_agent_id": "nobody"}, 422, "invalid_chat_agent"),
        ({"chat_agent_id": "agt_other"}, 403, "chat_agent_not_owned"),
    ],
)
def test_api_chat_agent_errors_are_typed(state_backend, seeded_app_both, monkeypatch, body, status, error):
    from src.repositories import agents_repo

    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    agents_repo().create(id="agt_other", owner_user_id="other1", name="Theirs", slug="theirs")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    r = c.patch(f"/api/artifacts/{pub['id']}", json=body, headers=tok)
    assert r.status_code == status, r.text
    assert r.json()["detail"]["error"] == error


@pytest.mark.pg_only
def test_api_chat_settings_are_refused_while_the_switch_is_off(state_backend, seeded_app_both, monkeypatch):
    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: False)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# X"}, headers=tok).json()
    r = c.patch(f"/api/artifacts/{pub['id']}", json={"chat_enabled": True}, headers=tok)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "artifact_chat_disabled"
    body = c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()
    assert body["chat_enabled"] is False and body["chat_available"] is False


@pytest.mark.pg_only
def test_deleting_an_agent_clears_every_artifact_pinned_to_it(state_backend, seeded_app_both, monkeypatch):
    """Spec §5.2: "cleared automatically if the agent is deleted". The pin is
    FK-less (agents are soft-deleted), so the agent-delete cascade does it."""
    from src.artifacts.service import service
    from src.repositories import agents_repo, artifacts_repo

    monkeypatch.setattr("app.instance_config.artifact_chat_enabled", lambda: True)
    agents_repo().create(id="agt_gone", owner_user_id="analyst1", name="Gone", slug="gone")
    agents_repo().create(id="agt_stays", owner_user_id="analyst1", name="Stays", slug="stays")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pinned = c.post("/api/artifacts", json={"markdown": "# A"}, headers=tok).json()
    other = c.post("/api/artifacts", json={"markdown": "# B"}, headers=tok).json()
    service().update_settings(
        actor={"id": "analyst1"}, artifact_id=pinned["id"], chat_enabled=True, chat_agent_id="gone"
    )
    service().update_settings(actor={"id": "analyst1"}, artifact_id=other["id"], chat_agent_id="stays")

    r = c.delete("/api/v1/agents/agt_gone", headers=tok)
    assert r.status_code == 204, r.text
    row = artifacts_repo().get(pinned["id"])
    assert row["chat_agent_id"] is None
    assert row["chat_enabled"] is True  # only the pin goes; the opt-in is the artifact's
    assert artifacts_repo().get(other["id"])["chat_agent_id"] == "agt_stays"


@pytest.mark.pg_only
def test_a_failing_pin_cleanup_never_blocks_the_agent_delete(state_backend, seeded_app_both, monkeypatch):
    """Best-effort like the grant cleanup: the delete has already committed
    when the pin is cleared, so a failure here is logged, not surfaced."""
    from src.repositories import agents_repo

    agents_repo().create(id="agt_flaky", owner_user_id="analyst1", name="Flaky", slug="flaky")

    class _Broken:
        def clear_chat_agent(self, agent_id):
            raise RuntimeError("artifacts table unreachable")

    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Broken(), raising=False)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.delete("/api/v1/agents/agt_flaky", headers=tok)
    assert r.status_code == 204, r.text
    assert agents_repo().get_by_id("agt_flaky")["deleted_at"] is not None


def test_agent_delete_still_answers_204_on_duckdb_where_artifacts_are_pg_only(state_backend, seeded_app_both):
    """The DuckDB half of the cascade: ``artifacts_repo()`` raises the typed
    ``RequiresPostgresBackend`` there, which the cascade tolerates."""
    if state_backend != "duckdb":
        pytest.skip("the DuckDB half")
    from src.repositories import agents_repo

    agents_repo().create(id="agt_duck", owner_user_id="analyst1", name="Duck", slug="duck")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.delete("/api/v1/agents/agt_duck", headers=tok)
    assert r.status_code == 204, r.text


@pytest.mark.pg_only
def test_design_system_ref_is_canonical_inherited_cleared_and_refused_when_gone(
    state_backend, seeded_app_both, fake_store
):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    bundle = {"tokens": {"color": {"$type": "color", "bg": {"$value": "#ffffff"}}}, "roles": {}, "guidance": "# G"}
    ds = c.post("/api/design-systems", json={"slug": "house", "name": "House"}, headers=tok).json()
    assert c.post("/api/design-systems/house/versions", json={"bundle": bundle}, headers=tok).status_code == 201
    canonical = f"{ds['id']}@1"

    pub = c.post("/api/artifacts", json={"markdown": "# v1", "design_system": "house@1"}, headers=tok)
    assert pub.status_code == 201, pub.text
    pub = pub.json()
    assert pub["design_system_ref"] == canonical

    def publish(base: int, **extra):
        return c.post(
            f"/api/artifacts/{pub['id']}/versions",
            json={"markdown": f"# v{base + 1}", "base_version": base, **extra},
            headers=tok,
        )

    def artifact_ref():
        return c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["design_system_ref"]

    assert publish(1).status_code == 201
    assert artifact_ref() == canonical
    assert publish(2, design_system=None).status_code == 201
    assert artifact_ref() is None
    assert publish(3).status_code == 201
    assert artifact_ref() is None
    assert publish(1, require_head=False).status_code == 201
    assert artifact_ref() == canonical

    assert c.delete("/api/design-systems/house", headers=tok).status_code == 204
    gone = publish(5)
    assert gone.status_code == 409 and gone.json()["detail"]["error"] == "design_system_unavailable"
    assert publish(5, design_system=None).status_code == 201


def _knowledge_on(monkeypatch, on: bool = True) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: on if name == "artifact_knowledge_spaces" else real(name)
    )


def _shared_with_reader(c, owner: dict, markdown: str) -> tuple[dict, dict]:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="reader1", email="reader1@test.com", name="Reader")
    pub = c.post("/api/artifacts", json={"markdown": markdown}, headers=owner).json()
    shared = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"users": [{"email": "reader1@test.com", "level": "read"}]},
        headers=owner,
    )
    assert shared.status_code == 200, shared.text
    return pub, _auth(create_access_token("reader1", "reader1@test.com"))


@pytest.mark.pg_only
def test_knowledge_bundle_is_refused_while_its_switch_is_off(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    _knowledge_on(monkeypatch, False)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Q3"}, headers=tok).json()

    r = c.get(f"/api/artifacts/{pub['id']}/knowledge", headers=tok)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"


@pytest.mark.pg_only
def test_knowledge_bundle_keeps_hidden_comments_from_a_reader(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    _knowledge_on(monkeypatch)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub, reader = _shared_with_reader(c, owner, "# Q3\n\nIntro.\n\n## Revenue\n\nUp.\n\n```\n# not a heading\n```\n")
    aid = pub["id"]
    assert c.post(f"/api/artifacts/{aid}/comments", json={"body": "owner only note"}, headers=owner).status_code == 201
    assert c.patch(f"/api/artifacts/{aid}", json={"comments_visible": False}, headers=owner).status_code == 200

    owner_view = c.get(f"/api/artifacts/{aid}/knowledge", headers=owner).json()
    assert [t["body"] for t in owner_view["comments"]["open"]] == ["owner only note"]

    r = c.get(f"/api/artifacts/{aid}/knowledge", headers=reader)
    assert r.status_code == 200, r.text
    bundle = r.json()
    assert bundle["comments"]["scope"] == "own"
    assert bundle["comments"]["open"] == [] and bundle["comments"]["recent"] == []
    assert "owner only note" not in r.text
    text = c.get(f"/api/artifacts/{aid}/content", headers=reader).json()["content"]
    headings = bundle["outline"]["headings"]
    assert [(h["level"], h["text"]) for h in headings] == [(1, "Q3"), (2, "Revenue")]
    assert all(text[h["offset"] :].startswith("#" * h["level"] + " " + h["text"]) for h in headings)
    assert all("id" not in h and "parent_id" not in h for h in headings)
    assert all(h["id"].startswith("sec_") for h in owner_view["outline"]["headings"])
    assert bundle["outline"]["status"] == "ok" and bundle["outline"]["revision"] == 1
    assert bundle["artifact"]["latest_version"] == 1 and bundle["as_of"]["head_version"] == 1


@pytest.mark.pg_only
def test_knowledge_bundle_lists_what_the_budget_cut(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    _knowledge_on(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Q3\n\nBody."}, headers=tok).json()
    aid = pub["id"]
    for n in range(4):
        r = c.post(f"/api/artifacts/{aid}/comments", json={"body": f"point {n} " + "x" * 900}, headers=tok)
        assert r.status_code == 201, r.text

    bundle = c.get(f"/api/artifacts/{aid}/knowledge", params={"max_chars": 5000}, headers=tok).json()
    assert len(bundle["comments"]["open"]) < 4
    cut = {o["section"]: o for o in bundle["omitted"]}
    assert cut["comments.open"]["reason"] == "budget"
    assert cut["comments.open"]["count"] == 4 - len(bundle["comments"]["open"])
    assert cut["comments.open"]["mcp"] == f'artifact_comments(artifact_id="{aid}", status="open", all_pages=True)'
    assert len(c.get(f"/api/artifacts/{aid}/knowledge", headers=tok).json()["comments"]["open"]) == 4


@pytest.mark.pg_only
def test_knowledge_pages_carry_the_canonical_id_and_kind(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    _knowledge_on(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Q3\n\nBody."}, headers=tok).json()
    page = c.post(f"/api/artifacts/{pub['id']}/pages", json={"title": "Notes", "markdown": "More"}, headers=tok).json()
    body = c.get(f"/api/artifacts/{pub['id']}/knowledge", headers=tok)
    assert body.status_code == 200, body.text
    items = body.json()["pages"]["data"]
    assert [(p["id"], p["kind"]) for p in items] == [("home", "home"), (page["id"], "page")]
    assert items[0]["canonical_id"].startswith("ap_") and items[1]["canonical_id"] == page["id"]


@pytest.mark.pg_only
def test_a_markdown_page_with_a_google_embed_on_a_form_artifact_gets_the_notice(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    from app import switches

    real = switches.switch_value
    on = {"artifact_knowledge_spaces", "artifact_space_reader", "artifact_embeds"}
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Q3\n\nBody."}, headers=tok).json()
    assert c.patch(f"/api/artifacts/{pub['id']}", json={"form_responses": True}, headers=tok).status_code == 200
    sheet = "https://docs.google.com/spreadsheets/d/" + "1" * 44 + "/edit"
    page = {"title": "Page", "markdown": f"# Page\n\n[Budget]({sheet}){{embed}}\n"}
    created = c.post(f"/api/artifacts/{pub['id']}/pages", json=page, headers=tok)
    assert created.status_code == 201, created.text
    assert [notice["code"] for notice in created.json()["notices"]] == ["embeds_google_hidden"]
    on.discard("artifact_embeds")
    quiet = c.post(f"/api/artifacts/{pub['id']}/pages", json=page, headers=tok)
    assert quiet.status_code == 201, quiet.text
    assert quiet.json()["notices"] == []
