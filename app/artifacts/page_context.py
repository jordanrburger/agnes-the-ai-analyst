"""What the React Artifact detail page needs beyond the artifact row itself."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import Request

from app.artifacts.access import at_least, human_id

logger = logging.getLogger(__name__)


def _owner_label(pub: dict) -> str:
    from src.repositories import users_repo

    owner = users_repo().get_by_id(pub["owner_user_id"]) or {}
    return owner.get("name") or owner.get("email") or pub["owner_user_id"]


def _people(svc: Any, artifact_id: str) -> list[dict]:
    try:
        return [
            {"user_id": g["user_id"], "name": g.get("name") or g.get("email") or g["user_id"], "level": g["level"]}
            for g in svc.repo.user_grants_for(artifact_id)
        ]
    except Exception:  # noqa: BLE001
        return []


def _data_settings(svc: Any, pub: dict, level: str) -> dict | None:
    if not at_least(level, "manage"):
        return None
    try:
        return svc.data_settings(pub["id"])
    except Exception:  # noqa: BLE001
        return None


def _my_tags(user: Any, pub: dict) -> list[str] | None:
    if pub.get("status") == "trashed":
        return None
    try:
        from app.artifacts.access import require_person
        from src.repositories import artifact_user_tags_repo

        return artifact_user_tags_repo().tags_on(require_person(user), pub["id"])
    except Exception:  # noqa: BLE001
        logger.debug("artifact tags unavailable for this caller", exc_info=True)
        return None


def _ask_url(request: Request, user: Any, pub: dict) -> str | None:
    from app.api.chat import user_may_start_chat
    from app.artifacts import pages
    from app.instance_config import artifact_chat_enabled

    if artifact_chat_enabled() and pub.get("chat_enabled") and user_may_start_chat(request.app, user):
        return pages.ask_page_path(str(pub["share_id"]))
    return None


def _can_edit_summary(svc: Any, pub: dict, user: Any, level: str) -> bool:
    head = pub.get("head_version")
    if not head:
        return False
    if at_least(level, "manage"):
        return True
    row = next((v for v in svc.repo.list_versions(pub["id"]) if v["number"] == head), None) or {}
    author = row.get("author_user_id")
    return bool(author) and author == human_id(user)


async def page_context(request: Request, user: Any, pub: dict, level: str, svc: Any) -> dict:
    from app.artifacts.edit_entry import edit_entry
    from app.artifacts.reach_summary import reach_summary_for
    from app.auth.access import is_user_admin
    from app.instance_config import artifacts_config
    from app.switches import switch_value
    from app.web.router import _artifact_shared_with, _summary_ai_available

    owner_label = _owner_label(pub)
    reach = reach_summary_for(
        pub,
        svc=svc,
        viewer_id=human_id(user),
        level=level,
        owner_label=owner_label,
        shared_with=_artifact_shared_with(svc.repo, pub["id"]),
        data_settings=_data_settings(svc, pub, level),
        people=_people(svc, pub["id"]),
    )
    comments = svc.list_comments(actor={"id": human_id(user), "level": level}, artifact_id=pub["id"])
    entry = await asyncio.to_thread(edit_entry, request.app, user, pub, level)
    return {
        "level": level,
        "is_owner": pub.get("owner_user_id") == human_id(user),
        "is_page_admin": is_user_admin(human_id(user)),
        "owner_label": owner_label,
        "threads_open": int(comments["counts"].get("open") or 0),
        "my_tags": _my_tags(user, pub),
        "can_edit_summary": _can_edit_summary(svc, pub, user, level),
        "summary_ai_available": _summary_ai_available(),
        "tags_link_to_list": bool(switch_value("artifact_web_editor")),
        "public_links": artifacts_config().get("external_access") != "deny",
        "ask_url": _ask_url(request, user, pub),
        "edit": None
        if entry is None
        else {"state": entry.state, "route": entry.route, "reason": entry.reason, "agnes_url": entry.agnes_url},
        "reach": reach,
    }
