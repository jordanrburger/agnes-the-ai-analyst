from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from app.auth.session_principal import AgentPrincipal, MonitoringPrincipal, PRINCIPAL_TYPES
from app.instance_config import BRAND_PLACEHOLDER, with_brand
from src.artifacts.data_reads import read_once_per_request
from src.monitoring.schemas import MonitoringRefused

DEFAULT_PROMPT = (
    "You are {brand}, evaluating monitored business indicators using only the context admitted for this run."
)
DEFAULT_SLUG = "agnes-monitoring"
SHIPPED_BRAND = "Agnes"


def is_default_prompt(text: str) -> bool:
    return text.strip() in {with_brand(DEFAULT_PROMPT), DEFAULT_PROMPT.replace(BRAND_PLACEHOLDER, SHIPPED_BRAND)}


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def user_ids(row: dict) -> list[str]:
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    if row.get("scope") == "personal":
        ids = [row["owner_user_id"]]
    else:
        groups = list(row.get("group_ids") or [])
        if not groups or any(user_groups_repo().get(gid) is None for gid in groups):
            raise MonitoringRefused("monitoring_audience_unavailable")
        members = user_group_members_repo().list_active_member_ids_by_group(groups)
        ids = sorted({uid for found in members.values() for uid in found})
    if not ids:
        raise MonitoringRefused("monitoring_audience_empty")
    people = [users_repo().get_by_id(uid) for uid in ids]
    if any(not p or not p.get("active", True) for p in people):
        raise MonitoringRefused("monitoring_audience_unavailable")
    humans = [p["id"] for p in people if p and (p.get("kind") or "human") == "human"]
    if not humans:
        raise MonitoringRefused("monitoring_audience_empty")
    if row.get("scope") == "shared" and row["owner_user_id"] not in humans:
        raise MonitoringRefused("monitoring_owner_not_in_audience")
    return humans


def provision_default_evaluator(owner_user_id: str) -> dict:
    from sqlalchemy.exc import IntegrityError

    from src.repositories import agents_repo

    repo = agents_repo()
    current = repo.get_runnable_by_slug(owner_user_id, DEFAULT_SLUG)
    if current:
        return current
    identifier = "monitoring_" + digest(owner_user_id)[:24]
    existing = repo.get_by_id(identifier)
    if existing is not None:
        raise MonitoringRefused("monitoring_default_unavailable", status=409)
    try:
        repo.create(
            id=identifier,
            owner_user_id=owner_user_id,
            name=with_brand("{brand} monitoring"),
            slug=DEFAULT_SLUG,
            description="Evaluates monitored indicators using the approved context for their audience.",
            system_prompt=with_brand(DEFAULT_PROMPT),
            runtime="tools",
            status="ready",
            tables_mode="all",
            plugins_mode="none",
            memory_mode="none",
            connections_mode="selected",
            memory_write_mode="off",
        )
    except IntegrityError:
        if repo.get_by_id(identifier) is None:
            raise
    created = repo.get_by_id(identifier)
    if created is None:
        raise MonitoringRefused("monitoring_default_unavailable", status=503)
    return created


def caller_id(user: Any) -> str | None:
    from app.auth.human_caller import resolve_human_caller

    caller = resolve_human_caller(user)
    return caller.user_id if caller else None


def may_read_set(row: dict, user: Any) -> bool:
    uid = caller_id(user)
    if not uid:
        return False
    if isinstance(user, PRINCIPAL_TYPES) and not isinstance(user, AgentPrincipal):
        return False
    if isinstance(user, AgentPrincipal):
        if row.get("scope") == "personal":
            return False
        from src.monitoring.sources import caller_can_read_sources

        if not caller_can_read_sources(row, user.intersection):
            return False
    try:
        members = user_ids(row)
    except MonitoringRefused:
        return False
    return uid in members and _sources_open(row, user)


def _sources_open(row: dict, user: Any) -> bool:
    from src.artifacts.audience import all_open_to, conversation_of, data_approvals_enabled
    from src.repositories import monitoring_repo
    from src.request_memo import memoized

    conversation = conversation_of(user)
    if conversation is None or not data_approvals_enabled():
        return True

    def check() -> bool:
        sources = [item.get("source") or {} for item in monitoring_repo().list_indicators(row["id"])]
        return all_open_to({str(s["artifact_id"]) for s in sources if s.get("artifact_id")}, user)

    return memoized(("monitoring_sources_open", row["id"], row.get("config_revision"), conversation), check)


def may_manage_set(row: dict, user: Any) -> bool:
    return caller_id(user) == row["owner_user_id"] and may_read_set(row, user)


def _profile(row: dict, members: list[str]) -> dict:
    from app.auth.access import has_resource_access
    from app.resource_types import ResourceType
    from src.repositories import agents_repo, users_repo
    from src.voice.instructions import (
        InstructionAccessDenied,
        InstructionsUnavailable,
        assert_caller_may_use,
        resolve_agent_instructions,
    )

    repo = agents_repo()
    agent = (
        repo.get_by_id(row["agent_id"])
        if row.get("agent_id")
        else repo.get_runnable_by_slug(row["owner_user_id"], DEFAULT_SLUG)
    )
    if not agent or agent.get("deleted_at") or agent.get("status") != "ready":
        raise MonitoringRefused("monitoring_agent_unavailable")
    owner = users_repo().get_by_id(agent["owner_user_id"])
    if not owner or not owner.get("active", True):
        raise MonitoringRefused("monitoring_agent_unavailable")
    try:
        for uid in members:
            user = users_repo().get_by_id(uid)
            if row.get("agent_id") and uid != agent["owner_user_id"]:
                if not has_resource_access(user, ResourceType.AGENT, agent["id"]):
                    raise MonitoringRefused("monitoring_agent_not_shared")
            assert_caller_may_use(user, agent)
        instructions = resolve_agent_instructions(agent)
    except InstructionAccessDenied:
        raise MonitoringRefused(
            "monitoring_instructions_not_shared", "The evaluator's instructions are unavailable to this audience."
        ) from None
    except InstructionsUnavailable:
        raise MonitoringRefused(
            "monitoring_instructions_unavailable", "The evaluator's instructions are unavailable.", status=409
        ) from None
    text = instructions.text
    if not row.get("agent_id"):
        if not is_default_prompt(text):
            raise MonitoringRefused("monitoring_default_modified", status=409)
        text = with_brand(DEFAULT_PROMPT)
    return {
        **agent,
        "_monitoring_instructions": text,
        "_monitoring_instruction_artifact_id": instructions.artifact_id,
        "_monitoring_instruction_hash": digest(
            [text, instructions.artifact_id, instructions.version, instructions.sha256]
        ),
    }


@read_once_per_request
def resolve_authority(
    row: dict, *, evaluation_id: str = "", attempt_token: str = ""
) -> tuple[MonitoringPrincipal, dict, dict]:
    from app.resource_types import ResourceType
    from app.switches import switch_value
    from src.agent_scope_intersection import reach_resolver, resolve_agent_authority
    from src.monitoring.sources import source_descriptor
    from src.repositories import users_repo

    if not switch_value("monitored_indicators"):
        raise MonitoringRefused("monitored_indicators_disabled", status=404)
    members = user_ids(row)
    agent = _profile(row, members)
    reach = reach_resolver()
    own = resolve_agent_authority(agent["id"], agent_row=agent, reach=reach)
    intersection: dict[str, frozenset[str]] = {}
    for kind in ResourceType:
        allowed = frozenset(own.get(kind.value, ()))
        for uid in members:
            allowed &= reach(uid, kind.value)
        if allowed:
            intersection[kind.value] = allowed
    person = users_repo().get_by_id(members[0]) if row.get("scope") == "personal" else None
    principal = MonitoringPrincipal(
        evaluation_id=evaluation_id,
        set_id=row["id"],
        attempt_token=attempt_token,
        agent_id=agent["id"],
        member_user_ids=tuple(members),
        intersection=intersection,
        personal_user_id=person["id"] if person else None,
        personal_email=person["email"] if person else None,
    )
    base = {
        "set_id": row["id"],
        "config_revision": row["config_revision"],
        "members": members,
        "scope": {key: sorted(value) for key, value in intersection.items()},
        "agent": {key: agent.get(key) for key in ("id", "model", "status", "updated_at")},
        "instructions": agent["_monitoring_instruction_hash"],
        "instruction_artifact_id": agent["_monitoring_instruction_artifact_id"],
        "sources": source_descriptor(row, principal),
    }
    base = json.loads(json.dumps(base, default=str))
    return (
        principal,
        {"base_hash": digest(base), "base": base, "dependencies": [], "observed_at": datetime.now(UTC).isoformat()},
        agent,
    )


def same_source_access(old: dict | None, new: dict | None) -> bool:
    if not old or not new or old.get("unavailable") or new.get("unavailable"):
        return False
    if old.get("kind") == "metric" and new.get("kind") == "metric":
        return old.get("id") == new.get("id") and old.get("tables") == new.get("tables")
    return old == new


def _artifact_withheld(
    revision: dict, query_name: str | None, principal: Any, moment: datetime, rules: dict[str, Any]
) -> bool:
    from src.access_policy_time import bound_crossed
    from src.artifacts import verified_metrics
    from src.monitoring.sources import _artifact, _live, _people

    if revision.get("kind") != "artifact":
        return False
    live = _live()
    artifact = _artifact(revision["id"], principal)
    queries = [query for query in live.manifest(artifact).queries if query.name == query_name]
    if not queries:
        return True
    if not rules:
        rules.update({str(table.get("id") or ""): table.get("access_policy_sql") for table in live.catalog.list_all()})
    tables = live._tables_of(queries[0])
    if tables is None:
        tables = list(rules)
    if any(bound_crossed(rules.get(str(table)), moment) for table in tables):
        return True
    if artifact.get("data_mode") == "viewer" and not principal.personal_user_id:
        return True
    viewer = _people(principal)[0] if artifact.get("data_mode") == "viewer" else None
    snapshot = live.snapshot(artifact, query_name, viewer=viewer, include_rows=False)
    if not snapshot or snapshot.get("last_error") or snapshot.get("row_count") is None:
        return True
    verification = snapshot.get("verification")
    return bool(verification) and verified_metrics.withholds_rows(verification)


def unchanged_access_indicators(row: dict, proof: dict, resolved: tuple[Any, dict] | None = None) -> set[str]:
    from src.access_policy_time import bound_crossed
    from src.repositories import monitoring_repo, table_registry_repo

    try:
        old = proof.get("base") or {}
        if not old:
            return set()
        principal, current = resolved if resolved is not None else resolve_authority(row)[:2]
        new = current["base"]
        if old.get("members") != new.get("members"):
            return set()
        reach = new.get("scope") or {}
        if any(not set(ids) <= set(reach.get(kind, [])) for kind, ids in (old.get("scope") or {}).items()):
            return set()
        moment = datetime.fromisoformat(proof["observed_at"])
        table_ids = {
            table["id"] for source in old.get("sources", []) for table in source.get("revision", {}).get("tables", [])
        }
        if any(
            bound_crossed(table.get("access_policy_sql"), moment)
            for table in table_registry_repo().get_many(list(table_ids))
        ):
            return set()
        now = {item["indicator_id"]: item for item in new.get("sources", []) if item.get("indicator_id")}
        kept = {
            item["indicator_id"]
            for item in old.get("sources", [])
            if item.get("indicator_id") in now
            and now[item["indicator_id"]].get("source") == item.get("source")
            and same_source_access(item.get("revision"), now[item["indicator_id"]].get("revision"))
        }
        queries = {
            indicator["id"]: (indicator.get("source") or {}).get("query_name")
            for indicator in monitoring_repo().list_indicators(row["id"])
        }
        rules: dict[str, Any] = {}
        return {
            indicator_id
            for indicator_id in kept
            if not _artifact_withheld(
                now[indicator_id]["revision"], queries.get(indicator_id), principal, moment, rules
            )
        }
    except Exception:
        return set()


def proof_is_current(row: dict, proof: dict, resolved: tuple[Any, dict] | None = None) -> bool:
    from src.access_policy_time import bound_crossed
    from src.monitoring.sources import dependencies_current
    from src.repositories import table_registry_repo

    try:
        if not proof.get("base_hash"):
            return False
        principal, current = resolved if resolved is not None else resolve_authority(row)[:2]
        if current["base_hash"] != proof.get("base_hash"):
            return False
        moment = datetime.fromisoformat(proof["observed_at"])
        table_ids = {
            table["id"]
            for source in proof.get("base", {}).get("sources", [])
            for table in source.get("revision", {}).get("tables", [])
        }
        if any(
            bound_crossed(table.get("access_policy_sql"), moment)
            for table in table_registry_repo().get_many(list(table_ids))
        ):
            return False
        return dependencies_current(row, principal, proof.get("dependencies") or [])
    except Exception:
        return False
