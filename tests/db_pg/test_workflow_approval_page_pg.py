from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src.workflows import approvals as A
from src.workflows.actions.common import digest_of
from src.workflows.engine.executors import ApprovalSpec
from src.workflows.errors import ApprovalClosed, NotEligible
from tests.db_pg.test_workflow_actions_pg import (
    CONTRACT,
    _bindings,
    _client,
    _ctx,
    _plan,
)
from tests.db_pg.test_workflows_pg import (  # noqa: F401
    OTHER,
    OWNER,
    THIRD,
    _activate,
    _artifacts_env,
    _running_run,
    _save,
    svc,
)

pytestmark = pytest.mark.pg_only


@pytest.fixture
def running(svc):  # noqa: F811
    return _running_run(_activate(_save(svc)))


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setattr("src.workflows.exposure.mode", lambda: "full")


PAYLOAD = {"contract": CONTRACT, "input": {"channel": "#alerts", "text": "x"}}


def _open_approval(run: dict, specs: tuple[ApprovalSpec, ...], step_path: str = "do[0].notify") -> dict:
    from src.db_pg import get_engine
    from src.repositories import workflow_approvals_repo, workflow_dispatch_repo, workflow_runs_repo

    step = workflow_runs_repo().ensure_step_run(run["id"], step_path)
    invocation, _ = workflow_dispatch_repo().plan_invocation(
        root_run_id=run["root_run_id"],
        run_id=run["id"],
        invocation_key="do[0].notify#0",
        contract_name=CONTRACT,
        effect="write",
        retry="once",
        payload_hash=digest_of(PAYLOAD),
        destination_digest="d",
        approvals_required=1,
        evidence_digest=digest_of({"e": 1}),
        policy_digest=digest_of({"p": 1}),
        step_run_id=step["id"],
    )
    state = A.WorkflowApprovalGate().evaluate(_ctx(run, bindings=_bindings()), invocation, _plan(PAYLOAD, specs))
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_step_runs SET decision = CAST(:decision AS jsonb) WHERE id = :id"),
            {"decision": json.dumps({"detail": state.detail}, default=str), "id": step["id"]},
        )
    return workflow_approvals_repo().for_invocation(invocation["id"])[0]


def _deputy(artifact_id: str, user_id: str, ends_at: datetime) -> None:
    from src.repositories import workflow_authority_repo

    workflow_authority_repo().set_deputy(artifact_id, user_id, OWNER, ends_at)


def _get(monkeypatch, user_id: str, approval_id: str):
    return _client(monkeypatch, user_id).get(f"/api/workflow-approvals/{approval_id}")


def test_the_detail_is_for_the_named_approver_only_and_hides_the_workflow_from_who_cannot_open_it(
    running, switch_on, monkeypatch
):
    row = _open_approval(running, (ApprovalSpec("person", "checker"),))
    _deputy(running["artifact_id"], OTHER, datetime.now(UTC) + timedelta(days=1))

    seen = _get(monkeypatch, THIRD, row["id"])
    assert seen.status_code == 200
    body = seen.json()
    assert body["state"] == "pending" and body["content"]["payload"] == PAYLOAD
    assert body["workflow_url"] is None

    missing = _get(monkeypatch, THIRD, "wfd_missing")
    for outsider in (OWNER, OTHER):
        refused = _get(monkeypatch, outsider, row["id"])
        assert refused.status_code == 404
        assert refused.json() == missing.json()


def test_an_owner_routed_detail_reaches_the_owner_and_an_active_deputy_but_not_an_ended_one(
    running, switch_on, monkeypatch, pg_engine
):
    row = _open_approval(running, (ApprovalSpec("person"),))
    artifact_id = running["artifact_id"]
    _deputy(artifact_id, OTHER, datetime.now(UTC) + timedelta(days=1))

    run_link = f"/workflows/{artifact_id}?tab=runs&run={running['id']}"
    owner = _get(monkeypatch, OWNER, row["id"])
    assert owner.status_code == 200 and owner.json()["workflow_url"] == run_link
    deputy = _get(monkeypatch, OTHER, row["id"])
    assert deputy.status_code == 200 and deputy.json()["workflow_url"] == run_link
    assert _get(monkeypatch, THIRD, row["id"]).status_code == 404

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_deputies SET ends_at = :past WHERE artifact_id = :a"),
            {"past": datetime.now(UTC) - timedelta(minutes=1), "a": artifact_id},
        )
    assert _get(monkeypatch, OTHER, row["id"]).status_code == 404


def test_a_pending_approval_past_its_deadline_reads_expired_without_content_and_a_decided_one_shows_none(
    running, switch_on, monkeypatch, pg_engine
):
    row = _open_approval(running, (ApprovalSpec("person", "checker"),))
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_approvals SET expires_at = :past WHERE id = :id"),
            {"past": datetime.now(UTC) - timedelta(seconds=5), "id": row["id"]},
        )
    expired = _get(monkeypatch, THIRD, row["id"]).json()
    assert expired["state"] == "expired" and expired["content"] is None

    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_approvals SET expires_at = :future WHERE id = :id"),
            {"future": datetime.now(UTC) + timedelta(hours=1), "id": row["id"]},
        )
    assert _get(monkeypatch, THIRD, row["id"]).json()["content"] is not None
    from src.repositories import workflow_approvals_repo

    workflow_approvals_repo().decide(row["id"], approve=True, decided_by_user_id=THIRD, via="person", now=A._now())
    decided = _get(monkeypatch, THIRD, row["id"]).json()
    assert decided["state"] == "approved" and decided["content"] is None
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_approvals SET expires_at = :past WHERE id = :id"),
            {"past": datetime.now(UTC) - timedelta(seconds=5), "id": row["id"]},
        )
    assert _get(monkeypatch, THIRD, row["id"]).json()["state"] == "expired"


def test_a_decision_after_the_deadline_is_refused_even_when_the_caller_clock_is_early(running, switch_on, pg_engine):
    from src.repositories import workflow_approvals_repo

    row = _open_approval(running, (ApprovalSpec("person", "checker"),))
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_approvals SET expires_at = now() - interval '1 second' WHERE id = :id"),
            {"id": row["id"]},
        )
    early = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(ApprovalClosed):
        workflow_approvals_repo().decide(row["id"], approve=True, decided_by_user_id=THIRD, via="person", now=early)
    assert workflow_approvals_repo().get(row["id"])["state"] == "pending"


def test_an_inbox_notice_with_the_old_url_opens_the_approval_page():
    from app.api.notifications_inbox import _item

    old = {
        "id": "n1",
        "kind": A.APPROVAL_KIND,
        "title": "t",
        "body": None,
        "url": "/workflows/art-1?tab=approvals",
        "target_type": A.APPROVAL_TARGET,
        "target_id": "wfd-1",
        "created_at": datetime.now(UTC),
    }
    item = _item(old, THIRD)
    assert item.url == "/workflow-approvals/wfd-1"
    assert _item({**old, "kind": "other", "target_type": "x"}, THIRD).url == old["url"]


def test_a_deputy_of_the_child_workflow_sees_and_decides_what_the_child_asks(svc, switch_on, monkeypatch):  # noqa: F811
    from src.repositories import workflow_approvals_repo, workflow_runs_repo
    from src.workflows.engine import jobs

    monkeypatch.setattr(jobs, "kick_run", lambda root, **_: None)
    parent_saved, child_saved = _save(svc), _save(svc)
    parent = _running_run(_activate(parent_saved))
    child_activation = _activate(child_saved)
    runs = workflow_runs_repo()
    child, _ = runs.create_child_run(
        parent_run_id=parent["id"], parent_invocation_key="k", activation_id=child_activation["id"]
    )
    assert runs.transition(child["id"], ("queued",), "running")
    child = runs.get(child["id"])
    row = _open_approval(child, (ApprovalSpec("person"),))
    soon = datetime.now(UTC) + timedelta(days=1)
    _deputy(child_saved["artifact_id"], OTHER, soon)
    _deputy(parent_saved["artifact_id"], THIRD, soon)

    repo = workflow_approvals_repo()
    assert [r["id"] for r in repo.pending_for_user(OTHER, A._now())] == [row["id"]]
    assert repo.pending_for_user(THIRD, A._now()) == []
    assert A.view_approval(row["id"], OTHER)["state"] == "pending"
    with pytest.raises(NotEligible):
        A.view_approval(row["id"], THIRD)
    decided = A.decide_by_person(approval_id=row["id"], user_id=OTHER, approve=True, payload_hash=row["payload_hash"])
    assert decided["state"] == "approved"


def test_the_detail_says_where_each_field_comes_from_only_while_the_content_is_shown(
    running, switch_on, monkeypatch, pg_engine
):
    row = _open_approval(running, (ApprovalSpec("person", "checker"),), step_path="notify")
    origins = {o["field"]: o for o in _get(monkeypatch, THIRD, row["id"]).json()["origins"]}
    assert origins["channel"]["declared"] is True
    assert origins["channel"]["sources"][0]["kind"] == "binding"
    assert origins["channel"]["sources"][0]["binding"] == "channel"
    step_sources = [src for src in origins["text"]["sources"] if src["kind"] == "step"]
    assert step_sources[0]["step"] == "assess"
    assert step_sources[0]["producer"] == "agent"

    from src.repositories import workflow_approvals_repo

    workflow_approvals_repo().decide(row["id"], approve=True, decided_by_user_id=THIRD, via="person", now=A._now())
    decided = _get(monkeypatch, THIRD, row["id"]).json()
    assert decided["content"] is None and decided["origins"] is None


def test_origins_are_absent_when_the_step_is_not_in_the_pinned_definition(running, switch_on, monkeypatch):
    unmatched = _open_approval(running, (ApprovalSpec("person", "checker"),))
    shown = _get(monkeypatch, THIRD, unmatched["id"]).json()
    assert shown["content"] is not None and shown["origins"] is None


def test_origins_are_absent_when_the_contract_disagrees_with_the_pinned_definition(
    running, switch_on, monkeypatch, pg_engine
):
    row = _open_approval(running, (ApprovalSpec("person", "checker"),), step_path="notify")
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_invocations SET contract_name = 'artifact.update' WHERE id = :id"),
            {"id": row["invocation_id"]},
        )
    assert _get(monkeypatch, THIRD, row["id"]).json()["origins"] is None


def _nested_approval(svc, monkeypatch) -> tuple[dict, dict, dict, dict]:  # noqa: F811
    from src.repositories import workflow_runs_repo
    from src.workflows.engine import jobs

    monkeypatch.setattr(jobs, "kick_run", lambda root, **_: None)
    parent_saved, child_saved = _save(svc), _save(svc)
    parent = _running_run(_activate(parent_saved))
    runs = workflow_runs_repo()
    child, _ = runs.create_child_run(
        parent_run_id=parent["id"], parent_invocation_key="k", activation_id=_activate(child_saved)["id"]
    )
    assert runs.transition(child["id"], ("queued",), "running")
    row = _open_approval(runs.get(child["id"]), (ApprovalSpec("person"),))
    return parent_saved, child_saved, parent, row


def test_a_nested_approval_links_to_the_top_level_run_for_who_may_view_it(svc, switch_on, monkeypatch):  # noqa: F811
    parent_saved, child_saved, parent, row = _nested_approval(svc, monkeypatch)
    _deputy(child_saved["artifact_id"], OTHER, datetime.now(UTC) + timedelta(days=1))

    owner = _get(monkeypatch, OWNER, row["id"]).json()
    assert owner["workflow_url"] == f"/workflows/{parent_saved['artifact_id']}?tab=runs&run={parent['id']}"
    deputy = _get(monkeypatch, OTHER, row["id"]).json()
    assert deputy["workflow_url"] == f"/workflows/{child_saved['artifact_id']}?tab=runs"


def test_a_nested_rejection_reason_is_shown_only_to_an_editor_of_the_nested_workflow(svc, switch_on, monkeypatch):  # noqa: F811
    from src.workflows.engine import console

    parent_saved, _child_saved, parent, row = _nested_approval(svc, monkeypatch)
    A.decide_by_person(
        approval_id=row["id"], user_id=OWNER, approve=False, payload_hash=row["payload_hash"], reason="secret plan"
    )
    _deputy(parent_saved["artifact_id"], THIRD, datetime.now(UTC) + timedelta(days=1))

    artifact_id = parent_saved["artifact_id"]
    assert console.rejection_reason(parent["id"], artifact_id, {"id": OWNER}) == "secret plan"
    assert console.rejection_reason(parent["id"], artifact_id, {"id": THIRD}) == console.NESTED_REJECTION


ASK = """
workflow: human-demo
goal: "A named person answers before the run goes on"
trigger: {manual: true}
bindings:
  checker: {person: wf-other}
do:
  - ok_to_file:
      human: $bindings.checker
      task: "Is the intake complete?"
"""


def test_a_person_step_answer_schema_reaches_only_who_may_read_the_design(svc, switch_on):  # noqa: F811
    from src.repositories import workflow_runs_repo
    from src.workflows import service as workflows
    from src.workflows.canonical import parse_definition_text
    from src.workflows.engine import runs as engine_runs

    saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=parse_definition_text(ASK), artifacts_service=svc
    )
    run = _running_run(_activate(saved))
    workflow_runs_repo().ensure_step_run(run["id"], "ok_to_file")
    _deputy(saved["artifact_id"], THIRD, datetime.now(UTC) + timedelta(days=1))

    def step(user_id: str) -> dict:
        detail = engine_runs.inspect_run(user={"id": user_id}, caller_user_id=user_id, run_id=run["id"])
        return next(s for s in detail["steps"] if s["step_path"] == "ok_to_file")

    owner = step(OWNER)
    assert owner["person_step"] is True
    assert owner["answer_schema"]["properties"]["answer"]["type"] == "string"
    deputy = step(THIRD)
    assert deputy["person_step"] is True
    assert deputy["answer_schema"] is None


def test_a_nested_workflow_the_deputy_may_edit_keeps_its_answer_schema(svc, switch_on, monkeypatch, pg_engine):  # noqa: F811
    from src.repositories import workflow_runs_repo
    from src.workflows import service as workflows
    from src.workflows.canonical import parse_definition_text
    from src.workflows.engine import jobs
    from src.workflows.engine import runs as engine_runs

    monkeypatch.setattr(jobs, "kick_run", lambda root, **_: None)
    parent_saved = _save(svc)
    child_saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=parse_definition_text(ASK), artifacts_service=svc
    )
    parent = _running_run(_activate(parent_saved))
    runs = workflow_runs_repo()
    child, _ = runs.create_child_run(
        parent_run_id=parent["id"], parent_invocation_key="k", activation_id=_activate(child_saved)["id"]
    )
    runs.ensure_step_run(child["id"], "ok_to_file")
    _deputy(parent_saved["artifact_id"], THIRD, datetime.now(UTC) + timedelta(days=1))
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO artifact_user_grants (artifact_id, user_id, level) VALUES (:a, :u, 'manage')"),
            {"a": child_saved["artifact_id"], "u": THIRD},
        )

    detail = engine_runs.inspect_run(user={"id": THIRD}, caller_user_id=THIRD, run_id=parent["id"])
    nested = next(s for s in detail["steps"] if s["step_path"] == "ok_to_file")
    assert detail["console"]["definition"] is None
    assert nested["answer_schema"]["properties"]["answer"]["type"] == "string"


MESSAGE = """
workflow: message-demo
goal: "A person is told when the intake is filed"
trigger: {manual: true}
bindings:
  checker: {person: wf-other}
do:
  - tell_filed:
      human: $bindings.checker
      task: "The intake is filed."
      answer: none
"""


def test_a_message_only_person_step_is_not_one_a_person_answers(svc, switch_on):  # noqa: F811
    from src.repositories import workflow_runs_repo
    from src.workflows import service as workflows
    from src.workflows.canonical import parse_definition_text
    from src.workflows.engine import runs as engine_runs

    saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=parse_definition_text(MESSAGE), artifacts_service=svc
    )
    run = _running_run(_activate(saved))
    workflow_runs_repo().ensure_step_run(run["id"], "tell_filed")

    detail = engine_runs.inspect_run(user={"id": OWNER}, caller_user_id=OWNER, run_id=run["id"])
    message = next(s for s in detail["steps"] if s["step_path"] == "tell_filed")
    assert message["person_step"] is False
    assert message["answer_schema"] is None
