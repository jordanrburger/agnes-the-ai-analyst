from __future__ import annotations

from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from src.directory.import_parse import ParsedImport
from src.directory.import_plan import (
    EMPTY,
    INVALID_EMAIL,
    MASS_REMOVAL,
    OLDER_SNAPSHOT,
    UNIT_GROUP_EMPTIED,
    build_plan,
)
from src.repositories import directory_imports_repo
from src.repositories.directory_imports_pg import DirectoryImportError


def _unit_groups(emails: Collection[str]) -> dict[str, Any]:
    repo = directory_imports_repo()
    groups = repo.unit_group_members()
    return {"unit_groups": groups, "unit_accounts": repo.unit_group_accounts(emails) if groups else {}}


def effective_columns(source: str, explicit: dict[str, Any] | None) -> dict[str, Any] | None:
    if explicit:
        return explicit
    return directory_imports_repo().source_state(source).columns


def saved_columns(parsed: ParsedImport) -> dict[str, str | None]:
    saved: dict[str, str | None] = {h.strip().lower(): f for h, f in parsed.columns.items()}
    saved.update({h.strip().lower(): None for h in parsed.ignored})
    return saved


def plan_import(
    *,
    source: str,
    mode: str,
    parsed: ParsedImport,
    generated_at: datetime | None,
    created_by: str | None,
    channel: str,
    save_columns: dict[str, str | None] | None = None,
    unit_path_separator: str | None = None,
    status: str = "planned",
) -> dict[str, Any]:
    repo = directory_imports_repo()
    state = repo.source_state(source)
    if mode == "delete" and not state.exists:
        raise DirectoryImportError("directory_source_not_found", f"No imported source named {source!r}.")
    if generated_at is not None and generated_at.tzinfo is None:
        generated_at = generated_at.replace(tzinfo=UTC)
    incoming = {r["email"] for r in parsed.rows}
    current = set(state.rows)
    everyone = incoming | current
    managers = {r["manager_email"] for r in parsed.rows if r.get("manager_email")} - everyone
    plan = build_plan(
        source=source,
        mode=mode,
        incoming=parsed.rows,
        generated_at=generated_at,
        state=state,
        accounts=repo.account_emails(everyone),
        invalid_emails=parsed.invalid_emails,
        duplicates=parsed.duplicates,
        held_elsewhere=repo.held_elsewhere(source, everyone),
        agent_owners=repo.agent_owners(incoming if mode == "delete" else current - incoming)
        if mode != "upsert"
        else {},
        known_emails=repo.known_emails(managers),
        rows_received=parsed.received - parsed.blank_rows,
        **_unit_groups(everyone),
    )
    extra: dict[str, Any] = {
        "columns": parsed.columns,
        "unmapped_columns": parsed.unmapped,
        "unit_path_separator": unit_path_separator,
        "blank_rows": parsed.blank_rows,
    }
    return repo.create(
        source=source,
        plan=plan,
        state=state,
        generated_at=generated_at,
        created_by=created_by,
        channel=channel,
        summary_extra=extra,
        payload_extra={"columns": save_columns},
        status=status,
    )


def plan_removal(
    *, source: str, created_by: str | None, channel: str, reverts: str | None = None, discards: int = 0
) -> dict[str, Any]:
    repo = directory_imports_repo()
    state = repo.source_state(source)
    if not state.exists:
        raise DirectoryImportError("directory_source_not_found", f"No imported source named {source!r}.")
    everyone = set(state.rows)
    plan = build_plan(
        source=source,
        mode="delete",
        incoming=[{"email": e, "present_fields": []} for e in sorted(everyone)],
        generated_at=None,
        state=state,
        accounts=repo.account_emails(everyone),
        held_elsewhere=repo.held_elsewhere(source, everyone, removing=True),
        agent_owners=repo.agent_owners(everyone),
        skip_guards=(EMPTY, MASS_REMOVAL, OLDER_SNAPSHOT, INVALID_EMAIL, UNIT_GROUP_EMPTIED),
        **_unit_groups(everyone),
    )
    plan.no_change = False
    plan.summary["no_change"] = False
    extra: dict[str, Any] = {"remove_source": True, "discards": discards}
    return repo.create(
        source=source,
        plan=plan,
        state=state,
        generated_at=None,
        created_by=created_by,
        channel=channel,
        summary_extra=extra,
        payload_extra={"remove_source": True},
        reverts=reverts,
    )


def plan_revert(*, import_id: str, created_by: str | None, channel: str) -> dict[str, Any]:
    repo = directory_imports_repo()
    original = repo.get(import_id, with_changes=False, as_read=True)
    if original is None:
        raise DirectoryImportError("import_plan_not_found", "No import plan has that id.")
    if original["status"] == "superseded":
        raise DirectoryImportError(
            "import_not_revertable",
            f"Import {import_id} was discarded by the revert of {original['superseded_reverts'] or 'an earlier import'}"
            f" (revert {original['superseded_by']}); revert that revert to bring it back in force.",
        )
    before = repo.before_state(import_id) if original["status"] == "applied" else None
    if before is None:
        raise DirectoryImportError(
            "import_not_revertable",
            f"Import {import_id} is {original['status']}; only an applied import that changed something and was not reverted can be reverted.",
        )
    source = original["source"]
    state = repo.source_state(source)
    if not state.exists and repo.latest_removal(source) != import_id:
        raise DirectoryImportError(
            "import_not_revertable",
            f"The source {source!r} was removed; revert its removal first.",
        )
    open_plan = repo.open_revert(import_id, base_version=state.version, created_by=created_by)
    if open_plan is not None:
        return open_plan
    meta = before.get("meta")
    discards = repo.later_applied(import_id)
    if meta is None:
        return plan_removal(source=source, created_by=created_by, channel=channel, reverts=import_id, discards=discards)
    incoming = list(before["rows"])
    everyone = set(state.rows) | {r["email"] for r in incoming}
    generated_at = datetime.fromisoformat(meta["generated_at"]) if meta.get("generated_at") else datetime.now(UTC)
    plan = build_plan(
        source=source,
        mode="replace",
        incoming=incoming,
        generated_at=generated_at,
        state=state,
        accounts=repo.account_emails(everyone),
        held_elsewhere=repo.held_elsewhere(source, everyone),
        agent_owners=repo.agent_owners(set(state.rows) - {r["email"] for r in incoming}),
        skip_guards=(EMPTY, OLDER_SNAPSHOT, INVALID_EMAIL),
        **_unit_groups(everyone),
    )
    extra: dict[str, Any] = {"reverts": import_id, "discards": discards}
    return repo.create(
        source=source,
        plan=plan,
        state=state,
        generated_at=generated_at,
        created_by=created_by,
        channel=channel,
        summary_extra=extra,
        payload_extra={"restore": meta},
        reverts=import_id,
    )
