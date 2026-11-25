from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.test_mcp_oauth_handshake import _authorize_and_mint, _refresh, _register_client


@pytest.fixture
def oauth_app(tmp_path, monkeypatch, pg_engine):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    return build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)


def _enforce(tmp_path):
    from app.instance_config import reset_cache

    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "instance.yaml").write_text("mcp:\n  refresh_reuse_ends_grant: true\n")
    reset_cache()


def _rotate_once(client, admin_token):
    reg = _register_client(client, auth_method="none")
    first = _authorize_and_mint(client, admin_token, reg)
    r = _refresh(client, reg, first["refresh_token"])
    assert r.status_code == 200, r.text
    return reg, first, r.json()


def _age_rotations(seconds: int) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE oauth_refresh_tokens SET rotated_at = rotated_at - make_interval(secs => :s) "
                "WHERE rotated_at IS NOT NULL"
            ),
            {"s": seconds},
        )


def _access_works(client, access_token) -> bool:
    return client.get("/api/me/profile", headers={"Authorization": f"Bearer {access_token}"}).status_code == 200


def _reuse_events() -> list[dict]:
    from src.repositories import audit_repo

    return audit_repo().query(action="mcp_oauth.refresh_reuse", limit=10)[0]


def test_reusing_a_rotated_out_refresh_token_ends_the_grant(oauth_app, tmp_path):
    client, admin_token = oauth_app
    _enforce(tmp_path)
    reg, first, second = _rotate_once(client, admin_token)
    other_reg = _register_client(client, auth_method="none")
    other = _authorize_and_mint(client, admin_token, other_reg)
    _age_rotations(300)

    r = _refresh(client, reg, first["refresh_token"])

    assert r.status_code == 400, r.text
    assert r.json()["error"] == "invalid_grant"
    assert not _access_works(client, second["access_token"])
    assert _refresh(client, reg, second["refresh_token"]).status_code == 400
    assert _access_works(client, other["access_token"])
    assert _refresh(client, other_reg, other["refresh_token"]).status_code == 200
    events = _reuse_events()
    assert len(events) == 1
    assert events[0]["params"]["grant_ended"] is True


def test_a_retry_right_after_rotation_keeps_the_grant(oauth_app, tmp_path):
    client, admin_token = oauth_app
    _enforce(tmp_path)
    reg, first, second = _rotate_once(client, admin_token)

    r = _refresh(client, reg, first["refresh_token"])

    assert r.status_code == 400, r.text
    assert _access_works(client, second["access_token"])
    assert _refresh(client, reg, second["refresh_token"]).status_code == 200
    assert _reuse_events() == []


def test_a_token_that_died_with_its_grant_does_not_end_the_next_grant(oauth_app, tmp_path):
    client, admin_token = oauth_app
    _enforce(tmp_path)
    reg, first, second = _rotate_once(client, admin_token)
    r = client.post(
        "/api/mcp/http/revoke",
        data={"token": second["refresh_token"], "token_type_hint": "refresh_token", "client_id": reg["client_id"]},
    )
    assert r.status_code == 200, r.text
    third = _authorize_and_mint(client, admin_token, reg)
    _age_rotations(300)

    for dead in (second["refresh_token"], first["refresh_token"]):
        assert _refresh(client, reg, dead).status_code == 400

    assert _access_works(client, third["access_token"])
    assert _refresh(client, reg, third["refresh_token"]).status_code == 200


def test_reuse_is_only_recorded_while_the_setting_is_off(oauth_app):
    client, admin_token = oauth_app
    reg, first, second = _rotate_once(client, admin_token)
    _age_rotations(300)

    r = _refresh(client, reg, first["refresh_token"])

    assert r.status_code == 400, r.text
    assert _access_works(client, second["access_token"])
    assert _refresh(client, reg, second["refresh_token"]).status_code == 200
    events = _reuse_events()
    assert len(events) == 1
    assert events[0]["params"]["grant_ended"] is False
