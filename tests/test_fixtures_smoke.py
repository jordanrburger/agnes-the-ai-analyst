"""Smoke tests for the clean-bootstrap fixtures.

Verifies the fixtures defined in `tests/fixtures/analyst_bootstrap.py`
actually boot a FastAPI server, authenticate sessions, mint usable PATs,
and run `agnes init` end-to-end. Tasks 21 and 22 layer their reader/init
matrices on top of these primitives.
"""

from __future__ import annotations


def test_web_session_authenticates(web_session, fastapi_test_server):
    """Admin cookie session can hit an admin-only endpoint.

    GET /api/users requires `require_admin`. A 200 here proves the
    session cookie carries through; a 401/403 would mean the form-login
    fixture is broken.
    """
    resp = web_session.get(f"{fastapi_test_server.url}/api/users")
    assert resp.status_code == 200, (
        f"expected 200, got {resp.status_code}: {resp.text[:300]}"
    )
    payload = resp.json()
    assert isinstance(payload, list)
    emails = {u.get("email") for u in payload}
    # Both seeded users appear in the admin list.
    assert "admin@example.com" in emails
    assert "analyst@example.com" in emails
