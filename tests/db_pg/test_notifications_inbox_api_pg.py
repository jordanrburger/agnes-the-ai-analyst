from __future__ import annotations

import hashlib
import uuid

import pytest

from app.auth.jwt import create_access_token

_BASE = "/api/notifications"


def _db_ms() -> int:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return int(conn.execute(sa.text("SELECT floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint")).scalar())


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pat(user_id: str, email: str, *, surface: str = "all", typ: str = "pat", agent_id: str | None = None) -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    token = create_access_token(
        user_id=user_id,
        email=email,
        token_id=token_id,
        typ=typ,
        extra_claims={"agent_id": agent_id} if agent_id else None,
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        **({"agent_id": agent_id} if agent_id else {"surface": surface}),
    )
    return token


@pytest.fixture
def env(state_backend, seeded_app_both):
    from src.repositories import notifications_inbox_repo, users_repo

    analyst = users_repo().get_by_email("analyst@test.com")
    admin = users_repo().get_by_email("admin@test.com")
    repo = notifications_inbox_repo()
    return {
        "c": seeded_app_both["client"],
        "repo": repo,
        "analyst": analyst,
        "admin": admin,
        "analyst_h": _h(seeded_app_both["analyst_token"]),
        "admin_h": _h(seeded_app_both["admin_token"]),
    }


def _seed(env, user, n=1, prefix="k"):
    for i in range(n):
        env["repo"].add(user_id=user["id"], kind="artifact_mention", title=f"Item {i}", event_key=f"{prefix}{i}")


@pytest.mark.pg_only
def test_list_returns_only_the_callers_items_with_a_reason(env):
    _seed(env, env["analyst"], 2)
    _seed(env, env["admin"], 1, prefix="adm")
    resp = env["c"].get(_BASE, headers=env["analyst_h"])
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["items"]) == 2 and body["next_cursor"] is None
    item = body["items"][0]
    assert item["reason"] == "You were mentioned"
    assert set(item) == {
        "id",
        "kind",
        "title",
        "body",
        "url",
        "frame_url",
        "reason",
        "target_type",
        "target_id",
        "created_at",
        "read_at",
        "resolved_at",
        "resolution",
        "resolved_by_you",
        "needs_you",
        "deadline",
    }


@pytest.mark.pg_only
def test_pagination_walks_every_item_once(env):
    _seed(env, env["analyst"], 5)
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 2, **({"before": cursor} if cursor else {})}
        body = env["c"].get(_BASE, params=params, headers=env["analyst_h"]).json()
        seen += [i["id"] for i in body["items"]]
        cursor = body["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 5 and len(set(seen)) == 5


@pytest.mark.pg_only
def test_limit_is_capped_and_a_bad_cursor_is_refused(env):
    assert env["c"].get(_BASE, params={"limit": 201}, headers=env["analyst_h"]).status_code == 422
    assert env["c"].get(_BASE, params={"before": "%%%"}, headers=env["analyst_h"]).status_code == 400


@pytest.mark.pg_only
def test_unread_count_mark_read_and_read_all(env):
    _seed(env, env["analyst"], 3)
    c, h = env["c"], env["analyst_h"]
    assert c.get(f"{_BASE}/unread-count", headers=h).json()["count"] == 3
    first = c.get(_BASE, headers=h).json()["items"][0]["id"]
    assert c.post(f"{_BASE}/{first}/read", headers=h).json() == {"id": first, "read": True}
    assert c.post(f"{_BASE}/{first}/read", headers=h).status_code == 200
    assert c.get(f"{_BASE}/unread-count", headers=h).json()["count"] == 2
    assert [i["id"] for i in c.get(_BASE, params={"unread": "true"}, headers=h).json()["items"]].count(first) == 0
    assert c.post(f"{_BASE}/read-all", headers=h).json() == {"marked": 2}
    assert c.get(f"{_BASE}/unread-count", headers=h).json()["count"] == 0


@pytest.mark.pg_only
def test_another_users_item_is_404(env):
    _seed(env, env["admin"], 1)
    other = env["repo"].list_for_user(env["admin"]["id"])[0]["id"]
    resp = env["c"].post(f"{_BASE}/{other}/read", headers=env["analyst_h"])
    assert resp.status_code == 404
    assert env["repo"].unread_count(env["admin"]["id"]) == 1


@pytest.mark.pg_only
def test_a_user_pat_of_either_surface_is_allowed(env):
    _seed(env, env["analyst"], 1)
    for surface in ("all", "stack"):
        token = _pat(env["analyst"]["id"], env["analyst"]["email"], surface=surface)
        resp = env["c"].get(_BASE, headers=_h(token))
        assert resp.status_code == 200, (surface, resp.text)
        assert len(resp.json()["items"]) == 1


@pytest.mark.pg_only
def test_an_agent_pat_is_refused(env):
    from src.repositories import agents_repo

    agent = agents_repo().get_or_create_default(env["analyst"]["id"])
    token = _pat(env["analyst"]["id"], env["analyst"]["email"], typ="agent_pat", agent_id=agent["id"])
    for call in (
        lambda: env["c"].get(_BASE, headers=_h(token)),
        lambda: env["c"].get(f"{_BASE}/unread-count", headers=_h(token)),
        lambda: env["c"].post(f"{_BASE}/read-all", headers=_h(token)),
    ):
        assert call().status_code in (401, 403)


@pytest.mark.pg_only
def test_a_restricted_agent_principal_is_refused(env):
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal.__new__(AgentPrincipal)
    app = env["c"].app
    app.dependency_overrides[get_current_user] = lambda: principal
    try:
        assert env["c"].get(_BASE).status_code == 403
        assert env["c"].post(f"{_BASE}/read-all").status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.pg_only
def test_unauthenticated_is_401(env):
    assert env["c"].get(_BASE).status_code == 401


def test_the_duckdb_backend_answers_a_typed_501(state_backend, seeded_app_both):
    if state_backend != "duckdb":
        pytest.skip("DuckDB-only contract")
    c = seeded_app_both["client"]
    h = _h(seeded_app_both["analyst_token"])
    for resp in (
        c.get(_BASE, headers=h),
        c.get(f"{_BASE}/unread-count", headers=h),
        c.post(f"{_BASE}/read-all", headers=h),
        c.post(f"{_BASE}/x/read", headers=h),
    ):
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"


@pytest.mark.pg_only
def test_read_all_ignores_a_skewed_application_clock(env, monkeypatch):
    from datetime import UTC, datetime, timedelta

    import app.api.notifications_inbox as mod

    class _BehindClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(UTC) - timedelta(hours=1)

    monkeypatch.setattr(mod, "datetime", _BehindClock)
    _seed(env, env["analyst"], 2)
    assert env["c"].post(f"{_BASE}/read-all", headers=env["analyst_h"]).json() == {"marked": 2}
    assert env["repo"].unread_count(env["analyst"]["id"]) == 0


@pytest.mark.pg_only
@pytest.mark.parametrize("limit", ["0", "-1", "201", "abc"])
def test_an_out_of_range_limit_is_422(env, limit):
    assert env["c"].get(_BASE, params={"limit": limit}, headers=env["analyst_h"]).status_code == 422


def _cursor(raw: str) -> str:
    import base64

    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


@pytest.mark.pg_only
@pytest.mark.parametrize(
    "cursor",
    [
        "!!!",
        _cursor("not-a-date|x"),
        _cursor("2026-10-01T00:00:00|x"),
        _cursor("2026-10-01T00:00:00+00:00|"),
        "%ff%fe",
        "A" * 5000,
    ],
)
def test_a_malformed_cursor_is_400(env, cursor):
    resp = env["c"].get(_BASE, params={"before": cursor}, headers=env["analyst_h"])
    assert resp.status_code == 400, resp.text


@pytest.mark.pg_only
def test_a_cursor_built_from_another_users_item_never_returns_their_rows(env):
    _seed(env, env["admin"], 3, prefix="adm")
    _seed(env, env["analyst"], 2)
    other = env["repo"].list_for_user(env["admin"]["id"])[0]
    stamp = (other["created_at"]).isoformat()
    resp = env["c"].get(_BASE, params={"before": _cursor(f"{stamp}|{other['id']}")}, headers=env["analyst_h"])
    assert resp.status_code == 200
    admin_ids = {r["id"] for r in env["repo"].list_for_user(env["admin"]["id"])}
    assert not admin_ids & {i["id"] for i in resp.json()["items"]}


@pytest.mark.pg_only
def test_lookalike_ids_never_reach_another_users_item(env):
    _seed(env, env["admin"], 1)
    other = env["repo"].list_for_user(env["admin"]["id"])[0]["id"]
    for variant in (other, other + " ", other + "%20", other.upper(), " " + other, other + "%09"):
        resp = env["c"].post(f"{_BASE}/{variant}/read", headers=env["analyst_h"])
        assert resp.status_code == 404, (variant, resp.status_code)
    assert env["repo"].unread_count(env["admin"]["id"]) == 1


@pytest.mark.pg_only
def test_the_scheduler_token_is_refused(env, monkeypatch):
    secret = "s" * 48
    monkeypatch.setenv("SCHEDULER_API_TOKEN", secret)
    for resp in (
        env["c"].get(_BASE, headers=_h(secret)),
        env["c"].get(f"{_BASE}/unread-count", headers=_h(secret)),
        env["c"].post(f"{_BASE}/read-all", headers=_h(secret)),
    ):
        assert resp.status_code in (401, 403), resp.text


@pytest.mark.pg_only
def test_a_storage_api_token_credential_is_refused(env):
    from app.auth.dependencies import get_current_user

    app = env["c"].app
    app.dependency_overrides[get_current_user] = lambda: dict(env["analyst"])
    try:
        resp = env["c"].get(_BASE, headers={"X-StorageApi-Token": "kbc-token"})
        assert resp.status_code == 403
        assert env["c"].post(f"{_BASE}/read-all", headers={"X-StorageApi-Token": "kbc-token"}).status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.pg_only
def test_a_stack_surface_connector_token_is_allowed(env):
    token = _pat(env["analyst"]["id"], env["analyst"]["email"], surface="stack")
    assert env["c"].post(f"{_BASE}/read-all", headers=_h(token)).status_code == 200
    assert env["c"].get(f"{_BASE}/unread-count", headers=_h(token)).status_code == 200


@pytest.mark.pg_only
def test_a_handled_item_is_listed_with_resolved_at_and_not_counted_unread(env):
    _seed(env, env["analyst"], 2)
    c, h = env["c"], env["analyst_h"]
    env["repo"].resolve("k0")
    items = {i["title"]: i for i in c.get(_BASE, headers=h).json()["items"]}
    assert items["Item 0"]["resolved_at"] is not None and items["Item 0"]["read_at"] is None
    assert items["Item 1"]["resolved_at"] is None
    assert c.get(f"{_BASE}/unread-count", headers=h).json()["count"] == 1
    assert [i["title"] for i in c.get(_BASE, params={"unread": "true"}, headers=h).json()["items"]] == ["Item 1"]


def _add(env, user, kind, key, **kw):
    env["repo"].add(user_id=user["id"], kind=kind, title=key, event_key=key, **kw)


@pytest.mark.pg_only
def test_work_waiting_on_you_is_its_own_section_and_stays_there_once_read(env):
    c, h = env["c"], env["analyst_h"]
    _add(env, env["analyst"], "artifact_access_request", "request")
    _add(env, env["analyst"], "artifact_mention", "mention")
    _add(env, env["analyst"], "artifact_access_request", "decided")
    env["repo"].resolve("decided")

    def titles(section):
        return [i["title"] for i in c.get(_BASE, params={"section": section}, headers=h).json()["items"]]

    assert titles("needs_you") == ["request"]
    assert sorted(titles("updates")) == ["decided", "mention"]
    items = {i["title"]: i for i in c.get(_BASE, headers=h).json()["items"]}
    assert items["request"]["needs_you"] is True
    assert items["mention"]["needs_you"] is False and items["decided"]["needs_you"] is False
    request_id = items["request"]["id"]
    c.post(f"{_BASE}/{request_id}/read", headers=h)
    assert titles("needs_you") == ["request"]


@pytest.mark.pg_only
def test_the_bell_counts_say_what_waits_on_you_and_what_is_new(env):
    c, h = env["c"], env["analyst_h"]
    _add(env, env["analyst"], "artifact_access_request", "r1")
    _add(env, env["analyst"], "admin_queue", "q1")
    _add(env, env["analyst"], "artifact_mention", "m1")
    before = _db_ms()
    counts = c.get(f"{_BASE}/unread-count", headers=h).json()
    after = _db_ms()
    first = counts.pop("needs_you_new_as_of")
    assert isinstance(first, int) and before <= first <= after
    assert counts == {
        "count": 3,
        "needs_you": 2,
        "needs_you_new": 2,
        "needs_you_badge": 2,
        "updates_unread": 1,
        "agents_need_you": 0,
    }
    assert c.post(f"{_BASE}/seen", headers=h).status_code == 204
    counts = c.get(f"{_BASE}/unread-count", headers=h).json()
    assert counts.pop("needs_you_new_as_of") >= first
    assert counts == {
        "count": 3,
        "needs_you": 2,
        "needs_you_new": 0,
        "needs_you_badge": 0,
        "updates_unread": 1,
        "agents_need_you": 0,
    }


@pytest.mark.pg_only
@pytest.mark.parametrize("switch", ["home_dashboard", "agents_inbox_next"])
def test_home_or_the_agents_inbox_gets_the_agent_count_and_only_cached_admin_checks(env, monkeypatch, switch):
    from app import switches
    from app.services import admin_dashboard

    real = switches.switch_value
    gates = {"home_dashboard", "agents_inbox_next"}
    monkeypatch.setattr(switches, "switch_value", lambda name: name == switch or (name not in gates and real(name)))
    monkeypatch.setattr(admin_dashboard, "_cache_value", None)
    monkeypatch.setattr(admin_dashboard, "resolve_needs_fixing", lambda **_: pytest.fail("poll ran the checks"))
    c, h = env["c"], env["analyst_h"]
    body = c.get(f"{_BASE}/unread-count", headers=h).json()
    assert body["agents_need_you"] == 0 and "admin_signals" not in body


@pytest.mark.pg_only
def test_marking_the_inbox_seen_does_not_read_anything(env):
    c, h = env["c"], env["analyst_h"]
    _add(env, env["analyst"], "artifact_access_request", "r1")
    c.post(f"{_BASE}/seen", headers=h)
    item = c.get(_BASE, headers=h).json()["items"][0]
    assert item["read_at"] is None and item["needs_you"] is True
    assert c.get(f"{_BASE}/unread-count", headers=h).json()["count"] == 1


@pytest.mark.pg_only
def test_an_item_that_arrives_after_the_inbox_was_seen_is_new(env):
    c, h = env["c"], env["analyst_h"]
    _add(env, env["analyst"], "artifact_access_request", "r1")
    c.post(f"{_BASE}/seen", headers=h)
    _add(env, env["analyst"], "artifact_access_request", "r2")
    counts = c.get(f"{_BASE}/unread-count", headers=h).json()
    assert counts["needs_you"] == 2 and counts["needs_you_new"] == 1


@pytest.mark.pg_only
def test_a_rearmed_item_is_new_again_after_the_inbox_was_seen(env):
    c, h = env["c"], env["analyst_h"]
    _add(env, env["analyst"], "artifact_access_request", "r1")
    c.post(f"{_BASE}/seen", headers=h)
    env["repo"].resolve("r1", "Done")
    env["repo"].upsert_rolling(
        user_id=env["analyst"]["id"], kind="artifact_access_request", title="r1", event_key="r1", rearm=True
    )
    assert c.get(f"{_BASE}/unread-count", headers=h).json()["needs_you_new"] == 1


@pytest.mark.pg_only
def test_seen_is_per_user_and_read_all_keeps_working(env):
    c = env["c"]
    _add(env, env["analyst"], "artifact_access_request", "r1")
    _add(env, env["admin"], "artifact_access_request", "a1")
    c.post(f"{_BASE}/seen", headers=env["analyst_h"])
    assert c.get(f"{_BASE}/unread-count", headers=env["admin_h"]).json()["needs_you_new"] == 1
    assert c.post(f"{_BASE}/read-all", params={"section": "needs_you"}, headers=env["admin_h"]).json() == {"marked": 1}
    assert c.get(f"{_BASE}/unread-count", headers=env["admin_h"]).json()["count"] == 0


@pytest.mark.pg_only
def test_seen_needs_a_signed_in_caller(env):
    assert env["c"].post(f"{_BASE}/seen").status_code == 401


@pytest.mark.pg_only
def test_your_own_decision_reads_by_you_and_everyone_elses_keeps_the_name(env):
    c = env["c"]
    for user in (env["analyst"], env["admin"]):
        env["repo"].add(
            user_id=user["id"],
            kind="admin_queue",
            title="Q3 churn",
            event_key=f"admin_queue:x:{user['id']}",
            target_type="admin_queue",
            target_id="x",
        )
    env["repo"].resolve_target(
        "admin_queue", "admin_queue", "x", "Approved by Dana Novak", by_user_id=env["admin"]["id"]
    )
    mine = c.get(_BASE, headers=env["admin_h"]).json()["items"][0]
    theirs = c.get(_BASE, headers=env["analyst_h"]).json()["items"][0]
    assert mine["resolution"] == "Approved by you" and mine["resolved_by_you"] is True
    assert theirs["resolution"] == "Approved by Dana Novak" and theirs["resolved_by_you"] is False


@pytest.mark.pg_only
def test_a_resolution_with_no_actor_is_left_alone_for_the_resolver(env):
    c = env["c"]
    _add(env, env["admin"], "admin_queue", "k1")
    env["repo"].resolve("k1", "Deleted", env["admin"]["id"])
    item = c.get(_BASE, headers=env["admin_h"]).json()["items"][0]
    assert item["resolution"] == "Deleted" and item["resolved_by_you"] is True


@pytest.mark.pg_only
def test_a_rearmed_row_forgets_who_resolved_it(env):
    _add(env, env["analyst"], "artifact_access_request", "r1")
    env["repo"].resolve("r1", "Approved by Dana", env["analyst"]["id"])
    env["repo"].upsert_rolling(
        user_id=env["analyst"]["id"], kind="artifact_access_request", title="r1", event_key="r1", rearm=True
    )
    item = env["c"].get(_BASE, headers=env["analyst_h"]).json()["items"][0]
    assert item["resolution"] is None and item["resolved_by_you"] is False


@pytest.mark.pg_only
def test_marking_updates_read_leaves_new_work_alone(env):
    c, h = env["c"], env["analyst_h"]
    _add(env, env["analyst"], "artifact_access_request", "r1")
    _add(env, env["analyst"], "artifact_mention", "m1")
    assert c.post(f"{_BASE}/read-all", params={"section": "updates"}, headers=h).json() == {"marked": 1}
    counts = c.get(f"{_BASE}/unread-count", headers=h).json()
    assert counts["needs_you_new"] == 1 and counts["updates_unread"] == 0


@pytest.mark.pg_only
def test_an_unknown_section_is_refused(env):
    c, h = env["c"], env["analyst_h"]
    assert c.get(_BASE, params={"section": "inbox"}, headers=h).status_code == 422
    assert c.post(f"{_BASE}/read-all", params={"section": "inbox"}, headers=h).status_code == 422


def _id(env, user, key):
    return next(r["id"] for r in env["repo"].list_for_user(user["id"]) if r["event_key"] == key)


@pytest.mark.pg_only
def test_an_item_can_be_marked_unread_again_and_only_by_its_owner(env):
    _add(env, env["analyst"], "artifact_mention", "mention")
    c, h = env["c"], env["analyst_h"]
    nid = _id(env, env["analyst"], "mention")
    c.post(f"{_BASE}/{nid}/read", headers=h)
    assert c.post(f"{_BASE}/{nid}/unread", headers=h).json() == {"id": nid, "read": False}
    assert c.post(f"{_BASE}/{nid}/unread", headers=h).status_code == 200
    assert c.get(f"{_BASE}/unread-count", headers=h).json()["count"] == 1
    assert c.post(f"{_BASE}/{nid}/unread", headers=env["admin_h"]).status_code == 404
    assert c.post(f"{_BASE}/nope/unread", headers=h).status_code == 404


@pytest.mark.pg_only
def test_an_update_or_handled_item_can_be_deleted_but_work_waiting_on_you_cannot(env):
    c, h = env["c"], env["analyst_h"]
    _add(env, env["analyst"], "artifact_mention", "mention")
    _add(env, env["analyst"], "artifact_access_request", "request")
    _add(env, env["analyst"], "artifact_access_request", "decided")
    env["repo"].resolve("decided")
    mention, request, decided = (_id(env, env["analyst"], k) for k in ("mention", "request", "decided"))

    refused = c.delete(f"{_BASE}/{request}", headers=h)
    assert refused.status_code == 409
    assert "still needs you" in refused.json()["detail"]
    deleted = c.delete(f"{_BASE}/{mention}", headers=h)
    assert deleted.status_code == 204 and deleted.content == b""
    assert c.delete(f"{_BASE}/{decided}", headers=h).status_code == 204
    assert c.delete(f"{_BASE}/{mention}", headers=h).status_code == 404
    assert [i["id"] for i in c.get(_BASE, headers=h).json()["items"]] == [request]


@pytest.mark.pg_only
def test_another_users_item_cannot_be_deleted(env):
    _add(env, env["admin"], "artifact_mention", "mention")
    other = _id(env, env["admin"], "mention")
    assert env["c"].delete(f"{_BASE}/{other}", headers=env["analyst_h"]).status_code == 404
    assert len(env["repo"].list_for_user(env["admin"]["id"])) == 1


@pytest.mark.pg_only
def test_delete_read_updates_keeps_unread_updates_and_work_waiting_on_you(env):
    c, h = env["c"], env["analyst_h"]
    _add(env, env["analyst"], "artifact_mention", "read_update")
    _add(env, env["analyst"], "artifact_mention", "unread_update")
    _add(env, env["analyst"], "artifact_access_request", "request")
    _add(env, env["admin"], "artifact_mention", "someone_elses")
    c.post(f"{_BASE}/{_id(env, env['analyst'], 'read_update')}/read", headers=h)
    c.post(f"{_BASE}/{_id(env, env['analyst'], 'request')}/read", headers=h)
    env["repo"].mark_all_read(env["admin"]["id"])

    assert c.delete(_BASE, params={"section": "updates", "read": "true"}, headers=h).json() == {"deleted": 1}
    titles = sorted(i["title"] for i in c.get(_BASE, headers=h).json()["items"])
    assert titles == ["request", "unread_update"]
    assert len(env["repo"].list_for_user(env["admin"]["id"])) == 1


@pytest.mark.pg_only
@pytest.mark.parametrize(
    "params",
    [{"section": "updates"}, {"read": "true"}, {"section": "needs_you", "read": "true"}],
)
def test_bulk_delete_needs_the_updates_section_and_read(env, params):
    assert env["c"].delete(_BASE, params=params, headers=env["analyst_h"]).status_code == 422


@pytest.mark.pg_only
def test_bulk_delete_refuses_read_false(env):
    resp = env["c"].delete(_BASE, params={"section": "updates", "read": "false"}, headers=env["analyst_h"])
    assert resp.status_code == 400


def _expired_id(env, key: str) -> str:
    import sqlalchemy as sa

    with env["repo"].engine.connect() as conn:
        return conn.execute(sa.text("SELECT id FROM notifications WHERE event_key = :k"), {"k": key}).scalar_one()


@pytest.mark.pg_only
def test_one_item_is_read_by_id_by_its_owner_only(env):
    from datetime import UTC, datetime, timedelta

    deadline = datetime.now(UTC) + timedelta(minutes=10)
    env["repo"].add(
        user_id=env["analyst"]["id"], kind="agent_question", title="Mine", event_key="one", expires_at=deadline
    )
    [listed] = env["c"].get(_BASE, headers=env["analyst_h"]).json()["items"]
    got = env["c"].get(f"{_BASE}/{listed['id']}", headers=env["analyst_h"])
    assert got.status_code == 200 and got.json() == listed
    assert datetime.fromisoformat(got.json()["deadline"]) == deadline
    assert env["c"].get(f"{_BASE}/{listed['id']}", headers=env["admin_h"]).status_code == 404
    assert env["c"].get(f"{_BASE}/missing", headers=env["analyst_h"]).status_code == 404
    env["repo"].add(
        user_id=env["analyst"]["id"],
        kind="agent_question",
        title="Expired",
        event_key="two",
        expires_at=datetime.now(UTC) - timedelta(minutes=1),
    )
    expired = _expired_id(env, "two")
    assert env["c"].get(f"{_BASE}/{expired}", headers=env["analyst_h"]).status_code == 404


@pytest.mark.pg_only
def test_a_monitoring_item_the_caller_can_no_longer_read_shows_no_stored_text(env):
    env["repo"].add(
        user_id=env["analyst"]["id"],
        kind="monitoring_finding",
        title="Secret revenue needs attention",
        body="Secret finding",
        event_key="finding",
        target_type="monitoring_finding",
        target_id="no-such-finding",
    )
    [listed] = env["repo"].list_for_user(env["analyst"]["id"])
    got = env["c"].get(f"{_BASE}/{listed['id']}", headers=env["analyst_h"])
    assert got.status_code == 200 and "Secret" not in got.text
    assert got.json()["title"] == "A number needs attention" and got.json()["body"] is None


@pytest.mark.pg_only
def test_the_badge_leaves_out_only_the_row_that_sums_up_a_queue(env):
    import sqlalchemy as sa

    from app.services.admin_queue_notify import ROLLED_UP_QUEUE_KEYS

    queue = sorted(ROLLED_UP_QUEUE_KEYS)[0]
    roll_up = {"kind": "admin_queue", "title": "T", "event_key": f"admin_queue:{queue}", "target_type": queue}

    def counts() -> dict:
        return env["c"].get(f"{_BASE}/unread-count", headers=env["admin_h"]).json()

    env["repo"].upsert_rolling(user_id=env["admin"]["id"], rearm=True, **roll_up)
    with env["repo"].engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO admin_queue_notification_state (queue_key, last_count) VALUES (:q, 648)"), {"q": queue}
        )
    _add(env, env["admin"], "artifact_access_request", "mine")
    _add(
        env,
        env["admin"],
        "admin_queue",
        "admin_queue:agent_share_requests:r1",
        target_type="agent_share_requests",
        target_id="r1",
    )
    first = counts()
    assert (first["needs_you"], first["needs_you_new"], first["needs_you_badge"]) == (650, 3, 2)

    assert env["c"].post(f"{_BASE}/seen", headers=env["admin_h"]).status_code == 204
    env["repo"].upsert_rolling(user_id=env["admin"]["id"], rearm=True, **roll_up)
    again = counts()
    assert (again["needs_you"], again["needs_you_new"], again["needs_you_badge"]) == (650, 1, 0)
