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


@pytest.fixture(autouse=True)
def _fresh_rate_buckets():
    from app.api.mcp_policy import reset_rate_buckets_for_tests

    reset_rate_buckets_for_tests()
    yield
    reset_rate_buckets_for_tests()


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


def _share_with_a_person(c, tok, aid: str) -> list[dict]:
    other = _other_user()
    r = c.put(
        f"/api/sharing/artifact/{aid}", json={"users": [{"email": "other@test.com", "level": "read"}]}, headers=tok
    )
    assert r.status_code == 200, r.text
    return [other]


def _share_with_a_group(c, tok, aid: str) -> list[dict]:
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name="viewers")
    user_group_members_repo().add_member("analyst1", group["id"], source="test")
    r = c.put(f"/api/sharing/artifact/{aid}", json={"group_ids": [group["id"]]}, headers=tok)
    assert r.status_code == 200, r.text
    return []


def _publish(c, tok, aid: str) -> list[dict]:
    r = c.patch(f"/api/artifacts/{aid}", json={"status": "final"}, headers=tok)
    assert r.status_code == 200, r.text
    return []


def _link_visibility(c, tok, aid: str) -> list[dict]:
    from src.repositories import artifacts_repo

    artifacts_repo().update_settings(aid, visibility="public")
    return []


def _everyone_audience(c, tok, aid: str) -> list[dict]:
    from src.repositories import artifacts_repo

    artifacts_repo().update_settings(aid, instance_audience="everyone")
    return []


def _unshare(c, tok, aid: str) -> None:
    c.put(f"/api/sharing/artifact/{aid}", json={"users": []}, headers=tok)


@pytest.mark.parametrize(
    "mutate,undo",
    [
        pytest.param(_share_with_a_person, _unshare, id="share-with-a-person"),
        pytest.param(_share_with_a_group, None, id="share-with-a-group"),
        pytest.param(_publish, None, id="publish"),
        pytest.param(_link_visibility, None, id="link-visibility"),
        pytest.param(_everyone_audience, None, id="everyone-audience"),
    ],
)
def test_a_change_that_reaches_others_ends_the_exemption(ctx, mutate, undo):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    readers = mutate(c, tok, aid)
    for reader in [tok, *readers]:
        held = _data(c, reader, aid)
        assert held.status_code == 409 and held.json()["detail"]["error"] == "viewer_data_author_not_approved"
    listed = c.get("/api/me/home/pins?with_values=true", headers=tok).json()["pins"][0]
    assert listed["available"] is False and listed["unavailable_reason"] == "held"
    assert listed["last_value"] is None
    if undo:
        undo(c, tok, aid)
        assert _data(c, tok, aid).status_code == 200


def test_pinning_the_same_query_again_reuses_the_pin_and_revalidates_the_number(ctx, monkeypatch):
    c, tok = ctx
    first = _pin(c, tok).json()
    again = _pin(c, tok, sql=f"{SQL};  ")
    assert again.status_code == 200
    assert again.json()["id"] == first["id"] and again.json()["artifact_id"] == first["artifact_id"]
    assert len(c.get("/api/me/home/pins", headers=tok).json()["pins"]) == 1
    monkeypatch.setattr("app.api.home_pins._single_number", lambda result: False)
    r = _pin(c, tok)
    assert r.status_code == 422 and r.json()["detail"]["error"] == "not_a_single_number"


def _placeholder() -> str:
    from src.artifacts.owner_only_data import placeholder_html

    return placeholder_html("Answer")


@pytest.mark.parametrize(
    "html,queries",
    [
        pytest.param("<h1>Answer</h1>", [{"name": "value", "sql": SQL}], id="html-without-script"),
        pytest.param("<h1>x</h1><script>1</script>", [{"name": "value", "sql": SQL}], id="script"),
        pytest.param(None, [{"name": "value", "sql": "SELECT 1337 AS answer", "max_rows": 2}], id="other-sql"),
        pytest.param(None, [{"name": "value", "sql": SQL, "max_rows": 500}], id="more-rows"),
        pytest.param(None, [{"name": "other", "sql": SQL, "max_rows": 2}], id="other-query-name"),
        pytest.param(
            None,
            [{"name": "value", "sql": SQL, "max_rows": 2}, {"name": "extra", "sql": "SELECT 2", "max_rows": 2}],
            id="extra-query",
        ),
    ],
)
def test_a_new_version_of_another_shape_loses_the_exemption(ctx, html, queries):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    from src.artifacts.owner_only_data import owner_only_chat_live_data
    from src.repositories import artifacts_repo

    r = c.post(
        f"/api/artifacts/{aid}/versions",
        json={"html": html or _placeholder(), "title": "Answer", "queries": queries, "base_version": 1},
        headers=tok,
    )
    assert r.status_code == 201, r.text
    repo = artifacts_repo()
    art = repo.get(aid)
    assert owner_only_chat_live_data(art, repo.get_version(aid, art["head_version"])) is False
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


@pytest.mark.parametrize(
    "sql,status,error",
    [
        pytest.param("SELECT 1 AS a, 2 AS b", 422, "not_a_single_number", id="two-columns"),
        pytest.param("SELECT * FROM (VALUES (1), (2)) t(n)", 422, "not_a_single_number", id="two-rows"),
        pytest.param("SELECT 'x' AS s", 422, "not_a_single_number", id="text"),
        pytest.param("SELECT TRUE AS b", 422, "not_a_single_number", id="boolean"),
        pytest.param("DROP TABLE users", 400, "sql_not_select", id="write-statement"),
    ],
)
def test_a_statement_that_is_not_one_number_is_refused_and_creates_nothing(ctx, sql, status, error):
    c, tok = ctx
    r = _pin(c, tok, sql=sql)
    assert r.status_code == status and r.json()["detail"]["error"] == error, r.text
    assert c.get("/api/me/home/pins", headers=tok).json()["pins"] == []
    listing = c.get("/api/artifacts", headers=tok).json()
    assert (listing.get("items") or listing.get("data") or listing.get("artifacts") or []) == []


def test_pin_limit_is_checked_before_anything_is_created(ctx):
    c, tok = ctx
    for i in range(8):
        assert _pin(c, tok, sql=f"SELECT {i} AS n").status_code == 201
    r = _pin(c, tok, sql="SELECT 99 AS n")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "pin_limit"
    listing = c.get("/api/artifacts", headers=tok).json()
    items = listing.get("items") or listing.get("data") or listing.get("artifacts") or []
    assert len(items) == 8


def _as_override(c, principal, method: str, path: str, **kw):
    from app.auth.dependencies import get_current_user

    c.app.dependency_overrides[get_current_user] = lambda: principal
    try:
        return c.request(method, path, **kw)
    finally:
        c.app.dependency_overrides.pop(get_current_user, None)


def _agent():
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="s",
        agent_id="agent-1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={},
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )


def _service_account():
    from src.repositories import users_repo

    users_repo().create_service_account("svc1", "svc1@test.com", "svc")
    return users_repo().get_by_id("svc1")


@pytest.mark.parametrize(
    "principal",
    [pytest.param(_agent, id="agent"), pytest.param(_service_account, id="service-account")],
)
def test_every_pin_route_refuses_a_restricted_principal(ctx, principal):
    c, _tok = ctx
    who = principal()
    calls = [
        ("GET", "/api/me/home/pins", {}),
        ("POST", "/api/me/home/pins", {"json": {"artifact_id": "x", "query_name": "value"}}),
        ("POST", "/api/me/home/pins/from-query", {"json": {"sql": SQL}}),
        ("PUT", "/api/me/home/pins/order", {"json": {"ids": []}}),
        ("DELETE", "/api/me/home/pins/some-id", {}),
        ("GET", "/api/me/home/tile-candidates", {}),
    ]
    for method, path, kw in calls:
        r = _as_override(c, who, method, path, **kw)
        assert r.status_code == 403, (method, path, r.text)
    assert c.get("/api/me/home/pins", headers=_tok).json()["pins"] == []


def test_deleting_a_pin_trashes_its_chat_artifact_only_while_unshared(ctx):
    c, tok = ctx
    from src.repositories import artifacts_repo

    alone = _pin(c, tok).json()
    shared = _pin(c, tok, sql="SELECT 7 AS n").json()
    _other_user()
    r = c.put(
        f"/api/sharing/artifact/{shared['artifact_id']}",
        json={"users": [{"email": "other@test.com", "level": "read"}]},
        headers=tok,
    )
    assert r.status_code == 200, r.text
    for pin in (alone, shared):
        assert c.delete(f"/api/me/home/pins/{pin['id']}", headers=tok).status_code == 204
    assert artifacts_repo().get(alone["artifact_id"])["status"] == "trashed"
    assert artifacts_repo().get(shared["artifact_id"])["status"] != "trashed"
    again = _pin(c, tok)
    assert again.status_code == 201 and again.json()["artifact_id"] != alone["artifact_id"]


def test_only_the_owner_can_restore_a_trashed_chat_pin(ctx):
    c, tok = ctx
    from src.repositories import artifacts_repo

    pin = _pin(c, tok).json()
    assert c.delete(f"/api/me/home/pins/{pin['id']}", headers=tok).status_code == 204
    other = _other_user()
    body = {"artifact_id": pin["artifact_id"], "query_name": "value"}
    assert c.post("/api/me/home/pins", json=body, headers=other).status_code == 404
    assert artifacts_repo().get(pin["artifact_id"])["status"] == "trashed"
    back = c.post("/api/me/home/pins", json=body, headers=tok)
    assert back.status_code == 201 and back.json()["artifact_id"] == pin["artifact_id"]
    assert artifacts_repo().get(pin["artifact_id"])["status"] == "draft"
    assert _data(c, tok, pin["artifact_id"]).status_code == 200


def test_chat_pin_artifact_cap_per_owner(ctx, monkeypatch):
    c, tok = ctx
    from app.api import home_pins

    monkeypatch.setattr(home_pins, "CHAT_PIN_ARTIFACT_LIMIT", 2)
    monkeypatch.setattr(home_pins, "FROM_QUERY_PER_MINUTE", 1000)
    first = _pin(c, tok, sql="SELECT 1 AS n").json()
    assert _pin(c, tok, sql="SELECT 2 AS n").status_code == 201
    r = _pin(c, tok, sql="SELECT 3 AS n")
    assert r.status_code == 409 and r.json()["detail"]["error"] == "chat_pin_artifact_limit"
    assert c.delete(f"/api/me/home/pins/{first['id']}", headers=tok).status_code == 204
    assert _pin(c, tok, sql="SELECT 3 AS n").status_code == 201


def test_from_query_is_rate_limited(ctx, monkeypatch):
    c, tok = ctx
    from app.api import home_pins
    from app.api.mcp_policy import reset_rate_buckets_for_tests

    reset_rate_buckets_for_tests()
    monkeypatch.setattr(home_pins, "FROM_QUERY_PER_MINUTE", 2)
    assert _pin(c, tok, sql="SELECT 1 AS n").status_code == 201
    assert _pin(c, tok, sql="SELECT 2 AS n").status_code == 201
    r = _pin(c, tok, sql="SELECT 3 AS n")
    assert r.status_code == 429 and r.headers.get("retry-after")
    reset_rate_buckets_for_tests()


def test_concurrent_adds_cannot_exceed_the_limit(ctx):
    from concurrent.futures import ThreadPoolExecutor

    c, tok = ctx
    from src.models.home_pins import HOME_PIN_LIMIT
    from src.repositories import home_pins_repo
    from src.repositories.home_pins_pg import HomePinLimitReached

    aid = _pin(c, tok).json()["artifact_id"]
    repo = home_pins_repo()

    def add(i):
        try:
            return repo.add("analyst1", aid, f"q{i}", limit=HOME_PIN_LIMIT)[1]
        except HomePinLimitReached:
            return False

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(add, range(20)))
    assert len(repo.list_for_user("analyst1")) == HOME_PIN_LIMIT


def test_a_second_person_has_no_access_to_the_exempt_artifact(ctx):
    c, tok = ctx
    aid = _pin(c, tok).json()["artifact_id"]
    other = _other_user()
    from src.artifacts import owner_only_data
    from src.repositories import artifacts_repo, users_repo

    art = artifacts_repo().get(aid)
    assert art["visibility"] == "instance" and art["instance_audience"] == "shared" and art["status"] == "draft"
    from app.artifacts import access as pub_access

    assert pub_access.effective_level(users_repo().get_by_id("other1"), art) is None
    assert _data(c, other, aid).status_code == 404
    assert c.get(f"/api/artifacts/{aid}", headers=other).status_code == 404
    assert owner_only_data.owner_only_chat_live_data(art, artifacts_repo().get_version(aid, art["head_version"]))
    assert owner_only_data.owner_only_chat_live_data(art, None) is False
