from __future__ import annotations

import pytest

from tests.db_pg import test_workflow_form_pg as form_case
from tests.db_pg.test_workflow_form_pg import ANSWER, FORM_FLOW, THIRD, _token, _world
from tests.db_pg.test_workflows_engine_pg import (  # noqa: F401
    OTHER,
    OWNER,
    _artifacts_env,
    _claim_authority_is_not_under_test,
)

pytestmark = pytest.mark.pg_only

svc = form_case.svc
switch = form_case.switch

MANUAL_FLOW = FORM_FLOW.replace(
    """trigger:
  form:
    fields:
      title: string
      "level?": [low, high]
      "count?": integer
    by: [$bindings.checker]
""",
    "trigger: {manual: true}\n",
)


def _card(client, aid: str, who: str, card: dict | None = None):
    params = {"offer": card["offer_id"], "activation": card["activation_id"]} if card else None
    return client.get(f"/api/workflows/{aid}/run-card", params=params, headers=_token(who))


def test_the_owner_runs_from_the_card_once_and_the_card_names_the_run(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid, activation = _world(svc, MANUAL_FLOW)

    shown = _card(client, aid, OWNER)
    assert shown.status_code == 200, shown.text
    card = shown.json()
    assert (card["version"], card["activation_id"], card["summary"]) == (1, activation["id"], "Triage a request")
    assert (card["budget_usd"], card["fields"], card["refusal"], card["delivery"]) == ("1", None, None, "link")
    assert card["live"] == {"allowed": True, "reason": None} and card["test"]["allowed"] is True

    stale = {"idempotency_key": f"run-card:{card['offer_id']}", "expected_activation_id": "wfa_older"}
    refused = client.post(f"/api/workflows/{aid}/runs", json=stale, headers=_token(OWNER))
    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "version_changed"

    key = {"idempotency_key": f"run-card:{card['offer_id']}", "expected_activation_id": activation["id"]}
    first = client.post(f"/api/workflows/{aid}/runs", json=key, headers=_token(OWNER))
    again = client.post(f"/api/workflows/{aid}/runs", json=key, headers=_token(OWNER))
    assert first.status_code == 201, first.text
    assert again.json()["id"] == first.json()["id"] and again.json()["created"] is False

    reloaded = _card(client, aid, OWNER, card).json()
    assert reloaded["started_live"]["id"] == first.json()["id"]
    assert reloaded["started_live"]["href"].endswith(f"?tab=runs&run={first.json()['id']}")
    assert reloaded["started_test"] is None and reloaded["offer_id"] == card["offer_id"]

    tests = [
        client.post(
            f"/api/workflows/{aid}/test-runs",
            json={
                "idempotency_key": f"run-card:{card['offer_id']}:{click}",
                "expected_activation_id": activation["id"],
            },
            headers=_token(OWNER),
        )
        for click in ("a1", "a2")
    ]
    assert [r.status_code for r in tests] == [201, 201] and tests[0].json()["id"] != tests[1].json()["id"]
    assert _card(client, aid, OWNER, card).json()["started_test"]["id"] == tests[1].json()["id"]


def test_a_named_submitter_sends_the_form_but_may_not_test_and_a_stranger_sees_nothing(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid, _activation = _world(svc)

    card = _card(client, aid, OTHER).json()
    assert card["fields"]["required"] == ["title"] and card["href"].endswith("/form")
    assert card["live"]["allowed"] is True
    assert card["test"]["allowed"] is False and card["test"]["reason"]

    sent = client.post(
        f"/api/workflows/{aid}/form-runs",
        json={
            "activation_id": card["activation_id"],
            "input": ANSWER,
            "idempotency_key": f"run-card:{card['offer_id']}",
        },
        headers=_token(OTHER),
    )
    assert sent.status_code == 201, sent.text
    reloaded = _card(client, aid, OTHER, card).json()
    assert reloaded["started_live"]["id"] == sent.json()["run_id"]
    assert reloaded["started_live"]["href"].endswith("/form")

    assert _card(client, aid, THIRD).status_code == 404


def test_a_deputy_is_refused_and_sees_nothing_of_the_definition(svc, seeded_app_both, switch):
    from datetime import UTC, datetime, timedelta

    from src.repositories import workflow_authority_repo

    client = seeded_app_both["client"]
    aid, _activation = _world(svc)
    workflow_authority_repo().set_deputy(aid, THIRD, OWNER, datetime.now(UTC) + timedelta(days=7))

    card = _card(client, aid, THIRD).json()
    assert card["refusal"]["code"] == "deputy_cannot_start"
    assert (card["summary"], card["fields"], card["budget_usd"]) == (None, None, None)


def test_a_paused_workflow_is_refused_with_its_reason(svc, seeded_app_both, switch):
    from src.workflows.operators import pause

    client = seeded_app_both["client"]
    aid, _activation = _world(svc, MANUAL_FLOW)
    pause(user_id=OWNER, artifact_id=aid)

    card = _card(client, aid, OWNER).json()
    assert card["refusal"]["code"] == "workflow_paused"
    assert card["live"]["allowed"] is False and card["test"]["allowed"] is False
    assert _card(client, aid, OWNER, {"offer_id": "nope", "activation_id": None}).status_code == 422


def test_a_chat_outside_the_web_gets_a_link_instead_of_the_card(svc, seeded_app_both, switch):
    from app.auth.access import mint_session_jwt
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    client = seeded_app_both["client"]
    aid, _activation = _world(svc, MANUAL_FLOW)
    email = f"{OWNER}@example.com"
    for surface, delivery in ((Surface.SLACK_DM, "link"), (Surface.WEB, "card")):
        session = chat_session_repo().create_session(user_email=email, surface=surface)
        token = {"Authorization": f"Bearer {mint_session_jwt(email, session.id)}"}
        card = client.get(f"/api/workflows/{aid}/run-card", headers=token).json()
        assert (card["delivery"], card["yours"], card["owner_name"]) == (delivery, True, None)
        assert (card["link"] or card["href"]).endswith(f"/workflows/{aid}")
