from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Literal

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from src.accounts.errors import AccountChangeRefused
from src.accounts.files import move_email_paths, plan_email_paths
from src.accounts.guards import (
    privileged_addresses,
    raise_if_address_taken,
    refuse_workdir_collision,
    require_person,
    valid_address,
)
from src.accounts.moves import ColumnResult, move_all, remaining
from src.accounts.references import WORKFLOW_BINDINGS, email_live_refs
from src.user_identity import normalize_email

logger = logging.getLogger(__name__)

EMAIL_CHANGE_KILL_REASON = "account_email_change"
FOLLOW_REFUSAL_REASONS = {
    "email_taken": "email_taken",
    "privileged_address": "privileged_address",
    "not_a_person": "not_a_person",
    "account_merged": "not_a_person",
    "user_not_found": "not_a_person",
}


@dataclass
class EmailChangeReport:
    user_id: str
    old_email: str
    new_email: str
    rewritten: dict[str, ColumnResult]
    orphans_replaced: int
    orphans_adopted: dict[str, int]
    files: dict[str, str]
    relinked: bool
    linked_identity_warning: bool
    dry_run: bool


def pg_engine() -> Engine:
    from src.repositories import RequiresPostgresBackend, use_pg

    if not use_pg():
        raise RequiresPostgresBackend("changing an account's email")
    from src.db_pg import get_engine

    return get_engine()


def account_row(conn: Connection, user_id: str, *, lock: bool) -> dict[str, Any] | None:
    sql = "SELECT * FROM users WHERE id = :id" + (" FOR UPDATE" if lock else "")
    row = conn.execute(sa.text(sql), {"id": user_id}).mappings().first()
    return dict(row) if row else None


def _allowed_address(conn: Connection, account: dict[str, Any] | None, new_email: str) -> tuple[dict[str, Any], str]:
    person = require_person(account)
    new = valid_address(new_email)
    old = normalize_email(person["email"])
    if old == new:
        raise AccountChangeRefused("same_email", "the account already has this address")
    privileged = privileged_addresses()
    if old in privileged or new in privileged:
        raise AccountChangeRefused(
            "privileged_address",
            "the current or the new address grants admin rights by address (access.super_admins or the seed "
            "admin); change that configuration first",
        )
    holder = conn.execute(
        sa.text("SELECT id FROM users WHERE lower(email) = :email AND id <> :id LIMIT 1"),
        {"email": new, "id": person["id"]},
    ).scalar()
    if holder is not None:
        raise AccountChangeRefused(
            "email_taken", "another account holds this address; merge that account into this one instead"
        )
    refuse_workdir_collision(conn, new, (person["id"],))
    return person, new


def check_email_change(user_id: str, new_email: str) -> dict[str, Any]:
    with pg_engine().connect() as conn:
        person, _new = _allowed_address(conn, account_row(conn, user_id, lock=False), new_email)
    return person


def follow_refusal_reason(code: str) -> str:
    return FOLLOW_REFUSAL_REASONS.get(code, code)


def email_follow_decision(user: dict[str, Any], asserted_email: str) -> tuple[bool, str | None]:
    from src.accounts import feature_on

    if normalize_email(user.get("email")) == normalize_email(asserted_email) or not feature_on():
        return False, None
    try:
        check_email_change(user["id"], asserted_email)
    except AccountChangeRefused as refused:
        return False, follow_refusal_reason(refused.code)
    return True, None


def rewrite_email_keys(conn: Connection, old: str, new: str) -> dict[str, ColumnResult]:
    return move_all(conn, email_live_refs(), old, new)


def _json_handler_occurrences(conn: Connection, address: str) -> dict[str, int]:
    found: dict[str, int] = {}

    def add(column: str, count: int) -> None:
        if count:
            found[column] = count

    add(
        "agent_exchange_policies.allowed_emails",
        conn.execute(
            sa.text("SELECT count(*) FROM agent_exchange_policies WHERE allowed_emails @> CAST(:needle AS jsonb)"),
            {"needle": json.dumps([address])},
        ).scalar()
        or 0,
    )
    versions = 0
    for row in conn.execute(
        sa.text("SELECT definition FROM workflow_versions WHERE strpos(lower(CAST(definition AS text)), :needle) > 0"),
        {"needle": address},
    ):
        definition = row.definition if isinstance(row.definition, dict) else {}
        entries = [*(definition.get("bindings") or {}).values(), *(definition.get("consents") or [])]
        if any(
            isinstance(entry, dict)
            and isinstance(entry.get("person"), str)
            and normalize_email(entry["person"]) == address
            for entry in entries
        ):
            versions += 1
    add("workflow_versions.definition", versions)
    connections = 0
    for row in conn.execute(
        sa.text("SELECT config FROM source_connections WHERE strpos(lower(config), :needle) > 0"),
        {"needle": address},
    ):
        try:
            config = json.loads(row.config)
        except (TypeError, ValueError):
            continue
        owner = config.get("user_email") if isinstance(config, dict) else None
        if isinstance(owner, str) and normalize_email(owner) == address:
            connections += 1
    add("source_connections.config", connections)
    add(
        "chat_session_participants.user_email",
        conn.execute(
            sa.text("SELECT count(*) FROM chat_session_participants WHERE user_email = :new"), {"new": address}
        ).scalar()
        or 0,
    )
    return found


def _relink(conn: Connection, user_id: str) -> bool:
    removed = 0
    for table in ("user_external_identities", "group_sync_state"):
        removed += conn.execute(sa.text(f"DELETE FROM {table} WHERE user_id = :id"), {"id": user_id}).rowcount or 0
    return removed > 0


def _drop_membership_snapshot(user_id: str) -> None:
    from src.repositories import sharepoint_memberships_repo
    from src.sharepoint_access.readability_cache import publish_invalidation

    try:
        sharepoint_memberships_repo().drop_user_snapshot(user_id)
        publish_invalidation()
    except Exception:
        logger.exception("email change: could not drop the SharePoint membership snapshot of %s", user_id)


def _audit(report: EmailChangeReport, *, actor_id: str, source: str, relink_requested: bool) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=actor_id,
        action="user.email_change",
        resource=f"user:{report.user_id}",
        params={
            "source": source,
            "relink_requested": relink_requested,
            "relinked": report.relinked,
            "dry_run": report.dry_run,
            "rows_moved": sum(result.moved for result in report.rewritten.values()),
            "rows_kept": sum(result.kept_conflict for result in report.rewritten.values()),
            "rows_invalid": sum(result.kept_invalid for result in report.rewritten.values()),
            "orphans_replaced": report.orphans_replaced,
            "orphans_adopted": sum(report.orphans_adopted.values()),
            "workflow_versions_rebound": report.rewritten[WORKFLOW_BINDINGS].moved
            if WORKFLOW_BINDINGS in report.rewritten
            else 0,
            "files_failed": sum(1 for outcome in report.files.values() if outcome.startswith("error:")),
        },
    )


def change_account_email(
    user_id: str,
    new_email: str,
    *,
    actor_id: str,
    source: Literal["admin", "sso"],
    relink: bool = False,
    dry_run: bool = False,
) -> EmailChangeReport:
    engine = pg_engine()
    try:
        with engine.connect() as conn, conn.begin() as transaction:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:id))"), {"id": user_id})
            person, new = _allowed_address(conn, account_row(conn, user_id, lock=True), new_email)
            old = person["email"]
            orphans = conn.execute(sa.text("DELETE FROM user_workdirs WHERE user_email = :new"), {"new": new}).rowcount
            adopted = {
                column: count
                for column, count in {
                    **remaining(conn, email_live_refs(), new),
                    **_json_handler_occurrences(conn, new),
                }.items()
                if count
            }
            rewritten = rewrite_email_keys(conn, old, new)
            conn.execute(sa.text("UPDATE users SET email = :new WHERE id = :id"), {"new": new, "id": user_id})
            linked = (
                conn.execute(
                    sa.text("SELECT 1 FROM user_external_identities WHERE user_id = :id"), {"id": user_id}
                ).first()
                is not None
            )
            relinked = _relink(conn, user_id) if relink else False
            if dry_run:
                transaction.rollback()
    except IntegrityError as error:
        raise_if_address_taken(error)
        raise
    if dry_run:
        files = plan_email_paths(old, new)
    else:
        if relink:
            _drop_membership_snapshot(user_id)
        files = move_email_paths(old, new)
    report = EmailChangeReport(
        user_id=user_id,
        old_email=old,
        new_email=new,
        rewritten=rewritten,
        orphans_replaced=int(orphans or 0),
        orphans_adopted=adopted,
        files=files,
        relinked=relinked,
        linked_identity_warning=linked and not relink,
        dry_run=dry_run,
    )
    _audit(report, actor_id=actor_id, source=source, relink_requested=relink)
    return report
