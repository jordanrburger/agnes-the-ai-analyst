from __future__ import annotations

from pathlib import Path

import pytest

from tests.db_pg.test_artifacts_api_pg import _auth, _other_user

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "workflows" / "linear_watch.yaml"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    state = {"on": True}
    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: state["on"] if name == "agent_workflows" else real(name, *a, **k),
    )
    return state


def _yaml() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.mark.pg_only
def test_every_workflow_route_answers_404_while_the_switch_is_off(state_backend, seeded_app_both, switch):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    switch["on"] = False
    for method, path, body in (
        ("get", "/api/workflows/dsl", None),
        ("post", "/api/workflows/validate", {"yaml": _yaml()}),
        ("get", "/api/workflows", None),
        ("post", "/api/workflows", {"yaml": _yaml()}),
        ("get", "/api/workflows/anything", None),
        ("post", "/api/workflows/anything/versions", {"yaml": _yaml(), "base_version": 1}),
    ):
        r = getattr(c, method)(path, headers=tok, **({"json": body} if body is not None else {}))
        assert (r.status_code, r.json()["detail"]["error"]) == (404, "feature_disabled"), path


@pytest.mark.pg_only
def test_the_mcp_tools_are_hidden_while_the_switch_is_off(state_backend, seeded_app_both, switch):
    from app.api.mcp.foundation_tools import WORKFLOW_TOOL_NAMES, feature_hidden_tool_names

    switch["on"] = False
    assert WORKFLOW_TOOL_NAMES <= feature_hidden_tool_names()
    switch["on"] = True
    assert not WORKFLOW_TOOL_NAMES & feature_hidden_tool_names()


@pytest.mark.pg_only
def test_write_validate_save_list_and_read_a_workflow(state_backend, seeded_app_both, switch):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    dsl = c.get("/api/workflows/dsl", headers=tok).json()
    assert dsl["json_schema"]["$id"] == "urn:agnes:workflow:v1" and "slack.post_message" in {
        x["name"] for x in dsl["contracts"]
    }

    checked = c.post("/api/workflows/validate", json={"yaml": _yaml()}, headers=tok).json()
    assert checked["valid"] and checked["digest"].startswith("sha256:")
    assert c.post("/api/workflows/validate", json={}, headers=tok).status_code == 400
    assert c.post("/api/workflows/validate", json={"yaml": "a: 1\na: 2"}, headers=tok).status_code == 400

    bad = _yaml().replace("approval: none", "")
    refused = c.post("/api/workflows", json={"yaml": bad}, headers=tok)
    assert refused.status_code == 422
    assert [e["code"] for e in refused.json()["detail"]["errors"]] == ["approval_required"]

    made = c.post("/api/workflows", json={"yaml": _yaml()}, headers=tok)
    assert made.status_code == 201, made.text
    wf = made.json()
    assert wf["version_number"] == 1 and wf["digest"] == checked["digest"]

    listed = c.get("/api/workflows", headers=tok).json()["data"]
    assert [row["artifact_id"] for row in listed] == [wf["artifact_id"]]
    assert listed[0]["active_version"] is None and listed[0]["latest_version"] == 1
    assert listed[0]["owner_email"]
    assert c.get("/api/workflows", headers=tok).json()["truncated"] is False
    second = c.post("/api/workflows", json={"yaml": _yaml()}, headers=tok)
    assert second.status_code == 201, second.text
    capped = c.get("/api/workflows?limit=1", headers=tok).json()
    assert capped["truncated"] is True and len(capped["data"]) == 1
    full = c.get("/api/workflows?limit=2", headers=tok).json()
    assert full["truncated"] is False and len(full["data"]) == 2

    shown = c.get(f"/api/workflows/{wf['artifact_id']}", headers=tok).json()
    assert shown["version"]["digest"] == wf["digest"] and "linear-watch" in shown["version"]["yaml"]
    assert shown["paused"] is None and shown["authority_epoch"] == 0
    assert shown["owner_email"] == listed[0]["owner_email"]

    newer = c.post(
        f"/api/workflows/{wf['artifact_id']}/versions",
        json={"yaml": _yaml().replace("within 3 hours", "within 2 hours"), "base_version": 1, "note": "tighter"},
        headers=tok,
    )
    assert newer.status_code == 201 and newer.json()["version_number"] == 2
    stale = c.post(
        f"/api/workflows/{wf['artifact_id']}/versions", json={"yaml": _yaml(), "base_version": 1}, headers=tok
    )
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "base_not_head")
    assert c.get(f"/api/workflows/{wf['artifact_id']}?version=1", headers=tok).json()["version"]["version_number"] == 1
    missing = c.get(f"/api/workflows/{wf['artifact_id']}?version=99", headers=tok)
    assert (missing.status_code, missing.json()["detail"]["error"]) == (404, "version_not_found")
    long_note = c.post(
        f"/api/workflows/{wf['artifact_id']}/versions",
        json={"yaml": _yaml(), "base_version": 2, "note": "x" * 501},
        headers=tok,
    )
    assert long_note.status_code == 422
    generic = c.post(
        f"/api/artifacts/{wf['artifact_id']}/versions", json={"markdown": "# replaced", "base_version": 2}, headers=tok
    )
    assert (generic.status_code, generic.json()["detail"]["error"]) == (409, "invalid_state")


@pytest.mark.pg_only
def test_a_reader_cannot_save_a_version_and_a_stranger_cannot_see_the_workflow(state_backend, seeded_app_both, switch):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=owner).json()
    path = f"/api/workflows/{wf['artifact_id']}"

    assert c.get(path, headers=reader).status_code == 404
    assert c.get("/api/workflows", headers=reader).json()["data"] == []
    assert c.post(f"{path}/versions", json={"yaml": _yaml(), "base_version": 1}, headers=reader).status_code == 404

    shared = c.patch(f"/api/artifacts/{wf['artifact_id']}", json={"instance_audience": "everyone"}, headers=owner)
    assert shared.status_code == 200, shared.text

    assert c.get(path, headers=reader).status_code == 200
    denied = c.post(f"{path}/versions", json={"yaml": _yaml(), "base_version": 1}, headers=reader)
    assert (denied.status_code, denied.json()["detail"]["error"]) == (403, "insufficient_level")


@pytest.mark.pg_only
def test_turning_the_switch_off_between_two_calls_stops_the_second(state_backend, seeded_app_both, switch):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=tok).json()
    path = f"/api/workflows/{wf['artifact_id']}"
    assert c.get(path, headers=tok).status_code == 200

    switch["on"] = False
    assert c.get(path, headers=tok).status_code == 404
    assert c.post(f"{path}/versions", json={"yaml": _yaml(), "base_version": 1}, headers=tok).status_code == 404

    switch["on"] = True
    assert c.get(path, headers=tok).json()["versions"][0]["version_number"] == 1


@pytest.mark.pg_only
def test_the_route_gate_reads_the_switch_at_call_time(state_backend, seeded_app_both, switch, monkeypatch):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    monkeypatch.setattr("app.instance_config.get_agent_workflows_enabled", lambda: False)
    r = c.get("/api/workflows/dsl", headers=tok)
    assert (r.status_code, r.json()["detail"]["error"]) == (404, "feature_disabled")


@pytest.mark.pg_only
def test_the_runs_summary_is_for_editors_validates_its_window_and_is_gone_with_the_switch_off(
    state_backend, seeded_app_both, switch
):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=owner).json()
    path = f"/api/workflows/{wf['artifact_id']}/runs/summary"
    c.patch(f"/api/artifacts/{wf['artifact_id']}", json={"instance_audience": "everyone"}, headers=owner)

    denied = c.get(path, headers=reader)
    assert (denied.status_code, denied.json()["detail"]["error"]) == (403, "insufficient_level")

    empty = c.get(path, headers=owner)
    assert empty.status_code == 200, empty.text
    body = empty.json()
    assert (body["runs"], body["steps_executed"], body["total_usd"], body["average_usd"], body["has_runs"]) == (
        0,
        0,
        "0",
        None,
        False,
    )

    for query in (
        "since=2026-10-01T00:00:00&until=2026-10-02T00:00:00Z",
        "since=2026-10-02T00:00:00Z&until=2026-10-01T00:00:00Z",
        "since=2025-01-01T00:00:00Z&until=2026-10-01T00:00:00Z",
        "status=bogus",
        "mode=bogus",
    ):
        assert c.get(f"{path}?{query}", headers=owner).status_code == 422, query
        assert c.get(f"/api/workflows/{wf['artifact_id']}/runs?{query}", headers=owner).status_code == 422, query

    until = "2026-10-01T00:00:00Z"
    derived = c.get(f"{path}?until={until}", headers=owner).json()
    assert derived["until"].startswith("2026-10-01T00:00:00") and derived["since"].startswith("2026-09-01T00:00:00")

    switch["on"] = False
    off = c.get(path, headers=owner)
    assert (off.status_code, off.json()["detail"]["error"]) == (404, "feature_disabled")
    assert c.get(f"/api/workflows/{wf['artifact_id']}/runs", headers=owner).status_code == 200


@pytest.mark.pg_only
def test_a_summary_that_hits_the_statement_timeout_is_a_503_and_other_errors_are_not(
    state_backend, seeded_app_both, switch, monkeypatch
):
    from sqlalchemy.exc import OperationalError

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=owner).json()
    path = f"/api/workflows/{wf['artifact_id']}/runs/summary"

    class _Orig(Exception):
        def __init__(self, sqlstate):
            self.sqlstate = sqlstate

    def fail(sqlstate):
        def _raise(*args, **kwargs):
            raise OperationalError("SELECT 1", {}, _Orig(sqlstate))

        return _raise

    monkeypatch.setattr("app.api.workflow_runs.console.runs_summary", fail("57014"))
    timed_out = c.get(path, headers=owner)
    assert (timed_out.status_code, timed_out.json()["detail"]["error"]) == (503, "summary_timeout")

    monkeypatch.setattr("app.api.workflow_runs.console.runs_summary", fail("08006"))
    with pytest.raises(OperationalError):
        c.get(path, headers=owner)
