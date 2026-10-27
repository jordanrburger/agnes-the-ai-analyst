from __future__ import annotations

import json
import logging
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from src.workflows.errors import NotEligible, WorkflowError
from src.workflows.readiness import Prober, ReadinessReport, readiness

logger = logging.getLogger(__name__)


class NotReady(WorkflowError):
    code = "not_ready"

    def __init__(self, report: ReadinessReport):
        super().__init__("the workflow is not ready to be activated")
        self.report = report


class FeatureOff(WorkflowError):
    code = "feature_disabled"


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _require_owner(user_id: str, artifact_id: str) -> dict[str, Any]:
    from src.repositories import workflows_repo

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise WorkflowError("no such workflow")
    if workflow["owner_user_id"] != user_id:
        raise NotEligible("only the workflow's owner can do this")
    return workflow


def check_readiness(
    *,
    artifact_id: str,
    version_number: int | None = None,
    acknowledged: Collection[str] = (),
    probe: bool = True,
    prober: Prober | None = None,
) -> ReadinessReport:
    return readiness(artifact_id, version_number, acknowledged=acknowledged, probe=probe, prober=prober)


def activate(
    *,
    user_id: str,
    artifact_id: str,
    version_number: int | None = None,
    acknowledged: Collection[str] = (),
    prober: Prober | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    from app.instance_config import get_agent_workflows_enabled
    from src.repositories import workflow_activations_repo, workflows_repo

    _require_owner(user_id, artifact_id)
    if version_number is None:
        latest = workflows_repo().latest_version(artifact_id)
        if latest is None:
            raise WorkflowError("the workflow has no version")
        version_number = int(latest["version_number"])
    report = readiness(artifact_id, version_number, acknowledged=set(acknowledged), probe=True, prober=prober)
    if not report.ready or report.digest is None or report.authority_epoch is None:
        raise NotReady(report)
    if not get_agent_workflows_enabled():
        raise FeatureOff("workflows were turned off while the check ran")
    stamp = (now or datetime.now(UTC)).isoformat()
    acknowledgements = [
        {
            "pair_id": pair["pair_id"],
            "source": pair["source"],
            "destination": pair["destination"],
            "text": pair["text"],
            "acknowledged_by": user_id,
            "at": stamp,
        }
        for pair in report.disclosure["acknowledgements_required"]
    ]
    activation = workflow_activations_repo().activate(
        artifact_id=artifact_id,
        version_number=int(report.version_number or version_number),
        expected_digest=report.digest,
        activated_by=user_id,
        expected_epoch=report.authority_epoch,
        expect_current=report.current_activation_id,
        pins=_json_safe(report.pins),
        execution_snapshot=_json_safe(report.execution_snapshot),
        acknowledgements=_json_safe(acknowledgements),
    )
    _tell_agent_owners(activation, user_id, artifact_id)
    logger.info(
        "workflow activated artifact=%s version=%s activation=%s epoch=%s",
        artifact_id,
        activation["version_number"],
        activation["id"],
        activation["authority_epoch"],
    )
    return activation


def _tell_agent_owners(activation: dict[str, Any], activator: str, artifact_id: str) -> None:
    from src.workflows.notify import deliver

    snapshot = (activation.get("execution_snapshot") or {}).get("agents") or {}
    for step, entry in snapshot.items():
        owner = entry.get("agent_owner_user_id")
        if not owner or owner == activator:
            continue
        deliver(
            owner,
            {
                "kind": "workflow_shared_agent",
                "title": "Your agent is used in a workflow",
                "body": f"Agent {entry.get('slug')} runs step {step} of a workflow whose owner you shared it with",
                "event_key": f"workflow-shared-agent:{activation['id']}:{entry.get('agent_id')}:{step}",
                "url": f"/artifacts/{artifact_id}",
                "target_type": "artifact",
                "target_id": artifact_id,
            },
        )


def deactivate(*, user_id: str, artifact_id: str) -> dict[str, Any]:
    from src.repositories import workflow_activations_repo

    _require_owner(user_id, artifact_id)
    repo = workflow_activations_repo()
    active = repo.get_active(artifact_id)
    if active is None:
        return {"deactivated": False, "activation_id": None}
    return {"deactivated": repo.retire(active["id"], by_owner=user_id), "activation_id": active["id"]}


def list_activations(artifact_id: str) -> list[dict[str, Any]]:
    from src.repositories import workflow_activations_repo

    return workflow_activations_repo().list_for_artifact(artifact_id)
