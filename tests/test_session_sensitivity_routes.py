import app.instance_config as instance_config


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_owner_hold_is_not_found_while_scoring_is_off(seeded_app, monkeypatch):
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: None)
    resp = seeded_app["client"].put(
        "/api/upload/restricted-sessions/abc",
        json={"restricted": True},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 404
    assert resp.json()["detail"] == {"error": "session_sensitivity_disabled"}


def test_override_is_refused_to_a_non_admin(seeded_app):
    resp = seeded_app["client"].put(
        "/api/admin/session-analysis/sensitivity/analyst/abc/override",
        json={"decision": "normal"},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 403
