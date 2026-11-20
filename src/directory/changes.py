from __future__ import annotations

import json
from collections.abc import Iterable
from typing import Any

import sqlalchemy as sa


def record(conn: sa.Connection, rows: Iterable[dict[str, Any]]) -> None:
    batch = [
        {
            "email": r["email"],
            "kind": r["kind"],
            "before": json.dumps(r.get("before")),
            "after": json.dumps(r.get("after")),
            "source": r.get("source"),
        }
        for r in rows
    ]
    if not batch:
        return
    conn.execute(
        sa.text(
            "INSERT INTO directory_changes (email, kind, before, after, source) "
            "VALUES (:email, :kind, CAST(:before AS jsonb), CAST(:after AS jsonb), :source)"
        ),
        batch,
    )


def entries_for(
    email: str, before: dict[str, Any] | None, new: dict[str, Any], source: str | None
) -> list[dict[str, Any]]:
    from src.directory.derive import field_value

    if before is None:
        return [
            {
                "email": email,
                "kind": "joined",
                "before": None,
                "after": {
                    "unit": _unit(new),
                    "manager_email": field_value(new, "manager_email"),
                    "title": field_value(new, "title"),
                },
                "source": source,
            }
        ]
    out: list[dict[str, Any]] = []
    origins = new.get("filled_from") or {}
    for kind, name in (("moved", "unit"), ("manager", "manager_email"), ("title", "title")):
        old_value = field_value(before, name)
        new_value = field_value(new, name)
        if old_value == new_value:
            continue
        origin = origins.get(name) or source
        if name == "unit":
            out.append({"email": email, "kind": kind, "before": _unit(before), "after": _unit(new), "source": origin})
        else:
            out.append({"email": email, "kind": kind, "before": old_value, "after": new_value, "source": origin})
    return out


def _unit(row: dict[str, Any]) -> str | None:
    from src.directory.derive import unit_value

    path = unit_value(row)
    return " / ".join(path) if path else None
