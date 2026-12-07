from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from typing import Any

logger = logging.getLogger(__name__)


def pinned_agent_matches(snapshot: Mapping[str, Any], agents: Mapping[str, Mapping[str, Any]] | None = None) -> bool:
    from src.repositories import agents_repo
    from src.workflows import rights

    pinned = snapshot.get("agent_digest")
    agent_id = snapshot.get("agent_id")
    if not pinned or not agent_id:
        return False
    agent = (
        agents.get(str(agent_id))
        if agents is not None
        else agents_repo().get_by_id(str(agent_id), include_managed=True)
    )
    if agent is None or agent.get("deleted_at") is not None:
        return False
    try:
        return rights.agent_digest(dict(agent)) == pinned
    except Exception:
        logger.warning("the digest of agent %s could not be computed", agent_id, exc_info=True)
        return False


def stopped_artifacts(artifact_ids: list[str]) -> set[str]:
    from src.repositories import agents_repo, workflow_activations_repo

    rows = workflow_activations_repo().active_snapshots(artifact_ids)
    pins: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        agents = ((row["execution_snapshot"] or {}).get("agents")) or {}
        pins[row["artifact_id"]] = [s for s in agents.values() if isinstance(s, Mapping) and s.get("agent_id")]
    wanted = {str(s["agent_id"]) for snaps in pins.values() for s in snaps}
    found = agents_repo().get_by_ids(sorted(wanted), include_managed=True) if wanted else {}
    return {aid for aid, snaps in pins.items() if any(not pinned_agent_matches(s, found) for s in snaps)}


def agent_changes(
    activation: Mapping[str, Any] | None, may_name: Callable[[str], bool] | None = None
) -> list[dict[str, Any]]:
    if activation is None:
        return []
    from src.repositories import agents_repo

    pinned = ((activation.get("execution_snapshot") or {}).get("agents")) or {}
    steps = {name: snap for name, snap in pinned.items() if isinstance(snap, Mapping) and snap.get("agent_id")}
    agents = agents_repo().get_by_ids([str(s["agent_id"]) for s in steps.values()], include_managed=True)
    out: list[dict[str, Any]] = []
    for step, snap in steps.items():
        if pinned_agent_matches(snap):
            continue
        agent = agents.get(str(snap["agent_id"])) or {}
        named = may_name is None or may_name(str(snap["agent_id"]))
        out.append(
            {
                "step": step,
                "agent_id": str(snap["agent_id"]) if named else None,
                "agent_name": (agent.get("name") or snap.get("slug")) if named else None,
                "agent_gone": not agent or agent.get("deleted_at") is not None,
                "step_title": None,
            }
        )
    if out:
        from src.repositories import workflows_repo
        from src.workflows import definition_view

        version = workflows_repo().get_version(str(activation["artifact_id"]), int(activation["version_number"]))
        definition = (version or {}).get("definition") or {}
        for change in out:
            body = definition_view.step_body(definition, change["step"]) or {}
            title = body.get("title")
            change["step_title"] = title.strip() if isinstance(title, str) and title.strip() else None
    return out


def workflows_using_agent(user: Any, agent_id: str) -> dict[str, Any]:
    from app.artifacts.access import at_least, effective_level
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.repositories import artifacts_repo, workflow_activations_repo, workflows_repo
    from src.workflows import exposure

    rows = workflow_activations_repo().active_using_agent(agent_id)
    if not rows:
        return {"data": [], "hidden_count": 0}
    artifacts = artifacts_repo().get_many([r["artifact_id"] for r in rows])
    shown = exposure.workflow_filter(user)
    data: list[dict[str, Any]] = []
    hidden = 0
    for row in rows:
        artifact = artifacts.get(row["artifact_id"])
        if artifact is None or artifact.get("status") == "trashed":
            continue
        workflow = workflows_repo().get(row["artifact_id"]) or {"owner_user_id": row["owner_user_id"]}
        level = None if isinstance(user, PRINCIPAL_TYPES) else effective_level(user, artifact)
        if not shown(workflow) or level is None or not at_least(level, "read"):
            hidden += 1
            continue
        pinned = (row["execution_snapshot"] or {}).get("agents") or {}
        steps = [s for s, snap in pinned.items() if isinstance(snap, Mapping) and snap.get("agent_id") == agent_id]
        data.append(
            {
                "artifact_id": row["artifact_id"],
                "title": artifact.get("title"),
                "version": row["version_number"],
                "steps": steps,
                "stopped": any(not pinned_agent_matches(pinned[s]) for s in steps),
            }
        )
    return {"data": data, "hidden_count": hidden}
