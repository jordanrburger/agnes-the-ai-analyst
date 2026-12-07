from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from src.accounts.catalog import json_columns
from src.accounts.email_change import account_row, pg_engine, rewrite_email_keys
from src.accounts.errors import AccountChangeRefused
from src.accounts.files import merge_user_paths, move_knowledge_repository
from src.accounts.guards import privileged_addresses, raise_if_address_taken, require_person
from src.accounts.moves import ColumnResult, move_all, quote, remaining, scan_unhandled_json
from src.accounts.references import IDENTITY_TABLES, REFS, WORKFLOW_BINDINGS, Ref, email_live_refs, id_refs
from src.user_identity import normalize_email

logger = logging.getLogger(__name__)

MERGE_KILL_REASON = "account_merge"
TOMBSTONE_DOMAIN = "merged.invalid"
LINK_FIELDS = ("slack_user_id",)
LINK_TIME_FALLBACK = {"user_external_identities": "linked_at", "group_sync_state": "linked_at"}
INACTIVE_CREDENTIALS = {
    "personal_access_tokens": "UPDATE personal_access_tokens SET revoked_at = :now WHERE user_id = :id "
    "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > :now)",
    "oauth_access_tokens": "UPDATE oauth_access_tokens SET revoked_at = :now WHERE subject = :id "
    "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > :epoch)",
    "oauth_refresh_tokens": "UPDATE oauth_refresh_tokens SET revoked_at = :now WHERE subject = :id "
    "AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > :epoch)",
    "oauth_auth_codes": "UPDATE oauth_auth_codes SET expires_at = 0 WHERE subject = :id AND expires_at > :epoch",
    "setup_tokens": "UPDATE setup_tokens SET used_at = :now WHERE user_id = :id AND used_at IS NULL "
    "AND expires_at > :now",
    "user_phone_pins": "UPDATE user_phone_pins SET locked_at = :now WHERE user_id = :id AND locked_at IS NULL",
    "phone_enrolment_challenges": "UPDATE phone_enrolment_challenges SET expires_at = :now WHERE user_id = :id "
    "AND consumed_at IS NULL AND expires_at > :now",
}
PHONE_CHANNEL = ("user_phone_pins", "phone_enrolment_challenges")
PHONE_CHANNEL_KEPT = "phone channel of an account deactivated before the merge"
WORKFLOW_PAUSE_REASON = "ownership_transfer"
TRANSFER_CLOSE_REASON = "account_merged"
GRANT_KEPT = "access granted to an account deactivated before the merge"
GROUP_MEMBERSHIP = ("user_group_members", "user_id")
GRANT_LABELS: dict[tuple[str, str], str] = {
    ("artifact_user_grants", "user_id"): "SELECT 'artifact ' || artifact_id || ' (' || level || ')' "
    "FROM artifact_user_grants WHERE user_id = :id ORDER BY artifact_id",
    ("chat_channel_artifact_grants", "user_id"): "SELECT 'artifact ' || artifact_id || ' through chat channel ' "
    "|| channel_id FROM chat_channel_artifact_grants WHERE user_id = :id ORDER BY artifact_id",
    ("data_app_collaborators", "principal_id"): "SELECT 'data app ' || coalesce(a.slug, c.app_id) || ' (' || c.role "
    "|| ')' FROM data_app_collaborators c LEFT JOIN data_apps a ON a.id = c.app_id "
    "WHERE c.principal_type = 'user' AND c.principal_id = :id ORDER BY 1",
    ("chat_channel_members", "user_id"): "SELECT 'chat channel ' || channel_id || ' (' || role || ')' "
    "FROM chat_channel_members WHERE user_id = :id AND left_at IS NULL ORDER BY channel_id",
    ("chat_channel_invitations", "user_id"): "SELECT 'chat channel invitation ' || channel_id "
    "FROM chat_channel_invitations WHERE user_id = :id AND status = 'pending' ORDER BY channel_id",
    ("workflow_deputies", "deputy_user_id"): "SELECT 'workflow deputy ' || artifact_id "
    "FROM workflow_deputies WHERE deputy_user_id = :id ORDER BY artifact_id",
    ("spending_mandate_spenders", "principal_id"): "SELECT 'spending mandate ' || mandate_id "
    "FROM spending_mandate_spenders WHERE principal_type = 'user' AND principal_id = :id ORDER BY mandate_id",
    ("wallet_allowances", "user_id"): "SELECT 'wallet allowance ' || id FROM wallet_allowances WHERE user_id = :id "
    "ORDER BY id",
    ("metric_owners", "owner_user_id"): "SELECT 'metric owner ' || metric_id FROM metric_owners "
    "WHERE owner_user_id = :id ORDER BY metric_id",
    ("artifact_ownership_transfers", "to_user_id"): "SELECT 'artifact ownership offer ' || id || ' (cancelled)' "
    "FROM artifact_ownership_transfers WHERE status = 'pending' AND (to_user_id = :id OR from_user_id = :id) "
    "ORDER BY id",
    ("data_app_ownership_offers", "to_user_id"): "SELECT 'data app ownership offer ' || id || ' (cancelled)' "
    "FROM data_app_ownership_offers WHERE status = 'pending' AND (to_user_id = :id OR from_user_id = :id) "
    "ORDER BY id",
    ("workflow_approvals", "assignee_user_id"): "SELECT 'workflow approval ' || id FROM workflow_approvals "
    "WHERE assignee_user_id = :id AND state = 'pending' ORDER BY id",
    ("workflow_human_tasks", "assignee_user_id"): "SELECT 'workflow task ' || id FROM workflow_human_tasks "
    "WHERE assignee_user_id = :id AND state = 'open' ORDER BY id",
    ("workflow_human_tasks", "escalated_to_user_id"): "SELECT 'workflow task ' || id || ' (escalated to it)' "
    "FROM workflow_human_tasks WHERE escalated_to_user_id = :id AND state = 'open' ORDER BY id",
    ("issue_participants", "user_id"): "SELECT 'issue ' || issue_id FROM issue_participants WHERE user_id = :id "
    "ORDER BY issue_id",
    ("spending_mandates", "funding_user_id"): "SELECT 'spending mandate ' || id || ' (funding)' "
    "FROM spending_mandates WHERE funding_user_id = :id ORDER BY id",
    ("user_groups", "owner_id"): "SELECT 'owned group ' || name || ' (' || id || ')' FROM user_groups "
    "WHERE owner_id = :id ORDER BY name, id",
}
EMAIL_GRANTS = (
    "agent_exchange_policies.allowed_emails",
    "workflow_versions.definition",
    "source_connections.config",
)
CREDENTIAL_KEPT = "own credential to an outside system of an account deactivated before the merge"
CREDENTIAL_LABELS: dict[tuple[str, str], str] = {
    ("source_user_credentials", "user_id"): "SELECT 'source connection credential ' || connection_key "
    "FROM source_user_credentials WHERE user_id = :id ORDER BY connection_key",
    ("source_oauth_flows", "user_id"): "SELECT 'source connection sign-in in progress ' || connection_key "
    "FROM source_oauth_flows WHERE user_id = :id ORDER BY connection_key",
    ("mcp_user_oauth_tokens", "user_id"): "SELECT 'MCP source OAuth token ' || source_id "
    "FROM mcp_user_oauth_tokens WHERE user_id = :id ORDER BY source_id",
    ("mcp_user_secrets", "user_id"): "SELECT 'MCP source secret ' || source_id "
    "FROM mcp_user_secrets WHERE user_id = :id ORDER BY source_id",
    ("mcp_oauth_flows", "user_id"): "SELECT 'MCP source sign-in in progress ' || source_id "
    "FROM mcp_oauth_flows WHERE user_id = :id ORDER BY source_id",
    ("computers", "owner_user_id"): "SELECT 'computer ' || name || ' (' || id || ')' "
    "FROM computers WHERE owner_user_id = :id ORDER BY name, id",
}
UNLISTED_GRANTS = (
    ("artifact_access_ends", "target_id"),
    ("artifact_ownership_transfers", "from_user_id"),
    ("data_app_ownership_offers", "from_user_id"),
)
ACCESS_GRANTS = frozenset({GROUP_MEMBERSHIP, *GRANT_LABELS, *UNLISTED_GRANTS})
KNOWLEDGE_REPOSITORY_TABLES = "knowledge_repositor"
KNOWLEDGE_REPOSITORY_KEPT = "the merged account's own knowledge repository; the survivor has one of its own"
PARTLY_KEPT = {
    "workflow_versions.definition": "person bindings in workflows it does not own, of an account deactivated before "
    "the merge (bindings in its own workflows moved)",
}
KEPT_WHEN_INACTIVE = {
    **{f"{table}.{column}": GRANT_KEPT for table, column in sorted(ACCESS_GRANTS)},
    **{column: GRANT_KEPT for column in EMAIL_GRANTS},
    **{f"{table}.{column}": CREDENTIAL_KEPT for table, column in sorted(CREDENTIAL_LABELS)},
    **PARTLY_KEPT,
}


@dataclass
class MergeReport:
    survivor_id: str
    merged_id: str
    survivor_email: str
    merged_email: str
    final_email: str
    kept_email: str
    moved: dict[str, ColumnResult]
    kept_by_policy: dict[str, str]
    identity_swaps: dict[str, str]
    user_fields: dict[str, str]
    unhandled_json: dict[str, int]
    access_kept: list[str]
    groups_brought: dict[str, dict[str, Any]]
    owned_groups_brought: dict[str, str]
    oauth_tokens_revoked: int
    deactivated_credentials_revoked: dict[str, int]
    phone_numbers_released: int
    agents_paused: int
    default_agent_disabled: dict[str, int]
    workflows_paused: int
    brain_score_people_archived: int
    assistant_merged: dict[str, int]
    assistant_kept: str | None
    assistants_retired: list[str]
    files_status: str
    files: dict[str, str]
    duration_ms: dict[str, int]
    replay: bool
    dry_run: bool


def tombstone_email(merged_id: str) -> str:
    return normalize_email(f"{merged_id}@{TOMBSTONE_DOMAIN}")


def workflow_versions_rebound(report: MergeReport) -> int:
    renamed = report.moved.get(f"email:renamed:{WORKFLOW_BINDINGS}")
    joined = report.moved.get(WORKFLOW_BINDINGS)
    count = renamed.moved if renamed else 0
    if joined and report.kept_email == "survivor":
        count += joined.moved
    return count


def _elapsed_ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def _merged_elsewhere(survivor_id: str | None) -> AccountChangeRefused:
    if survivor_id is None:
        return AccountChangeRefused(
            "account_merged", "this account was merged into an account that has since been deleted"
        )
    return AccountChangeRefused(
        "account_merged",
        f"this account was already merged into account {survivor_id}; to finish an unfinished files step, "
        f"repeat the merge into {survivor_id}",
    )


def _refuse_pair(conn: Connection, survivor_id: str, merged_id: str, actor_id: str, *, lock: bool) -> tuple[dict, dict]:
    survivor = require_person(account_row(conn, survivor_id, lock=lock))
    merged = require_person(account_row(conn, merged_id, lock=lock))
    if not survivor.get("active", True):
        raise AccountChangeRefused("survivor_inactive", "the account to keep is deactivated; activate it first")
    if actor_id == merged_id:
        raise AccountChangeRefused("actor_is_merged", "the account being merged away cannot run the merge")
    privileged = privileged_addresses()
    if {normalize_email(survivor["email"]), normalize_email(merged["email"])} & privileged:
        raise AccountChangeRefused(
            "privileged_address",
            "one of the addresses grants admin rights by address (access.super_admins or the seed admin); "
            "change that configuration first",
        )
    return survivor, merged


def _revoke_stale_oauth_tokens(conn: Connection, merged: dict, now: datetime) -> int:
    floor = merged.get("session_revoked_before")
    if floor is None:
        return 0
    revoked = conn.execute(
        sa.text(
            "UPDATE oauth_access_tokens SET revoked_at = :now WHERE subject = :id AND revoked_at IS NULL "
            "AND (expires_at IS NULL OR expires_at > :epoch) "
            "AND date_trunc('second', created_at) <= date_trunc('second', CAST(:floor AS timestamptz))"
        ),
        {"now": now, "id": merged["id"], "epoch": int(now.timestamp()), "floor": floor},
    ).rowcount
    return int(revoked or 0)


def _revoke_inactive_credentials(conn: Connection, merged: dict, now: datetime) -> dict[str, int]:
    if merged.get("active", True):
        return {}
    params = {"id": merged["id"], "now": now, "epoch": int(now.timestamp())}
    revoked = {table: conn.execute(sa.text(sql), params).rowcount or 0 for table, sql in INACTIVE_CREDENTIALS.items()}
    return {table: int(count) for table, count in revoked.items() if count}


def _release_phone_numbers(conn: Connection, merged: dict) -> int:
    if merged.get("active", True):
        return 0
    released = conn.execute(sa.text("DELETE FROM user_phone_numbers WHERE user_id = :id"), {"id": merged["id"]})
    return int(released.rowcount or 0)


def _pause_inactive_agents(conn: Connection, merged: dict, actor_id: str, now: datetime) -> list[str]:
    if merged.get("active", True):
        return []
    from src.agents_managed import MANAGED_PREFIX
    from src.repositories import agent_pauses_repo

    agent_ids = (
        conn.execute(
            sa.text(
                "SELECT id FROM agents WHERE owner_user_id = :id AND NOT is_default AND deleted_at IS NULL "
                "AND left(id, :n) <> :managed ORDER BY id"
            ),
            {"id": merged["id"], "n": len(MANAGED_PREFIX), "managed": MANAGED_PREFIX},
        )
        .scalars()
        .all()
    )
    pauses = agent_pauses_repo()
    return [agent_id for agent_id in agent_ids if pauses.pause_on(conn, agent_id, actor_id, now=now)["created"]]


def _moved_to(conn: Connection, agent_ids: list[str], survivor_id: str) -> int:
    if not agent_ids:
        return 0
    count = conn.execute(
        sa.text("SELECT count(*) FROM agents WHERE id = ANY(:ids) AND owner_user_id = :survivor"),
        {"ids": agent_ids, "survivor": survivor_id},
    ).scalar()
    return int(count or 0)


def _disable_assistant_automation(conn: Connection, merged: dict, assistants: _Assistants | None) -> dict[str, int]:
    if merged.get("active", True):
        return {}
    from src.repositories import agent_triggers_repo
    from src.repositories.agent_schedules_pg import update_on as update_schedule_on

    legacy = [assistants.bound[1]] if assistants is not None and assistants.bound[1] else []
    agent_ids = (
        conn.execute(
            sa.text(
                "SELECT id FROM agents WHERE deleted_at IS NULL AND owner_user_id = :id "
                "AND (is_default OR id = ANY(:legacy)) ORDER BY id"
            ),
            {"id": merged["id"], "legacy": legacy},
        )
        .scalars()
        .all()
    )
    if not agent_ids:
        return {}
    schedules = (
        conn.execute(
            sa.text("SELECT id FROM agent_schedules WHERE enabled AND agent_id = ANY(:ids) ORDER BY id"),
            {"ids": list(agent_ids)},
        )
        .scalars()
        .all()
    )
    for schedule_id in schedules:
        update_schedule_on(conn, schedule_id, {"enabled": False})
    triggers = (
        conn.execute(
            sa.text("SELECT id FROM agent_triggers WHERE enabled AND agent_id = ANY(:ids) ORDER BY id"),
            {"ids": list(agent_ids)},
        )
        .scalars()
        .all()
    )
    trigger_repo = agent_triggers_repo()
    for trigger_id in triggers:
        trigger_repo.update_on(conn, trigger_id, enabled=False)
    revoked = conn.execute(
        sa.text(
            "UPDATE agent_triggers SET secret_enc = decode('', 'hex'), updated_at = now() "
            "WHERE agent_id = ANY(:ids) AND octet_length(secret_enc) > 0"
        ),
        {"ids": list(agent_ids)},
    ).rowcount
    disabled = {
        "agent_schedules": len(schedules),
        "agent_triggers": len(triggers),
        "agent_trigger_secrets_revoked": int(revoked or 0),
    }
    return {table: count for table, count in disabled.items() if count}


def _live_default_id(conn: Connection, owner_id: str) -> str | None:
    agent_id = conn.execute(
        sa.text(
            "SELECT id FROM agents WHERE owner_user_id = :id AND is_default AND deleted_at IS NULL "
            "ORDER BY created_at, id LIMIT 1"
        ),
        {"id": owner_id},
    ).scalar()
    return str(agent_id) if agent_id is not None else None


@dataclass(frozen=True)
class _Assistants:
    defaults: tuple[str | None, str | None]
    bound: tuple[str | None, str | None]
    aliases: tuple[str | None, str | None]
    dropped: dict[str, Any] | None


def _assistant_consolidation_on() -> bool:
    from src.chief_of_staff.provisioning import enabled

    return enabled()


def _bound_agent_id(conn: Connection, user_id: str) -> str | None:
    agent_id = conn.execute(
        sa.text(
            "SELECT a.id FROM personal_agents AS p JOIN agents AS a ON a.id = p.agent_id "
            "WHERE p.user_id = :id AND a.owner_user_id = :id AND a.deleted_at IS NULL"
        ),
        {"id": user_id},
    ).scalar()
    return str(agent_id) if agent_id is not None else None


def _take_assistants(conn: Connection, survivor_id: str, merged_id: str) -> _Assistants | None:
    if not _assistant_consolidation_on():
        return None
    from src.repositories import personal_agents_repo

    bindings = personal_agents_repo()
    for user_id in sorted((survivor_id, merged_id)):
        bindings.lock_user(conn, user_id)
    defaults = (_live_default_id(conn, survivor_id), _live_default_id(conn, merged_id))
    bound = (_bound_agent_id(conn, survivor_id), _bound_agent_id(conn, merged_id))
    rows = (bindings.get_in(conn, survivor_id), bindings.get_in(conn, merged_id))
    aliases = (
        str(rows[0]["merged_agent_id"]) if rows[0] and rows[0].get("merged_agent_id") else None,
        str(rows[1]["merged_agent_id"]) if rows[1] and rows[1].get("merged_agent_id") else None,
    )
    dropped = bindings.drop_on(conn, merged_id) if rows[0] is not None else None
    return _Assistants(defaults=defaults, bound=bound, aliases=aliases, dropped=dropped)


def _carry_about(conn: Connection, survivor_id: str, dropped: dict[str, Any]) -> dict[str, int]:
    from src.repositories import personal_agents_repo, standing_instructions_repo

    about = str(dropped.get("about") or "").strip()
    bindings = personal_agents_repo()
    binding = bindings.get_in(conn, survivor_id)
    if not about or binding is None:
        return {}
    kept = str(binding.get("about") or "").strip()
    if not kept:
        bindings.set_about_on(conn, survivor_id, about)
        return {"about_moved": 1}
    if kept == about:
        return {}
    standing_instructions_repo().add_moved_on(
        conn, agent_id=str(binding["agent_id"]), person_user_id=survivor_id, text=about
    )
    return {"about_kept_as_instruction": 1}


def _hand_over_retired(conn: Connection, agent: dict[str, Any], survivor_id: str) -> None:
    if str(agent["owner_user_id"]) == survivor_id:
        return
    taken = set(
        conn.execute(
            sa.text("SELECT slug FROM agents WHERE owner_user_id = :owner AND left(slug, :n) = :prefix"),
            {"owner": survivor_id, "n": len(str(agent["slug"])), "prefix": str(agent["slug"])},
        ).scalars()
    )
    base = f"{agent['slug']}-merged"
    slug = next(name for name in (base, *(f"{base}-{n}" for n in range(2, len(taken) + 3))) if name not in taken)
    conn.execute(
        sa.text("UPDATE agents SET owner_user_id = :owner, slug = :slug, updated_at = now() WHERE id = :id"),
        {"owner": survivor_id, "slug": slug, "id": str(agent["id"])},
    )


def _merge_assistants(
    conn: Connection, survivor_id: str, final_email: str, assistants: _Assistants | None
) -> tuple[dict[str, int], str | None, list[str]]:
    if assistants is None:
        return {}, None, []
    from src.chief_of_staff.provisioning import merge_into_default

    survivor_default, merged_default = assistants.defaults
    survivor_bound, merged_bound = assistants.bound
    order = [survivor_default, merged_default, survivor_bound, merged_bound]
    candidates = list(dict.fromkeys(agent_id for agent_id in order if agent_id))
    rows = {
        str(row["id"]): dict(row)
        for row in conn.execute(
            sa.text("SELECT * FROM agents WHERE id = ANY(:ids) AND deleted_at IS NULL ORDER BY id FOR UPDATE"),
            {"ids": candidates},
        ).mappings()
    }
    live = [agent_id for agent_id in candidates if agent_id in rows]
    kept_id = live[0] if live else None
    counts: dict[str, int] = {}
    retired: list[str] = []
    owner = {"id": survivor_id, "email": final_email}
    retiring = [survivor_bound, merged_bound, merged_default, survivor_default]
    for agent_id in dict.fromkeys(agent_id for agent_id in retiring if agent_id in rows and agent_id != kept_id):
        assert kept_id is not None
        for key, value in merge_into_default(conn, owner, rows[agent_id], rows[kept_id]).items():
            counts[key] = counts.get(key, 0) + value
        _hand_over_retired(conn, rows[agent_id], survivor_id)
        retired.append(agent_id)
    alias = next(
        (
            agent_id
            for agent_id in (assistants.aliases[0], survivor_bound, assistants.aliases[1], merged_bound)
            if agent_id and agent_id != kept_id and (agent_id not in rows or agent_id in retired)
        ),
        None,
    )
    if retired and alias is not None:
        from src.repositories import personal_agents_repo

        personal_agents_repo().set_merged_alias_on(conn, survivor_id, alias)
    if assistants.dropped is not None:
        counts["binding_dropped"] = 1
        counts.update(_carry_about(conn, survivor_id, assistants.dropped))
    return {key: value for key, value in counts.items() if value}, kept_id if retired else None, retired


def _archive_brain_score_people(conn: Connection, merged_id: str) -> int:
    archived = conn.execute(
        sa.text("UPDATE brain_score_personas SET archived_at = now() WHERE user_id = :id AND archived_at IS NULL"),
        {"id": merged_id},
    ).rowcount
    return int(archived or 0)


def _pause_inactive_workflows(conn: Connection, merged: dict) -> int:
    if merged.get("active", True):
        return 0
    from src.repositories import workflows_repo

    artifact_ids = (
        conn.execute(
            sa.text(
                "SELECT artifact_id FROM workflows WHERE owner_user_id = :id AND paused_at IS NULL ORDER BY artifact_id"
            ),
            {"id": merged["id"]},
        )
        .scalars()
        .all()
    )
    repo = workflows_repo()
    return sum(1 for artifact_id in artifact_ids if repo.pause_in(conn, artifact_id, WORKFLOW_PAUSE_REASON))


def _privileged_group(group: dict[str, Any]) -> bool:
    from app.auth.super_admin import is_protected_group
    from src.db import SYSTEM_ADMIN_GROUP, SYSTEM_SUPER_ADMIN_GROUP

    names = {SYSTEM_ADMIN_GROUP.casefold(), SYSTEM_SUPER_ADMIN_GROUP.casefold()}
    return str(group.get("name") or "").casefold() in names or is_protected_group(group)


def _new_groups(conn: Connection, merged_id: str, survivor_id: str) -> dict[str, dict[str, Any]]:
    from app.auth.super_admin import group_display_name

    rows = conn.execute(
        sa.text(
            "SELECT g.id, g.name, g.description, g.is_system FROM user_group_members m "
            "JOIN user_groups g ON g.id = m.group_id WHERE m.user_id = :merged AND NOT EXISTS "
            "(SELECT 1 FROM user_group_members s WHERE s.group_id = m.group_id AND s.user_id = :survivor) "
            "ORDER BY g.name"
        ),
        {"merged": merged_id, "survivor": survivor_id},
    ).mappings()
    return {
        str(row["id"]): {"name": group_display_name(dict(row)), "privileged": _privileged_group(dict(row))}
        for row in rows
    }


def _owned_groups(conn: Connection, merged_id: str) -> dict[str, str]:
    rows = conn.execute(
        sa.text("SELECT id, name FROM user_groups WHERE owner_id = :merged ORDER BY name, id"), {"merged": merged_id}
    ).all()
    return {str(row.id): str(row.name) for row in rows}


def _email_grants(conn: Connection, merged_id: str, address: str) -> list[str]:
    from src.accounts.references import connection_owner, names_person

    labels = [
        f"agent exchange allow-list of {owner}"
        for owner in conn.execute(
            sa.text(
                "SELECT owner_user_id FROM agent_exchange_policies WHERE allowed_emails @> CAST(:needle AS jsonb) "
                "ORDER BY owner_user_id"
            ),
            {"needle": json.dumps([address])},
        ).scalars()
    ]
    bound = conn.execute(
        sa.text(
            "SELECT artifact_id, definition FROM workflow_versions "
            "WHERE strpos(lower(CAST(definition AS text)), :address) > 0 "
            "AND artifact_id NOT IN (SELECT artifact_id FROM workflows WHERE owner_user_id = :merged)"
        ),
        {"address": address, "merged": merged_id},
    ).all()
    labels.extend(
        f"workflow person binding {artifact_id}"
        for artifact_id in sorted({row.artifact_id for row in bound if names_person(row.definition, address)})
    )
    connections = conn.execute(
        sa.text("SELECT id, config FROM source_connections WHERE strpos(lower(config), :address) > 0 ORDER BY id"),
        {"address": address},
    ).all()
    labels.extend(f"source connection owner {row.id}" for row in connections if connection_owner(row.config) == address)
    return labels


def _access_kept(conn: Connection, merged_id: str, address: str, groups: dict[str, dict[str, Any]]) -> list[str]:
    labels = [
        f"group {group['name']} ({group_id}){' (privileged)' if group['privileged'] else ''}"
        for group_id, group in groups.items()
    ]
    for sql in (*GRANT_LABELS.values(), *CREDENTIAL_LABELS.values()):
        labels.extend(
            str(label) for label in conn.execute(sa.text(sql), {"id": merged_id, "address": address}).scalars()
        )
    return labels + _email_grants(conn, merged_id, address)


def _own_workflows(conn: Connection, merged_id: str) -> list[str]:
    return list(
        conn.execute(
            sa.text("SELECT artifact_id FROM workflows WHERE owner_user_id = :id ORDER BY artifact_id"),
            {"id": merged_id},
        ).scalars()
    )


def _rebind_own_workflows(conn: Connection, tombstone: str, final: str, artifact_ids: list[str]) -> ColumnResult:
    from src.accounts.references import rebind_workflow_persons

    if not artifact_ids:
        return ColumnResult(0, 0, 0)
    moved, _kept = rebind_workflow_persons(conn, tombstone, final, artifact_ids)
    return ColumnResult(before=moved, moved=moved, kept_conflict=0)


def _cancel_transfer_offers(conn: Connection, merged_id: str) -> tuple[list[str], list[str]]:
    from src.repositories import artifact_ownership_transfers_repo, data_app_ownership_offers_repo

    artifact_ids = artifact_ownership_transfers_repo().cancel_pending_for_user_in(
        conn, merged_id, TRANSFER_CLOSE_REASON
    )
    app_ids = data_app_ownership_offers_repo().cancel_pending_for_user_in(conn, merged_id, TRANSFER_CLOSE_REASON)
    return artifact_ids, app_ids


def _cancel_offers_between(conn: Connection, merged_id: str, survivor_id: str) -> list[str]:
    from src.repositories import data_app_ownership_offers_repo

    return data_app_ownership_offers_repo().cancel_pending_between_in(
        conn, merged_id, survivor_id, TRANSFER_CLOSE_REASON
    )


def _move_deactivated_by(conn: Connection, merged_id: str, survivor_id: str) -> ColumnResult:
    count = conn.execute(
        sa.text("UPDATE users SET deactivated_by = :survivor WHERE deactivated_by = :merged AND id <> :merged"),
        {"survivor": survivor_id, "merged": merged_id},
    ).rowcount
    return ColumnResult(before=int(count or 0), moved=int(count or 0), kept_conflict=0)


def _key_columns(conn: Connection, table: str) -> list[str]:
    names = conn.execute(
        sa.text(
            "SELECT a.attname FROM pg_index i "
            "JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey) "
            "WHERE i.indrelid = CAST(:table AS regclass) AND i.indisprimary"
        ),
        {"table": table},
    ).scalars()
    return sorted(name for name in names if name != "user_id")


def _recency(conn: Connection, table: str, column: str) -> str:
    fallback = LINK_TIME_FALLBACK.get(table)
    if fallback is None:
        return quote(conn, column)
    return f"coalesce({quote(conn, column)}, {quote(conn, fallback)})"


def _newer(candidate: Any, current: Any) -> bool:
    return candidate is not None and (current is None or candidate > current)


def _swap_rows(conn: Connection, table: str, match: str, params: dict[str, Any], ids: dict[str, str]) -> None:
    rows = (
        conn.execute(
            sa.text(f"SELECT to_jsonb(t) FROM {table} t WHERE user_id IN (:survivor, :merged){match}"),
            {**params, **ids},
        )
        .scalars()
        .all()
    )
    conn.execute(sa.text(f"DELETE FROM {table} WHERE user_id IN (:survivor, :merged){match}"), {**params, **ids})
    swapped = {ids["survivor"]: ids["merged"], ids["merged"]: ids["survivor"]}
    for row in rows:
        conn.execute(
            sa.text(
                f"INSERT INTO {table} SELECT * FROM jsonb_populate_record(CAST(NULL AS {table}), CAST(:row AS jsonb))"
            ),
            {"row": json.dumps({**row, "user_id": swapped[row["user_id"]]})},
        )


def _swap_identities(conn: Connection, survivor_id: str, merged_id: str) -> dict[str, str]:
    ids = {"survivor": survivor_id, "merged": merged_id}
    outcomes: dict[str, str] = {}
    for name, recency in IDENTITY_TABLES.items():
        table = quote(conn, name)
        keys = _key_columns(conn, name)
        used = _recency(conn, name, recency)
        rows = (
            conn.execute(sa.text(f"SELECT *, {used} AS merge_recency FROM {table} WHERE user_id = :merged"), ids)
            .mappings()
            .all()
        )
        for row in rows:
            match = "".join(f" AND {quote(conn, key)} = :k{i}" for i, key in enumerate(keys))
            params = {f"k{i}": row[key] for i, key in enumerate(keys)}
            label = ":".join([name, *(str(row[key]) for key in keys)])
            mine = conn.execute(
                sa.text(f"SELECT {used} FROM {table} WHERE user_id = :survivor{match}"),
                {**params, **ids},
            ).first()
            if mine is None:
                conn.execute(
                    sa.text(f"UPDATE {table} SET user_id = :survivor WHERE user_id = :merged{match}"),
                    {**params, **ids},
                )
                outcomes[label] = "moved"
            elif _newer(row["merge_recency"], mine[0]):
                _swap_rows(conn, table, match, params, ids)
                outcomes[label] = "swapped"
            else:
                outcomes[label] = "kept_survivor"
    return outcomes


def _move_link_fields(conn: Connection, survivor: dict, merged: dict) -> dict[str, str]:
    outcomes: dict[str, str] = {}
    for field in LINK_FIELDS:
        value = merged.get(field)
        if not value:
            continue
        if survivor.get(field):
            outcomes[field] = "kept_on_merged"
            continue
        column = quote(conn, field)
        conn.execute(sa.text(f"UPDATE users SET {column} = NULL WHERE id = :id"), {"id": merged["id"]})
        conn.execute(
            sa.text(f"UPDATE users SET {column} = :value WHERE id = :id"), {"value": value, "id": survivor["id"]}
        )
        outcomes[field] = "moved"
    return outcomes


def _self_check(conn: Connection, checks: list[tuple[str, list[Ref], str, dict[str, ColumnResult]]]) -> None:
    for target, refs, value, results in checks:
        for column, count in remaining(conn, refs, value).items():
            expected = results[column].kept if column in results else 0
            if count != expected:
                raise AccountChangeRefused(
                    "self_check_failed",
                    f"{column}: {count} row(s) still point at the {target} where {expected} were kept",
                    500,
                )


def _with_rows(results: dict[str, ColumnResult], prefix: str = "") -> dict[str, ColumnResult]:
    return {f"{prefix}{column}": result for column, result in results.items() if result.before or result.kept}


def _kept_by_policy() -> dict[str, str]:
    return {f"{ref.table}.{ref.column}": ref.reason for ref in REFS if ref.policy == "keep" and ref.is_user_reference}


def _unhandled_json(survivor: dict, merged: dict, final_email: str) -> dict[str, int]:
    needles = [merged["id"]]
    for account in (merged, survivor):
        if normalize_email(account["email"]) != normalize_email(final_email):
            needles.append(account["email"])
    exclude = {f"{ref.table}.{ref.column}" for ref in REFS if ref.kind == "handler"} | {"account_merges"}
    with pg_engine().connect() as conn:
        return scan_unhandled_json(conn, needles, json_columns(conn), exclude)


def _has_knowledge_repository(conn: Connection, user_id: str) -> bool:
    row = conn.execute(sa.text("SELECT 1 FROM knowledge_repositories WHERE user_id = :id"), {"id": user_id})
    return row.first() is not None


def _transfer_knowledge_repository(conn: Connection, merged_id: str, survivor_id: str) -> int:
    columns = list(
        conn.execute(
            sa.text(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'knowledge_repositories' "
                "ORDER BY ordinal_position"
            )
        ).scalars()
    )
    names = ", ".join(quote(conn, column) for column in columns)
    values = ", ".join(":survivor" if column == "user_id" else quote(conn, column) for column in columns)
    ids = {"merged": merged_id, "survivor": survivor_id}
    conn.execute(
        sa.text(
            f"INSERT INTO knowledge_repositories ({names}) SELECT {values} FROM knowledge_repositories "
            "WHERE user_id = :merged"
        ),
        ids,
    )
    conn.execute(
        sa.text(
            "UPDATE knowledge_repository_leases SET user_id = :survivor, holder_kind = NULL, holder_ref = NULL, "
            "holder_label = NULL, token_hash = NULL, acquired_at = NULL, expires_at = NULL, "
            "generation = generation + 1 WHERE user_id = :merged"
        ),
        ids,
    )
    conn.execute(
        sa.text("UPDATE knowledge_repository_share_stops SET user_id = :survivor WHERE user_id = :merged"), ids
    )
    return conn.execute(sa.text("DELETE FROM knowledge_repositories WHERE user_id = :merged"), ids).rowcount


def _knowledge_repository_followed(merged_id: str, survivor_id: str) -> bool:
    with pg_engine().connect() as conn:
        return _has_knowledge_repository(conn, survivor_id) and not _has_knowledge_repository(conn, merged_id)


def _merge_rows(
    conn: Connection,
    survivor: dict,
    merged: dict,
    *,
    keep_email: str,
    actor_id: str,
    unhandled: dict[str, int],
    dry_run: bool,
    started: float,
) -> tuple[MergeReport, tuple[list[str], list[str]]]:
    survivor_id, merged_id = survivor["id"], merged["id"]
    survivor_email, merged_email = survivor["email"], merged["email"]
    final = survivor_email if keep_email == "survivor" else merged_email
    tombstone = tombstone_email(merged_id)
    now = datetime.now(UTC)
    inactive = not merged.get("active", True)
    assistants = _take_assistants(conn, survivor_id, merged_id)
    inactive_credentials = _revoke_inactive_credentials(conn, merged, now)
    phone_numbers_released = _release_phone_numbers(conn, merged)
    paused_agents = _pause_inactive_agents(conn, merged, actor_id, now)
    default_agent_disabled = _disable_assistant_automation(conn, merged, assistants)
    workflows_paused = _pause_inactive_workflows(conn, merged)
    brain_score_people_archived = _archive_brain_score_people(conn, merged_id)
    stale_tokens = _revoke_stale_oauth_tokens(conn, merged, now)
    conn.execute(
        sa.text(
            "UPDATE users SET email = :tombstone, active = FALSE, deactivated_at = :now, deactivated_by = :actor, "
            "session_revoked_before = :now, updated_at = :now WHERE id = :id"
        ),
        {"tombstone": tombstone, "now": now, "actor": actor_id, "id": merged_id},
    )
    freed = rewrite_email_keys(conn, merged_email, tombstone)
    renamed = rewrite_email_keys(conn, survivor_email, final) if final != survivor_email else {}
    conn.execute(
        sa.text("UPDATE users SET email = :email, updated_at = :now WHERE id = :id"),
        {"email": final, "now": now, "id": survivor_id},
    )
    groups = _new_groups(conn, merged_id, survivor_id)
    owned_groups = {} if inactive else _owned_groups(conn, merged_id)
    access_kept = _access_kept(conn, merged_id, tombstone, groups) if inactive else []
    own_workflows = _own_workflows(conn, merged_id) if inactive else []
    offers_cancelled = (
        _cancel_transfer_offers(conn, merged_id)
        if inactive
        else ([], _cancel_offers_between(conn, merged_id, survivor_id))
    )
    merged_repository = _has_knowledge_repository(conn, merged_id)
    repository_kept = merged_repository and _has_knowledge_repository(conn, survivor_id)
    if merged_repository and not repository_kept:
        _transfer_knowledge_repository(conn, merged_id, survivor_id)
    repository_refs = {
        f"{ref.table}.{ref.column}"
        for ref in id_refs(conn)
        if repository_kept and ref.table.startswith(KNOWLEDGE_REPOSITORY_TABLES)
    }
    refs = [
        ref
        for ref in id_refs(conn)
        if f"{ref.table}.{ref.column}" not in repository_refs
        and not (inactive and (ref.table in PHONE_CHANNEL or f"{ref.table}.{ref.column}" in KEPT_WHEN_INACTIVE))
    ]
    by_id = {
        **move_all(conn, refs, merged_id, survivor_id),
        "users.deactivated_by": _move_deactivated_by(conn, merged_id, survivor_id),
    }
    agents_paused = _moved_to(conn, paused_agents, survivor_id)
    email_refs = email_live_refs()
    joined_refs = [ref for ref in email_refs if not (inactive and f"{ref.table}.{ref.column}" in KEPT_WHEN_INACTIVE)]
    joined = move_all(conn, joined_refs, tombstone, final)
    own_workflow_bindings = (
        {WORKFLOW_BINDINGS: _rebind_own_workflows(conn, tombstone, final, own_workflows)} if inactive else {}
    )
    swaps = _swap_identities(conn, survivor_id, merged_id)
    fields = _move_link_fields(conn, survivor, merged)
    checks = [
        ("merged account id", refs, merged_id, by_id),
        ("tombstone address", joined_refs, tombstone, joined),
    ]
    if final != merged_email:
        checks.append(("merged account's former address", email_refs, merged_email, freed))
    if final != survivor_email:
        checks.append(("survivor's former address", email_refs, survivor_email, renamed))
    _self_check(conn, checks)
    assistant_merged, assistant_kept, assistants_retired = _merge_assistants(conn, survivor_id, final, assistants)
    report = MergeReport(
        survivor_id=survivor_id,
        merged_id=merged_id,
        survivor_email=survivor_email,
        merged_email=merged_email,
        final_email=final,
        kept_email=keep_email,
        moved={
            **_with_rows(by_id),
            **_with_rows(joined),
            **_with_rows(own_workflow_bindings),
            **_with_rows(freed, "email:freed:"),
            **_with_rows(renamed, "email:renamed:"),
        },
        kept_by_policy={
            **_kept_by_policy(),
            **({f"{table}.user_id": PHONE_CHANNEL_KEPT for table in PHONE_CHANNEL} if inactive else {}),
            **(KEPT_WHEN_INACTIVE if inactive else {}),
            **dict.fromkeys(sorted(repository_refs), KNOWLEDGE_REPOSITORY_KEPT),
        },
        identity_swaps=swaps,
        user_fields=fields,
        unhandled_json=unhandled,
        access_kept=access_kept,
        groups_brought={} if inactive else groups,
        owned_groups_brought=owned_groups,
        oauth_tokens_revoked=stale_tokens,
        deactivated_credentials_revoked=inactive_credentials,
        phone_numbers_released=phone_numbers_released,
        agents_paused=agents_paused,
        default_agent_disabled=default_agent_disabled,
        workflows_paused=workflows_paused,
        brain_score_people_archived=brain_score_people_archived,
        assistant_merged=assistant_merged,
        assistant_kept=assistant_kept,
        assistants_retired=assistants_retired,
        files_status="pending",
        files={},
        duration_ms={"database": _elapsed_ms(started)},
        replay=False,
        dry_run=dry_run,
    )
    from src.repositories import account_merges_repo

    account_merges_repo().insert(
        conn,
        merged_user_id=merged_id,
        survivor_user_id=survivor_id,
        merged_by=actor_id,
        kept_email=keep_email,
        report=asdict(report),
    )
    return report, offers_cancelled


def _settle_cancelled_offers(cancelled: tuple[list[str], list[str]]) -> None:
    transfer_ids, app_offer_ids = cancelled
    try:
        from src.artifacts.ownership_offers import settle_closed

        settle_closed(transfer_ids, TRANSFER_CLOSE_REASON)
    except Exception:
        logger.exception("account merge: could not settle the cancelled ownership offers %s", transfer_ids)
    try:
        from src.data_apps.ownership_offers import settle_closed as settle_closed_app_offers

        settle_closed_app_offers(app_offer_ids, TRANSFER_CLOSE_REASON)
    except Exception:
        logger.exception("account merge: could not settle the cancelled app ownership offers %s", app_offer_ids)


def _drop_membership_snapshots(user_ids: list[str]) -> None:
    from src.repositories import sharepoint_memberships_repo
    from src.sharepoint_access.readability_cache import publish_invalidation

    try:
        repo = sharepoint_memberships_repo()
        for user_id in user_ids:
            repo.drop_user_snapshot(user_id)
        publish_invalidation()
    except Exception:
        logger.exception("account merge: could not drop the SharePoint membership snapshots of %s", user_ids)


def _move_files(report: MergeReport, merged_side: tuple[str, ...] = ()) -> MergeReport:
    from src.repositories import account_merges_repo

    started = time.monotonic()
    try:
        files = merge_user_paths(
            report.merged_id,
            report.survivor_id,
            report.merged_email,
            report.final_email,
            report.survivor_email,
            merged_side=merged_side,
        )
        if _knowledge_repository_followed(report.merged_id, report.survivor_id):
            moved = move_knowledge_repository(report.merged_id, report.survivor_id)
            files.update(moved)
            if not any(outcome.startswith("error:") for outcome in moved.values()):
                from src.knowledge_repository.owner_shares import enqueue_write_back

                enqueue_write_back(report.survivor_id)
    except Exception as error:
        logger.exception("account merge: the files step of %s failed", report.merged_id)
        files = {"files": f"error:{type(error).__name__}"}
    elapsed = _elapsed_ms(started)
    status = "partial" if any(outcome.startswith("error:") for outcome in files.values()) else "done"
    try:
        account_merges_repo().set_files(report.merged_id, status, files, duration_ms=elapsed)
    except Exception as error:
        logger.exception("account merge: could not record the files outcome of %s", report.merged_id)
        files = {**files, "merge_record": f"error:{type(error).__name__}"}
        status = "partial"
    return replace(report, files_status=status, files=files, duration_ms={**report.duration_ms, "files": elapsed})


def _stored_groups(groups: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        key: value if isinstance(value, dict) else {"name": key, "privileged": bool(value)}
        for key, value in groups.items()
    }


def _former_survivor_addresses(record: dict[str, Any], survivor_id: str) -> tuple[str, ...]:
    from src.repositories import account_merges_repo

    addresses: list[str] = []
    seen: set[str] = set()
    current: dict[str, Any] | None = record
    while current is not None and current["report"]["survivor_id"] != survivor_id:
        if current["merged_user_id"] in seen:
            break
        seen.add(current["merged_user_id"])
        addresses.append(current["report"]["survivor_email"])
        current = account_merges_repo().get(current["report"]["survivor_id"])
    return tuple(reversed(addresses))


def _replay(record: dict[str, Any], *, dry_run: bool, on_recorded: Callable[[MergeReport], None] | None) -> MergeReport:
    stored = record["report"]
    survivor_id = record["survivor_user_id"]
    with pg_engine().connect() as conn:
        survivor = account_row(conn, survivor_id, lock=False)
    if survivor is None:
        raise AccountChangeRefused("user_not_found", "no account has this id", 404)
    formers = _former_survivor_addresses(record, survivor_id)
    report = MergeReport(
        survivor_id=survivor_id,
        merged_id=record["merged_user_id"],
        survivor_email=survivor["email"] if formers else stored["survivor_email"],
        merged_email=stored["merged_email"],
        final_email=survivor["email"],
        kept_email=record["kept_email"],
        moved={column: ColumnResult(**result) for column, result in stored["moved"].items()},
        kept_by_policy=stored["kept_by_policy"],
        identity_swaps=stored["identity_swaps"],
        user_fields=stored["user_fields"],
        unhandled_json=stored["unhandled_json"],
        access_kept=stored.get("access_kept", []),
        groups_brought=_stored_groups(stored.get("groups_brought", {})),
        owned_groups_brought=stored.get("owned_groups_brought", {}),
        oauth_tokens_revoked=stored.get("oauth_tokens_revoked", 0),
        deactivated_credentials_revoked=stored.get("deactivated_credentials_revoked", {}),
        phone_numbers_released=stored.get("phone_numbers_released", 0),
        agents_paused=stored.get("agents_paused", 0),
        default_agent_disabled=stored.get("default_agent_disabled", {}),
        workflows_paused=stored.get("workflows_paused", 0),
        brain_score_people_archived=stored.get("brain_score_people_archived", 0),
        assistant_merged=stored.get("assistant_merged", {}),
        assistant_kept=stored.get("assistant_kept"),
        assistants_retired=stored.get("assistants_retired", []),
        files_status=record["files_status"],
        files={},
        duration_ms={},
        replay=True,
        dry_run=dry_run,
    )
    if on_recorded is not None:
        on_recorded(report)
    if dry_run or record["files_status"] == "done":
        return report
    return _move_files(report, formers)


def check_merge(
    survivor_id: str, merged_id: str, keep_email: Literal["survivor", "merged"], *, actor_id: str
) -> tuple[dict[str, Any], dict[str, Any], bool]:
    from src.repositories import account_merges_repo

    if survivor_id == merged_id:
        raise AccountChangeRefused("same_account", "an account cannot be merged into itself")
    with pg_engine().connect() as conn:
        record = account_merges_repo().get(merged_id)
        if record is not None and record["survivor_user_id"] != survivor_id:
            raise _merged_elsewhere(record["survivor_user_id"])
        if record is not None:
            survivor, merged = account_row(conn, survivor_id, lock=False), account_row(conn, merged_id, lock=False)
            if survivor is None or merged is None:
                raise AccountChangeRefused("user_not_found", "no account has this id", 404)
            return survivor, merged, True
        survivor, merged = _refuse_pair(conn, survivor_id, merged_id, actor_id, lock=False)
        return survivor, merged, False


def merge_accounts(
    survivor_id: str,
    merged_id: str,
    *,
    keep_email: Literal["survivor", "merged"],
    actor_id: str,
    dry_run: bool = False,
    on_recorded: Callable[[MergeReport], None] | None = None,
) -> MergeReport:
    if survivor_id == merged_id:
        raise AccountChangeRefused("same_account", "an account cannot be merged into itself")
    from src.repositories import account_merges_repo

    record = account_merges_repo().get(merged_id)
    if record is not None and record["survivor_user_id"] != survivor_id:
        raise _merged_elsewhere(record["survivor_user_id"])
    if record is not None:
        return _replay(record, dry_run=dry_run, on_recorded=on_recorded)
    started = time.monotonic()
    engine = pg_engine()
    with engine.connect() as conn:
        survivor, merged = _refuse_pair(conn, survivor_id, merged_id, actor_id, lock=False)
    final = survivor["email"] if keep_email == "survivor" else merged["email"]
    unhandled = _unhandled_json(survivor, merged, final)
    try:
        with engine.connect() as conn, conn.begin() as transaction:
            for user_id in sorted((survivor_id, merged_id)):
                conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:id))"), {"id": user_id})
            survivor, merged = _refuse_pair(conn, survivor_id, merged_id, actor_id, lock=True)
            report, offers_cancelled = _merge_rows(
                conn,
                survivor,
                merged,
                keep_email=keep_email,
                actor_id=actor_id,
                unhandled=unhandled,
                dry_run=dry_run,
                started=started,
            )
            if dry_run:
                transaction.rollback()
    except IntegrityError as error:
        raise_if_address_taken(error)
        raise
    if dry_run:
        report = replace(report, files_status="not_run")
    if on_recorded is not None:
        on_recorded(report)
    if dry_run:
        return report
    _settle_cancelled_offers(offers_cancelled)
    linked_changed = report.identity_swaps.get("user_external_identities") in ("moved", "swapped")
    _drop_membership_snapshots([merged_id, survivor_id] if linked_changed else [merged_id])
    return _move_files(report)
