from __future__ import annotations

import pytest

from tests.remote._client import brief, json_or_none

pytestmark = pytest.mark.remote

ONE_YEAR_PLUS_ONE_DAY = 366


def _revoke_if_minted(admin, response) -> None:
    body = json_or_none(response)
    token_id = body.get("id") if isinstance(body, dict) else None
    if response.status_code < 300 and token_id:
        admin.delete(f"/auth/admin/tokens/{token_id}")


def test_pat_mint_refuses_a_pat_credential(analyst_a, admin, remote_config):
    response = analyst_a.post("/auth/tokens", json={"name": f"{remote_config.prefix}via-pat", "expires_in_days": 1})
    _revoke_if_minted(admin, response)
    assert response.status_code == 403, (
        f"#1292: a PAT must not mint another PAT, only an interactive session may; {brief(response)}"
    )


def test_pat_mint_refuses_more_than_one_year(analyst_a_session, admin, remote_config):
    response = analyst_a_session.post(
        "/auth/tokens", json={"name": f"{remote_config.prefix}366d", "expires_in_days": ONE_YEAR_PLUS_ONE_DAY}
    )
    _revoke_if_minted(admin, response)
    assert response.status_code == 400, f"#2827: user PATs expire within 365 days; {brief(response)}"


def test_pat_mint_refuses_no_expiry(analyst_a_session, admin, remote_config):
    response = analyst_a_session.post(
        "/auth/tokens", json={"name": f"{remote_config.prefix}never", "expires_in_days": None}
    )
    _revoke_if_minted(admin, response)
    assert response.status_code == 400, f"#2827: a user PAT must expire; {brief(response)}"
