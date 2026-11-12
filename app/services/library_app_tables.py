from __future__ import annotations

from typing import Any

from src.repositories import RequiresPostgresBackend, use_pg


def example_query(view: str) -> str:
    return f'agnes query "SELECT * FROM {view} LIMIT 10"'


def visible_app_tables(user: Any, conn: Any = None) -> list[dict]:
    if not use_pg() or not isinstance(user, dict) or not user.get("id"):
        return []
    from app.auth.access import owned_data_app_ids
    from src.rbac import get_accessible_tables
    from src.repositories import data_app_tables_repo, data_apps_repo, users_repo

    accessible = get_accessible_tables(user, conn)
    if accessible is not None and not accessible:
        return []
    try:
        declared = data_app_tables_repo().list_all()
    except RequiresPostgresBackend:
        return []
    if accessible is not None:
        allowed = set(accessible)
        declared = [d for d in declared if d["view_name"] in allowed]
    if not declared:
        return []

    apps = {a["id"]: a for a in data_apps_repo().list(include_drafts=True, include_trashed=True, limit=100000)}
    own_ids = owned_data_app_ids(user, conn, admin_sees_all=False) or frozenset()
    users = users_repo()
    owner_labels: dict[str, str] = {}
    rows: list[dict] = []
    for d in declared:
        app = apps.get(d["app_id"])
        if app is None:
            continue
        owner_id = app["owner_user_id"]
        if owner_id not in owner_labels:
            owner_labels[owner_id] = (users.get_by_id(owner_id) or {}).get("email") or owner_id
        if owner_id == user["id"]:
            relation = "owner"
        elif app["id"] in own_ids:
            relation = "collaborator"
        else:
            relation = "admin"
        rows.append(
            {
                "view": d["view_name"],
                "table_name": d["table_name"],
                "description": d.get("description") or "",
                "columns": list(d.get("columns") or []),
                "primary_key": d.get("primary_key"),
                "row_count": int(d.get("row_count") or 0),
                "size_bytes": int(d.get("size_bytes") or 0),
                "app_id": app["id"],
                "app_slug": app["slug"],
                "app_name": app.get("name") or app["slug"],
                "owner_user_id": owner_id,
                "owner_label": owner_labels[owner_id],
                "relation": relation,
                "created_at": d.get("created_at"),
            }
        )
    return rows


def app_table_detail_payload(view: str, user: Any, conn: Any = None) -> dict | None:
    row = next((r for r in visible_app_tables(user, conn) if r["view"] == view), None)
    if row is None:
        return None
    return {
        "table": row["view"],
        "app": row["app_name"],
        "app_slug": row["app_slug"],
        "app_path": f"/apps/detail/{row['app_slug']}",
        "description": row["description"],
        "column_count": len(row["columns"]),
        "columns": row["columns"],
        "primary_key": row["primary_key"] or [],
        "row_count": row["row_count"],
        "size_bytes": row["size_bytes"],
        "example_query": example_query(row["view"]),
    }
