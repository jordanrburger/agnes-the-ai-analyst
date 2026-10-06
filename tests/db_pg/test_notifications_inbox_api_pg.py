from __future__ import annotations

import hashlib
import uuid

import pytest

from app.auth.jwt import create_access_token

_BASE = "/api/notifications"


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
    if state_backend != "pg":
        pytest.skip("The notification inbox is Postgres-only (A3 ratchet)")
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
        "reason",
        "target_type",
        "target_id",
        "created_at",
        "read_at",
    }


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


def test_limit_is_capped_and_a_bad_cursor_is_refused(env):
    assert env["c"].get(_BASE, params={"limit": 201}, headers=env["analyst_h"]).status_code == 422
    assert env["c"].get(_BASE, params={"before": "%%%"}, headers=env["analyst_h"]).status_code == 400


def test_unread_count_mark_read_and_read_all(env):
    _seed(env, env["analyst"], 3)
    c, h = env["c"], env["analyst_h"]
    assert c.get(f"{_BASE}/unread-count", headers=h).json() == {"count": 3}
    first = c.get(_BASE, headers=h).json()["items"][0]["id"]
    assert c.post(f"{_BASE}/{first}/read", headers=h).json() == {"id": first, "read": True}
    assert c.post(f"{_BASE}/{first}/read", headers=h).status_code == 200
    assert c.get(f"{_BASE}/unread-count", headers=h).json() == {"count": 2}
    assert [i["id"] for i in c.get(_BASE, params={"unread": "true"}, headers=h).json()["items"]].count(first) == 0
    assert c.post(f"{_BASE}/read-all", headers=h).json() == {"marked": 2}
    assert c.get(f"{_BASE}/unread-count", headers=h).json() == {"count": 0}


def test_another_users_item_is_404(env):
    _seed(env, env["admin"], 1)
    other = env["repo"].list_for_user(env["admin"]["id"])[0]["id"]
    resp = env["c"].post(f"{_BASE}/{other}/read", headers=env["analyst_h"])
    assert resp.status_code == 404
    assert env["repo"].unread_count(env["admin"]["id"]) == 1


def test_a_user_pat_of_either_surface_is_allowed(env):
    _seed(env, env["analyst"], 1)
    for surface in ("all", "stack"):
        token = _pat(env["analyst"]["id"], env["analyst"]["email"], surface=surface)
        resp = env["c"].get(_BASE, headers=_h(token))
        assert resp.status_code == 200, (surface, resp.text)
        assert len(resp.json()["items"]) == 1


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
