from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.directory.sync import SYNC_FIELDS
from src.directory.units import unit_path_of

MODES = ("replace", "upsert", "delete")
EMPTY = "empty"
MASS_REMOVAL = "mass_removal"
OLDER_SNAPSHOT = "older_snapshot"
INVALID_EMAIL = "invalid_email"
UNIT_GROUP_EMPTIED = "unit_group_emptied"
UNIT_GROUP_ACCESS = "unit_group_access"
GUARD_CODES = (EMPTY, MASS_REMOVAL, OLDER_SNAPSHOT, INVALID_EMAIL, UNIT_GROUP_EMPTIED)
AGENT_OWNER_REMOVED = "agent_owner_removed"
MANAGER_UNKNOWN = "manager_unknown"
DEFAULT_REMOVAL_PERCENT = 20
MIN_REMOVED_FOR_REFUSAL = 10
MAX_LISTED = 20


@dataclass
class SourceState:
    exists: bool = False
    version: int = 0
    generated_at: datetime | None = None
    mass_removal_threshold: int | None = None
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)
    columns: dict[str, str] | None = None


@dataclass
class Plan:
    mode: str
    rows: list[dict[str, Any]]
    removals: list[str]
    changes: list[dict[str, Any]]
    summary: dict[str, Any]
    guards: list[dict[str, Any]]
    notices: list[dict[str, Any]]
    no_change: bool
    content_sha256: str


def stored_row(row: dict[str, Any]) -> dict[str, Any]:
    fields = row.get("fields") or {}
    return {
        "email": row["email"],
        "unit": fields.get("unit"),
        "unit_path": fields.get("unit_path") or None,
        "manager_email": fields.get("manager_email"),
        "title": fields.get("title"),
        "name": fields.get("name"),
        "present_fields": sorted(row.get("present_fields") or []),
    }


def state_fingerprint(state: SourceState) -> str:
    body = json.dumps(
        {
            "exists": state.exists,
            "generated_at": state.generated_at.isoformat() if state.generated_at else None,
            "mass_removal_threshold": state.mass_removal_threshold,
            "rows": sorted((stored_row(r) for r in state.rows.values()), key=lambda r: r["email"]),
        },
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def matches_terms(haystack: str, query: str | None) -> bool:
    def fold(text: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)).lower()

    terms = fold(query or "").split()
    folded = fold(haystack)
    return all(term in folded for term in terms)


def _value(row: dict[str, Any], name: str) -> Any:
    if name == "unit":
        return unit_path_of(row.get("unit"), row.get("unit_path"))
    return row.get(name) or None


def _state(row: dict[str, Any], name: str) -> tuple[bool, Any]:
    return (name in row["present_fields"], _value(row, name))


def _representation(row: dict[str, Any], name: str) -> Any:
    if name != "unit":
        return None
    path = row.get("unit_path")
    if isinstance(path, str):
        path = json.loads(path)
    return (row.get("unit") or None, [str(p) for p in path] if path else None)


def _diff(before: dict[str, Any] | None, after: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = {}
    for name in SYNC_FIELDS:
        old = _state(before, name) if before else (False, None)
        new = _state(after, name) if after else (False, None)
        old_form = _representation(before, name) if before else None
        new_form = _representation(after, name) if after else None
        if old == new and old_form == new_form:
            continue
        entry: dict[str, Any] = {"before": old[1], "after": new[1]}
        if old[1] == new[1]:
            entry["speaks"] = new[0]
        found[name] = entry
    return found


def merged(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    result = dict(existing)
    present = set(existing["present_fields"])
    for name in incoming["present_fields"]:
        if name == "unit":
            result["unit"] = incoming["unit"]
            result["unit_path"] = incoming["unit_path"]
        else:
            result[name] = incoming[name]
        present.add(name)
    result["present_fields"] = sorted(present)
    return result


def content_hash(mode: str, rows: list[dict[str, Any]], removals: list[str]) -> str:
    body = json.dumps(
        {"mode": mode, "rows": sorted(rows, key=lambda r: r["email"]), "removals": sorted(removals)},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(body.encode()).hexdigest()


def _capped(values: Iterable[str]) -> list[str]:
    return sorted(values)[:MAX_LISTED]


def removal_limit(current: int, threshold: int | None) -> float:
    percent = threshold if threshold else DEFAULT_REMOVAL_PERCENT
    return max(MIN_REMOVED_FOR_REFUSAL, current * percent / 100)


def build_plan(
    *,
    source: str,
    mode: str,
    incoming: list[dict[str, Any]],
    generated_at: datetime | None,
    state: SourceState,
    accounts: Collection[str],
    invalid_emails: list[str] | None = None,
    duplicates: list[str] | None = None,
    held_elsewhere: Collection[str] = (),
    agent_owners: dict[str, int] | None = None,
    known_emails: Collection[str] = (),
    skip_guards: Collection[str] = (),
    rows_received: int | None = None,
    unit_groups: Collection[dict[str, Any]] = (),
    unit_accounts: Mapping[str, str] | None = None,
) -> Plan:
    current = {email: stored_row(row) for email, row in state.rows.items()}
    incoming_by_email = {row["email"]: row for row in incoming}
    rows: list[dict[str, Any]] = []
    removals: list[str] = []
    changes: list[dict[str, Any]] = []
    added = changed = unchanged = 0
    not_held: list[str] = []

    def entry(email: str, kind: str, fields: dict[str, Any] | None = None) -> None:
        item: dict[str, Any] = {"email": email, "kind": kind, "has_account": email in accounts}
        if fields:
            item["fields"] = fields
        changes.append(item)

    if mode == "delete":
        for email in sorted(incoming_by_email):
            if email in current:
                removals.append(email)
            else:
                not_held.append(email)
        unchanged = len(current) - len(removals)
    else:
        for email in sorted(incoming_by_email):
            row = incoming_by_email[email]
            before = current.get(email)
            final = merged(before, row) if (mode == "upsert" and before) else row
            rows.append(final)
            if before is None:
                added += 1
                entry(email, "added", _diff(None, final))
                continue
            fields = _diff(before, final)
            if fields:
                changed += 1
                entry(email, "changed", fields)
            else:
                unchanged += 1
        if mode == "replace":
            removals = sorted(set(current) - set(incoming_by_email))
        else:
            unchanged += len(set(current) - set(incoming_by_email))
    for email in removals:
        entry(email, "removed", _diff(current[email], None))
    changes.sort(key=lambda c: ({"added": 0, "changed": 1, "removed": 2}[c["kind"]], c["email"]))
    no_change = state.exists and not added and not changed and not removals
    if mode == "replace":
        held_after = set(incoming_by_email)
    elif mode == "upsert":
        held_after = set(current) | set(incoming_by_email)
    else:
        held_after = set(current) - set(removals)
    held_after_without_account = sum(1 for e in held_after if e not in accounts)
    elsewhere = set(held_elsewhere)
    summary: dict[str, Any] = {
        "mode": mode,
        "rows_received": rows_received if rows_received is not None else len(incoming) + len(invalid_emails or []),
        "rows_valid": len(incoming),
        "added": added,
        "changed": changed,
        "removed": len(removals),
        "unchanged": unchanged,
        "no_change": no_change,
        "without_account": held_after_without_account,
        "changes_without_account": sum(1 for c in changes if c["kind"] != "removed" and not c["has_account"]),
        "duplicates": len(duplicates or []),
        "invalid_email": len(invalid_emails or []),
        "not_held": len(not_held),
        "joins_directory": sum(1 for c in changes if c["kind"] == "added" and c["email"] not in elsewhere),
        "leaves_directory": sum(1 for c in changes if c["kind"] == "removed" and c["email"] not in elsewhere),
        "source_rows_before": len(current),
    }
    guards = _guards(
        source=source,
        mode=mode,
        valid=len(incoming),
        removed=len(removals),
        current=len(current),
        threshold=state.mass_removal_threshold,
        generated_at=generated_at,
        stored=state.generated_at if state.exists else None,
        invalid=invalid_emails or [],
        skip=skip_guards,
    )
    effects = unit_group_effects(
        changes, unit_groups, elsewhere, unit_accounts, {row["email"]: _explicit_unit_path(row) for row in rows}
    )
    guards.extend(_unit_group_guards(effects, skip_guards))
    notices = _notices(
        rows=rows,
        removals=removals,
        incoming_emails=set(incoming_by_email) | set(current),
        agent_owners=agent_owners or {},
        known_emails=known_emails,
        duplicates=duplicates or [],
    )
    notices.extend(_unit_group_notices(effects))
    return Plan(
        mode=mode,
        rows=rows,
        removals=removals,
        changes=changes,
        summary=summary,
        guards=guards,
        notices=notices,
        no_change=no_change,
        content_sha256=content_hash(mode, rows, removals),
    )


def _guards(
    *,
    source: str,
    mode: str,
    valid: int,
    removed: int,
    current: int,
    threshold: int | None,
    generated_at: datetime | None,
    stored: datetime | None,
    invalid: list[str],
    skip: Collection[str],
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if EMPTY not in skip and valid == 0 and not (mode == "delete" and removed):
        found.append(
            {
                "code": EMPTY,
                "accept": EMPTY,
                "message": (
                    f"No row names a person with an email, so importing would remove everyone {source!r} holds. "
                    "Import anyway by accepting empty, or remove the source on purpose."
                    if mode == "replace"
                    else "No row names a person with an email, so there is nothing to change."
                ),
                "detail": {"current_rows": current},
            }
        )
    limit = removal_limit(current, threshold)
    if MASS_REMOVAL not in skip and removed > limit:
        found.append(
            {
                "code": MASS_REMOVAL,
                "accept": MASS_REMOVAL,
                "message": (
                    f"Importing this would remove {removed} of {current} people the source holds. "
                    "Check who leaves in the plan first, or import anyway by accepting mass_removal."
                ),
                "detail": {"would_remove": removed, "current_rows": current, "limit": int(limit)},
            }
        )
    if OLDER_SNAPSHOT not in skip and mode != "delete" and generated_at and stored and generated_at < stored:
        found.append(
            {
                "code": OLDER_SNAPSHOT,
                "accept": OLDER_SNAPSHOT,
                "message": (
                    f"This snapshot was generated at {generated_at.isoformat()}, before the one already imported "
                    f"({stored.isoformat()}). Export the directory again and import the newer file, "
                    "or accept older_snapshot to import it anyway."
                ),
                "detail": {"generated_at": generated_at.isoformat(), "stored_generated_at": stored.isoformat()},
            }
        )
    if INVALID_EMAIL not in skip and invalid:
        found.append(
            {
                "code": INVALID_EMAIL,
                "accept": INVALID_EMAIL,
                "message": (
                    f"{len(invalid)} {'row has' if len(invalid) == 1 else 'rows have'} no valid email address "
                    "and are left out of the import. "
                    "Fix them and import again, or accept invalid_email to import the rest."
                ),
                "detail": {"count": len(invalid), "values": _capped(v for v in invalid if v)},
            }
        )
    return found


def _notices(
    *,
    rows: list[dict[str, Any]],
    removals: list[str],
    incoming_emails: set[str],
    agent_owners: dict[str, int],
    known_emails: Collection[str],
    duplicates: list[str],
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    owners = {e: n for e, n in agent_owners.items() if e in set(removals) and n}
    if owners:
        found.append(
            {
                "code": AGENT_OWNER_REMOVED,
                "message": (
                    f"{len(owners)} removed {'person owns' if len(owners) == 1 else 'people own'} "
                    f"{'an agent' if sum(owners.values()) == 1 else 'agents'} ({sum(owners.values())} in all). "
                    f"Transfer {'it' if sum(owners.values()) == 1 else 'them'} or let their backups take over."
                ),
                "detail": {"count": len(owners), "emails": _capped(owners)},
            }
        )
    known = set(known_emails) | incoming_emails
    unknown = {r["manager_email"] for r in rows if r.get("manager_email") and r["manager_email"] not in known}
    if unknown:
        found.append(
            {
                "code": MANAGER_UNKNOWN,
                "message": (
                    f"{len(unknown)} {'manager' if len(unknown) == 1 else 'managers'} named in the file "
                    f"{'is' if len(unknown) == 1 else 'are'} not in the directory and "
                    f"{'has' if len(unknown) == 1 else 'have'} no account."
                ),
                "detail": {"count": len(unknown), "emails": _capped(unknown)},
            }
        )
    if duplicates:
        found.append(
            {
                "code": "duplicate_rows",
                "message": (
                    f"{len(duplicates)} {'person appears' if len(duplicates) == 1 else 'people appear'} "
                    "more than once in the file; the last row of each is used."
                ),
                "detail": {"count": len(duplicates), "emails": _capped(duplicates)},
            }
        )
    return found


def _explicit_unit_path(row: dict[str, Any]) -> list[str] | None:
    path = row.get("unit_path")
    if isinstance(path, str):
        path = json.loads(path)
    return [str(part) for part in path] if isinstance(path, list) and path else None


def _unit_matches(path: list[str] | None, group: dict[str, Any]) -> bool:
    if not path:
        return False
    target = list(group["unit_path"])
    return path[: len(target)] == target if group["include_below"] else path == target


def unit_group_effects(
    changes: list[dict[str, Any]],
    groups: Collection[dict[str, Any]],
    elsewhere: Collection[str] = (),
    accounts: Mapping[str, str] | None = None,
    paths: Mapping[str, list[str] | None] | None = None,
) -> list[dict[str, Any]]:
    paired = accounts or {}
    explicit = paths or {}
    found: list[dict[str, Any]] = []
    unit_changes = []
    for change in changes:
        unit = (change.get("fields") or {}).get("unit")
        if unit is None and change["kind"] != "removed":
            continue
        gone = change["kind"] == "removed" and change["email"] not in elsewhere
        if change["kind"] == "removed" and not gone:
            continue
        unit_changes.append((change["email"], None if gone else explicit.get(change["email"])))
    for group in groups:
        members: dict[str, str] = dict(group["emails"])
        current = set(members.values())
        leaving: set[str] = set()
        joining: set[str] = set()
        for email, after in unit_changes:
            account = members.get(email) or paired.get(email)
            if not account:
                continue
            now = _unit_matches(after, group)
            if account in current and not now:
                leaving.add(account)
            elif now and account not in current:
                joining.add(account)
        if leaving or joining:
            found.append(
                {
                    "group_id": group["group_id"],
                    "name": group["name"],
                    "members": len(current),
                    "leaving": len(leaving),
                    "joining": len(joining),
                }
            )
    return sorted(found, key=lambda g: (g["name"], g["group_id"]))


def _unit_group_guards(effects: list[dict[str, Any]], skip: Collection[str]) -> list[dict[str, Any]]:
    if UNIT_GROUP_EMPTIED in skip:
        return []
    hit = [
        g
        for g in effects
        if g["members"] and (g["leaving"] >= g["members"] or (g["leaving"] >= 2 and g["leaving"] * 4 > g["members"]))
    ]
    if not hit:
        return []
    return [
        {
            "code": UNIT_GROUP_EMPTIED,
            "accept": UNIT_GROUP_EMPTIED,
            "message": (
                f"Importing this would empty, or take more than a quarter of the members from, {len(hit)} unit "
                f"{'group' if len(hit) == 1 else 'groups'}. A renamed unit looks like this. "
                "Check the groups in the plan, re-point a group to the new unit name, or import anyway by "
                "accepting unit_group_emptied."
            ),
            "detail": {
                "groups": [
                    {"group_id": g["group_id"], "name": g["name"], "members": g["members"], "leaving": g["leaving"]}
                    for g in hit[:MAX_LISTED]
                ],
                "count": len(hit),
            },
        }
    ]


def _unit_group_notices(effects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not effects:
        return []
    return [
        {
            "code": UNIT_GROUP_ACCESS,
            "message": (
                f"This changes who is in {len(effects)} unit {'group' if len(effects) == 1 else 'groups'}, "
                "and so what those members can reach."
            ),
            "detail": {"count": len(effects), "groups": effects[:MAX_LISTED]},
        }
    ]


def unaccepted(guards: list[dict[str, Any]], accept: Collection[str]) -> list[dict[str, Any]]:
    return [g for g in guards if g["code"] not in set(accept)]
