from __future__ import annotations

import dataclasses
from urllib.parse import unquote

import pytest

from app.web.spa import build_spa_router, load_spa_routes
from tests.conftest import _seed_users_and_mint_tokens

_ROUTES = load_spa_routes()
_ROLES = ("admin", "km_admin", "analyst", "viewer", "anonymous")


@pytest.fixture(scope="module")
def _forced_spa_app(tmp_path_factory):
    import app.main as main_module

    data_dir = tmp_path_factory.mktemp("spa_role_parity")
    (data_dir / "extracts").mkdir()
    (data_dir / "analytics").mkdir()
    (data_dir / "state").mkdir()

    mp = pytest.MonkeyPatch()
    mp.setenv("DATA_DIR", str(data_dir))
    mp.setenv("SESSION_DATA_DIR", str(data_dir / "user_sessions"))
    mp.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    forced_routes = [dataclasses.replace(route, spa=True) for route in _ROUTES]
    mp.setattr(main_module, "spa_router", build_spa_router(forced_routes))

    app = main_module.create_app()
    seeded = _seed_users_and_mint_tokens(app)

    yield seeded

    mp.undo()


def _headers(seeded: dict, role: str) -> dict:
    if role == "anonymous":
        return {}
    return {"Authorization": f"Bearer {seeded[f'{role}_token']}"}


_STORE_EXAMPLES = next(r for r in _ROUTES if r.path == "/store/examples")


@pytest.mark.parametrize("role", _ROLES)
def test_store_examples_serves_the_shell_to_every_signed_in_role(_forced_spa_app, role):
    client = _forced_spa_app["client"]
    resp = client.get(_STORE_EXAMPLES.path, headers=_headers(_forced_spa_app, role), follow_redirects=False)
    if role == "anonymous":
        assert resp.status_code == 302, resp.status_code
        assert unquote(resp.headers["location"]).startswith("/login"), resp.headers["location"]
        return
    assert resp.status_code == 200, resp.text
    assert 'id="agnes-spa"' in resp.text


_FIRST_TIME_SETUP = next(r for r in _ROUTES if r.path == "/first-time-setup")


@pytest.mark.parametrize("scheduler_user", [False, True], ids=["empty", "scheduler-only"])
def test_first_time_setup_serves_the_wizard_on_an_empty_instance(
    _forced_spa_app, scheduler_user, tmp_path, monkeypatch
):
    from app.auth.scheduler_token import ensure_scheduler_user
    from src.db import close_system_db

    for sub in ("state", "analytics", "extracts"):
        (tmp_path / sub).mkdir()
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    close_system_db()
    try:
        if scheduler_user:
            ensure_scheduler_user()
        client = _forced_spa_app["client"]
        spa_resp = client.get(_FIRST_TIME_SETUP.path, follow_redirects=False)
    finally:
        close_system_db()

    assert spa_resp.status_code == 200, spa_resp.headers.get("location")
    assert 'id="agnes-spa"' in spa_resp.text
