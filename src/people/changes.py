from __future__ import annotations

from datetime import datetime
from typing import Any

from app.cursor import decode_key_cursor, encode_key_cursor, raise_invalid_cursor
from src.directory.names import display_name, with_directory_names
from src.people.hidden import hidden_people
from src.repositories import agent_place_repo, directory_changes_repo, users_repo
from src.user_identity import normalize_email

DEFAULT_LIMIT = 100
MAX_LIMIT = 500
ADMIN_KINDS = ("group_joined", "group_left")
STORED = "1"
ORPHAN = "0"


def _tiebreak(kind: str, ident: Any) -> str:
    return f"{kind}:{int(ident):020d}" if kind == STORED else f"{kind}:{ident}"


def _decode(cursor: str | None) -> tuple[datetime, str] | None:
    try:
        key = decode_key_cursor(cursor, parts=2)
        if key is None:
            return None
        at = datetime.fromisoformat(key[0])
        if at.tzinfo is None or key[1][:2] not in (f"{STORED}:", f"{ORPHAN}:"):
            raise ValueError("malformed cursor")
        if key[1].startswith(f"{STORED}:") and not 0 <= int(key[1][2:]) < 2**63:
            raise ValueError("malformed cursor")
        return at, key[1]
    except ValueError:
        raise_invalid_cursor()


def _hide_managers(entry: dict[str, Any], hidden: dict[str, str]) -> None:
    def shown(value: Any) -> Any:
        return None if isinstance(value, str) and normalize_email(value) in hidden else value

    if entry["kind"] == "manager":
        entry["before"] = shown(entry["before"])
        entry["after"] = shown(entry["after"])
    elif entry["kind"] == "joined" and isinstance(entry["after"], dict):
        entry["after"] = {**entry["after"], "manager_email": shown(entry["after"].get("manager_email"))}


def _account_names(entries: list[dict[str, Any]]) -> None:
    from src.people.search import accounts_preferring_active

    emails = sorted({normalize_email(e["email"]) for e in entries if not display_name(e.get("name"), None)})
    if not emails:
        return
    accounts = accounts_preferring_active(users_repo().list_by_emails_ci(emails))
    for entry in entries:
        if not display_name(entry.get("name"), None):
            account = accounts.get(normalize_email(entry["email"]))
            entry["name"] = display_name(account.get("name") if account else None, None)


def changes(
    since: datetime, limit: int, *, admin: bool, cursor: str | None = None
) -> tuple[list[dict[str, Any]], str | None]:
    limit = max(1, min(limit, MAX_LIMIT))
    hidden = hidden_people()
    after = _decode(cursor)
    before_id = int(after[1][2:]) if after and after[1].startswith(f"{STORED}:") else None
    rows = directory_changes_repo().since(
        since,
        limit + 1,
        sorted(hidden),
        before_at=after[0] if after else None,
        before_id=before_id,
        skip_kinds=[] if admin else list(ADMIN_KINDS),
    )
    found: list[tuple[datetime, str, dict[str, Any]]] = [
        (
            r["at"],
            _tiebreak(STORED, r["id"]),
            {
                "email": r["email"],
                "name": None,
                "kind": r["kind"],
                "before": r["before"],
                "after": r["after"],
                "source": r["source"],
                "at": r["at"],
            },
        )
        for r in rows
    ]
    if admin:
        for agent in agent_place_repo().orphans():
            gone = agent.get("owner_deactivated_at")
            if gone is None or gone < since:
                continue
            owner = normalize_email(agent.get("owner_email"))
            if owner in hidden:
                continue
            tie = _tiebreak(ORPHAN, agent["id"])
            if after is not None and (gone, tie) >= after:
                continue
            found.append(
                (
                    gone,
                    tie,
                    {
                        "email": owner,
                        "name": agent.get("owner_name"),
                        "kind": "agent_orphaned",
                        "before": None,
                        "after": {"agent_id": agent["id"], "agent_name": agent.get("name")},
                        "source": None,
                        "at": gone,
                    },
                )
            )
    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    more = len(found) > limit
    page = found[:limit]
    out = [item[2] for item in page]
    for entry in out:
        _hide_managers(entry, hidden)
    _account_names(out)
    with_directory_names(out)
    next_cursor = encode_key_cursor([page[-1][0].isoformat(), page[-1][1]]) if more and page else None
    return out, next_cursor
