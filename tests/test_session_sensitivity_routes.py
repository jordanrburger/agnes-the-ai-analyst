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


def test_scores_and_reasons_are_blanked_for_an_admin_who_cannot_read_restricted_sessions(monkeypatch):
    from types import SimpleNamespace

    from app.api import admin_session_sensitivity as route
    from src.session_analysis.sensitivity import DEFAULT_CATEGORIES, SensitivityConfig

    row = {
        "source": "analyst",
        "thread_id": "t1",
        "user_id": "u1",
        "decision": "restricted",
        "scores": {"mnpi": 0.93},
        "reasons": {"mnpi": "Forecast figures"},
        "classified_at": None,
        "override_at": None,
        "purged_at": None,
        "override_decision": None,
        "owner_restricted": False,
    }
    repo = SimpleNamespace(
        report=lambda since, limit: {"held": [row], "counts": {}, "overridden": 0, "purged": 0, "unclassified": 0}
    )
    monkeypatch.setattr(route, "session_classification_repo", lambda: repo)
    monkeypatch.setattr(route, "get_session_sensitivity_config", lambda: SensitivityConfig(1, DEFAULT_CATEGORIES))
    for reaches in (False, True):
        monkeypatch.setattr(route, "actor_reaches_restricted", lambda actor, conn=None, reaches=reaches: reaches)
        held = route.sensitivity_report(days=30, user={"id": "a"}).held[0]
        assert bool(held.scores) is reaches
        assert bool(held.reasons) is reaches
