from __future__ import annotations

import hashlib
import threading
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

pytestmark = pytest.mark.pg_only

OWNER_ID = "analyst1"
READER_ID = "other1"
LIST = "/api/me/recent-artifacts"
SETTINGS = "/api/me/recent-artifacts/settings"
REMOVE = "/api/me/recent-artifacts/remove"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    real = switches.switch_value
    state = {"recent": True, "personal": True}

    def _value(name):
        if name == "artifact_recently_opened":
            return state["recent"]
        if name == "personal_artifact_agent":
            return state["personal"]
        return real(name)

    monkeypatch.setattr(switches, "switch_value", _value)
    return state


@pytest.fixture
def env(state_backend, seeded_app_both, switch):
    return {
        "c": seeded_app_both["client"],
        "owner": _auth(seeded_app_both["analyst_token"]),
        "admin": _auth(seeded_app_both["admin_token"]),
        "reader": _auth(_other_user(state_backend)),
        "switch": switch,
    }


def _create(env, **extra) -> dict:
    body = {"markdown": "# Travel policy\n\nv1", "instance_audience": "everyone", **extra}
    r = env["c"].post("/api/artifacts", json=body, headers=env["owner"])
    assert r.status_code == 201, r.text
    return r.json()


def _repo():
    from src.repositories import artifact_recent_opens_repo

    return artifact_recent_opens_repo()


def _record(user_id: str, artifact_id: str, at: datetime, *, title: str = "Seen", share: str | None = None) -> bool:
    return _repo().record(user_id=user_id, artifact_id=artifact_id, title=title, share_id=share, opened_at=at)


def _rows(pg_engine, user_id: str) -> list[dict]:
    with pg_engine.connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                sa.text("SELECT * FROM artifact_recent_opens WHERE user_id = :u ORDER BY artifact_id"),
                {"u": user_id},
            ).mappings()
        ]


def _sql(pg_engine, statement: str, **params) -> None:
    with pg_engine.begin() as conn:
        conn.execute(sa.text(statement), params)


def _list(env, who="owner", **params) -> dict:
    r = env["c"].get(LIST, params=params, headers=env[who])
    assert r.status_code == 200, r.text
    return r.json()


def _user_pat(user_id: str, email: str) -> dict:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
    )
    return _auth(token)


def test_open_from_the_artifact_page_lists_with_details(env, pg_engine):
    pub = _create(env)
    r = env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=env["reader"])
    assert r.status_code == 204
    r = env["c"].get(LIST, headers=env["reader"])
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "private, no-store"
    [item] = r.json()["items"]
    assert item["artifact_id"] == pub["id"] and item["accessible"] is True
    assert item["title"] == "Travel policy"
    assert item["web_url"] == f"/artifacts/{pub['id']}"
    assert item["reader_url"] == f"https://hub.agnes.example.com/p/{pub['share_id']}"
    assert item["cover_source"] == "generated"
    assert item["cover_url"].startswith(f"/api/artifacts/{pub['id']}/cover?h=")
    assert item["content_kind"] == "document"
    assert item["owner_user_id"] == OWNER_ID and item["changed_since_opened"] is False
    assert _list(env, "owner")["items"] == []


def _age(pg_engine, artifact_id: str, *, opened_minutes: int, published_minutes: int) -> None:
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_recent_opens SET last_opened_at = now() - make_interval(mins => :m) "
                "WHERE artifact_id = :a"
            ),
            {"a": artifact_id, "m": opened_minutes},
        )
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET finalized_at = now() - make_interval(mins => :m) WHERE artifact_id = :a"
            ),
            {"a": artifact_id, "m": published_minutes},
        )


def test_only_a_change_by_someone_else_counts_as_updated_since_you_opened(env, pg_engine):
    pub = _create(env)
    env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=env["reader"])
    _age(pg_engine, pub["id"], opened_minutes=10, published_minutes=20)
    assert _list(env, "reader")["items"][0]["changed_since_opened"] is False
    _age(pg_engine, pub["id"], opened_minutes=10, published_minutes=5)
    assert _list(env, "reader")["items"][0]["changed_since_opened"] is True
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET author_user_id = :u WHERE artifact_id = :a"),
            {"a": pub["id"], "u": READER_ID},
        )
    assert _list(env, "reader")["items"][0]["changed_since_opened"] is False
    _age(pg_engine, pub["id"], opened_minutes=10, published_minutes=10)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET author_user_id = :u WHERE artifact_id = :a"),
            {"a": pub["id"], "u": OWNER_ID},
        )
    assert _list(env, "reader")["items"][0]["changed_since_opened"] is False


def test_a_publication_behind_a_pin_is_not_an_update(env, pg_engine):
    pub = _create(env)
    c, owner = env["c"], env["owner"]
    assert (
        c.put(f"/api/artifacts/{pub['id']}/head", json={"mode": "pinned", "number": 1}, headers=owner).status_code
        == 200
    )
    c.post(f"/api/artifacts/{pub['id']}/opened", headers=env["reader"])
    r = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"markdown": "# Travel policy\n\nv2", "base_version": 1},
        headers=owner,
    )
    assert r.status_code in (200, 201), r.text
    _sql(
        pg_engine,
        "UPDATE artifact_recent_opens SET last_opened_at = now() - interval '10 minutes' WHERE artifact_id = :id",
        id=pub["id"],
    )
    _sql(
        pg_engine,
        "UPDATE artifact_versions SET finalized_at = now() - interval '20 minutes' WHERE artifact_id = :id AND number = 1",
        id=pub["id"],
    )
    _sql(
        pg_engine,
        "UPDATE artifact_versions SET finalized_at = now() - interval '5 minutes' WHERE artifact_id = :id AND number = 2",
        id=pub["id"],
    )
    assert _list(env, "reader")["items"][0]["changed_since_opened"] is False
    assert c.put(f"/api/artifacts/{pub['id']}/head", json={"mode": "latest"}, headers=owner).status_code == 200
    assert _list(env, "reader")["items"][0]["changed_since_opened"] is True


def test_a_captured_screenshot_is_the_recent_preview(env, pg_engine, monkeypatch):
    from tests.db_pg.test_artifact_previews_pg import _render_next

    monkeypatch.setattr("app.render.previews.kick", lambda: None)
    pub = _create(env)
    assert _render_next() == "rendered"
    env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=env["reader"])
    [item] = _list(env, "reader")["items"]
    assert item["cover_source"] == "rendered"
    image = env["c"].get(item["cover_url"], headers=env["reader"])
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"


def test_clear_wins_over_an_open_that_started_before_it(env, pg_engine):
    pub = _create(env)
    started = datetime.now(UTC)
    r = env["c"].delete(LIST, headers=env["reader"])
    assert r.status_code == 204
    assert _record(READER_ID, pub["id"], started) is False
    assert _rows(pg_engine, READER_ID) == []
    assert _record(READER_ID, pub["id"], datetime.now(UTC) + timedelta(seconds=1)) is True
    assert [row["artifact_id"] for row in _rows(pg_engine, READER_ID)] == [pub["id"]]


def test_clear_removes_every_entry_and_counts_them(env, pg_engine):
    first, second = _create(env), _create(env)
    now = datetime.now(UTC)
    _record(READER_ID, first["id"], now)
    _record(READER_ID, second["id"], now)
    r = env["c"].delete(LIST, headers=env["reader"])
    assert r.status_code == 204
    assert _rows(pg_engine, READER_ID) == []
    with pg_engine.connect() as conn:
        params = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'artifact.recent.clear' AND user_id = :u"),
            {"u": READER_ID},
        ).scalar()
    assert params["count"] == 2


def test_a_failing_recorder_still_answers_204(env, pg_engine, monkeypatch):
    pub = _create(env)

    class _Broken:
        def record(self, **_kwargs):
            raise RuntimeError("database is down")

    monkeypatch.setattr("src.repositories.artifact_recent_opens_repo", lambda: _Broken())
    r = env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=env["reader"])
    assert r.status_code == 204


def test_an_open_of_a_purged_artifact_is_swallowed(env, pg_engine):
    from src.artifacts import recent_opens

    stored = recent_opens.record(
        user_id=READER_ID, artifact_id="gone", title="x", share_id=None, opened_at=datetime.now(UTC)
    )
    assert stored is False


def test_concurrent_opens_keep_one_row_and_the_newest_time(env, pg_engine):
    pub = _create(env)
    base = datetime.now(UTC) - timedelta(hours=1)
    stamps = [base + timedelta(seconds=120 * k) for k in (3, 0, 7, 5, 1, 6, 2, 4)]
    threads = [
        threading.Thread(target=_record, args=(READER_ID, pub["id"], at), kwargs={"title": f"t{at.isoformat()}"})
        for at in stamps
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    [row] = _rows(pg_engine, READER_ID)
    newest = max(stamps)
    assert row["last_opened_at"] == newest
    assert row["title_seen"] == f"t{newest.isoformat()}"


def test_an_older_delayed_open_never_overwrites_a_newer_one(env, pg_engine):
    pub = _create(env)
    t0 = datetime.now(UTC) - timedelta(minutes=10)
    assert _record(READER_ID, pub["id"], t0, title="first") is True
    assert _record(READER_ID, pub["id"], t0 + timedelta(seconds=30), title="throttled") is False
    assert _record(READER_ID, pub["id"], t0 + timedelta(seconds=120), title="newer") is True
    assert _record(READER_ID, pub["id"], t0 + timedelta(seconds=60), title="delayed") is False
    [row] = _rows(pg_engine, READER_ID)
    assert row["last_opened_at"] == t0 + timedelta(seconds=120) and row["title_seen"] == "newer"


def test_switch_off_hides_the_list_but_keeps_clear_remove_and_settings(env, pg_engine):
    pub = _create(env)
    _record(READER_ID, pub["id"], datetime.now(UTC))
    env["switch"]["recent"] = False
    c, h = env["c"], env["reader"]
    off = c.get(LIST, headers=h)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "recent_artifacts_disabled"
    assert c.post(f"/api/artifacts/{pub['id']}/opened", headers=env["owner"]).status_code == 204
    assert _rows(pg_engine, OWNER_ID) == []
    assert c.get(SETTINGS, headers=h).status_code == 200
    assert c.put(SETTINGS, json={"retention_days": 30}, headers=h).status_code == 200
    assert c.post(REMOVE, json={"artifact_id": pub["id"]}, headers=h).status_code == 204
    _record_direct(pg_engine, READER_ID, pub["id"])
    assert c.delete(LIST, headers=h).status_code == 204
    assert _rows(pg_engine, READER_ID) == []


def _record_direct(pg_engine, user_id: str, artifact_id: str) -> None:
    _sql(
        pg_engine,
        "INSERT INTO artifact_recent_opens (user_id, artifact_id, last_opened_at, title_seen) "
        "VALUES (:u, :a, now(), 'x')",
        u=user_id,
        a=artifact_id,
    )


def test_revoked_access_keeps_the_row_with_only_what_was_seen(env, pg_engine):
    from app.api.sharing import add_artifact_user_grant

    pub = _create(env, instance_audience="shared")
    add_artifact_user_grant(pub["id"], READER_ID, "read", actor={"id": OWNER_ID})
    assert env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=env["reader"]).status_code == 204
    assert _list(env, "reader")["items"][0]["accessible"] is True
    _sql(pg_engine, "DELETE FROM artifact_user_grants WHERE artifact_id = :a", a=pub["id"])
    [item] = _list(env, "reader")["items"]
    assert set(item) == {"artifact_id", "last_opened_at", "accessible", "title_seen"}
    assert item["accessible"] is False and item["title_seen"] == "Travel policy"


def test_a_trashed_artifact_is_not_accessible(env, pg_engine):
    pub = _create(env)
    _record(OWNER_ID, pub["id"], datetime.now(UTC), title="Travel policy")
    _sql(pg_engine, "UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = :id", id=pub["id"])
    [item] = _list(env, "owner")["items"]
    assert item["accessible"] is False and "web_url" not in item


def test_a_public_link_open_stays_accessible_until_the_link_rotates(env, pg_engine):
    pub = _create(env, instance_audience="shared")
    _sql(pg_engine, "UPDATE artifacts SET visibility = 'public' WHERE id = :id", id=pub["id"])
    _record(READER_ID, pub["id"], datetime.now(UTC), share=pub["share_id"])
    [item] = _list(env, "reader")["items"]
    assert item["accessible"] is True
    assert item["reader_url"] == f"https://hub.agnes.example.com/p/{pub['share_id']}"
    assert "web_url" not in item and "owner_name" not in item and "cover_url" not in item
    _sql(pg_engine, "UPDATE artifacts SET share_id = 'rotated123' WHERE id = :id", id=pub["id"])
    [item] = _list(env, "reader")["items"]
    assert item["accessible"] is False and "reader_url" not in item


def test_a_password_gated_public_link_is_not_accessible(env, pg_engine):
    pub = _create(env, instance_audience="shared")
    _sql(
        pg_engine,
        "UPDATE artifacts SET visibility = 'public', password_hash = 'x' WHERE id = :id",
        id=pub["id"],
    )
    _record(READER_ID, pub["id"], datetime.now(UTC), share=pub["share_id"])
    [item] = _list(env, "reader")["items"]
    assert item["accessible"] is False and "reader_url" not in item


def test_the_list_prunes_by_the_retention_saved_now(env, pg_engine):
    pub = _create(env)
    _record(READER_ID, pub["id"], datetime.now(UTC) - timedelta(days=40))
    _sql(
        pg_engine,
        "INSERT INTO user_preferences (user_id, recent_opens_retention_days) VALUES (:u, 60) "
        "ON CONFLICT (user_id) DO UPDATE SET recent_opens_retention_days = 60",
        u=READER_ID,
    )
    assert _repo().prune_user(READER_ID, 90) == 0
    assert len(_rows(pg_engine, READER_ID)) == 1
    _sql(pg_engine, "UPDATE user_preferences SET recent_opens_retention_days = 30 WHERE user_id = :u", u=READER_ID)
    assert _repo().prune_user(READER_ID, 90) == 1


def test_a_user_pat_reads_the_list_but_never_records(env, pg_engine):
    pub = _create(env)
    pat = _user_pat(READER_ID, "other@test.com")
    assert env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=pat).status_code == 204
    assert _rows(pg_engine, READER_ID) == []
    _record(READER_ID, pub["id"], datetime.now(UTC))
    r = env["c"].get(LIST, headers=pat)
    assert r.status_code == 200 and [i["artifact_id"] for i in r.json()["items"]] == [pub["id"]]


def test_view_as_is_refused_and_records_nothing(env, monkeypatch):
    from fastapi import HTTPException

    from app.api import artifact_recent_opens as api
    from src.artifacts import recent_opens

    monkeypatch.setattr("app.auth.view_as.active_ticket", lambda: SimpleNamespace(target_user_id=READER_ID))
    request = SimpleNamespace(headers={}, cookies={}, state=SimpleNamespace())
    user = {"id": READER_ID, "email": "other@test.com"}
    for agent_allowed in (True, False):
        with pytest.raises(HTTPException) as refused:
            api._caller(request, user, agent_allowed=agent_allowed)
        assert refused.value.status_code == 403
        assert refused.value.detail["error"] == "recent_artifacts_view_as"
    assert recent_opens.web_open_qualifies(request, user) is False


def test_shorter_retention_deletes_older_entries_for_good(env, pg_engine):
    old, fresh = _create(env), _create(env)
    now = datetime.now(UTC)
    _record(READER_ID, old["id"], now - timedelta(days=30))
    _record(READER_ID, fresh["id"], now - timedelta(days=2))
    r = env["c"].put(SETTINGS, json={"retention_days": 7}, headers=env["reader"])
    assert r.status_code == 200 and r.json()["effective_retention_days"] == 7
    assert [row["artifact_id"] for row in _rows(pg_engine, READER_ID)] == [fresh["id"]]
    back = env["c"].put(SETTINGS, json={"retention_days": None}, headers=env["reader"])
    assert back.json() == {
        "effective_retention_days": 90,
        "user_retention_days": None,
        "server_retention_days": 90,
        "note": None,
    }
    assert [i["artifact_id"] for i in _list(env, "reader")["items"]] == [fresh["id"]]


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"retention_days": True}, "invalid_retention_days"),
        ({"retention_days": 7.5}, "invalid_retention_days"),
        ({"retention_days": "7"}, "invalid_retention_days"),
        ({"retention_days": 0}, "invalid_retention_days"),
        ({"retention_days": -3}, "invalid_retention_days"),
        ({"retention_days": 91}, "retention_above_server"),
    ],
)
def test_retention_values_that_cannot_be_stored_are_refused(env, pg_engine, body, code):
    r = env["c"].put(SETTINGS, json=body, headers=env["reader"])
    assert r.status_code == 422 and r.json()["detail"]["error"] == code
    assert env["c"].get(SETTINGS, headers=env["reader"]).json()["user_retention_days"] is None


def test_retention_without_the_field_is_not_a_reset(env):
    env["c"].put(SETTINGS, json={"retention_days": 14}, headers=env["reader"])
    assert env["c"].put(SETTINGS, json={}, headers=env["reader"]).status_code == 422
    assert env["c"].put(SETTINGS, json={"retention_days": 14, "x": 1}, headers=env["reader"]).status_code == 422
    assert env["c"].get(SETTINGS, headers=env["reader"]).json()["user_retention_days"] == 14


def test_the_daily_prune_follows_each_persons_retention(env, pg_engine):
    a, b = _create(env), _create(env)
    now = datetime.now(UTC)
    _record(READER_ID, a["id"], now - timedelta(days=10))
    _record(READER_ID, b["id"], now - timedelta(days=5))
    _record(OWNER_ID, a["id"], now - timedelta(days=91))
    _record(OWNER_ID, b["id"], now - timedelta(days=60))
    _sql(
        pg_engine,
        "INSERT INTO user_preferences (user_id, recent_opens_retention_days) VALUES (:u, 7)",
        u=READER_ID,
    )
    r = env["c"].post("/api/admin/run-retention-prune", headers=env["admin"])
    assert r.status_code == 200, r.text
    assert r.json()["details"]["artifact_recent_opens"]["pruned"] == 2
    assert [row["artifact_id"] for row in _rows(pg_engine, READER_ID)] == [b["id"]]
    assert [row["artifact_id"] for row in _rows(pg_engine, OWNER_ID)] == [b["id"]]


def test_the_list_prunes_what_a_lower_server_limit_expired(env, pg_engine, monkeypatch):
    pub = _create(env)
    _record(READER_ID, pub["id"], datetime.now(UTC) - timedelta(days=40))
    monkeypatch.setattr("app.instance_config.get_artifact_recent_opens_retention_days", lambda: 30)
    assert _list(env, "reader")["items"] == []
    monkeypatch.setattr("app.instance_config.get_artifact_recent_opens_retention_days", lambda: 90)
    assert _list(env, "reader")["items"] == []
    assert _rows(pg_engine, READER_ID) == []


def test_paging_is_stable_and_a_tampered_cursor_is_refused(env, pg_engine):
    ids = sorted(_create(env)["id"] for _ in range(3))
    at = datetime.now(UTC) - timedelta(minutes=1)
    for artifact_id in ids:
        _record(OWNER_ID, artifact_id, at)
    first = _list(env, "owner", limit=2)
    second = _list(env, "owner", limit=2, cursor=first["next_cursor"])
    seen = [i["artifact_id"] for i in first["items"] + second["items"]]
    assert seen == sorted(ids, reverse=True) and "next_cursor" not in second
    for bad in ("not-base64!", "Zm9v", "x" * 401):
        r = env["c"].get(LIST, params={"cursor": bad}, headers=env["owner"])
        assert r.status_code == 422


def test_remove_one_audits_without_the_artifact_id(env, pg_engine):
    pub = _create(env)
    _record(READER_ID, pub["id"], datetime.now(UTC))
    assert env["c"].post(REMOVE, json={"artifact_id": pub["id"]}, headers=env["reader"]).status_code == 204
    assert env["c"].post(REMOVE, json={"artifact_id": "never-opened"}, headers=env["reader"]).status_code == 204
    assert _rows(pg_engine, READER_ID) == []
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT resource, params FROM audit_log WHERE action = 'artifact.recent.remove'")
        ).all()
    assert rows
    assert all(pub["id"] not in f"{resource} {params}" for resource, params in rows)


def _agent_principal(agent_id: str, owner_id: str, artifact_ids: set[str], caller: str | None = None):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id="s1",
        agent_id=agent_id,
        owner_user_id=owner_id,
        owner_email="analyst@test.com",
        intersection={"artifact": frozenset(artifact_ids)},
        caller_user_id=caller,
    )


@pytest.fixture
def as_principal(env):
    from app.auth.dependencies import get_current_user

    app = env["c"].app
    holder: dict = {}

    def _use(principal):
        holder["p"] = principal
        app.dependency_overrides[get_current_user] = lambda: holder["p"]

    yield _use
    app.dependency_overrides.pop(get_current_user, None)


def test_the_personal_agent_sees_only_rows_within_its_reach(env, pg_engine, as_principal):
    from src.personal_agent.provisioning import ensure_personal_agent

    inside, outside = _create(env), _create(env)
    now = datetime.now(UTC)
    _record(OWNER_ID, inside["id"], now)
    _record(OWNER_ID, outside["id"], now - timedelta(minutes=5))
    binding = ensure_personal_agent(OWNER_ID)
    as_principal(_agent_principal(str(binding["agent_id"]), OWNER_ID, {inside["id"]}))
    r = env["c"].get(LIST, headers=env["owner"])
    assert r.status_code == 200, r.text
    assert [i["artifact_id"] for i in r.json()["items"]] == [inside["id"]]
    for method, path, body in (
        ("delete", LIST, None),
        ("post", REMOVE, {"artifact_id": inside["id"]}),
        ("get", SETTINGS, None),
        ("put", SETTINGS, {"retention_days": 7}),
    ):
        refused = env["c"].request(method.upper(), path, json=body, headers=env["owner"])
        assert refused.status_code == 403, (method, path, refused.text)
    assert len(_rows(pg_engine, OWNER_ID)) == 2


def test_any_other_agent_or_a_borrowed_personal_agent_is_refused(env, pg_engine, as_principal):
    from src.personal_agent.provisioning import ensure_personal_agent

    pub = _create(env)
    _record(OWNER_ID, pub["id"], datetime.now(UTC))
    as_principal(_agent_principal("some-other-agent", OWNER_ID, {pub["id"]}))
    assert env["c"].get(LIST, headers=env["owner"]).status_code == 403
    binding = ensure_personal_agent(OWNER_ID)
    as_principal(_agent_principal(str(binding["agent_id"]), OWNER_ID, {pub["id"]}, caller=READER_ID))
    assert env["c"].get(LIST, headers=env["owner"]).status_code == 403
    as_principal(_agent_principal(str(binding["agent_id"]), READER_ID, {pub["id"]}))
    assert env["c"].get(LIST, headers=env["owner"]).status_code == 403


def test_an_open_stalled_before_a_clear_is_not_added_back(env, pg_engine):
    from app.auth.dependencies import get_current_user
    from src.repositories import users_repo

    pub = _create(env)
    person = users_repo().get_by_id(READER_ID)
    app = env["c"].app

    def _clear_while_the_open_waits():
        _repo().clear(READER_ID, cleared_at=datetime.now(UTC))
        return person

    app.dependency_overrides[get_current_user] = _clear_while_the_open_waits
    try:
        r = env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=env["reader"])
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert r.status_code == 204
    assert _rows(pg_engine, READER_ID) == []


def test_the_agent_cursor_never_points_at_an_entry_it_cannot_open(env, pg_engine, as_principal):
    import base64

    from src.personal_agent.provisioning import ensure_personal_agent

    gone, kept = _create(env), _create(env)
    now = datetime.now(UTC)
    _record(OWNER_ID, gone["id"], now)
    _record(OWNER_ID, kept["id"], now - timedelta(minutes=5))
    _sql(pg_engine, "UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = :id", id=gone["id"])
    binding = ensure_personal_agent(OWNER_ID)
    as_principal(_agent_principal(str(binding["agent_id"]), OWNER_ID, {gone["id"], kept["id"]}))
    body = _list(env, "owner", limit=1)
    assert [i["artifact_id"] for i in body["items"]] == [kept["id"]]
    cursor = body.get("next_cursor")
    if cursor:
        assert gone["id"] not in base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()


def test_ids_postgres_cannot_store_are_refused_before_the_query(env):
    import base64

    nul = base64.urlsafe_b64encode("2026-11-12T00:00:00+00:00|A\x00".encode()).decode().rstrip("=")
    r = env["c"].get(LIST, params={"cursor": nul}, headers=env["reader"])
    assert r.status_code == 422 and r.json()["detail"]["error"] == "invalid_cursor"
    for bad in ("A\x00", "a/b", "", "x" * 201):
        r = env["c"].post(REMOVE, json={"artifact_id": bad}, headers=env["reader"])
        assert r.status_code == 422, bad


def _chat_headers(session_id: str) -> dict:
    from app.auth.jwt import create_access_token

    return _auth(
        create_access_token(
            user_id=OWNER_ID,
            email="analyst@test.com",
            extra_claims={"scope": "chat", "chat_session_id": session_id},
        )
    )


def _agent_authority(monkeypatch, artifact_ids: set[str]) -> None:
    monkeypatch.setattr(
        "src.agent_scope_intersection.resolve_caller_authority",
        lambda agent_id, caller_user_id, conn=None: {"artifact": frozenset(artifact_ids)},
    )


def _personal_conversation():
    from app.chat.types import Surface
    from src.personal_agent.provisioning import ensure_personal_agent
    from src.repositories import chat_session_repo

    binding = ensure_personal_agent(OWNER_ID)
    session = chat_session_repo().create_session(
        user_email="analyst@test.com", surface=Surface.WEB, agent_id=str(binding["agent_id"])
    )
    return str(binding["agent_id"]), session


def test_the_personal_agent_reads_in_its_own_conversation_and_plain_chat_is_refused(env, pg_engine, monkeypatch):
    from app.auth.access import mint_agent_session_jwt
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    pub = _create(env)
    _record(OWNER_ID, pub["id"], datetime.now(UTC))
    _agent_authority(monkeypatch, {pub["id"]})
    _agent_id, own = _personal_conversation()
    plain = chat_session_repo().create_session(user_email="analyst@test.com", surface=Surface.WEB)
    c = env["c"]
    r = c.get(LIST, headers=_chat_headers(own.id))
    assert r.status_code == 200, r.text
    assert [i["artifact_id"] for i in r.json()["items"]] == [pub["id"]]
    for method, path, body in (
        ("DELETE", LIST, None),
        ("POST", REMOVE, {"artifact_id": pub["id"]}),
        ("GET", SETTINGS, None),
        ("PUT", SETTINGS, {"retention_days": 7}),
    ):
        assert c.request(method, path, json=body, headers=_chat_headers(own.id)).status_code == 403, path
    assert c.get(LIST, headers=_chat_headers(plain.id)).status_code == 403
    assert c.get(LIST, headers=_auth(mint_agent_session_jwt(own.id))).status_code == 200
    env["switch"]["personal"] = False
    assert c.get(LIST, headers=_chat_headers(own.id)).status_code == 403
    assert len(_rows(pg_engine, OWNER_ID)) == 1


def test_a_person_on_their_own_mcp_connector_is_the_person(env, pg_engine, monkeypatch):
    from app.auth.jwt import create_access_token

    monkeypatch.setattr("app.auth.mcp_oauth.issued_access_token", lambda _token: object())
    connector = _auth(
        create_access_token(user_id=READER_ID, email="other@test.com", extra_claims={"scope": "mcp-oauth"})
    )
    pub = _create(env)
    _record(READER_ID, pub["id"], datetime.now(UTC))
    c = env["c"]
    r = c.get(LIST, headers=connector)
    assert r.status_code == 200 and [i["artifact_id"] for i in r.json()["items"]] == [pub["id"]]
    assert c.get(SETTINGS, headers=connector).status_code == 200
    assert c.put(SETTINGS, json={"retention_days": 30}, headers=connector).status_code == 200
    assert c.post(REMOVE, json={"artifact_id": pub["id"]}, headers=connector).status_code == 204
    assert c.delete(LIST, headers=connector).status_code == 204
    assert c.post(f"/api/artifacts/{pub['id']}/opened", headers=connector).status_code == 204
    assert _rows(pg_engine, READER_ID) == []


def test_a_deleted_personal_agent_with_a_live_chat_credential_is_refused(env, pg_engine, monkeypatch):
    pub = _create(env)
    _record(OWNER_ID, pub["id"], datetime.now(UTC))
    _agent_authority(monkeypatch, {pub["id"]})
    agent_id, own = _personal_conversation()
    headers = _chat_headers(own.id)
    assert env["c"].get(LIST, headers=headers).status_code == 200
    _sql(pg_engine, "UPDATE agents SET deleted_at = now() WHERE id = :id", id=agent_id)
    assert env["c"].get(LIST, headers=headers).status_code == 403


def test_a_narrowed_personal_agent_sees_only_its_current_scope(env, pg_engine, monkeypatch):
    kept, dropped = _create(env), _create(env)
    now = datetime.now(UTC)
    _record(OWNER_ID, kept["id"], now)
    _record(OWNER_ID, dropped["id"], now - timedelta(minutes=1))
    _agent_authority(monkeypatch, {kept["id"], dropped["id"]})
    _agent_id, own = _personal_conversation()
    headers = _chat_headers(own.id)
    wide = env["c"].get(LIST, headers=headers).json()["items"]
    assert {i["artifact_id"] for i in wide} == {kept["id"], dropped["id"]}
    _agent_authority(monkeypatch, {kept["id"]})
    narrow = env["c"].get(LIST, headers=headers).json()["items"]
    assert [i["artifact_id"] for i in narrow] == [kept["id"]]


def test_an_ordinary_stack_pat_is_refused(env, pg_engine):
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=READER_ID, email="other@test.com", token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=READER_ID,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="stack",
    )
    stack = _auth(token)
    for method, path, body in (
        ("GET", LIST, None),
        ("DELETE", LIST, None),
        ("POST", REMOVE, {"artifact_id": "abc"}),
        ("GET", SETTINGS, None),
    ):
        assert env["c"].request(method, path, json=body, headers=stack).status_code == 403, path


def _login(user_id: str, email: str, *, scope: str = "cli-login", claims: dict | None = None) -> tuple[str, dict]:
    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=user_id, email=email, token_id=token_id, typ="pat", extra_claims={"scope": scope, **(claims or {})}
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="Agnes for iPhone",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="stack",
    )
    return token_id, _auth(token)


def test_the_persons_own_login_reads_the_list_and_changes_nothing(env, pg_engine):
    from src.repositories import access_token_repo

    pub = _create(env)
    _record(READER_ID, pub["id"], datetime.now(UTC))
    token_id, login = _login(READER_ID, "other@test.com")
    r = env["c"].get(LIST, headers=login)
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "private, no-store"
    assert [(i["artifact_id"], i["accessible"]) for i in r.json()["items"]] == [(pub["id"], True)]
    for method, path, body in (
        ("DELETE", LIST, None),
        ("POST", REMOVE, {"artifact_id": pub["id"]}),
        ("GET", SETTINGS, None),
        ("PUT", SETTINGS, {"retention_days": 7}),
    ):
        assert env["c"].request(method, path, json=body, headers=login).status_code == 403, (method, path)
    assert len(_rows(pg_engine, READER_ID)) == 1
    env["switch"]["recent"] = False
    off = env["c"].get(LIST, headers=login)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "recent_artifacts_disabled"
    env["switch"]["recent"] = True
    access_token_repo().revoke(token_id)
    assert env["c"].get(LIST, headers=login).status_code == 401


def test_an_admins_own_login_keeps_its_narrowed_surface(env, pg_engine):
    hidden = _create(env, instance_audience="shared")
    _record("admin1", hidden["id"], datetime.now(UTC), title="Seen before")
    _token_id, login = _login("admin1", "admin@test.com")
    [item] = env["c"].get(LIST, headers=login).json()["items"]
    assert item["accessible"] is False and item["title_seen"] == "Seen before"


@pytest.mark.parametrize(
    ("scope", "claims"),
    [
        ("mcp-headless", None),
        ("cowork", None),
        ("general", None),
        ("cli-login", {"scopes": ["issue-connector"]}),
        ("cli-login", {"chat_session_id": "someone-elses-chat"}),
    ],
)
def test_only_the_login_itself_reads_the_list(env, scope, claims):
    _token_id, headers = _login(READER_ID, "other@test.com", scope=scope, claims=claims)
    assert env["c"].get(LIST, headers=headers).status_code in (401, 403)


def test_a_service_accounts_login_is_refused(env, pg_engine):
    _sql(pg_engine, "UPDATE users SET kind = 'service' WHERE id = :id", id=READER_ID)
    _token_id, login = _login(READER_ID, "other@test.com")
    assert env["c"].get(LIST, headers=login).status_code == 403


def test_the_persons_own_login_records_an_open(env, pg_engine):
    pub = _create(env)
    _token_id, login = _login(READER_ID, "other@test.com")
    opened = f"/api/artifacts/{pub['id']}/opened"
    assert env["c"].post(opened, headers={**login, "Sec-Purpose": "prefetch"}).status_code == 204
    env["switch"]["recent"] = False
    assert env["c"].post(opened, headers=login).status_code == 204
    env["switch"]["recent"] = True
    assert _rows(pg_engine, READER_ID) == []
    assert env["c"].post(opened, headers=login).status_code == 204
    assert [row["artifact_id"] for row in _rows(pg_engine, READER_ID)] == [pub["id"]]
    hidden = _create(env, instance_audience="shared")
    assert env["c"].post(f"/api/artifacts/{hidden['id']}/opened", headers=login).status_code == 404
    assert len(_rows(pg_engine, READER_ID)) == 1


@pytest.mark.parametrize(
    ("scope", "claims"),
    [
        ("mcp-headless", None),
        ("cowork", None),
        ("general", None),
        ("cli-login", {"scopes": ["issue-connector"]}),
        ("cli-login", {"chat_session_id": "someone-elses-chat"}),
    ],
)
def test_no_other_token_records_an_open(env, pg_engine, scope, claims):
    pub = _create(env)
    _token_id, headers = _login(READER_ID, "other@test.com", scope=scope, claims=claims)
    assert env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=headers).status_code in (204, 401, 403)
    assert _rows(pg_engine, READER_ID) == []


def test_a_service_accounts_login_an_agent_and_view_as_record_no_open(env, pg_engine, monkeypatch):
    from src.artifacts import recent_opens

    pub = _create(env)
    _sql(pg_engine, "UPDATE users SET kind = 'service' WHERE id = :id", id=READER_ID)
    _token_id, login = _login(READER_ID, "other@test.com")
    env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=login)
    assert _rows(pg_engine, READER_ID) == []
    person = {
        "id": OWNER_ID,
        "email": "analyst@test.com",
        "token_type": "pat",
        "credential_surface": "stack",
        "pat_kind": "pat",
        "pat_scope": "cli-login",
    }
    _token_id, own = _login(OWNER_ID, "analyst@test.com")
    request = SimpleNamespace(headers={"authorization": own["Authorization"]}, cookies={}, state=SimpleNamespace())
    assert recent_opens.open_qualifies(request, person) is True
    for agent in ({"agent_id": "a1"}, {"pat_kind": "agent_pat"}, {"token_type": "agent_pat"}):
        assert recent_opens.open_qualifies(request, {**person, **agent}) is False
    monkeypatch.setattr("app.auth.view_as.active_ticket", lambda: SimpleNamespace(target_user_id=READER_ID))
    assert recent_opens.open_qualifies(request, person) is False


def test_the_agent_page_is_one_query_whatever_it_hides(env, pg_engine, as_principal, monkeypatch):
    from app.api import artifact_recent_opens as api
    from src.personal_agent.provisioning import ensure_personal_agent
    from src.repositories import artifact_recent_opens_repo

    hidden = [_create(env) for _ in range(3)]
    visible = _create(env)
    now = datetime.now(UTC)
    _record(OWNER_ID, visible["id"], now - timedelta(minutes=10))
    for offset, pub in enumerate(hidden):
        _record(OWNER_ID, pub["id"], now - timedelta(minutes=offset))
        _sql(pg_engine, "UPDATE artifacts SET status = 'trashed', trashed_at = now() WHERE id = :id", id=pub["id"])
    real = artifact_recent_opens_repo()
    calls: list[str] = []

    class _Counting:
        def __getattr__(self, name):
            attr = getattr(real, name)
            if name in ("page", "page_visible"):

                def counted(*args, **kwargs):
                    calls.append(name)
                    return attr(*args, **kwargs)

                return counted
            return attr

    monkeypatch.setattr("src.repositories.artifact_recent_opens_repo", lambda: _Counting())
    monkeypatch.setattr(api, "_AGENT_SCAN", 1, raising=False)
    binding = ensure_personal_agent(OWNER_ID)
    as_principal(_agent_principal(str(binding["agent_id"]), OWNER_ID, {p["id"] for p in [*hidden, visible]}))
    body = _list(env, "owner", limit=1)
    assert [i["artifact_id"] for i in body["items"]] == [visible["id"]]
    assert "next_cursor" not in body
    assert len(calls) == 1


def test_an_open_without_request_timing_is_not_recorded(env, pg_engine, monkeypatch):
    pub = _create(env)
    monkeypatch.setattr("src.audit_context.request_started_at", lambda: None)
    assert env["c"].post(f"/api/artifacts/{pub['id']}/opened", headers=env["reader"]).status_code == 204
    assert _rows(pg_engine, READER_ID) == []


def test_the_agent_cursor_always_names_an_entry_it_returned(env, pg_engine, as_principal, monkeypatch):
    import base64

    from app.api import artifact_recent_opens as api
    from src.personal_agent.provisioning import ensure_personal_agent

    newer, older = _create(env), _create(env)
    now = datetime.now(UTC)
    _record(OWNER_ID, newer["id"], now)
    _record(OWNER_ID, older["id"], now - timedelta(minutes=1))
    monkeypatch.setattr(api, "_readable_rows", lambda caller, ids: {})
    binding = ensure_personal_agent(OWNER_ID)
    as_principal(_agent_principal(str(binding["agent_id"]), OWNER_ID, {newer["id"], older["id"]}))
    body = _list(env, "owner", limit=1)
    returned = [i["artifact_id"] for i in body["items"]]
    assert returned == [newer["id"]]
    assert body["items"][0]["title"] == "Travel policy" and body["items"][0]["owner_name"]
    cursor = body["next_cursor"]
    decoded = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)).decode()
    assert decoded.endswith("|" + returned[-1])
