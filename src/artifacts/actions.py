from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any

from src.artifacts.errors import ArtifactError

MAX_ACTIONS = 8
MAX_INPUTS = 6
MAX_LABEL_CHARS = 80
MAX_TASK_CHARS = 4000

_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{0,39}$")
_ALIAS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")
_TOKEN_RE = re.compile(r"\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*)\}|[{}]")
_ACTION_KEYS = frozenset({"id", "label", "agent_id", "task", "inputs"})
_SEALED_KEYS = _ACTION_KEYS | {"fingerprint"}


def _refuse(message: str, hint: str | None = None) -> ArtifactError:
    return ArtifactError("invalid_actions", 422, message, hint=hint)


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("report_actions"))


def require_enabled() -> None:
    if not enabled():
        raise ArtifactError(
            "feature_disabled",
            409,
            "report actions are not turned on for this instance",
            hint="an admin turns them on in /admin/server-config (features.report_actions_enabled)",
        )


def task_placeholders(task: str) -> list[str]:
    names: list[str] = []
    for match in _TOKEN_RE.finditer(task):
        token = match.group(0)
        if match.group(1) is not None:
            if match.group(1) not in names:
                names.append(match.group(1))
        elif token in ("{", "}"):
            raise _refuse(
                "a single brace in the task is not a placeholder",
                hint="write {alias} for an input, and {{ or }} for a literal brace",
            )
    return names


def render_task(task: str, values: Mapping[str, str]) -> str:
    def _sub(match: re.Match[str]) -> str:
        token = match.group(0)
        if token == "{{":
            return "{"
        if token == "}}":
            return "}"
        return values[match.group(1)]

    return _TOKEN_RE.sub(_sub, task)


def normalize_actions(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise _refuse("actions must be a list", hint='[{"id", "label", "agent_id", "task", "inputs"}]')
    if len(raw) > MAX_ACTIONS:
        raise _refuse(f"a version declares at most {MAX_ACTIONS} actions")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        where = f"action #{index + 1}"
        if not isinstance(item, dict):
            raise _refuse(f"{where} must be an object")
        extra = sorted(set(item) - _SEALED_KEYS)
        if extra:
            raise _refuse(f"{where} has unknown keys: {', '.join(map(str, extra))}")
        action_id = item.get("id")
        if not isinstance(action_id, str) or not _ID_RE.match(action_id):
            raise _refuse(f"{where}: id must be lowercase letters, digits, - or _ (start with a letter, max 40)")
        if action_id in seen:
            raise _refuse(f"{where}: duplicate action id {action_id!r}")
        seen.add(action_id)
        label = item.get("label")
        if not isinstance(label, str) or not label.strip() or len(label) > MAX_LABEL_CHARS:
            raise _refuse(f"action {action_id!r}: label must be 1-{MAX_LABEL_CHARS} characters")
        agent_id = item.get("agent_id")
        if not isinstance(agent_id, str) or not agent_id.strip() or len(agent_id) > 128:
            raise _refuse(f"action {action_id!r}: agent_id must name an agent profile")
        task = item.get("task")
        if not isinstance(task, str) or not task.strip() or len(task) > MAX_TASK_CHARS or "\x00" in task:
            raise _refuse(f"action {action_id!r}: task must be 1-{MAX_TASK_CHARS} characters")
        inputs = item.get("inputs", {})
        if not isinstance(inputs, dict) or len(inputs) > MAX_INPUTS:
            raise _refuse(f"action {action_id!r}: inputs must map up to {MAX_INPUTS} aliases to query names")
        for alias, query_name in inputs.items():
            if not isinstance(alias, str) or not _ALIAS_RE.match(alias):
                raise _refuse(f"action {action_id!r}: input alias {alias!r} is not a valid placeholder name")
            if not isinstance(query_name, str) or not query_name.strip():
                raise _refuse(f"action {action_id!r}: input {alias!r} must name a query of this version")
        placeholders = task_placeholders(task)
        missing = [name for name in placeholders if name not in inputs]
        unused = [alias for alias in inputs if alias not in placeholders]
        if missing or unused:
            raise _refuse(
                f"action {action_id!r}: placeholders and inputs differ"
                + (f" (no input for {', '.join(missing)})" if missing else "")
                + (f" (input never used: {', '.join(unused)})" if unused else ""),
                hint="every {alias} in the task needs an inputs entry and every input must appear in the task",
            )
        entry: dict[str, Any] = {
            "id": action_id,
            "label": label.strip(),
            "agent_id": agent_id.strip(),
            "task": task,
            "inputs": {str(a): str(q) for a, q in inputs.items()},
        }
        if isinstance(item.get("fingerprint"), str):
            entry["fingerprint"] = item["fingerprint"]
        out.append(entry)
    return out


def check_against_manifest(actions: list[dict[str, Any]], query_names: list[str]) -> None:
    known = set(query_names)
    for action in actions:
        for alias, query_name in action["inputs"].items():
            if query_name not in known:
                raise _refuse(
                    f"action {action['id']!r}: input {alias!r} names query {query_name!r}, which this version does not publish",
                    hint="declare the query in queries.json of the same version, or send queries with the actions",
                )


def template_policy_digest(agent_id: str) -> str:
    from src.repositories import RequiresPostgresBackend, agent_action_policy_repo

    try:
        policy = agent_action_policy_repo().policy_for_agent(agent_id)
    except RequiresPostgresBackend:
        return ""
    if not policy:
        return ""
    return hashlib.sha256(json.dumps(policy, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def policy_tools(agent_id: str) -> list[dict[str, Any]]:
    from src.repositories import RequiresPostgresBackend, agent_action_policy_repo, mcp_sources_repo, tool_registry_repo

    try:
        policy = agent_action_policy_repo().policy_for_agent(agent_id)
    except RequiresPostgresBackend:
        return []
    out: list[dict[str, Any]] = []
    for tool_id, constraints in sorted(policy.items()):
        tool = tool_registry_repo().get(tool_id) or {}
        source = mcp_sources_repo().get(tool["source_id"]) if tool.get("source_id") else None
        rules = []
        for argument, rule in sorted((constraints or {}).items()):
            if "fixed" in rule:
                rules.append({"argument": argument, "kind": "fixed", "values": [rule["fixed"]]})
            elif "allowed" in rule:
                rules.append({"argument": argument, "kind": "allowed", "values": list(rule["allowed"])})
        out.append(
            {
                "tool_id": tool_id,
                "tool": tool.get("exposed_name") or tool_id,
                "source": (source or {}).get("name"),
                "constraints": rules,
            }
        )
    return out


def template_fingerprint(agent_id: str) -> str | None:
    from src.repositories import agents_repo
    from src.voice.instructions import resolve_agent_instructions

    repo = agents_repo()
    row = repo.get_by_id(agent_id)
    if not row or row.get("deleted_at") is not None:
        return None
    material = {
        "instructions": resolve_agent_instructions(row).text,
        "model": row.get("model"),
        "plugins_mode": row.get("plugins_mode"),
        "connections_mode": row.get("connections_mode"),
        "tables_mode": row.get("tables_mode"),
        "memory_mode": row.get("memory_mode"),
        "scope": sorted((str(s["item_type"]), str(s["item_id"])) for s in repo.get_scope(agent_id)),
        "policy": template_policy_digest(agent_id),
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def seal(actions: list[dict[str, Any]], author_user_id: str | None) -> list[dict[str, Any]]:
    from src.repositories import agents_repo

    sealed: list[dict[str, Any]] = []
    for action in actions:
        entry = {k: v for k, v in action.items() if k != "fingerprint"}
        runnable = agents_repo().get_runnable_by_slug(author_user_id, action["agent_id"]) if author_user_id else None
        if runnable is None:
            raise _refuse(
                f"action {action['id']!r}: you cannot run agent {action['agent_id']!r}",
                hint="pin an agent profile you own or that has been shared with you",
            )
        if not template_policy_digest(runnable["id"]):
            raise _refuse(
                f"action {action['id']!r}: agent {action['agent_id']!r} has no action policy",
                hint="an owner sets the tools the agent may call with `agnes agent action-policy`",
            )
        fingerprint = template_fingerprint(runnable["id"])
        if fingerprint is None:
            raise _refuse(f"action {action['id']!r}: agent {action['agent_id']!r} no longer exists")
        entry["agent_id"] = runnable["id"]
        entry["fingerprint"] = fingerprint
        sealed.append(entry)
    return sealed


def actions_hash(actions: list[dict[str, Any]]) -> str:
    return hashlib.sha256(json.dumps(actions, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def public_view(actions: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    return [{"id": a["id"], "label": a["label"], "inputs": dict(a.get("inputs") or {})} for a in (actions or [])]
