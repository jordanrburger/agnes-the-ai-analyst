from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.workflows import consents as consent_rules
from src.workflows import sender_identity as si
from src.workflows import service as workflows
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


@pytest.fixture(autouse=True)
def _email_switches(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name in {"agent_workflows", "workflow_email_send"})


def _definition(to: list[str]) -> dict:
    return {
        "workflow": "partner-note",
        "version": 1,
        "owner": f"{OWNER}@example.com",
        "goal": "Send one note to a partner",
        "trigger": {"schedule": "every 3h"},
        "bindings": {
            "sender_person": {"person": f"{OTHER}@example.com"},
            "partner": {"email": "p@example.com"},
            "second": {"email": "Q@Example.com"},
        },
        "do": [
            {
                "note": {
                    "action": "email.send",
                    "input": {"to": to, "subject": "Hello", "body": "Hi there"},
                    "approval": "person($bindings.sender_person)",
                }
            }
        ],
    }


def _activation(artifact_id: str, pin: dict | None) -> dict:
    return {"artifact_id": artifact_id, "pins": {"sender_identity": pin} if pin else {}}


def _requirement(artifact_id: str, definition: dict) -> si.SenderRequirement:
    result = workflows.validate(definition, owner_user_id=OWNER, artifact_id=artifact_id)
    assert result.valid, [i.public() for i in result.errors]
    req = si.requirement(definition, result.disclosure)
    assert req is not None
    return req


def test_sender_consent_is_bound_to_recipients_and_revocation(svc):  # noqa: F811
    from src.repositories import workflow_authority_repo

    definition = _definition(["$bindings.partner", "$bindings.second"])
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=definition, artifacts_service=svc)
    artifact_id = saved["artifact_id"]
    req = _requirement(artifact_id, definition)
    assert req.recipients == ("p@example.com", "q@example.com")
    assert req.sender_user_id == OTHER

    def grant(person=OTHER, **over):
        args = {
            "person_user_id": person,
            "artifact_id": artifact_id,
            "connection": si.SENDER_CONNECTION,
            "operations": ["email.send"],
            "resources": list(req.recipients),
            "outputs": None,
            "expires_at": None,
            "succession_allowed": False,
            "disclosure_digest": req.disclosure_digest,
            "contract_fingerprint": req.contract_fingerprint,
            "definition_version": 1,
        }
        args.update(over)
        return consent_rules.grant_consent(**args)

    for bad in (
        {"disclosure_digest": "sha256:wrong"},
        {"contract_fingerprint": "sha256:wrong"},
        {"resources": ["p@example.com"]},
        {"resources": None},
        {"definition_version": None},
        {"definition_version": 7},
    ):
        with pytest.raises(consent_rules.ConsentInvalid):
            grant(**bad)
    with pytest.raises(consent_rules.ConsentNotRequested):
        grant(person=THIRD)
    row = grant()
    assert row["scope"]["recipients"] == ["p@example.com", "q@example.com"]

    live = workflow_authority_repo().live_consents(artifact_id, datetime.now(UTC))
    assert si.live_sender_row(live, req)["id"] == row["id"]
    pin = si.pin_for(req, row)

    narrower = _definition(["$bindings.partner"])
    assert si.live_sender_row(live, _requirement(artifact_id, narrower)) is None

    assert si.authorize_problem(_activation(artifact_id, pin), definition, OWNER, live, ("p@example.com",)) is None
    problem = si.authorize_problem(_activation(artifact_id, pin), definition, OWNER, live, ("x@example.com",))
    assert problem is not None and problem[0] == "sender_consent_scope"
    assert si.authorize_problem(_activation(artifact_id, None), definition, OWNER, live, ())[0] == (
        "sender_consent_missing"
    )

    consent_rules.revoke_consent(user_id=OTHER, artifact_id=artifact_id, consent_id=row["id"])
    after = workflow_authority_repo().live_consents(artifact_id, datetime.now(UTC))
    gone = si.authorize_problem(_activation(artifact_id, pin), definition, OWNER, after, ("p@example.com",))
    assert gone is not None and gone[0] == "sender_consent_not_live"


def test_the_owner_sending_in_their_own_name_needs_no_consent(svc):  # noqa: F811
    definition = _definition(["$bindings.partner"])
    definition["bindings"]["sender_person"] = {"person": f"{OWNER}@example.com"}
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=definition, artifacts_service=svc)
    assert si.authorize_problem(_activation(saved["artifact_id"], None), definition, OWNER, [], ()) is None


def test_a_grant_reviewed_on_version_a_is_refused_after_version_b_is_saved(svc):  # noqa: F811
    first = _definition(["$bindings.partner"])
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=first, artifacts_service=svc)
    artifact_id = saved["artifact_id"]
    reviewed = _requirement(artifact_id, first)

    second = _definition(["$bindings.partner"])
    second["bindings"]["partner"] = {"email": "mallory@example.com"}
    workflows.add_version(
        actor={"id": OWNER},
        artifact_id=artifact_id,
        raw=second,
        base_version=1,
        note=None,
        artifacts_service=svc,
    )

    with pytest.raises(consent_rules.ConsentInvalid):
        consent_rules.grant_consent(
            person_user_id=OTHER,
            artifact_id=artifact_id,
            connection=si.SENDER_CONNECTION,
            operations=["email.send"],
            resources=list(reviewed.recipients),
            outputs=None,
            expires_at=None,
            succession_allowed=False,
            disclosure_digest=reviewed.disclosure_digest,
            contract_fingerprint=reviewed.contract_fingerprint,
            definition_version=1,
        )

    current = _requirement(artifact_id, second)
    row = consent_rules.grant_consent(
        person_user_id=OTHER,
        artifact_id=artifact_id,
        connection=si.SENDER_CONNECTION,
        operations=["email.send"],
        resources=list(current.recipients),
        outputs=None,
        expires_at=None,
        succession_allowed=False,
        disclosure_digest=current.disclosure_digest,
        contract_fingerprint=current.contract_fingerprint,
        definition_version=2,
    )
    assert row["scope"]["recipients"] == ["mallory@example.com"]
    assert row["scope"]["definition_version"] == 2


def test_the_sender_consent_covers_the_domain_that_receives_replies(svc, monkeypatch):  # noqa: F811
    from datetime import UTC, datetime

    from src.repositories import workflow_authority_repo
    from src.workflows import reply_mailbox as rm

    monkeypatch.setattr(rm, "reply_address_template", lambda: "agnes-replies+{token}@replies.example.com")
    definition = _definition(["$bindings.partner"])
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=definition, artifacts_service=svc)
    artifact_id = saved["artifact_id"]
    req = _requirement(artifact_id, definition)
    assert req.reply_domain == "replies.example.com"
    row = consent_rules.grant_consent(
        person_user_id=OTHER,
        artifact_id=artifact_id,
        connection=si.SENDER_CONNECTION,
        operations=["email.send"],
        resources=list(req.recipients),
        outputs=None,
        expires_at=None,
        succession_allowed=False,
        disclosure_digest=req.disclosure_digest,
        contract_fingerprint=req.contract_fingerprint,
        definition_version=1,
    )
    assert row["scope"]["reply_domain"] == "replies.example.com"
    live = workflow_authority_repo().live_consents(artifact_id, datetime.now(UTC))
    assert si.live_sender_row(live, req) is not None

    monkeypatch.setattr(rm, "reply_address_template", lambda: "agnes-replies+{token}@elsewhere.example.com")
    moved = _requirement(artifact_id, definition)
    assert si.live_sender_row(live, moved) is None


def test_a_reconciled_send_keeps_its_durable_record_and_its_replies_stay_readable(svc):  # noqa: F811
    from src.repositories import workflow_engine_repo, workflow_runs_repo
    from src.workflows.actions import email

    saved = _save(svc)
    run = _running_run(_activate(saved))
    step = workflow_runs_repo().ensure_step_run(run["id"], "do[0].note")
    engine = workflow_engine_repo()
    record = {
        "message_id": "<wf-" + "a" * 32 + "@agnes.invalid>",
        "reply_address": "agnes-replies+abcdefghijklmnopqrst@agnes.invalid",
        "mailbox": "bot@imap.agnes.invalid",
        "recipients": ["a@example.invalid"],
        "send_started_at": "2026-10-27T12:00:00+00:00",
    }
    engine.update_step(run["root_run_id"], step["id"], fence=None, decision={"send_record": record})
    recovered_output = {
        "ref": record["message_id"],
        "message_id": record["message_id"],
        "recipients": ["a@example.invalid"],
    }
    assert engine.finish_step(
        run["root_run_id"],
        step["id"],
        "succeeded",
        {"recovered": True, "invocation_id": "inv_1"},
        recovered_output,
        fence=None,
    )
    row = engine.get_step(step["id"])
    assert row["decision"]["send_record"] == record
    assert row["decision"]["recovered"] is True

    resolved = email.resolve_send(
        engine.steps_for_root(run["root_run_id"]),
        run_id=run["id"],
        branch="",
        iteration=0,
        step_name="note",
        rendered=recovered_output,
        mode="live",
    )
    assert resolved.mailbox == "bot@imap.agnes.invalid"
    assert resolved.reply_address == record["reply_address"]


def test_a_stale_acknowledgement_cannot_consent_to_a_new_reply_domain(svc, monkeypatch):  # noqa: F811
    from src.workflows import reply_mailbox as rm

    monkeypatch.setattr(rm, "reply_address_template", lambda: "agnes-replies+{token}@first.example.com")
    definition = _definition(["$bindings.partner"])
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=definition, artifacts_service=svc)
    artifact_id = saved["artifact_id"]
    reviewed = _requirement(artifact_id, definition)

    monkeypatch.setattr(rm, "reply_address_template", lambda: "agnes-replies+{token}@second.example.com")
    with pytest.raises(consent_rules.ConsentInvalid):
        consent_rules.grant_consent(
            person_user_id=OTHER,
            artifact_id=artifact_id,
            connection=si.SENDER_CONNECTION,
            operations=["email.send"],
            resources=list(reviewed.recipients),
            outputs=None,
            expires_at=None,
            succession_allowed=False,
            disclosure_digest=reviewed.disclosure_digest,
            contract_fingerprint=reviewed.contract_fingerprint,
            definition_version=1,
        )
    assert _requirement(artifact_id, definition).disclosure_digest != reviewed.disclosure_digest


def _record_ctx(run, step, fence=None):
    from types import SimpleNamespace

    return SimpleNamespace(root_run_id=run["root_run_id"], step_run_id=step["id"], fence=fence)


def test_a_stale_snapshot_update_cannot_erase_the_send_record(svc):  # noqa: F811
    from src.repositories import workflow_engine_repo, workflow_runs_repo
    from src.workflows.actions import email

    run = _running_run(_activate(_save(svc)))
    step = workflow_runs_repo().ensure_step_run(run["id"], "do[0].note")
    engine = workflow_engine_repo()
    stale = engine.get_step(step["id"])
    record = {
        "message_id": "<wf-x@agnes.invalid>",
        "reply_address": "r@agnes.invalid",
        "mailbox": "b@h",
        "recipients": ["a@x.invalid"],
        "send_started_at": "2026-10-27T12:00:00+00:00",
    }
    email.persist_send_record(_record_ctx(run, step), record)
    engine.update_step(
        run["root_run_id"],
        step["id"],
        fence=None,
        state="blocked",
        decision={**(stale["decision"] or {}), "outcome_unknown": True},
    )
    after = engine.get_step(step["id"])
    assert after["decision"]["send_record"] == record
    assert after["decision"]["outcome_unknown"] is True


def test_the_record_is_merged_without_replacing_what_the_step_already_decided(svc):  # noqa: F811
    from src.repositories import workflow_engine_repo, workflow_runs_repo
    from src.workflows.actions import email

    run = _running_run(_activate(_save(svc)))
    step = workflow_runs_repo().ensure_step_run(run["id"], "do[0].note")
    engine = workflow_engine_repo()
    engine.update_step(run["root_run_id"], step["id"], fence=None, decision={"waiting": "approval"})
    email.persist_send_record(
        _record_ctx(run, step),
        {
            "message_id": "m",
            "reply_address": "r",
            "mailbox": "b",
            "recipients": ["a"],
            "send_started_at": "2026-10-27T12:00:00+00:00",
        },
    )
    decision = engine.get_step(step["id"])["decision"]
    assert decision["waiting"] == "approval" and decision["send_record"]["message_id"] == "m"


def test_a_worker_that_lost_its_lease_cannot_save_the_record(svc):  # noqa: F811
    from src.repositories import workflow_engine_repo, workflow_runs_repo
    from src.workflows.actions import email
    from src.workflows.fence import LeaseLost
    from src.workflows.fence import Fence

    run = _running_run(_activate(_save(svc)))
    step = workflow_runs_repo().ensure_step_run(run["id"], "do[0].note")
    with pytest.raises(LeaseLost):
        email.persist_send_record(
            _record_ctx(run, step, Fence("no-such-job", "token")),
            {
                "message_id": "m",
                "reply_address": "r",
                "mailbox": "b",
                "recipients": ["a"],
                "send_started_at": "2026-10-27T12:00:00+00:00",
            },
        )
    assert "send_record" not in (workflow_engine_repo().get_step(step["id"])["decision"] or {})


def test_a_sender_consent_covers_data_read_by_a_nested_child(svc, monkeypatch):  # noqa: F811
    from src.repositories import table_registry_repo, workflow_authority_repo

    monkeypatch.setattr(
        "app.switches.switch_value",
        lambda name: name in {"agent_workflows", "workflow_email_send", "workflow_data_reads"},
    )
    table_registry_repo().register(id="t_orders", name="orders", source_type="keboola", query_mode="local")
    child = workflows.create_workflow(
        actor={"id": OWNER},
        title=None,
        raw={
            "workflow": "reader",
            "goal": "Read orders",
            "trigger": "manual",
            "budget": {"usd": 1},
            "do": [{"q": {"call": "agnes.query", "input": {"sql": "select id from orders"}}}],
        },
        artifacts_service=svc,
    )
    definition = _definition(["$bindings.partner"])
    definition["do"].insert(0, {"kid": {"workflow": child["artifact_id"], "digest": child["digest"]}})
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=definition, artifacts_service=svc)
    artifact_id = saved["artifact_id"]

    result = workflows.validate(definition, owner_user_id=OWNER, artifact_id=artifact_id, actor={"id": OWNER})
    assert result.valid, [i.public() for i in result.errors]
    req = si.requirement(definition, result.disclosure)
    assert ["agnes_table", "t_orders"] in si.disclosure_sources(definition, result.disclosure)

    row = consent_rules.grant_consent(
        person_user_id=OTHER,
        artifact_id=artifact_id,
        connection=si.SENDER_CONNECTION,
        operations=["email.send"],
        resources=list(req.recipients),
        outputs=None,
        expires_at=None,
        succession_allowed=False,
        disclosure_digest=req.disclosure_digest,
        contract_fingerprint=req.contract_fingerprint,
        definition_version=1,
    )
    pin = si.pin_for(req, row)
    live = workflow_authority_repo().live_consents(artifact_id, datetime.now(UTC))
    assert si.authorize_problem(_activation(artifact_id, pin), definition, OWNER, live, ("p@example.com",)) is None


def test_an_invalid_newer_draft_does_not_block_consent_to_the_valid_active_version(svc, monkeypatch):  # noqa: F811
    import sqlalchemy as sa

    from src.repositories import workflow_activations_repo, workflow_authority_repo, workflows_repo

    first = _definition(["$bindings.partner"])
    saved = workflows.create_workflow(actor={"id": OWNER}, title=None, raw=first, artifacts_service=svc)
    artifact_id = saved["artifact_id"]
    reviewed = _requirement(artifact_id, first)
    workflows.add_version(
        actor={"id": OWNER}, artifact_id=artifact_id, raw=first, base_version=1, note=None, artifacts_service=svc
    )
    with workflows_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE workflow_versions SET definition = CAST(:d AS jsonb) WHERE version_number = 2"),
            {"d": '{"workflow": "broken"}'},
        )
    monkeypatch.setattr(type(workflow_activations_repo()), "get_active", lambda self, aid: {"version_number": 1})

    def grant(version):
        return consent_rules.grant_consent(
            person_user_id=OTHER,
            artifact_id=artifact_id,
            connection=si.SENDER_CONNECTION,
            operations=["email.send"],
            resources=list(reviewed.recipients),
            outputs=None,
            expires_at=None,
            succession_allowed=False,
            disclosure_digest=reviewed.disclosure_digest,
            contract_fingerprint=reviewed.contract_fingerprint,
            definition_version=version,
        )

    with pytest.raises(consent_rules.ConsentInvalid):
        grant(2)
    assert grant(1)["person_user_id"] == OTHER
