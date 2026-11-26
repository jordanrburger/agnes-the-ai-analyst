from __future__ import annotations

from src.repositories import user_groups_repo

GROUP_NAME_MAX_LENGTH = 120


def _folded(name: object) -> str:
    return str(name or "").strip().casefold()


def find_name_clash(name: str, exclude_id: str | None = None) -> dict | None:
    wanted = _folded(name)
    clashes = [g for g in user_groups_repo().list_all() if g["id"] != exclude_id and _folded(g["name"]) == wanted]
    if not clashes:
        return None
    exact = name.strip()
    return min(clashes, key=lambda g: (g["name"] != exact, not g.get("is_system"), g["name"]))


def name_clash_message(name: str, clash: dict) -> str:
    wanted = name.strip()
    if clash["name"] == wanted:
        return f"Group {wanted!r} already exists"
    kind = "built-in group" if clash.get("is_system") else "existing group"
    return (
        f"The name {wanted!r} differs only by letter case from the {kind} {clash['name']!r}. Choose a different name."
    )
