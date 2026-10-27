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
    _artifacts_env,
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

    with pytest.raises(consent_rules.ConsentInvalid):
        consent_rules.grant_consent(
            person_user_id=OTHER,
            artifact_id=artifact_id,
            connection=si.SENDER_CONNECTION,
            operations=["email.send"],
            resources=None,
            outputs=None,
            expires_at=None,
            succession_allowed=False,
            disclosure_digest="sha256:wrong",
        )
    with pytest.raises(consent_rules.ConsentNotRequested):
        consent_rules.grant_consent(
            person_user_id=THIRD,
            artifact_id=artifact_id,
            connection=si.SENDER_CONNECTION,
            operations=["email.send"],
            resources=None,
            outputs=None,
            expires_at=None,
            succession_allowed=False,
            disclosure_digest=req.disclosure_digest,
        )
    row = consent_rules.grant_consent(
        person_user_id=OTHER,
        artifact_id=artifact_id,
        connection=si.SENDER_CONNECTION,
        operations=["email.send"],
        resources=None,
        outputs=None,
        expires_at=None,
        succession_allowed=False,
        disclosure_digest=req.disclosure_digest,
    )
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
