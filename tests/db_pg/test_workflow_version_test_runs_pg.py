from __future__ import annotations

import pytest

from src.workflows import activation as act
from src.workflows import service as workflows
from src.workflows.canonical import parse_definition_text
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg
from tests.db_pg.test_workflows_engine_pg import (  # noqa: F401
    OTHER,
    OWNER,
    _artifacts_env,
    _claim_authority_is_not_under_test,
)

pytestmark = pytest.mark.pg_only

FLOW = """
workflow: weekly
goal: "{goal}"
trigger: {{manual: true}}
budget: {{usd: 1}}
bindings:
  triager: {{person: {person}}}
do:
  - first:
      human: $bindings.triager
      task: "Check the week"
"""


@pytest.fixture
def svc(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.artifacts.service import service
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, OTHER):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    return service()


@pytest.fixture
def switch(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, *a, **k: True if name == "agent_workflows" else real(name, *a, **k),
    )


def _token(user_id: str) -> dict:
    from app.auth.jwt import create_access_token

    return _auth(create_access_token(user_id, f"{user_id}@example.com"))


def _flow(goal: str, person: str = f"{OWNER}@example.com") -> dict:
    return parse_definition_text(FLOW.format(goal=goal, person=person))


def _world(svc) -> str:
    saved = workflows.create_workflow(
        actor={"id": OWNER}, title=None, raw=_flow("Say what changed"), artifacts_service=svc
    )
    aid = saved["artifact_id"]
    act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=[], prober=None)
    workflows.add_version(
        actor={"id": OWNER},
        artifact_id=aid,
        raw=_flow("Say what changed this week"),
        base_version=1,
        note=None,
        artifacts_service=svc,
    )
    return aid


def test_owner_and_editor_test_a_saved_version_on_a_snapshot_only_test_runs_use(svc, seeded_app_both, switch):
    from src.db_pg import get_engine
    from src.repositories import artifacts_repo, workflow_activations_repo, workflow_runs_repo
    from src.workflows.authority import Operation, authorize_operation
    from src.workflows.engine.coordinator import Coordinator
    from src.workflows.errors import ActivationInactive

    client = seeded_app_both["client"]
    aid = _world(svc)
    owner, editor = _token(OWNER), _token(OTHER)
    path = f"/api/workflows/{aid}/test-runs"

    started = client.post(path, json={"version": 2, "idempotency_key": "k1"}, headers=owner)
    assert started.status_code == 201, started.text
    run = started.json()
    snapshot = workflow_activations_repo().get(run["activation_id"])
    assert (snapshot["state"], snapshot["version_number"], run["mode"]) == ("test", 2, "test")
    assert workflow_activations_repo().get_active(aid)["version_number"] == 1
    again = client.post(path, json={"version": 2, "idempotency_key": "k1"}, headers=owner).json()
    assert (again["id"], again["created"]) == (run["id"], False)

    shown = client.get(f"/api/workflows/{aid}", headers=owner).json()
    assert shown["can_test_versions"] is True and shown["active_version"] == 1
    assert {v["version_number"]: v["last_activation"] for v in shown["versions"]}[2] is None
    assert all(a["state"] != "test" for a in act.list_activations(aid))
    with pytest.raises(ActivationInactive):
        workflow_runs_repo().create_root_run(
            activation_id=snapshot["id"], initiator_user_id=OWNER, trigger_kind="manual", trigger_key=None
        )

    Coordinator().tick(run["id"])
    ticked = workflow_runs_repo().get(run["id"])
    assert ticked["state"] not in ("failed", "rejected"), ticked["error"]
    denials = authorize_operation(Operation(run["id"], "linear.read_comments")).denials
    assert "activation_inactive" not in {d.code for d in denials}

    assert client.post(path, json={"version": 2}, headers=editor).status_code in (403, 404)
    with get_engine().begin() as conn:
        artifacts_repo().upsert_user_grant_in(conn, aid, OTHER, "manage", actor_id=OWNER)
    by_editor = client.post(path, json={"version": 2}, headers=editor)
    assert by_editor.status_code == 201, by_editor.text
    assert by_editor.json()["initiator_user_id"] == OTHER
    assert client.post(path, json={}, headers=editor).status_code == 201
    replay = client.post(path, json={"replay_run_id": run["id"]}, headers=editor)
    assert (replay.status_code, replay.json()["detail"]["error"]) == (403, "not_owner")

    console = client.get(f"/api/workflow-runs/{run['id']}", headers=owner).json()["console"]
    assert (console["version_test"], console["definition_version"]) == (True, 2)


def test_a_version_with_a_blocker_or_combined_with_a_seed_is_refused(svc, seeded_app_both, switch):
    client = seeded_app_both["client"]
    aid = _world(svc)
    workflows.add_version(
        actor={"id": OWNER},
        artifact_id=aid,
        raw=_flow("Ask someone who left", person="gone@example.com"),
        base_version=2,
        note=None,
        artifacts_service=svc,
    )
    owner = _token(OWNER)
    path = f"/api/workflows/{aid}/test-runs"

    blocked = client.post(path, json={"version": 3}, headers=owner)
    assert (blocked.status_code, blocked.json()["detail"]["error"]) == (409, "not_ready"), blocked.text
    missing = client.post(path, json={"version": 9}, headers=owner)
    assert (missing.status_code, missing.json()["detail"]["error"]) == (404, "version_not_found")
    mixed = client.post(path, json={"version": 2, "replay_run_id": "wfr_x"}, headers=owner)
    assert (mixed.status_code, mixed.json()["detail"]["error"]) == (422, "invalid_request")


def test_an_editor_tests_only_a_version_the_owner_saved_or_activated(svc, seeded_app_both, switch):
    from src.db_pg import get_engine
    from src.repositories import artifacts_repo

    client = seeded_app_both["client"]
    aid = _world(svc)
    owner, editor = _token(OWNER), _token(OTHER)
    with get_engine().begin() as conn:
        artifacts_repo().upsert_user_grant_in(conn, aid, OTHER, "manage", actor_id=OWNER)
    saved = client.post(
        f"/api/workflows/{aid}/versions",
        json={"definition": _flow("Say what changed, by the Editor"), "base_version": 2},
        headers=editor,
    )
    assert saved.status_code == 201, saved.text
    path = f"/api/workflows/{aid}/test-runs"

    refused = client.post(path, json={"version": 3}, headers=editor)
    assert (refused.status_code, refused.json()["detail"]["error"]) == (403, "owner_must_test"), refused.text
    shown = {v["version_number"]: v for v in client.get(f"/api/workflows/{aid}", headers=editor).json()["versions"]}
    assert shown[3]["test_refusal"] and shown[2]["test_refusal"] is None
    owners_view = client.get(f"/api/workflows/{aid}", headers=owner).json()["versions"]
    assert all(v["test_refusal"] is None for v in owners_view)
    assert client.post(path, json={"version": 3}, headers=owner).status_code == 201

    act.activate(user_id=OWNER, artifact_id=aid, version_number=3, acknowledged=[], prober=None)
    act.activate(user_id=OWNER, artifact_id=aid, version_number=1, acknowledged=[], prober=None)
    assert client.post(path, json={"version": 3}, headers=editor).status_code == 201
