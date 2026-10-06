from __future__ import annotations

import pytest

from app.auth import source_connect_state as scs


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")


def test_round_trip():
    state = scs.sign_connect_state("bigquery", "u1", "n1")
    assert scs.verify_connect_state(state) == {"connection": "bigquery", "user_id": "u1", "nonce": "n1"}


def test_tampered_state_is_invalid():
    state = scs.sign_connect_state("bigquery", "u1", "n1")
    with pytest.raises(scs.ConnectStateInvalid):
        scs.verify_connect_state(state[:-2] + ("A" if state[-2] != "A" else "B") + state[-1])


def test_mcp_state_is_not_a_source_state():
    from app.auth.oauth_connect_state import sign_connect_state as mcp_sign

    with pytest.raises(scs.ConnectStateInvalid):
        scs.verify_connect_state(mcp_sign("bigquery", "u1", "n1"))


def test_expired_state_is_invalid(monkeypatch):
    state = scs.sign_connect_state("bigquery", "u1", "n1")
    monkeypatch.setattr(scs, "MAX_AGE_SECONDS", -1)
    with pytest.raises(scs.ConnectStateInvalid):
        scs.verify_connect_state(state)


def test_missing_key_is_invalid():
    state = scs._serializer().dumps({"connection": "bigquery", "user_id": "u1"})
    with pytest.raises(scs.ConnectStateInvalid):
        scs.verify_connect_state(state)
