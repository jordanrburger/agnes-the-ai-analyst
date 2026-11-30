from __future__ import annotations

import logging
from collections.abc import Callable
from functools import cache, lru_cache
from typing import Any

from fastapi import Request

from app.artifacts.access import at_least, human_id, real_person
from app.artifacts.reach_summary import NAMES_PEOPLE_LEVELS

logger = logging.getLogger(__name__)


def owner_label_for(pub: dict) -> str:
    from src.repositories import users_repo

    owner = users_repo().get_by_id(pub["owner_user_id"]) or {}
    return owner.get("name") or owner.get("email") or pub["owner_user_id"]


def people_for(svc: Any, artifact_id: str) -> list[dict]:
    try:
        return [
            {
                "user_id": g["user_id"],
                "name": g.get("name") or g.get("email") or g["user_id"],
                "level": g["level"],
                "ended": bool(g.get("ended")),
            }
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
    except Exception:
        logger.debug("artifact tags unavailable for this caller", exc_info=True)
        return None


def _ask_url(pub: dict, may_start_chat: Callable[[], bool]) -> str | None:
    from app.artifacts import pages
    from app.instance_config import artifact_chat_enabled

    if artifact_chat_enabled() and pub.get("chat_enabled") and may_start_chat():
        return pages.ask_page_path(str(pub["share_id"]))
    return None


def _fold_url(pub: dict, level: str, may_start_chat: Callable[[], bool]) -> str | None:
    from urllib.parse import quote

    from app.switches import switch_value

    if (
        at_least(level, "manage")
        and pub.get("status") != "trashed"
        and (pub.get("status") != "final" or switch_value("artifact_settings_redesign"))
        and pub.get("share_id")
        and may_start_chat()
    ):
        return f"/chat?artifact={quote(str(pub['share_id']), safe='')}"
    return None


def _can_edit_summary(svc: Any, pub: dict, actor: dict, user: Any, level: str) -> bool:
    head = pub.get("head_version")
    if not head or not (at_least(level, "manage") or real_person(user) is not None):
        return False
    try:
        svc.require_summary_editor(actor=actor, artifact_id=pub["id"], number=head)
    except Exception:  # noqa: BLE001
        return False
    return True


def _remind_agent_ref(pub: dict, level: str) -> str:
    ref = pub.get("expiry_reminder_agent_id") or ""
    if not ref or not at_least(level, "manage"):
        return ref
    try:
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(ref)
    except Exception:  # noqa: BLE001
        return ref
    return (agent or {}).get("slug") or ref


def _author_slides(svc: Any, pub: dict, level: str, version: dict) -> int | None:
    if not (at_least(level, "manage") and pub.get("head_version")):
        return None
    if not version.get("html_key") or version.get("state") == "reserved":
        return None
    try:
        return _slide_count(svc.store, str(version["html_key"]), version.get("html_sha256"))
    except Exception:  # noqa: BLE001
        return None


@lru_cache(maxsize=1024)
def _slide_count(store: Any, html_key: str, html_sha256: str | None) -> int:
    from src.artifacts.service import STREAM_CHUNK_BYTES
    from src.artifacts.slides import author_slide_count

    html = b"".join(store.iter_bytes(html_key, STREAM_CHUNK_BYTES)).decode("utf-8", "replace")
    return author_slide_count(html) or 0


def chat_agent_options(user: Any, decorated: dict, level: str, chat_switch: bool) -> list[dict]:
    if not (chat_switch and at_least(level, "manage")):
        return []
    options = [{"value": "", "label": "None"}]
    pinned = decorated.get("chat_agent_id") or ""
    person = real_person(user)
    try:
        from src.repositories import agents_repo

        own = agents_repo().list_for_user(person) if person is not None else []
    except Exception:  # noqa: BLE001
        own = []
    for agent in own:
        label = str(agent.get("name") or agent.get("slug") or agent["id"])
        if agent.get("slug"):
            label = f"{label} ({agent['slug']})"
        options.append({"value": agent["id"], "label": label})
    if pinned and all(o["value"] != pinned for o in options):
        name = decorated.get("chat_agent_name") or pinned
        options.append({"value": pinned, "label": f"{name} — pinned by another editor"})
    return options


def _head_content_system(ref: str | None, user: Any) -> dict | None:
    if not ref:
        return None
    from urllib.parse import quote

    from src.artifacts.service import ArtifactsService
    from src.content_systems import resolve

    try:
        found = resolve.resolve(ref, ArtifactsService.content_system_viewer(user) or human_id(user))
    except resolve.ContentSystemError:
        return {"label": ref, "href": None}
    number = found.ref.rpartition("@")[2]
    return {
        "label": f"{found.title} v{number}",
        "href": f"/artifacts/content-systems/{quote(found.ref, safe='/@')}",
    }


def _head_design_system(ref: str | None, state: str | None) -> dict | None:
    if not ref:
        return None
    from urllib.parse import urlencode

    from src.repositories import design_systems_repo

    ds_id, _, number = ref.partition("@")
    if state == "unresolved" or not number.isdigit():
        return {"label": ref, "href": None}
    repo = design_systems_repo()
    row = repo.get(ds_id)
    if not row or repo.get_version(row["id"], int(number)) is None:
        return {"label": ref, "href": None}
    key = row.get("slug") or row["id"]
    return {
        "label": f"{row.get('name') or key} v{number}",
        "href": "/artifacts?" + urlencode({"view": "systems", "sel": f"design:{key}"}),
    }


def _head_version(svc: Any, pub: dict) -> dict:
    head = pub.get("head_version")
    return (svc.repo.get_version(pub["id"], int(head)) if head else None) or {}


def _head_systems(user: Any, version: dict) -> dict:
    return {
        "head_content_system": _head_content_system(version.get("content_system_ref"), user),
        "head_design_system": _head_design_system(
            version.get("design_system_ref"), version.get("design_system_ref_state")
        ),
    }


def page_flags(pub: dict) -> dict:
    from app.switches import switch_value
    from src.artifacts.spaces import reader_enabled

    knowledge_spaces_enabled = bool(switch_value("artifact_knowledge_spaces"))
    is_space = False
    has_pages = False
    if knowledge_spaces_enabled:
        from src.repositories import artifact_pages_repo, artifact_spaces_repo

        is_space = artifact_spaces_repo().get(pub["id"]) is not None
        has_pages = artifact_pages_repo().has_any(pub["id"])
    return {
        "knowledge_spaces_enabled": knowledge_spaces_enabled,
        "space_reader_enabled": reader_enabled(),
        "is_space": is_space,
        "has_pages": has_pages,
    }


def page_context(request: Request, user: Any, pub: dict, level: str, svc: Any, page_id: str | None = None) -> dict:
    from app.api.artifacts import _actor
    from app.api.chat import user_may_start_chat
    from app.artifacts.edit_entry import edit_entry, page_edit_entry
    from app.artifacts.reach_summary import reach_summary_for
    from app.auth.elevation import admin_reach
    from app.instance_config import artifact_chat_enabled, artifacts_config, get_instance_brand_short
    from app.switches import switch_value
    from app.web.artifact_page_state import artifact_shared_with, summary_ai_available
    from src.artifacts.code_review import as_seen_at

    seen = as_seen_at(pub, level)
    owner_label = owner_label_for(pub)
    shared_with = artifact_shared_with(svc.repo, pub["id"])
    people = people_for(svc, pub["id"])
    reach = reach_summary_for(
        pub,
        svc=svc,
        viewer_id=human_id(user),
        level=level,
        owner_label=owner_label,
        shared_with=shared_with,
        data_settings=_data_settings(svc, pub, level),
        people=people,
    )
    from src.artifacts import original_dates

    flags = page_flags(pub)
    knowledge_spaces_enabled = flags["knowledge_spaces_enabled"]
    actor = _actor(user, level=level)
    comment_counts = svc.comment_counts(actor=actor, artifact_id=pub["id"], all_pages=True)
    may_start_chat = cache(lambda: user_may_start_chat(request.app, user))
    entry = edit_entry(request.app, user, pub, level, may_start_chat=may_start_chat)
    page_entry = None
    if page_id is not None and knowledge_spaces_enabled:
        page_entry = page_edit_entry(request.app, user, pub, level, page_id, may_start_chat=may_start_chat)
    head_version = _head_version(svc, seen)
    return {
        **flags,
        "imported_first": original_dates.imported_first(pub),
        "confluence_import_enabled": bool(switch_value("confluence_import")),
        "settings_redesign_enabled": bool(switch_value("artifact_settings_redesign")),
        "quick_share_enabled": bool(switch_value("artifact_quick_share")),
        **_guest_context(pub),
        "level": level,
        "is_owner": pub.get("owner_user_id") == human_id(user),
        "is_page_admin": admin_reach(user),
        "owner_label": owner_label,
        "threads_open": int(comment_counts.get("open") or 0),
        "my_tags": _my_tags(user, pub),
        "can_edit_summary": _can_edit_summary(svc, seen, actor, user, level),
        "summary_ai_available": summary_ai_available(),
        "tags_link_to_list": bool(switch_value("artifact_web_editor")),
        "public_links": artifacts_config().get("external_access") != "deny",
        "ask_url": _ask_url(pub, may_start_chat),
        "fold_url": _fold_url(pub, level, may_start_chat),
        "edit": None
        if entry is None
        else {"state": entry.state, "route": entry.route, "reason": entry.reason, "agnes_url": entry.agnes_url},
        "page_edit": None
        if page_entry is None
        else {
            "state": page_entry.state,
            "route": page_entry.route,
            "reason": page_entry.reason,
            "agnes_url": page_entry.agnes_url,
        },
        "reach": reach,
        "shared_groups": _shared_groups(shared_with),
        "shared_people": people if level in NAMES_PEOPLE_LEVELS else [],
        "shared_people_count": len(people),
        **_head_systems(user, head_version),
        **_manager_context(
            svc, user, pub, level, artifact_chat_enabled(), get_instance_brand_short() or "Agnes", head_version
        ),
    }


def _guest_context(pub: dict) -> dict:
    from app.switches import switch_value
    from src.artifacts import guests
    from src.repositories import RequiresPostgresBackend, artifact_guests_repo

    try:
        if not switch_value(guests.ROLLOUT_SWITCH):
            return {"guests_enabled": False}
        artifact_guests_repo()
    except RequiresPostgresBackend:
        return {"guests_enabled": False}
    except Exception:
        logger.warning("artifact page: could not tell whether artifact guests are available", exc_info=True)
        return {"guests_enabled": False}
    return {"guests_enabled": True}


def _manager_context(
    svc: Any, user: Any, pub: dict, level: str, chat_switch: bool, brand: str, head_version: dict
) -> dict:
    from app.api.artifacts import _drop_manager_only
    from app.web.artifact_page_state import chat_questions_limits, reader_menu_items_context

    decorated = svc._decorated(pub)
    if not at_least(level, "manage"):
        _drop_manager_only(decorated)
        return {"chat_switch": chat_switch}
    return {
        "chat_switch": chat_switch,
        "remind_agent_ref": _remind_agent_ref(pub, level),
        "author_slides": _author_slides(svc, pub, level, head_version),
        "chat_agent_options": chat_agent_options(user, decorated, level, chat_switch),
        "chat_questions_limits": chat_questions_limits(),
        "reader_menu_items": [
            {k: item[k] for k in ("key", "group", "group_label", "label", "hint", "checked")}
            for item in reader_menu_items_context(decorated, brand)
        ],
        "data_panel": _data_panel(svc, user, pub),
    }


def _shared_groups(shared_with: list[dict]) -> list[dict]:
    from app.web.artifact_page_state import group_member_count

    rows = []
    for row in shared_with:
        members = None
        if not row.get("is_everyone"):
            try:
                members = group_member_count(row["id"])
            except Exception:
                members = None
        rows.append(
            {
                "id": row["id"],
                "name": row["name"],
                "level": row.get("level") or "read",
                "is_everyone": bool(row.get("is_everyone")),
                "members": members,
            }
        )
    return rows


def _data_panel(svc: Any, user: Any, pub: dict) -> dict:
    from app.auth.elevation import admin_reach
    from app.web.artifact_page_state import (
        ARTIFACT_CADENCE_CHOICES,
        any_remote_table_registered,
        artifact_backing_accounts,
        artifact_unoffered_service_accounts,
        mark_unreadable_tables,
    )
    from src.artifacts.viewer_authors import AUTHORS_GROUP, authors_group_id, is_approved_author

    try:
        settings = svc.data_settings(pub["id"])
    except Exception:
        settings = None
    accounts = artifact_backing_accounts()
    mark_unreadable_tables(accounts, svc, pub)
    page_admin = admin_reach(user)
    return {
        "settings": settings,
        "backing_accounts": [
            {
                "id": a["id"],
                "label": a.get("name") or a.get("email") or a["id"],
                "audience_names": a.get("audience_names") or [],
                "unreadable_tables": a.get("unreadable_tables"),
            }
            for a in accounts
        ],
        "other_service_accounts": artifact_unoffered_service_accounts(len(accounts)) if page_admin else 0,
        "remote_tables_available": any_remote_table_registered(),
        "viewer_authors": {
            "approved": is_approved_author(human_id(user)),
            "group": AUTHORS_GROUP,
            "group_id": authors_group_id() if page_admin else None,
        },
        "cadence_choices": [{"seconds": s, "label": label} for s, label in ARTIFACT_CADENCE_CHOICES],
    }
