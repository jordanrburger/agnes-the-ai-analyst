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

    state = {"on": True, "engine": False}
    real = switches.switch_value

    def value(name, *a, **k):
        if name == "agent_workflows":
            return state["on"]
        if name == "agent_workflows_engine":
            return state["engine"]
        if name == "data_app_jobs":
            return True
        return real(name, *a, **k)

    monkeypatch.setattr(switches, "switch_value", value)
    return state


def _yaml() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.mark.pg_only
def test_every_workflow_route_answers_404_while_the_switch_is_off(state_backend, seeded_app_both, switch):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    switch["on"] = False
    for method, path, body in (
        ("get", "/api/workflows/dsl", None),
        ("get", "/api/workflows/templates", None),
        ("get", "/api/workflows/templates/weekly-cloud-cost-check", None),
        ("post", "/api/workflows/validate", {"yaml": _yaml()}),
        ("get", "/api/workflows", None),
        ("post", "/api/workflows", {"yaml": _yaml()}),
        ("get", "/api/workflows/anything", None),
        ("post", "/api/workflows/anything/recipients-preview", {"step": "debtors"}),
        ("post", "/api/workflows/anything/versions", {"yaml": _yaml(), "base_version": 1}),
        ("post", "/api/workflows/anything/edits/preview", {"ops": []}),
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
def test_the_template_gallery_lists_by_department_and_reads_one_template(state_backend, seeded_app_both, switch):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    listed = c.get("/api/workflows/templates", headers=tok).json()
    assert 10 <= len(listed["templates"]) <= 15 and listed["departments"][0] == "Finance"
    finance = c.get("/api/workflows/templates", params={"department": "finance"}, headers=tok).json()
    assert {t["department"] for t in finance["templates"]} == {"Finance"}
    one = c.get("/api/workflows/templates/release-notes-draft", headers=tok).json()
    assert one["definition"]["workflow"] == "release-notes-draft" and "rework:" in one["yaml"]
    for missing in ("no-such-template", "..%2Fsecrets"):
        r = c.get(f"/api/workflows/templates/{missing}", headers=tok)
        assert r.status_code == 404, missing


@pytest.mark.pg_only
def test_write_validate_save_list_and_read_a_workflow(state_backend, seeded_app_both, switch):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])

    dsl = c.get("/api/workflows/dsl", headers=tok).json()
    assert dsl["json_schema"]["$id"] == "urn:agnes:workflow:v1" and "slack.post_message" in {
        x["name"] for x in dsl["contracts"]
    }
    brief = c.get("/api/workflows/dsl?brief=true", headers=tok).json()
    assert brief["editor"] is None and brief["json_schema"]["$id"] == "urn:agnes:workflow:v1"
    assert {tuple(x) for x in brief["contracts"]} == {("name", "title", "effect", "description")}
    one = c.get("/api/workflows/dsl?contract=slack.post_message", headers=tok).json()
    assert [x["name"] for x in one["contracts"]] == ["slack.post_message"] and one["json_schema"] is None
    assert one["contracts"][0]["destinations"]
    both = c.get("/api/workflows/dsl?contract=slack.post_message&brief=true", headers=tok).json()
    assert both["contracts"][0]["destinations"] and both["json_schema"] is None

    checked = c.post("/api/workflows/validate", json={"yaml": _yaml()}, headers=tok).json()
    assert checked["valid"] and checked["digest"].startswith("sha256:")
    assert c.post("/api/workflows/validate", json={}, headers=tok).status_code == 400
    assert c.post("/api/workflows/validate", json={"yaml": "a: 1\na: 2"}, headers=tok).status_code == 400

    bad = _yaml().replace("approval: person($bindings.lead)", "")
    refused = c.post("/api/workflows", json={"yaml": bad}, headers=tok)
    assert refused.status_code == 422
    assert [e["code"] for e in refused.json()["detail"]["errors"]] == [
        "approval_required",
        "outside_write_needs_person",
    ]

    made = c.post("/api/workflows", json={"yaml": _yaml()}, headers=tok)
    assert made.status_code == 201, made.text
    wf = made.json()
    assert wf["version_number"] == 1 and wf["digest"] == checked["digest"]

    listed = c.get("/api/workflows", headers=tok).json()["data"]
    assert [row["artifact_id"] for row in listed] == [wf["artifact_id"]]
    assert listed[0]["active_version"] is None and listed[0]["latest_version"] == 1
    assert listed[0]["owner_email"]
    assert listed[0]["created_at"], "the list carries the creation date so it can be ordered by it"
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

    draft = c.post("/api/workflows", json={"yaml": "workflow: new\ngoal: g\ntrigger: manual\ndo: []\n"}, headers=tok)
    assert draft.status_code == 201, draft.text
    empty = c.get(f"/api/workflows/{draft.json()['artifact_id']}", headers=tok).json()
    assert empty["version"]["definition"]["do"] == []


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
def test_engine_only_shows_admins_only_instance_workflows_and_users_nothing(state_backend, seeded_app_both, switch):
    import uuid

    import sqlalchemy as sa

    from app.api.mcp.foundation_tools import WORKFLOW_TOOL_NAMES, feature_hidden_tool_names
    from src.db_pg import get_engine
    from src.repositories import users_repo

    c = seeded_app_both["client"]
    user, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    instance = c.post("/api/workflows", json={"yaml": _yaml()}, headers=user).json()["artifact_id"]
    personal = c.post("/api/workflows", json={"yaml": _yaml()}, headers=user).json()["artifact_id"]
    agnes_id = str(uuid.uuid4())
    users_repo().create(agnes_id, "agnes@system.local", "Agnes")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE workflows SET owner_user_id = :o WHERE artifact_id = :a"), {"o": agnes_id, "a": instance}
        )

    switch["on"], switch["engine"] = False, True

    assert c.get("/api/workflows", headers=admin).json()["data"] == []
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE users SET kind = 'system' WHERE id = :id"), {"id": agnes_id})

    listed = c.get("/api/workflows", headers=admin)
    assert listed.status_code == 200, listed.text
    assert [row["artifact_id"] for row in listed.json()["data"]] == [instance]
    assert [row["artifact_id"] for row in c.get("/api/workflows?limit=1", headers=admin).json()["data"]] == [instance]
    refusal = "/api/page-data/refusal?path=/workflows/"
    assert c.get(f"{refusal}{instance}", headers=admin).json()["error"] is None
    assert c.get(f"{refusal}{personal}", headers=admin).json()["error"]["code"] == 404
    assert c.get(f"/api/workflows/{instance}", headers=admin).status_code == 200
    for method, path, body, tok in (
        ("get", f"/api/workflows/{personal}", None, admin),
        ("post", "/api/workflows", {"yaml": _yaml()}, admin),
        ("get", "/api/workflows/dsl", None, admin),
        ("post", "/api/workflows/validate", {"yaml": _yaml()}, admin),
        ("get", "/api/workflow-tasks", None, admin),
        ("get", "/api/workflow-approvals", None, admin),
        ("get", "/api/workflows", None, user),
        ("get", f"/api/workflows/{instance}", None, user),
        ("get", f"/api/workflows/{personal}", None, user),
        ("get", f"/api/workflows/{personal}/readiness", None, user),
    ):
        r = getattr(c, method)(path, headers=tok, **({"json": body} if body is not None else {}))
        assert (r.status_code, r.json()["detail"]["error"]) == (404, "feature_disabled"), (path, tok is admin)
    assert WORKFLOW_TOOL_NAMES <= feature_hidden_tool_names()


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
def test_the_runs_list_bounds_the_version_filter(state_backend, seeded_app_both, switch):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=owner).json()
    path = f"/api/workflows/{wf['artifact_id']}/runs"
    for bad in ("0", "2147483648"):
        assert c.get(f"{path}?definition_version={bad}", headers=owner).status_code == 422, bad
    ok = c.get(f"{path}?definition_version=2147483647", headers=owner)
    assert ok.status_code == 200 and ok.json()["data"] == []


@pytest.mark.pg_only
def test_the_version_filter_and_field_only_exist_while_the_switch_is_on(
    state_backend, seeded_app_both, switch, monkeypatch
):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=owner).json()
    path = f"/api/workflows/{wf['artifact_id']}/runs"
    seen: list[int | None] = []

    def fake(**kwargs):
        seen.append(kwargs["definition_version"])
        return [{"id": "r1", "artifact_id": wf["artifact_id"], "activation_id": "a", "mode": "live",
                 "state": "succeeded", "trigger_kind": "manual", "owner_user_id": "u", "definition_version": 3,
                 "created_at": "2026-10-27T08:00:00Z"}]

    monkeypatch.setattr("app.api.workflow_runs.engine_runs.list_runs", fake)
    on = c.get(f"{path}?definition_version=3", headers=owner).json()["data"][0]
    assert (seen[-1], on["definition_version"]) == (3, 3)

    switch["on"] = False
    off = c.get(f"{path}?definition_version=3", headers=owner)
    assert off.status_code == 200
    assert (seen[-1], off.json()["data"][0]["definition_version"]) == (None, None)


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


def _restore(c, tok, wf_id, k, base):
    return c.post(f"/api/workflows/{wf_id}/versions/{k}/restore", json={"base_version": base}, headers=tok)


def _three_versions(c, tok):
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=tok).json()
    for base, hours in ((1, 2), (2, 1)):
        r = c.post(
            f"/api/workflows/{wf['artifact_id']}/versions",
            json={"yaml": _yaml().replace("within 3 hours", f"within {hours} hours"), "base_version": base},
            headers=tok,
        )
        assert r.status_code == 201, r.text
    return wf["artifact_id"]


@pytest.mark.pg_only
def test_restoring_a_version_records_its_lineage_and_the_undo_target_skips_discarded_edits(
    state_backend, seeded_app_both, switch
):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    wf_id = _three_versions(c, tok)
    path = f"/api/workflows/{wf_id}"

    stale = _restore(c, tok, wf_id, 2, 2)
    assert (stale.status_code, stale.json()["detail"]["error"]) == (409, "base_not_head")
    from src.repositories import artifacts_repo, workflows_repo

    assert workflows_repo().latest_version(wf_id)["version_number"] == 3
    assert artifacts_repo().get(wf_id)["head_version"] == 3
    assert _restore(c, tok, wf_id, 99, 3).status_code == 404
    done = _restore(c, tok, wf_id, 2, 3)
    assert done.status_code == 201, done.text
    assert (done.json()["version_number"], done.json()["restored_from"]) == (4, 2)

    shown = c.get(path, headers=tok).json()
    assert shown["undo_target"] == 1 and shown["active_version"] is None
    by_number = {v["version_number"]: v for v in shown["versions"]}
    assert by_number[4]["restored_from"] == 2 and by_number[3]["restored_from"] is None
    assert by_number[4]["digest"] == by_number[2]["digest"]

    from src.workflows.service import undo_target

    assert undo_target(wf_id) == 1

    other = c.post("/api/workflows", json={"yaml": _yaml()}, headers=tok).json()["artifact_id"]
    edit = c.post(
        f"/api/workflows/{other}/versions",
        json={"yaml": _yaml().replace("within 3 hours", "within 2 hours"), "base_version": 1},
        headers=tok,
    )
    assert edit.status_code == 201, edit.text
    assert _restore(c, tok, other, 1, 2).json()["restored_from"] == 1
    chained = _restore(c, tok, other, 3, 3)
    assert (chained.json()["version_number"], chained.json()["restored_from"]) == (4, 1)
    assert undo_target(other) is None
    assert c.delete(f"/api/artifacts/{other}/versions/3", headers=tok).status_code == 204
    assert undo_target(other) is None


@pytest.mark.pg_only
def test_a_restore_needs_an_editor_the_switch_and_a_live_workflow(state_backend, seeded_app_both, switch):
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader = _auth(_other_user(state_backend))
    wf_id = _three_versions(c, owner)
    assert _restore(c, reader, wf_id, 1, 3).status_code == 404
    shared = c.patch(f"/api/artifacts/{wf_id}", json={"instance_audience": "everyone"}, headers=owner)
    assert shared.status_code == 200, shared.text
    denied = _restore(c, reader, wf_id, 1, 3)
    assert (denied.status_code, denied.json()["detail"]["error"]) == (403, "insufficient_level")

    switch["on"] = False
    off = _restore(c, owner, wf_id, 1, 3)
    assert (off.status_code, off.json()["detail"]["error"]) == (404, "feature_disabled")
    switch["on"] = True

    assert c.delete(f"/api/artifacts/{wf_id}", headers=owner).status_code == 204
    trashed = _restore(c, owner, wf_id, 1, 3)
    assert (trashed.status_code, trashed.json()["detail"]["error"]) == (409, "invalid_state")


@pytest.mark.pg_only
def test_a_restore_that_fails_validation_or_the_lineage_write_saves_nothing(
    state_backend, seeded_app_both, switch, monkeypatch
):
    from src.repositories import artifacts_repo, workflows_repo
    from src.workflows import service
    from src.workflows.validator import Issue, ValidationResult

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    wf_id = _three_versions(c, tok)

    def head() -> tuple[int, int]:
        return workflows_repo().latest_version(wf_id)["version_number"], artifacts_repo().get(wf_id)["head_version"]

    real_validate = service.validate
    monkeypatch.setattr(
        service, "validate", lambda *a, **k: ValidationResult(errors=[Issue("gone", "$.bindings", "no longer valid")])
    )
    refused = _restore(c, tok, wf_id, 1, 3)
    assert (refused.status_code, refused.json()["detail"]["errors"][0]["code"]) == (422, "gone")
    assert head() == (3, 3)
    monkeypatch.setattr(service, "validate", real_validate)

    repo_cls = type(workflows_repo())
    real_add = repo_cls.add_version_in

    def failing(self, conn, **kwargs):
        real_add(self, conn, **kwargs)
        raise RuntimeError("after the version write")

    monkeypatch.setattr(repo_cls, "add_version_in", failing)
    with pytest.raises(RuntimeError):
        _restore(c, tok, wf_id, 1, 3)
    assert head() == (3, 3)


_INSTANCE_YAML = """
workflow: data-sync
goal: Start the nightly data sync
trigger:
  schedule: every 15m
budget:
  usd: 1
  minutes: 9
do:
  - sync:
      call: app.run_job
      approval: none
      input:
        app: data-sync
        job: sync
"""


@pytest.mark.pg_only
def test_admins_operate_instance_workflows_that_may_only_start_their_granted_job(
    state_backend, seeded_app_both, switch, monkeypatch
):
    import uuid

    from src.repositories import data_app_jobs_repo, data_apps_repo, users_repo
    from src.workflows.job_grants import check_job_start

    c = seeded_app_both["client"]
    user, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    switch["on"], switch["engine"] = False, True
    body = {"yaml": _INSTANCE_YAML, "instance": True}

    assert c.post("/api/workflows", json=body, headers=user).status_code == 404
    assert c.post("/api/workflows/validate", json=body, headers=admin).status_code == 200
    uncapped = {"yaml": _INSTANCE_YAML.replace("  usd: 1\n", ""), "instance": True}
    unwarned = c.post("/api/workflows/validate", json=uncapped, headers=admin).json()
    assert unwarned["valid"] and "budget_cap_missing" not in {w["code"] for w in unwarned["warnings"]}, unwarned
    assert users_repo().get_by_email("agnes@system.local") is None
    refused = c.post("/api/workflows", json={"yaml": _yaml(), "instance": True}, headers=admin)
    assert refused.status_code == 422, refused.text
    assert {e["code"] for e in refused.json()["detail"]["errors"]} >= {"instance_definition_refused"}
    created = c.post("/api/workflows", json=body, headers=admin)
    assert created.status_code == 201, created.text
    wf = created.json()["artifact_id"]
    shown = c.get(f"/api/workflows/{wf}", headers=admin).json()
    assert shown["instance"] is True and shown["owner_email"] == "agnes@system.local"
    assert {"activate", "pause", "resume", "deactivate", "start_run", "test_run"} <= set(shown["instance_operations"])
    assert c.get(f"/api/workflows/{wf}", headers=user).status_code == 404
    stack = _auth(_stack_pat("admin1"))
    for refused in (
        c.post("/api/workflows/validate", json=body, headers=stack),
        c.get(f"/api/workflows/{wf}", headers=stack),
    ):
        detail = refused.json()["detail"]
        assert (refused.status_code, detail.get("reason")) == (403, "stack_surface_credential"), refused.text
        assert "agnes auth elevate" in detail["message"]
    assert "Service workflows are left out" in c.get("/api/workflows", headers=stack).json()["note"]

    account_id = str(uuid.uuid4())
    users_repo().create_service_account(account_id, "data-sync@service.local", "data-sync")
    apps = data_apps_repo()
    app_id = apps.create(slug="data-sync", name="data-sync", owner_user_id="admin1")
    apps.set_data_identity("data-sync", f"service_account:{account_id}")
    data_app_jobs_repo().replace_jobs(
        app_id,
        [{"name": "sync", "command": "python sync.py", "schedule": "manual", "timeout_s": 600, "position": 0}],
        deployment_id=None,
        sha="abc",
    )

    grant_path = f"/api/workflows/{wf}/job-grant"
    assert c.put(grant_path, json={"app": "data-sync", "job": "sync"}, headers=user).status_code == 403
    granted = c.put(grant_path, json={"app": "data-sync", "job": "sync"}, headers=admin)
    assert granted.status_code == 200, granted.text
    assert granted.json()["service_account_id"] == account_id
    shown_grant = c.get(f"/api/workflows/{wf}", headers=admin).json()
    assert "grant_job" in shown_grant["instance_operations"]
    assert {k: shown_grant["job_grant"][k] for k in ("app_name", "job_name", "service_account_name", "granted_by")} == {
        "app_name": "data-sync",
        "job_name": "sync",
        "service_account_name": "data-sync",
        "granted_by": "admin1",
    }
    assert check_job_start(wf, app_id, "sync") is None
    assert check_job_start(wf, app_id, "report") == "job_not_granted"
    not_running = c.post(f"/api/workflows/{wf}/activation", json={}, headers=admin)
    assert not_running.status_code == 422 and "app_not_runnable" in not_running.text, not_running.text
    apps.record_deploy(app_id, "abc")
    apps.set_state(app_id, "running")
    scheduled = {"name": "sync", "command": "python sync.py", "schedule": "every 15m", "timeout_s": 600, "position": 0}
    data_app_jobs_repo().replace_jobs(app_id, [scheduled], deployment_id=None, sha="abd")
    assert check_job_start(wf, app_id, "sync") == "job_has_schedule"
    apps.set_state(app_id, "stopped")
    checks = c.get(f"/api/workflows/{wf}/readiness", headers=admin).json()["checks"]
    reds = {chk["code"] for chk in checks if chk["status"] == "red"}
    assert {"app_not_runnable", "job_has_schedule"} <= reds, reds
    apps.set_state(app_id, "running")
    assert c.put(grant_path, json={"app": "data-sync", "job": "sync"}, headers=admin).status_code == 409
    not_ready = c.post(f"/api/workflows/{wf}/activation", json={}, headers=admin)
    assert not_ready.status_code == 422 and "job_has_schedule" in not_ready.text, not_ready.text
    data_app_jobs_repo().replace_jobs(app_id, [{**scheduled, "schedule": "manual"}], deployment_id=None, sha="abe")

    activated = c.post(f"/api/workflows/{wf}/activation", json={}, headers=admin)
    assert activated.status_code == 200, activated.text
    assert (activated.json()["activated_by"], activated.json()["owner_user_id"]) == ("admin1", shown["owner_user_id"])
    assert c.post(f"/api/workflows/{wf}/activation", json={}, headers=user).status_code == 404
    paused = c.post(f"/api/workflows/{wf}/pause", headers=admin)
    assert (paused.status_code, paused.json()["by"]) == (200, "instance_admin"), paused.text
    assert c.post(f"/api/workflows/{wf}/resume", headers=admin).json()["by"] == "instance_admin"
    assert c.post(f"/api/workflows/{wf}/pause", headers=user).status_code == 404

    users_repo().update(id=account_id, active=False)
    assert check_job_start(wf, app_id, "sync") == "service_account_inactive"
    apps.set_data_identity("data-sync", "owner")
    assert check_job_start(wf, app_id, "sync") == "service_account_changed"
    assert c.delete(grant_path, headers=admin).status_code == 204
    assert check_job_start(wf, app_id, "sync") == "job_not_granted"
    ungranted = c.post(f"/api/workflows/{wf}/runs", json={}, headers=admin)
    assert (ungranted.status_code, ungranted.json()["detail"]["error"]) == (409, "job_not_granted"), ungranted.text
    assert "agnes workflow grant-job" in ungranted.json()["detail"]["message"]

    switch["on"] = True
    from src.db_pg import get_engine
    from src.repositories import artifacts_repo

    with get_engine().begin() as conn:
        artifacts_repo().upsert_user_grant_in(conn, wf, "analyst1", "manage", actor_id="admin1")
    assert c.get(f"/api/workflows/{wf}", headers=user).status_code == 404
    assert c.get(f"/api/workflows/{wf}/runs", headers=user).status_code == 404
    personal = c.post("/api/workflows", json={"yaml": _yaml()}, headers=user).json()["artifact_id"]
    assert c.post(f"/api/workflows/{personal}/pause", headers=admin).status_code in (403, 404)
    agnes_id = users_repo().get_by_email("agnes@system.local")["id"]
    handed = c.post(f"/api/workflows/{personal}/handover", json={"new_owner_user_id": agnes_id}, headers=user)
    assert (handed.status_code, handed.json()["detail"]["error"]) == (409, "instance_workflow_owner_fixed"), handed.text
    fixed = c.post(f"/api/workflows/{wf}/handover", json={"new_owner_user_id": "analyst1"}, headers=admin)
    assert (fixed.status_code, fixed.json()["detail"]["error"]) == (409, "instance_workflow_owner_fixed"), fixed.text
    others = c.post("/api/workflows", json={"yaml": _yaml()}, headers=admin).json()["artifact_id"]
    hidden = c.post(f"/api/workflows/{others}/handover", json={"new_owner_user_id": agnes_id}, headers=user)
    assert (hidden.status_code, hidden.json()["detail"]["error"]) == (404, "artifact_not_found"), hidden.text
    assert wf not in [row["artifact_id"] for row in c.get("/api/workflows", headers=user).json()["data"]]
    assert wf in [row["artifact_id"] for row in c.get("/api/workflows", headers=admin).json()["data"]]

    from src.repositories import workflow_runs_repo

    run, _ = workflow_runs_repo().create_root_run(
        activation_id=activated.json()["id"], initiator_user_id="admin1", trigger_kind="manual", trigger_key=None
    )
    from src.workflows.engine.jobs import kick_run

    kick_run(run["id"])
    shown = c.get(f"/api/workflow-runs/{run['id']}", headers=admin).json()
    assert shown["job"]["status"] == "queued" and shown["job"]["due_at"] is None
    switch["on"], switch["engine"] = False, False
    assert c.get(f"/api/workflow-runs/{run['id']}", headers=admin).status_code == 200
    stopped = c.post(f"/api/workflow-runs/{run['id']}/cancel", headers=admin)
    assert (stopped.status_code, stopped.json()["state"]) == (200, "cancelling"), stopped.text


@pytest.mark.pg_only
def test_an_admin_creates_grants_and_revokes_an_instance_workflow_through_mcp(
    state_backend, seeded_app_both, switch, monkeypatch
):
    import asyncio
    import json
    import uuid
    from urllib.parse import urlsplit

    import httpx

    from app.api import mcp_http
    from app.api.mcp import foundation_tools
    from src.repositories import data_app_jobs_repo, data_apps_repo, users_repo

    c = seeded_app_both["client"]
    switch["engine"] = True

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def _call(self, method, url, json=None, params=None, headers=None, **_):
            answer = c.request(method, urlsplit(url).path, json=json, params=params, headers=headers)
            body = answer.json() if answer.content else None
            return httpx.Response(answer.status_code, json=body, request=httpx.Request(method, url))

        async def get(self, url, **kw):
            return await self._call("GET", url, **kw)

        async def post(self, url, **kw):
            return await self._call("POST", url, **kw)

        async def put(self, url, **kw):
            return await self._call("PUT", url, **kw)

        async def delete(self, url, **kw):
            return await self._call("DELETE", url, **kw)

    def call(name, arguments):
        result = asyncio.run(mcp_http.mcp.call_tool(name, arguments))
        return json.loads(result.content[0].text)

    account_id = str(uuid.uuid4())
    users_repo().create_service_account(account_id, "data-sync@service.local", "data-sync")
    app_id = data_apps_repo().create(slug="data-sync", name="data-sync", owner_user_id="admin1")
    data_apps_repo().set_data_identity("data-sync", f"service_account:{account_id}")
    job = {"name": "sync", "command": "python sync.py", "schedule": "manual", "timeout_s": 600, "position": 0}
    data_app_jobs_repo().replace_jobs(app_id, [job], deployment_id=None, sha="abc")

    monkeypatch.setattr(foundation_tools, "_self_call_client", lambda: _Client())
    reset = mcp_http._current_token.set(seeded_app_both["admin_token"])
    try:
        assert "app.run_job" in {item["name"] for item in call("workflow_dsl", {"instance": True})["contracts"]}
        assert call("workflow_validate", {"yaml": _INSTANCE_YAML, "instance": True})["valid"] is True
        wf = call("workflow_create", {"yaml": _INSTANCE_YAML, "instance": True})["artifact_id"]
        granted = call("workflow_grant_job", {"artifact_id": wf, "app": "data-sync", "job": "sync"})
        assert (granted["job_name"], granted["service_account_id"]) == ("sync", account_id)
        assert call("workflow_revoke_job", {"artifact_id": wf}) == {"ok": True}
        assert c.get(f"/api/workflows/{wf}", headers=_auth(seeded_app_both["admin_token"])).json()["job_grant"] is None
    finally:
        mcp_http._current_token.reset(reset)
    reset = mcp_http._current_token.set(seeded_app_both["analyst_token"])
    try:
        with pytest.raises(Exception, match="403|404"):
            call("workflow_grant_job", {"artifact_id": wf, "app": "data-sync", "job": "sync"})
    finally:
        mcp_http._current_token.reset(reset)


def _stack_pat(user_id: str) -> str:
    import hashlib
    import uuid

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo, users_repo

    token_id = str(uuid.uuid4())
    email = users_repo().get_by_id(user_id)["email"]
    token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="t",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="stack",
    )
    return token


_ROOT = {"owner": None, "part": "do"}
_EDITS = [
    {"op": "set", "step": "assess", "field": "title", "value": "Judge the comments"},
    {"op": "insert", "slot": {"list": _ROOT, "after": "assess"}, "kind": "agent", "title": "Draft summary"},
    {"op": "delete", "step": "ghost"},
]


def _contexts(monkeypatch) -> list[tuple]:
    from src.workflows import service

    seen: list[tuple] = []
    real = service.build_context

    def spy(*args, **kwargs):
        seen.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(service, "build_context", spy)
    return seen


@pytest.mark.pg_only
def test_an_edit_preview_applies_operations_in_the_owners_context_and_saves_nothing(
    state_backend, seeded_app_both, switch, monkeypatch
):
    from src.db_pg import get_engine
    from src.repositories import artifacts_repo

    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_user(state_backend))
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=owner).json()["artifact_id"]
    path = f"/api/workflows/{wf}/edits/preview"
    seen = _contexts(monkeypatch)

    r = c.post(path, json={"ops": _EDITS, "scope_for": ["draft_summary", "nobody"]}, headers=owner)
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["base_version"], body["head_version"], body["valid"]) == (1, 1, False)
    assert [(o["applied"], o["name"]) for o in body["ops"]] == [(True, None), (True, "draft_summary"), (False, None)]
    assert body["ops"][2]["reason"] == "there is no step named ghost"
    assert "do[2].draft_summary.agent" in {e["path"] for e in body["errors"]}
    assert body["changes"] == {
        "steps": [{"name": "assess", "change": "changed"}, {"name": "draft_summary", "change": "added"}],
        "other": ["do"],
    }
    assert "title: Draft summary" in body["yaml"] and body["definition"]["do"][2]["draft_summary"]["agent"] == ""
    assert [s["name"] for s in body["scope"]["draft_summary"]["steps"]] == ["read", "assess"]
    assert body["scope"]["nobody"] is None
    assert seen[-1][:2] == ("analyst1", wf) and seen[-1][2]["id"] == "analyst1"

    valid = c.post(path, json={"ops": _EDITS[:1], "base_version": 1}, headers=owner).json()
    assert valid["valid"] and valid["definition"]["do"][1]["assess"]["title"] == "Judge the comments"
    assert valid["definition"]["dsl"] == 1 and "title: Judge the comments" in valid["yaml"]
    assert [v["version_number"] for v in c.get(f"/api/workflows/{wf}", headers=owner).json()["versions"]] == [1]
    assert valid["next_runs"] == []
    zoned_trigger = {"schedule": "cron 0 7 * * 1-5", "timezone": "Europe/Prague"}
    zoned = c.post(path, json={"ops": [{"op": "set", "field": "trigger", "value": zoned_trigger}]}, headers=owner)
    assert zoned.json()["definition"]["trigger"] == zoned_trigger and len(zoned.json()["next_runs"]) == 3

    assert c.post(path, json={"ops": []}, headers=other).status_code == 404
    shared = c.patch(f"/api/artifacts/{wf}", json={"instance_audience": "everyone"}, headers=owner)
    assert shared.status_code == 200, shared.text
    denied = c.post(path, json={"ops": []}, headers=other)
    assert (denied.status_code, denied.json()["detail"]["error"]) == (403, "insufficient_level")
    with get_engine().begin() as conn:
        artifacts_repo().upsert_user_grant_in(conn, wf, "other1", "manage", actor_id="analyst1")
    editor = c.post(path, json={"ops": _EDITS[:1]}, headers=other)
    assert editor.status_code == 200 and editor.json()["valid"], editor.text
    assert seen[-1][:2] == ("analyst1", wf) and seen[-1][2]["id"] == "other1"
    assert c.delete(f"/api/artifacts/{wf}", headers=owner).status_code == 204
    trashed = c.post(path, json={"ops": []}, headers=owner)
    assert (trashed.status_code, trashed.json()["detail"]["error"]) == (409, "invalid_state")


@pytest.mark.pg_only
def test_an_edit_preview_starts_from_a_version_or_a_text_and_bounds_its_input(state_backend, seeded_app_both, switch):
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    wf = c.post("/api/workflows", json={"yaml": _yaml()}, headers=tok).json()["artifact_id"]
    path = f"/api/workflows/{wf}/edits/preview"
    tighter = _yaml().replace("within 3 hours", "within 2 hours")
    saved = c.post(f"/api/workflows/{wf}/versions", json={"yaml": tighter, "base_version": 1}, headers=tok)
    assert saved.status_code == 201, saved.text

    old = c.post(path, json={"ops": [], "base_version": 1}, headers=tok).json()
    assert (old["base_version"], old["head_version"], old["changes"]["other"]) == (1, 2, [])
    text = c.post(path, json={"ops": [], "yaml": _yaml()}, headers=tok).json()
    assert (text["base_version"], text["changes"]["other"]) == (2, ["goal"])
    missing = c.post(path, json={"ops": [], "base_version": 9}, headers=tok)
    assert (missing.status_code, missing.json()["detail"]["error"]) == (404, "version_not_found")

    for body, status, code in (
        ({"ops": [], "yaml": _yaml(), "definition": {"workflow": "x"}}, 400, "invalid_content"),
        ({"ops": [], "yaml": "a: 1\na: 2"}, 400, "invalid_content"),
        ({"ops": [], "yaml": "- a list"}, 400, "invalid_content"),
        ({"ops": [], "definition": {"goal": "x" * 300_000}}, 400, "too_large"),
        ({"ops": [{"op": "set", "field": "goal", "value": "x" * 300_000}]}, 400, "too_large"),
        ({"ops": [{"op": "delete", "step": "read"}] * 501}, 422, None),
        ({"ops": [], "scope_for": ["read"] * 6}, 422, None),
        ({"ops": [], "scope_for": ["Read me"]}, 422, None),
        ({"ops": [{"op": "delete", "step": "../x"}]}, 422, None),
        ({"ops": [{"op": "rename", "step": "read"}]}, 422, None),
        ({"ops": [{"op": "set", "field": "budget.usd"}]}, 422, None),
        ({"ops": [{"op": "set", "field": "budget.usd", "vaule": 2}]}, 422, None),
    ):
        r = c.post(path, json=body, headers=tok)
        assert r.status_code == status, (body if len(str(body)) < 200 else status, r.text[:300])
        if code:
            assert r.json()["detail"]["error"] == code
