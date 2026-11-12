from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

ACTION = "workflow.run.finish"


def _refs(invocations: list[dict[str, Any]]) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for invocation in invocations:
        if invocation.get("effect") != "write":
            continue
        for receipt in invocation.get("receipts") or []:
            ref = receipt.get("provider_ref")
            if ref:
                found.append({"contract": str(invocation["contract_name"]), "ref": str(ref)})
    return found


def record_finished_run(root_run_id: str) -> None:
    from src.audit_helpers import log_safe
    from src.repositories import workflow_activations_repo, workflow_engine_repo

    try:
        engine = workflow_engine_repo()
        run = engine.get_run(root_run_id)
        if run is None or run["parent_run_id"] is not None:
            return
        activation = workflow_activations_repo().get(run["activation_id"]) or {}
        log_safe(
            user_id=None,
            action=ACTION,
            resource=run["artifact_id"],
            params={
                "run_id": run["id"],
                "mode": run["mode"],
                "trigger_kind": run["trigger_kind"],
                "version_number": activation.get("version_number"),
                "execution_user_id": run["owner_user_id"],
                "activated_by": activation.get("activated_by"),
                "initiator_user_id": run["initiator_user_id"],
                "state": run["state"],
                "error": (run.get("error") or "")[:300] or None,
                "started_at": run["started_at"].isoformat() if run.get("started_at") else None,
                "finished_at": run["finished_at"].isoformat() if run.get("finished_at") else None,
                "refs": _refs(engine.invocations_for_root(root_run_id)),
            },
        )
    except Exception:
        logger.warning("workflow run %s: the finish record was not written", root_run_id, exc_info=True)
