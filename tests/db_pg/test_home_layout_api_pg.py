from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def home_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: name == "home_dashboard" or real(name))


@pytest.fixture
def ctx(state_backend, seeded_app_both, home_on):
    if state_backend != "pg":
        pytest.skip("home_layouts is Postgres-only (A3 ratchet)")
    return seeded_app_both["client"], _auth(seeded_app_both["admin_token"]), _auth(seeded_app_both["analyst_token"])


def test_roundtrip_per_user_and_reset(ctx):
    c, admin, analyst = ctx
    assert c.get("/api/me/home/layout", headers=admin).json() == {"layout": None, "updated_at": None}
    layout = {"version": 1, "order": ["day", "numbers"], "hidden": ["reports"]}
    r = c.put("/api/me/home/layout", json={"layout": layout}, headers=admin)
    assert r.status_code == 200 and r.json()["layout"] == layout and r.json()["updated_at"]
    layout2 = {"version": 2, "order": ["numbers"]}
    assert c.put("/api/me/home/layout", json={"layout": layout2}, headers=admin).json()["layout"] == layout2
    assert c.get("/api/me/home/layout", headers=admin).json()["layout"] == layout2
    assert c.get("/api/me/home/layout", headers=analyst).json()["layout"] is None
    assert c.delete("/api/me/home/layout", headers=admin).status_code == 204
    assert c.delete("/api/me/home/layout", headers=admin).status_code == 204
    assert c.get("/api/me/home/layout", headers=admin).json()["layout"] is None


@pytest.mark.parametrize(
    "layout,status,error",
    [
        pytest.param({"version": True}, 422, None, id="version-not-an-integer"),
        pytest.param({"version": 1, "x": "a" * 17000}, 413, None, id="too-large"),
        pytest.param([1], 422, None, id="not-an-object"),
        pytest.param({"version": 1, "sections": ["needs"]}, 422, "invalid_layout", id="sections-not-allowed"),
    ],
)
def test_validation(ctx, layout, status, error):
    c, admin, _b = ctx
    r = c.put("/api/me/home/layout", json={"layout": layout}, headers=admin)
    assert r.status_code == status
    if error:
        assert r.json()["detail"]["error"] == error


def test_stale_base_is_refused(ctx):
    c, admin, _b = ctx
    url = "/api/me/home/layout"
    assert c.put(url, json={"layout": {"version": 1}, "if_updated_at": None}, headers=admin).status_code == 200
    first = c.get(url, headers=admin).json()["updated_at"]
    assert c.put(url, json={"layout": {"version": 1}, "if_updated_at": None}, headers=admin).status_code == 409
    second = c.put(url, json={"layout": {"version": 1, "order": ["needs"]}, "if_updated_at": first}, headers=admin)
    assert second.status_code == 200
    stale = c.put(url, json={"layout": {"version": 1, "order": ["tasks"]}, "if_updated_at": first}, headers=admin)
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "layout_conflict"
    assert c.get(url, headers=admin).json()["layout"]["order"] == ["needs"]
    fresh = second.json()["updated_at"]
    assert c.put(url, json={"layout": {"version": 1}, "if_updated_at": fresh}, headers=admin).status_code == 200
    base = c.put(url, json={"layout": {"version": 1, "order": ["new"]}}, headers=admin)
    assert base.status_code == 200
    assert c.delete(url, headers=admin).status_code == 204
    reset = c.put(
        url,
        json={"layout": {"version": 1, "order": ["tasks"]}, "if_updated_at": base.json()["updated_at"]},
        headers=admin,
    )
    assert reset.status_code == 409 and reset.json()["detail"]["error"] == "layout_conflict"
    assert c.get(url, headers=admin).json()["layout"] is None


def test_agent_credentials_are_refused(ctx):
    c, admin, _b = ctx
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    principal = AgentPrincipal(
        session_id="s1", agent_id="a1", owner_user_id="admin1", owner_email="admin@test.com", intersection={}
    )
    c.app.dependency_overrides[get_current_user] = lambda: principal
    try:
        assert c.get("/api/me/home/layout", headers=admin).status_code == 403
        assert c.put("/api/me/home/layout", json={"layout": {"version": 1}}, headers=admin).status_code == 403
        assert c.delete("/api/me/home/layout", headers=admin).status_code == 403
    finally:
        c.app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize(
    "path,field,expected,analyst_status",
    [
        pytest.param("/api/admin/dashboard/signals", "zone", "needs_fixing", 403, id="admin-signals"),
        pytest.param("/api/me/connections", "sources", [], 200, id="connections"),
    ],
)
def test_home_dependencies_do_not_run_database_reads_on_the_event_loop(ctx, path, field, expected, analyst_status):
    import asyncio
    import threading

    import httpx
    import sqlalchemy as sa

    from app.services import admin_dashboard
    from src.db_pg import get_engine

    client, admin, analyst = ctx
    admin_dashboard.invalidate_cache()
    reads = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().lower().startswith("select"):
            reads.append(threading.get_ident())

    async def request():
        loop_thread = threading.get_ident()
        engine = get_engine()
        sa.event.listen(engine, "before_cursor_execute", capture)
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=client.app), base_url="http://testserver"
            ) as api:
                response = await api.get(path, headers=admin)
                refused = await api.get(path, headers=analyst)
        finally:
            sa.event.remove(engine, "before_cursor_execute", capture)
        assert response.status_code == 200, response.text
        assert response.json()[field] == expected
        assert refused.status_code == analyst_status
        assert reads
        assert loop_thread not in reads, f"{reads.count(loop_thread)} of {len(reads)} SELECTs ran on the event loop"

    asyncio.run(request())
