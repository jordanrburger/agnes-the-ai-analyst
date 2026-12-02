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
from src.accounts.references import WORKFLOW_BINDINGS, connection_owner, email_live_refs, names_person
from src.user_identity import normalize_email

logger = logging.getLogger(__name__)

EMAIL_CHANGE_KILL_REASON = "account_email_change"
FOLLOW_REFUSAL_REASONS = {
    "email_taken": "email_taken",
    "privileged_address": "privileged_address",
    "not_a_person": "not_a_person",
    "account_merged": "not_a_person",
    "address_has_references": "address_has_references",
    "user_not_found": "not_a_person",
    "other_email_sign_in": "other_email_sign_in",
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
    replay: bool = False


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


def pending_file_move(user_id: str, address: str) -> dict[str, Any] | None:
    from src.repositories import account_email_changes_repo

    row = account_email_changes_repo().get(user_id)
    if row is None or row["files_status"] == "done" or normalize_email(row["new_email"]) != normalize_email(address):
        return None
    return row


def _allowed_address(
    conn: Connection, account: dict[str, Any] | None, new_email: str, *, source: Literal["admin", "sso"]
) -> tuple[dict[str, Any], str]:
    person = require_person(account)
    new = valid_address(new_email)
    old = normalize_email(person["email"])
    if old == new:
        if pending_file_move(person["id"], new) is None:
            raise AccountChangeRefused("same_email", "the account already has this address")
        return person, new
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
    if source == "sso":
        refuse_referenced_address(conn, new)
    return person, new


def check_email_change(user_id: str, new_email: str, *, source: Literal["admin", "sso"] = "admin") -> dict[str, Any]:
    with pg_engine().connect() as conn:
        person, _new = _allowed_address(conn, account_row(conn, user_id, lock=False), new_email, source=source)
    return person


def follow_refusal_reason(code: str) -> str:
    return FOLLOW_REFUSAL_REASONS.get(code, code)


def email_follow_decision(user: dict[str, Any], asserted_email: str) -> tuple[bool, str | None]:
    from src.accounts import sso_email_follow_on

    if not sso_email_follow_on():
        return False, None
    from app.auth.provider_registry import email_matched_door_offered

    if normalize_email(user.get("email")) != normalize_email(asserted_email) and email_matched_door_offered():
        return False, "other_email_sign_in"
    if normalize_email(user.get("email")) == normalize_email(asserted_email):
        return pending_file_move(user["id"], asserted_email) is not None, None
    try:
        check_email_change(user["id"], asserted_email, source="sso")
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
    versions = conn.execute(
        sa.text("SELECT definition FROM workflow_versions WHERE strpos(lower(CAST(definition AS text)), :needle) > 0"),
        {"needle": address},
    ).scalars()
    add("workflow_versions.definition", sum(1 for definition in versions if names_person(definition, address)))
    configs = conn.execute(
        sa.text("SELECT config FROM source_connections WHERE strpos(lower(config), :needle) > 0"),
        {"needle": address},
    ).scalars()
    add("source_connections.config", sum(1 for config in configs if connection_owner(config) == address))
    return found


def address_references(conn: Connection, address: str) -> dict[str, int]:
    return {
        column: count
        for column, count in {
            **remaining(conn, email_live_refs(), address),
            **_json_handler_occurrences(conn, address),
        }.items()
        if count
    }


def refuse_referenced_address(conn: Connection, address: str) -> None:
    if any(address_references(conn, address).values()):
        raise AccountChangeRefused(
            "address_has_references",
            "records already exist under the asserted address (chats, uploads, access lists, workflow people or "
            "connection owners); an admin changes the email with change-email after reviewing its dry run",
        )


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
            "replay": report.replay,
        },
    )


PLANNED_PRESENT = "planned:present"
PLANNED_ABSENT = "planned:absent"
_MOVED_BEFORE = frozenset({"moved", PLANNED_PRESENT})


def _journal(row: dict[str, Any] | None) -> dict[str, Any]:
    report = (row or {}).get("files_report") or {}
    if isinstance(report, str):
        report = json.loads(report)
    return report if isinstance(report, dict) else {}


def _finish_files(user_id: str, old: str, new: str, previous: dict[str, Any] | None = None) -> dict[str, str]:
    from src.repositories import account_email_changes_repo

    previous = previous or {}
    moved_before = frozenset(label for label, outcome in previous.items() if outcome in _MOVED_BEFORE)
    try:
        plan = plan_email_paths(old, new)
        unreadable = {label: step for label, step in plan.items() if step.startswith("error:")}
        journal = {
            label: PLANNED_PRESENT if label in moved_before or step.startswith("would_move") else PLANNED_ABSENT
            for label, step in plan.items()
            if label not in unreadable
        }
        journal.update({label: previous[label] for label in unreadable if label in previous})
        account_email_changes_repo().set_files(user_id, "pending", journal)
    except Exception as error:
        logger.exception("email change: could not journal the files step of %s; nothing was moved", user_id)
        return {"files": f"error:{type(error).__name__}"}
    try:
        files = {**move_email_paths(old, new, moved_before=moved_before, skip=unreadable), **unreadable}
    except Exception as error:
        logger.exception("email change: the files step of %s failed", user_id)
        files = {"files": f"error:{type(error).__name__}"}
    status = "partial" if any(outcome.startswith("error:") for outcome in files.values()) else "done"
    try:
        recorded = {
            label: outcome for label, outcome in files.items() if label not in journal or label not in unreadable
        }
        account_email_changes_repo().set_files(user_id, status, {**journal, **recorded})
    except Exception as error:
        logger.exception("email change: could not record the files outcome of %s", user_id)
        files = {**files, "rename_record": f"error:{type(error).__name__}"}
    return files


def _resume_files(
    person: dict[str, Any], new: str, *, actor_id: str, source: Literal["admin", "sso"], dry_run: bool
) -> EmailChangeReport:
    row = pending_file_move(person["id"], new)
    if row is None:
        raise AccountChangeRefused("same_email", "the account already has this address")
    old = row["old_email"]
    files = plan_email_paths(old, new) if dry_run else _finish_files(person["id"], old, new, _journal(row))
    report = EmailChangeReport(
        user_id=person["id"],
        old_email=old,
        new_email=new,
        rewritten={},
        orphans_replaced=0,
        orphans_adopted={},
        files=files,
        relinked=False,
        linked_identity_warning=False,
        dry_run=dry_run,
        replay=True,
    )
    _audit(report, actor_id=actor_id, source=source, relink_requested=False)
    return report


def change_account_email(
    user_id: str,
    new_email: str,
    *,
    actor_id: str,
    source: Literal["admin", "sso"],
    relink: bool = False,
    dry_run: bool = False,
) -> EmailChangeReport:
    from src.repositories import account_email_changes_repo

    engine = pg_engine()
    with engine.connect() as conn:
        current = account_row(conn, user_id, lock=False)
    if current is not None and normalize_email(current["email"]) == normalize_email(new_email):
        return _resume_files(
            require_person(current), valid_address(new_email), actor_id=actor_id, source=source, dry_run=dry_run
        )
    try:
        with engine.connect() as conn, conn.begin() as transaction:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:id))"), {"id": user_id})
            person, new = _allowed_address(conn, account_row(conn, user_id, lock=True), new_email, source=source)
            old = person["email"]
            orphans = conn.execute(sa.text("DELETE FROM user_workdirs WHERE user_email = :new"), {"new": new}).rowcount
            adopted = address_references(conn, new)
            rewritten = rewrite_email_keys(conn, old, new)
            conn.execute(sa.text("UPDATE users SET email = :new WHERE id = :id"), {"new": new, "id": user_id})
            files_from = account_email_changes_repo().record_pending(
                conn, user_id=user_id, old_email=old, new_email=new
            )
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
        files = plan_email_paths(files_from, new)
    else:
        if relink:
            _drop_membership_snapshot(user_id)
        files = _finish_files(user_id, files_from, new)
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
