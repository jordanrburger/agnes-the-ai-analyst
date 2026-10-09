from __future__ import annotations

from tests.artifacts import reader_fixtures as _fx

SHARE = "sharE1"
artifact = _fx.artifact
artifacts_on = _fx.artifacts_on
reader_state = _fx.reader_state
reader_client = _fx.reader_client


def _anonymous_json(client):
    return client.get(f"/p/{SHARE}", headers={"Accept": "application/json"})


def test_a_stored_public_artifact_follows_the_instance_switch_both_ways(reader_client, artifacts_on):
    assert _anonymous_json(reader_client).status_code == 200

    artifacts_on["external_access"] = "deny"
    denied = _anonymous_json(reader_client)
    assert denied.status_code == 401
    assert denied.json()["error"] == "authentication_required"

    artifacts_on["external_access"] = "allow"
    assert _anonymous_json(reader_client).status_code == 200


def test_the_stored_visibility_is_not_rewritten_by_the_switch(reader_client, artifacts_on, reader_state):
    artifacts_on["external_access"] = "deny"
    _anonymous_json(reader_client)
    assert reader_state["artifact"]["visibility"] == "public"
