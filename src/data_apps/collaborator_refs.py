from __future__ import annotations


def keep_principals(rows: list[dict]) -> list[dict]:
    return [{"type": r["type"], "id": r["id"]} for r in rows]


def with_added(rows: list[dict], users: list[str] | None, groups: list[str] | None) -> list[dict]:
    return (
        keep_principals(rows)
        + [{"type": "user", "id": u} for u in users or []]
        + [{"type": "group", "id": g} for g in groups or []]
    )


def without(rows: list[dict], users: list[str] | None, groups: list[str] | None) -> list[dict]:
    drop_users = {u.strip().lower() for u in users or []}
    drop_groups = {g.strip().lower() for g in groups or []}
    kept = []
    for r in rows:
        if r["type"] == "user" and ((r.get("email") or "").lower() in drop_users or r["id"].lower() in drop_users):
            continue
        if r["type"] == "group" and ((r.get("name") or "").lower() in drop_groups or r["id"].lower() in drop_groups):
            continue
        kept.append({"type": r["type"], "id": r["id"]})
    return kept
