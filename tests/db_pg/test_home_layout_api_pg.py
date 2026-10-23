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


def test_404_while_switch_off(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("home_layouts is Postgres-only (A3 ratchet)")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    assert c.get("/api/me/home/layout", headers=tok).status_code == 404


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
    "layout,status",
    [({"version": True}, 422), ({"version": 1, "x": "a" * 17000}, 413)],
)
def test_validation(ctx, layout, status):
    c, admin, _b = ctx
    assert c.put("/api/me/home/layout", json={"layout": layout}, headers=admin).status_code == status
    assert c.put("/api/me/home/layout", json={"layout": [1]}, headers=admin).status_code == 422


def test_shape_validation(ctx):
    c, admin, _b = ctx
    r = c.put("/api/me/home/layout", json={"layout": {"version": 1, "sections": ["needs"]}}, headers=admin)
    assert r.status_code == 422 and r.json()["detail"]["error"] == "invalid_layout"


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
    assert c.put(url, json={"layout": {"version": 1, "order": ["new"]}}, headers=admin).status_code == 200


def test_stale_base_after_reset_is_refused(ctx):
    c, admin, _b = ctx
    url = "/api/me/home/layout"
    base = c.put(url, json={"layout": {"version": 1, "order": ["needs"]}}, headers=admin).json()["updated_at"]
    assert c.delete(url, headers=admin).status_code == 204
    stale = c.put(url, json={"layout": {"version": 1, "order": ["tasks"]}, "if_updated_at": base}, headers=admin)
    assert stale.status_code == 409 and stale.json()["detail"]["error"] == "layout_conflict"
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
