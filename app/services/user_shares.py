from __future__ import annotations

import logging

from app.auth.group_sources import group_labels

logger = logging.getLogger(__name__)


def shares_owned_by(owner_id: str) -> dict:
    from src.repositories import (
        agents_repo,
        file_corpora_repo,
        resource_grants_repo,
        user_groups_repo,
        users_repo,
    )

    groups = {g["id"]: group_labels.group_label(g) or g["id"] for g in user_groups_repo().list_all()}
    grants = resource_grants_repo()
    items: list[dict] = []
    for a in agents_repo().list_for_user(owner_id) or []:
        items.append(
            {"kind": "agent", "id": a["id"], "name": a.get("name") or a["id"], "href": f"/admin/agents#agent-{a['id']}"}
        )
    for c in file_corpora_repo().list_all() or []:
        if str(c.get("created_by") or "") == owner_id:
            items.append(
                {
                    "kind": "collection",
                    "id": c["id"],
                    "name": c.get("name") or c["id"],
                    "href": f"/library/{c['slug']}" if c.get("slug") else None,
                }
            )

    by_kind = {k: grants.list_all(resource_type=k) for k in ("agent", "collection")}
    ids = sorted(
        {
            str(g.get("assigned_by"))
            for rows in by_kind.values()
            for g in rows
            if g.get("assigned_by") and "@" not in str(g.get("assigned_by"))
        }
    )
    who: dict[str, str] = {}
    if ids:
        try:
            for uid_, info_ in (users_repo().get_info_by_ids(ids) or {}).items():
                who[uid_] = (info_ or {}).get("name") or (info_ or {}).get("email") or uid_
        except Exception:
            logger.exception("share names unresolved on /admin/users; falling back to raw ids")

    for it in items:
        it["grants"] = []
        for g in by_kind[it["kind"]]:
            if g.get("resource_id") != it["id"]:
                continue
            by = str(g.get("assigned_by") or "")
            it["grants"].append(
                {
                    "group_id": g.get("group_id"),
                    "group": groups.get(g.get("group_id"), g.get("group_id")),
                    "by_owner": by == owner_id,
                    "by": who.get(by, by.split("@")[0] if "@" in by else by),
                    "requirement": g.get("requirement") or "available",
                }
            )
        it["grants"].sort(key=lambda x: str(x["group"]).lower())
    items.sort(key=lambda x: (x["kind"], str(x["name"]).lower()))
    return {
        "owned": items,
        "shared": sum(1 for it in items if it["grants"]),
        "kinds_covered": ["agents", "collections"],
        "kinds_missing": ["data apps", "skills"],
    }
