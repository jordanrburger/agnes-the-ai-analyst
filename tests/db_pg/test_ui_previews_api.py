from __future__ import annotations

import pytest

from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg

KEY = "artifacts-list"


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    state = {"on": True}
    monkeypatch.setattr("app.api.ui_previews.switch_value", lambda name: state["on"])
    return state


def _put(c, tok, vote=1, comment=None, key=KEY, **kw):
    body = {"vote": vote}
    if comment is not None:
        body["comment"] = comment
    return c.put(f"/api/ui-previews/{key}/feedback", json=body, headers=_auth(tok), **kw)


def test_unknown_key_404_wins_over_disabled(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    switch_on["on"] = False
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    r = c.get("/api/ui-previews/nope", headers=_auth(tok))
    assert r.status_code == 404 and r.json()["detail"]["error"] == "unknown_preview"
    assert _put(c, tok, key="nope").json()["detail"]["error"] == "unknown_preview"


def test_disabled_switch_404(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    switch_on["on"] = False
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    visit = c.post(f"/api/ui-previews/{KEY}/visit", headers=_auth(tok))
    for r in (c.get(f"/api/ui-previews/{KEY}", headers=_auth(tok)), visit, _put(c, tok)):
        assert r.status_code == 404 and r.json()["detail"]["error"] == "preview_disabled"


def test_artifacts_disabled_is_disabled(state_backend, seeded_app_both, switch_on, monkeypatch):
    _skip_unless_pg(state_backend)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    from app.api.ui_previews import preview_enabled

    assert preview_enabled(KEY) is False
    assert preview_enabled("nope") is False


def test_visit_and_feedback_round_trip(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    first = c.post(f"/api/ui-previews/{KEY}/visit", headers=_auth(tok))
    assert first.status_code == 200, first.text
    assert first.json() == {"key": KEY, "enabled": True, "my_feedback": None}
    put = _put(c, tok, vote=-1, comment="  too busy  ")
    assert put.status_code == 200, put.text
    assert put.json()["vote"] == -1 and put.json()["comment"] == "too busy"
    again = c.get(f"/api/ui-previews/{KEY}", headers=_auth(tok)).json()
    assert again["my_feedback"] == {"vote": -1, "comment": "too busy"}


def test_get_is_read_only_and_post_records_the_visit(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    from src.repositories import ui_preview_feedback_repo

    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    assert c.get(f"/api/ui-previews/{KEY}", headers=_auth(tok)).status_code == 200
    assert ui_preview_feedback_repo().summary(KEY)["visitors"] == 0
    assert c.post(f"/api/ui-previews/{KEY}/visit", headers=_auth(tok)).status_code == 200
    assert ui_preview_feedback_repo().summary(KEY)["visitors"] == 1


def test_cross_origin_cookie_visit_rejected(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    cross = c.post(
        f"/api/ui-previews/{KEY}/visit",
        cookies={"access_token": tok},
        headers={"sec-fetch-site": "cross-site"},
    )
    assert cross.status_code == 403


def test_vote_must_be_plus_or_minus_one(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    for vote in (0, 2, "up"):
        assert _put(c, tok, vote=vote).status_code == 422


def test_comment_over_2000_rejected(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    assert _put(c, tok, comment="x" * 2001).status_code == 422
    assert _put(c, tok, comment="x" * 2000).status_code == 200


def test_restricted_principal_403_person_required(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    agent = AgentPrincipal(
        session_id="s",
        agent_id="a",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={},
        caller_user_id="analyst1",
        caller_email="analyst@test.com",
    )
    app = c.app
    app.dependency_overrides[get_current_user] = lambda: agent
    try:
        for r in (
            c.get(f"/api/ui-previews/{KEY}"),
            c.post(f"/api/ui-previews/{KEY}/visit"),
            c.put(f"/api/ui-previews/{KEY}/feedback", json={"vote": 1}),
            c.get(f"/api/admin/ui-previews/{KEY}/feedback"),
        ):
            assert r.status_code == 403, r.text
            assert r.json()["detail"]["error"] == "person_required", r.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_non_admin_summary_403(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    assert c.get(f"/api/admin/ui-previews/{KEY}/feedback", headers=_auth(tok)).status_code == 403


def test_admin_summary_reads_votes(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    _put(c, seeded_app_both["analyst_token"], vote=1, comment="great")
    r = c.get(f"/api/admin/ui-previews/{KEY}/feedback", headers=_auth(seeded_app_both["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["visitors"], body["up"], body["down"]) == (1, 1, 0)
    assert body["comments"][0]["comment"] == "great"
    unknown = c.get("/api/admin/ui-previews/nope/feedback", headers=_auth(seeded_app_both["admin_token"]))
    assert unknown.status_code == 404


def test_cross_origin_cookie_put_rejected(state_backend, seeded_app_both, switch_on):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    cookies = {"access_token": tok}
    cross = c.put(
        f"/api/ui-previews/{KEY}/feedback",
        json={"vote": 1},
        cookies=cookies,
        headers={"sec-fetch-site": "cross-site"},
    )
    assert cross.status_code == 403
    same = c.put(
        f"/api/ui-previews/{KEY}/feedback",
        json={"vote": 1},
        cookies=cookies,
        headers={"sec-fetch-site": "same-origin"},
    )
    assert same.status_code == 200, same.text


def test_duckdb_backend_typed_501(state_backend, seeded_app_both, switch_on):
    if state_backend != "duckdb":
        pytest.skip("DuckDB-only")
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    for r in (
        c.get(f"/api/ui-previews/{KEY}", headers=_auth(tok)),
        c.post(f"/api/ui-previews/{KEY}/visit", headers=_auth(tok)),
        _put(c, tok),
        c.get(f"/api/admin/ui-previews/{KEY}/feedback", headers=_auth(seeded_app_both["admin_token"])),
    ):
        assert r.status_code == 501, r.text
        assert r.json()["error"] == "requires_postgres_backend"


def test_audit_record_has_no_comment(state_backend, seeded_app_both, switch_on, monkeypatch):
    _skip_unless_pg(state_backend)
    calls = []
    monkeypatch.setattr("app.api.ui_previews.log_safe", lambda **kw: calls.append(kw))
    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    assert _put(c, tok, vote=1, comment="secret words").status_code == 200
    assert len(calls) == 1
    assert calls[0]["action"] == "ui_preview.feedback_submitted"
    assert calls[0]["params"] == {"preview_key": KEY, "vote": 1}
    assert "secret words" not in repr(calls[0])


def test_both_artifacts_pages_share_the_switch_and_keep_separate_votes(
    state_backend, seeded_app_both, switch_on
):
    _skip_unless_pg(state_backend)
    from app.api.ui_previews import preview_enabled

    c, tok = seeded_app_both["client"], seeded_app_both["analyst_token"]
    assert preview_enabled("artifacts-list") and preview_enabled("artifacts-filters")
    assert _put(c, tok, vote=1, key="artifacts-list").status_code == 200
    assert _put(c, tok, vote=-1, key="artifacts-filters").status_code == 200
    assert c.get("/api/ui-previews/artifacts-list", headers=_auth(tok)).json()["my_feedback"]["vote"] == 1
    assert c.get("/api/ui-previews/artifacts-filters", headers=_auth(tok)).json()["my_feedback"]["vote"] == -1
    switch_on["on"] = False
    assert not preview_enabled("artifacts-list") and not preview_enabled("artifacts-filters")
