from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

PROVIDER_CONNECTIONS = ("linear", "slack", "jira")


@dataclass(frozen=True)
class RightsResult:
    ok: bool
    code: str
    message: str
    source_id: str | None = None


_OK = RightsResult(True, "ok", "")


def user_is_active(user_id: str | None) -> bool:
    if not user_id:
        return False
    from src.repositories import users_repo

    row = users_repo().get_by_id(user_id)
    return row is not None and row.get("active") is not False


def user_by_email(email: str) -> dict[str, Any] | None:
    from src.repositories import users_repo

    return users_repo().get_by_email_ci(email)


def person_id(reference: str) -> str:
    if "@" not in reference:
        return reference
    row = user_by_email(reference.strip())
    return str(row["id"]) if row else reference


def norm_connection(name: str) -> str:
    return str(name).strip().casefold()


def resolve_connection(value: str) -> dict[str, Any] | None:
    from src.repositories import mcp_sources_repo

    repo = mcp_sources_repo()
    found = repo.get(value) or repo.get_by_name(value)
    if found is not None:
        return found
    wanted = norm_connection(value)
    folded = [row for row in repo.list_all() if norm_connection(row.get("name") or "") == wanted]
    return folded[0] if len(folded) == 1 else None


def find_connection(name: str) -> dict[str, Any] | None:
    return resolve_connection(name)


def connection_rights(user_id: str, connection: str) -> RightsResult:
    source = find_connection(connection)
    if source is None:
        return RightsResult(False, "connection_unknown", f"no connection named {connection!r} is set up")
    return source_rights(user_id, source["id"], connection)


def source_rights(user_id: str, source_id: str, label: str | None = None) -> RightsResult:
    from src.repositories import mcp_sources_repo

    source = mcp_sources_repo().get(source_id)
    connection = label or (source or {}).get("name") or source_id
    if source is None:
        return RightsResult(False, "connection_unknown", f"connection {connection!r} no longer exists")
    if source.get("enabled") is False:
        return RightsResult(False, "connection_disabled", f"connection {connection!r} is turned off", source["id"])
    from app.api.mcp_policy import visible_mcp_source_ids

    if source["id"] not in visible_mcp_source_ids(user_id, [source["id"]]):
        return RightsResult(
            False, "connection_not_granted", f"connection {connection!r} is not available to this person", source["id"]
        )
    if not person_connected(source, user_id):
        return RightsResult(
            False,
            "connection_not_connected",
            f"this person has not connected their own account to {connection!r}",
            source["id"],
        )
    return RightsResult(True, "ok", "", source["id"])


def person_connected(source: dict[str, Any], user_id: str | None) -> bool:
    if str(source.get("scope") or "shared") != "per_user":
        return True
    from app.api.mcp_policy import PerUserCredentialMissing, enforce_per_user_credential

    try:
        enforce_per_user_credential(source, user_id)
    except PerUserCredentialMissing:
        return False
    return True


@dataclass(frozen=True)
class MutatingGap:
    reason: str
    message: str
    tool_name: str | None = None
    tool_id: str | None = None


def mutating_tool_gap_detail(conn: Any, source_id: str, user_id: str, contract: Any) -> MutatingGap | None:
    import sqlalchemy as sa

    if contract.effect != "write" or contract.credential_source == "owner_service":
        return None
    if not contract.mcp_tool:
        return MutatingGap(
            "no_tool_declared",
            f"{contract.name} names no passthrough tool, so its mutating grant cannot be checked",
        )
    name = contract.mcp_tool
    rows = list(
        conn.execute(
            sa.text(
                "SELECT tool_id, enabled, mode FROM tool_registry WHERE source_id = :s AND original_name = :n "
                "ORDER BY tool_id"
            ),
            {"s": source_id, "n": name},
        ).mappings()
    )
    usable = [r for r in rows if r["enabled"] and r["mode"] == "passthrough"]
    if not usable:
        if not rows:
            reason = "not_registered"
        elif any(r["enabled"] for r in rows):
            reason = "not_passthrough"
        else:
            reason = "disabled"
        return MutatingGap(reason, f"tool {name} is not an enabled passthrough tool on that connection", name)
    if len(usable) > 1:
        return MutatingGap("duplicate", f"tool {name} is registered more than once on that connection", name)
    tool_id = usable[0]["tool_id"]
    from app.auth.access import everyone_tool_group_for

    granted = conn.execute(
        sa.text(
            "SELECT 1 FROM tool_grants g WHERE g.tool_id = :t AND COALESCE(g.allow_mutating, FALSE) "
            "AND (g.group_id = :everyone OR EXISTS ("
            "SELECT 1 FROM user_group_members m WHERE m.group_id = g.group_id AND m.user_id = :u))"
        ),
        {"t": tool_id, "u": user_id, "everyone": everyone_tool_group_for(user_id)},
    ).first()
    if granted is None:
        return MutatingGap(
            "no_mutating_grant",
            f"tool {name} changes things outside and needs a mutating grant for this person",
            name,
            tool_id,
        )
    return None


def marked_read_only(row: Mapping[str, Any]) -> bool:
    return row.get("mutating") is False and row.get("admin_read_only") is True


def registered_tool(conn: Any, source_id: str, tool: str) -> tuple[dict[str, Any] | None, str | None]:
    import sqlalchemy as sa

    rows = list(
        conn.execute(
            sa.text(
                "SELECT tool_id, enabled, mode, mutating, admin_read_only, input_schema FROM tool_registry "
                "WHERE source_id = :s AND original_name = :n ORDER BY tool_id"
            ),
            {"s": source_id, "n": tool},
        ).mappings()
    )
    usable = [dict(r) for r in rows if r["enabled"] and r["mode"] == "passthrough"]
    if not usable:
        return None, f"tool {tool} is not an enabled passthrough tool on that connection"
    if len(usable) > 1:
        return None, f"tool {tool} is registered more than once on that connection"
    return usable[0], None


def read_tool_gap(conn: Any, source_id: str, user_id: str, tool: str) -> str | None:
    import sqlalchemy as sa

    from app.auth.access import everyone_tool_group_for

    row, problem = registered_tool(conn, source_id, tool)
    if row is None:
        return problem
    if not marked_read_only(row):
        return (
            f"tool {tool} is not marked read-only by an admin, so a workflow treats it as a change "
            "(what the connected server says about its own tool does not count): use tool.write with an approval, "
            f"or ask an admin to mark it read-only with the command agnes admin mcp tool update {row['tool_id']} "
            "--no-mutating"
        )
    granted = conn.execute(
        sa.text(
            "SELECT 1 FROM tool_grants g WHERE g.tool_id = :t AND (g.group_id = :everyone OR EXISTS ("
            "SELECT 1 FROM user_group_members m WHERE m.group_id = g.group_id AND m.user_id = :u))"
        ),
        {"t": row["tool_id"], "u": user_id, "everyone": everyone_tool_group_for(user_id)},
    ).first()
    if granted is None:
        return f"tool {tool} is not granted to this person"
    return None


def mutating_tool_gap(conn: Any, source_id: str, user_id: str, contract: Any) -> str | None:
    gap = mutating_tool_gap_detail(conn, source_id, user_id, contract)
    return gap.message if gap else None


def artifact_rights(user_id: str, artifact_id: str, required: str = "manage") -> RightsResult:
    from app.artifacts.access import at_least, effective_level
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None:
        return RightsResult(False, "artifact_missing", f"artifact {artifact_id} does not exist")
    level = effective_level({"id": user_id}, artifact)
    if not at_least(level, required):
        return RightsResult(False, "artifact_not_allowed", f"this person cannot change artifact {artifact_id}")
    return _OK


def owned_agent(owner_user_id: str, ref: str, *, include_managed: bool = False) -> dict[str, Any] | None:
    from src.repositories import agents_repo

    repo = agents_repo()
    agent = repo.get_by_slug(owner_user_id, ref, include_managed=include_managed)
    if agent is not None:
        return agent
    found = repo.get_by_id(ref, include_managed=include_managed)
    if found is None or found.get("deleted_at") is not None or str(found.get("owner_user_id")) != str(owner_user_id):
        return None
    return found


def agent_rights(
    owner_user_id: str, slug: str, *, allow_managed: bool = False
) -> tuple[RightsResult, dict[str, Any] | None]:
    from src.repositories import agent_pauses_repo

    agent = owned_agent(owner_user_id, slug, include_managed=allow_managed)
    if agent is None:
        return RightsResult(False, "agent_missing", f"no agent {slug!r} exists for this owner"), None
    if str(agent.get("status") or "draft") != "ready":
        return RightsResult(False, "agent_not_ready", f"agent {slug!r} is a draft"), agent
    if agent_pauses_repo().is_paused(agent["id"]):
        return RightsResult(False, "agent_paused", f"agent {slug!r} is paused"), agent
    return _OK, agent


def agent_tool_gap(owner_user_id: str, slug: str, tool_id: str) -> str | None:
    from app.api.mcp_policy import agent_tool_policy

    agent = owned_agent(owner_user_id, slug)
    if agent is None:
        return None
    if agent.get("is_default"):
        return (
            "the default agent cannot be given a connection's tools; bind an agent whose action policy lists this tool"
        )
    try:
        policy = agent_tool_policy(str(agent["id"])) or {}
    except Exception:
        return f"the action policy of agent {slug!r} could not be read"
    if tool_id not in policy:
        return f"agent {slug!r} may not use this tool; add it to the agent's action policy"
    return None


def _instruction_source(agent: dict[str, Any]) -> dict[str, Any] | None:
    from src.voice.instructions import InstructionsUnavailable, bound_artifact_id, resolve_agent_instructions

    if bound_artifact_id(agent) is None:
        return None
    try:
        resolved = resolve_agent_instructions(agent)
    except InstructionsUnavailable as exc:
        return {"unavailable": exc.code}
    return {"artifact_id": resolved.artifact_id, "version": resolved.version, "sha256": resolved.sha256}


def agent_digest(agent: dict[str, Any]) -> str:
    keys = (
        "system_prompt",
        "model",
        "role",
        "tone",
        "greeting",
        "knowledge",
        "plugins",
        "plugins_mode",
        "connections_mode",
    )
    fields = {k: agent.get(k) for k in keys}
    source = _instruction_source(agent)
    if source is not None:
        fields["instructions"] = source
    payload = json.dumps(fields, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()
