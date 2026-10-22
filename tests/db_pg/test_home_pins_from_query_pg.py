"""``POST /api/me/home/pins/from-query`` and the owner-only live-data exemption
(``src/artifacts/owner_only_data.py``): a number pinned from a chat answer
shows to its owner with no author approval and no security review, and the
exemption ends the moment the artifact is not private-to-owner and script-free.
"""

from __future__ import annotations

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

SQL = "SELECT 42 AS answer"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "home_dashboard" or real(name))


def _other_user(uid: str = "other1", email: str = "other@test.com") -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id=uid, email=email, name=uid)
    return _auth(create_access_token(uid, email))


@pytest.fixture
def ctx(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("home_pins and artifacts are Postgres-only (A3 ratchet)")
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def _pin(c, tok, sql: str = SQL, title: str | None = "Answer"):
    return c.post("/api/me/home/pins/from-query", json={"sql": sql, "title": title}, headers=tok)


def _data(c, tok, aid: str):
    return c.get(f"/api/artifacts/{aid}/data/value", headers=tok)


def test_member_outside_the_authors_group_pins_and_reads_at_once(ctx):
    c, tok = ctx
    from src.artifacts.viewer_authors import is_approved_author

    assert is_approved_author("analyst1") is False
    r = _pin(c, tok)
    assert r.status_code == 201, r.text
    pin = r.json()
    assert pin["available"] is True and pin["artifact_title"] == "Answer"

    value = _data(c, tok, pin["artifact_id"])
    assert value.status_code == 200, value.text
    assert value.json()["rows"] == [[42]]

    listed = c.get("/api/me/home/pins?with_values=true", headers=tok).json()["pins"]
    assert listed[0]["last_value"]["rows"] == [[42]]

    art = c.get(f"/api/artifacts/{pin['artifact_id']}", headers=tok).json()
    assert art["visibility"] == "instance" and art["instance_audience"] == "shared"


def test_another_person_cannot_read_it(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    other = _other_user()
    assert _data(c, other, aid).status_code == 404


def test_pinning_the_same_query_again_reuses_artifact_and_pin(ctx):
    c, tok = ctx
    first = _pin(c, tok).json()
    again = _pin(c, tok, sql=f"{SQL};  ")
    assert again.status_code == 200
    assert again.json()["id"] == first["id"] and again.json()["artifact_id"] == first["artifact_id"]
    assert len(c.get("/api/me/home/pins", headers=tok).json()["pins"]) == 1


def test_a_second_query_is_a_second_pin(ctx):
    c, tok = ctx
    a = _pin(c, tok).json()
    b = _pin(c, tok, sql="SELECT 7 AS n").json()
    assert a["artifact_id"] != b["artifact_id"] and b["position"] > a["position"]


def test_sharing_ends_the_exemption_for_everyone(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    other = _other_user()
    r = c.put(
        f"/api/sharing/artifact/{aid}", json={"users": [{"email": "other@test.com", "level": "read"}]}, headers=tok
    )
    assert r.status_code == 200, r.text

    held = _data(c, other, aid)
    assert held.status_code == 409 and held.json()["detail"]["error"] == "viewer_data_author_not_approved"
    owner = _data(c, tok, aid)
    assert owner.status_code == 409 and owner.json()["detail"]["error"] == "viewer_data_author_not_approved"

    c.put(f"/api/sharing/artifact/{aid}", json={"users": []}, headers=tok)
    assert _data(c, tok, aid).status_code == 200


def test_a_group_share_ends_the_exemption(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="viewers")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    r = c.put(f"/api/sharing/artifact/{aid}", json={"group_ids": [group["id"]]}, headers=tok)
    assert r.status_code == 200, r.text
    assert _data(c, tok, aid).status_code == 409


def test_publishing_ends_the_exemption(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    r = c.patch(f"/api/artifacts/{aid}", json={"status": "final"}, headers=tok)
    assert r.status_code == 200, r.text
    assert _data(c, tok, aid).status_code == 409


def test_link_visibility_ends_the_exemption(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    from src.repositories import artifacts_repo

    artifacts_repo().update_settings(aid, visibility="public")
    assert _data(c, tok, aid).status_code == 409


def test_everyone_audience_ends_the_exemption(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    from src.repositories import artifacts_repo

    artifacts_repo().update_settings(aid, instance_audience="everyone")
    assert _data(c, tok, aid).status_code == 409


def test_adding_script_or_html_ends_the_exemption(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    queries = [{"name": "value", "sql": SQL}]

    plain = c.post(
        f"/api/artifacts/{aid}/versions",
        json={"html": "<h1>Answer</h1>", "title": "Answer", "queries": queries, "base_version": 1},
        headers=tok,
    )
    assert plain.status_code == 201, plain.text
    assert _data(c, tok, aid).status_code == 409

    scripted = c.post(
        f"/api/artifacts/{aid}/versions",
        json={"html": "<h1>x</h1><script>1</script>", "title": "Answer", "queries": queries, "base_version": 2},
        headers=tok,
    )
    assert scripted.status_code == 201, scripted.text
    assert _data(c, tok, aid).status_code == 409


def test_ownership_transfer_ends_the_exemption(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    from src.repositories import artifacts_repo

    other = _other_user()
    assert other
    with artifacts_repo().engine.begin() as conn:
        import sqlalchemy as sa

        conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'other1' WHERE id = :i"), {"i": aid})
    from src.artifacts.owner_only_data import owner_only_chat_live_data

    repo = artifacts_repo()
    art = repo.get(aid)
    assert owner_only_chat_live_data(art, repo.get_version(aid, art["head_version"])) is False


def test_not_a_single_number_is_refused_and_creates_nothing(ctx):
    c, tok = ctx
    for sql in ("SELECT 1 AS a, 2 AS b", "SELECT * FROM (VALUES (1), (2)) t(n)", "SELECT 'x' AS s", "SELECT TRUE AS b"):
        r = _pin(c, tok, sql=sql)
        assert r.status_code == 422 and r.json()["detail"]["error"] == "not_a_single_number", sql
    assert c.get("/api/me/home/pins", headers=tok).json()["pins"] == []


def test_a_write_statement_is_refused(ctx):
    c, tok = ctx
    r = _pin(c, tok, sql="DROP TABLE users")
    assert r.status_code >= 400
    assert c.get("/api/me/home/pins", headers=tok).json()["pins"] == []


def test_restricted_principals_are_refused(ctx):
    c, _tok = ctx
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    agent = AgentPrincipal(
        session_id="s",
        agent_id="agent-1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={},
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )
    c.app.dependency_overrides[get_current_user] = lambda: agent
    try:
        r = c.post("/api/me/home/pins/from-query", json={"sql": SQL})
    finally:
        c.app.dependency_overrides.pop(get_current_user, None)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "principal_not_supported"


def test_the_switch_off_hides_the_route(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Postgres-only")
    from app import switches

    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    assert _pin(c, tok).status_code == 404


def test_pin_limit_is_checked_before_anything_is_created(ctx):
    c, tok = ctx
    for i in range(8):
        assert _pin(c, tok, sql=f"SELECT {i} AS n").status_code == 201
    r = _pin(c, tok, sql="SELECT 99 AS n")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "pin_limit"
    listing = c.get("/api/artifacts", headers=tok).json()
    items = listing.get("items") or listing.get("data") or listing.get("artifacts") or []
    assert len(items) == 8
