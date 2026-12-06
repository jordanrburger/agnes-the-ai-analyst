import logging
from typing import Any
from urllib.parse import quote

from fastapi import HTTPException, Request

from src.artifacts import lifecycle

logger = logging.getLogger(__name__)

ARTIFACT_CADENCE_CHOICES = [
    (900, "Every 15 minutes"),
    (3600, "Hourly"),
    (21600, "Every 6 hours"),
    (86400, "Daily"),
]

ARTIFACT_VERSION_MAX = 2_147_483_647

READER_MENU_GROUP_LABELS: dict[str, str] = {
    "primary": "Primary",
    "read": "Read",
    "ai": "AI",
    "footer": "Footer",
}

READER_MENU_ITEM_META: dict[str, tuple[str, str]] = {
    "copy_link": ("primary", "Copy link"),
    "comment": ("primary", "Comment"),
    "present": ("read", "Present as slides"),
    "versions": ("read", "Version history"),
    "markdown": ("read", "Download Markdown"),
    "xlsx": ("read", "Download xlsx"),
    "nearby": ("read", "Nearby artifacts"),
    "chat": ("ai", "Ask {brand} / {brand} chat"),
    "copy_for_ai": ("ai", "Copy for an AI assistant"),
    "about": ("footer", "About artifacts"),
}


def artifact_public_links_enabled() -> bool:
    from app.instance_config import artifacts_config

    return artifacts_config().get("external_access") != "deny"


def artifact_backing_accounts() -> list[dict]:
    from app.auth.group_sources import group_labels
    from src.repositories import user_groups_repo, users_repo

    try:
        accounts = users_repo().list_artifact_backing_accounts()
    except Exception:
        return []
    try:
        group_names = {g["id"]: group_labels.display_name(g) or g["name"] for g in user_groups_repo().list_all()}
    except Exception:
        group_names = {}
    for account in accounts:
        account["audience_names"] = [
            group_names.get(gid, gid) for gid in account.get("artifact_audience_group_ids") or []
        ]
    return accounts


def mark_unreadable_tables(accounts: list[dict], svc: Any, pub: dict) -> None:
    for account in accounts:
        try:
            account["unreadable_tables"] = svc.tables_unreadable_by(pub, account["id"])
        except Exception:
            account["unreadable_tables"] = None
            logger.warning("artifact data panel: could not check what %s may read", account["id"], exc_info=True)


def artifact_unoffered_service_accounts(offered: int) -> int:
    from src.repositories import users_repo

    try:
        active = sum(1 for a in users_repo().list_service_accounts() if a.get("active"))
    except Exception:
        return 0
    return max(0, active - offered)


def any_remote_table_registered() -> bool:
    from src.repositories import table_registry_repo

    try:
        return any((t.get("query_mode") or "") == "remote" for t in table_registry_repo().list_all())
    except Exception:
        return False


def artifact_shared_with(repo, artifact_id: str, granted_group_ids: "set[str] | None" = None) -> list[dict]:
    from app.services.library_sharing import current_share_group_ids
    from app.auth.group_sources import group_labels
    from src.grant_scopes import EVERYONE_TARGET_ID
    from src.repositories import user_groups_repo

    granted = current_share_group_ids("artifact", artifact_id) if granted_group_ids is None else granted_group_ids
    try:
        levels = {g["group_id"]: g["level"] for g in repo.grants_for(artifact_id)}
    except Exception:
        levels = {}
    all_group_ids = set(granted) | set(levels)
    if not all_group_ids:
        return []
    try:
        names = {g["id"]: group_labels.group_label(g) for g in user_groups_repo().list_all()}
    except Exception:
        names = {}
    try:
        from src.repositories import artifact_access_ends_repo

        ended = {
            ("" if row["target_kind"] == "everyone" else row["target_id"]): bool(row["ended"])
            for row in artifact_access_ends_repo().list_for(artifact_id)
            if row["target_kind"] in ("everyone", "group")
        }
    except Exception:
        ended = {}
    rows = [
        {
            "id": gid,
            "name": "Everyone" if gid == EVERYONE_TARGET_ID else names.get(gid, gid),
            "level": levels.get(gid, "read"),
            "is_everyone": gid == EVERYONE_TARGET_ID,
            "ended": ended.get("" if gid == EVERYONE_TARGET_ID else gid, False),
        }
        for gid in all_group_ids
    ]
    rows.sort(key=lambda r: (not r["is_everyone"], r["name"].lower()))
    return rows


def artifact_sharing(pub: dict, repo: Any, *, manage: bool, public_links: bool) -> dict | None:
    from app.artifacts import access as pub_access
    from app.auth.system_users import is_brain_artifact
    from src.repositories import RequiresPostgresBackend, artifacts_repo

    if is_brain_artifact(pub):
        from src.brain_pages.access import brain_sharing

        found = brain_sharing(str(pub["id"]))
        return {**found, "people": 0 if manage else None} if found["level"] == "groups" else found
    if pub_access.public_link_active(pub) and public_links:
        return {"level": "public"}
    if pub_access.everyone_column_active(pub):
        return {"level": "everyone"}
    try:
        shared = [g for g in artifact_shared_with(repo, pub["id"]) if not g.get("ended")]
        groups = [g for g in shared if not g.get("is_everyone")]
        people = sum(1 for g in artifacts_repo().user_grants_for(pub["id"]) if not g.get("ended"))
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.exception("sharing lookup failed for artifact=%s", pub.get("id"))
        return None
    if any(g.get("is_everyone") for g in shared):
        return {"level": "everyone"}
    if not groups and not people:
        return {"level": "private"}
    return {"level": "groups", "groups": [str(g["name"]) for g in groups], "people": people if manage else None}


def summary_ai_available() -> bool:
    from src.artifacts.summaries import model_info

    return bool(model_info()["configured"])


def reader_menu_item_label(key: str, brand: str) -> str:
    _, label = READER_MENU_ITEM_META[key]
    return label.format(brand=brand)


def reader_menu_item_hint(key: str, *, pub: dict, brand: str) -> str | None:
    if key == "present":
        if (pub.get("presentation") or "available") == "off":
            return "Unavailable: presentation is off"
        return None
    if key == "comment":
        return "Shown to readers who may comment"
    if key == "chat":
        return f"Ask {brand} when it is on for this document, otherwise Open in {brand} chat"
    if key == "nearby":
        return "Shown to signed-in readers who can open this artifact's page"
    return None


def reader_menu_items_context(pub: dict, brand: str) -> list[dict]:
    from app.switches import switch_value
    from src.artifacts.reader_menu import READER_MENU_ITEMS

    hidden = set(pub.get("reader_menu_hidden") or [])
    items = []
    for key in READER_MENU_ITEMS:
        if key == "xlsx" and pub.get("content_kind") != "sheet":
            continue
        if key == "nearby" and not switch_value("better_search"):
            continue
        group, _ = READER_MENU_ITEM_META[key]
        items.append(
            {
                "key": key,
                "id": f"pd-menu-item-{key}",
                "group": group,
                "group_label": READER_MENU_GROUP_LABELS[group],
                "label": reader_menu_item_label(key, brand),
                "hint": reader_menu_item_hint(key, pub=pub, brand=brand),
                "checked": key not in hidden,
            }
        )
    return items


def group_member_count(group_id: str) -> int:
    from src.repositories import user_group_members_repo

    return user_group_members_repo().count_members(group_id)


def chat_questions_limits() -> dict[str, int]:
    from src.artifacts.service import CHAT_QUESTION_MAX_CHARS, CHAT_QUESTIONS_MAX

    return {"max": CHAT_QUESTIONS_MAX, "max_chars": CHAT_QUESTION_MAX_CHARS}


def artifact_ask_target(artifact_id: str, user: dict, v: str | None) -> tuple[dict, int | None]:
    from app.api.artifacts import _service
    from app.artifacts.access import at_least, resolve_agent_artifact, sandbox_read_level

    pub = resolve_agent_artifact(artifact_id)
    level = sandbox_read_level(user, pub, artifact_id) if pub else None
    if pub is None or level is None or not at_least(level, "read"):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    number: int | None = None
    if v is not None:
        try:
            number = int(v)
        except ValueError:
            number = None
        live = {int(row["number"]) for row in _service().repo.list_versions(pub["id"])}
        if number is None or not 1 <= number <= ARTIFACT_VERSION_MAX or number not in live:
            raise HTTPException(status_code=404, detail={"error": "version_not_found"})
    return pub, number


def artifact_ask_redirect(request: Request, user: dict, artifact_id: str, pub: dict, number: int | None) -> str | None:
    from app.web.route_helpers import artifact_askable, bound_artifact_chat_supported

    if pub.get("head_version") is None or not artifact_askable(request, user, pub):
        return None
    if bound_artifact_chat_supported():
        url = bound_artifact_chat_url(artifact_id, number)
    else:
        url = f"/chat?artifact={quote(str(artifact_id), safe='')}"
    return url + artifact_ask_page_suffix(request, pub)


def artifact_ask_page_suffix(request: Request, pub: dict) -> str:
    from urllib.parse import urlencode

    from app.artifacts.edit_entry import EDIT_PAGE_PROMPT_TEMPLATE, prompt_title
    from app.artifacts.headers import main_origin

    page_id = request.query_params.get("page") or ""
    if not page_id or len(page_id) > 200:
        return ""
    page_title = prompt_title(request.query_params.get("page_title"))
    page_url = f"{main_origin()}/artifacts/{quote(str(pub['id']), safe='')}?page={quote(page_id, safe='')}"
    prompt = EDIT_PAGE_PROMPT_TEMPLATE.format(page_title=page_title, title=prompt_title(pub.get("title")), url=page_url)
    return "&" + urlencode([("page", page_id), ("q", prompt)])


def artifact_ask_refusal(request: Request, user: dict, pub: dict) -> dict:
    from app.api.artifacts import _service
    from app.api.chat import user_may_start_chat
    from app.artifacts.access import effective_level

    decorated = _service()._decorated(pub)
    back_url = (
        f"/artifacts/{pub['id']}" if effective_level(user, pub) is not None else (decorated.get("url") or "/artifacts")
    )
    may_chat = user_may_start_chat(request.app, user)
    return {
        "title": str(pub.get("title") or ""),
        "back_url": back_url,
        "discuss_url": (
            f"/chat?artifact={quote(str(pub['share_id']), safe='')}" if may_chat and pub.get("share_id") else None
        ),
    }


def bound_artifact_chat_url(ref: str, version: int | None) -> str:
    url = f"/chat?artifact={quote(str(ref), safe='')}&ask=1"
    return url if version is None else f"{url}&v={int(version)}"


def artifact_settings_context(user: dict, pub: dict, level: str, svc: Any) -> dict:
    """The settings sheet's server-computed values for the artifact viewer (``include=settings``)."""
    from app.artifacts.access import at_least, human_id
    from app.artifacts.page_context import chat_agent_options, owner_label_for, people_for
    from app.artifacts.reach_summary import reach_summary_for
    from app.auth.elevation import admin_reach
    from app.instance_config import artifact_chat_enabled, artifacts_config
    from src.repositories import RequiresPostgresBackend, agents_repo

    me = human_id(user)
    page_admin = admin_reach(user)
    decorated = svc._decorated(pub)
    owner_label = owner_label_for(pub)
    shared_with = artifact_shared_with(svc.repo, pub["id"])
    people = people_for(svc, pub["id"])
    try:
        data_settings = svc.data_settings(pub["id"])
    except RequiresPostgresBackend:
        data_settings = None
    except Exception:
        logger.exception("artifact settings: data settings lookup failed for artifact=%s", pub.get("id"))
        data_settings = None
    reach = reach_summary_for(
        pub,
        svc=svc,
        viewer_id=me,
        level=level,
        owner_label=owner_label,
        shared_with=shared_with,
        data_settings=data_settings,
        people=people,
    )
    limits = chat_questions_limits()
    public_links = (artifacts_config() or {}).get("external_access") != "deny"
    if not at_least(level, "manage"):
        return {
            "reach": reach,
            "public_links": public_links,
            "chat_switch": False,
            "chat_agent_options": [],
            "chat_questions_max": limits["max"],
            "chat_question_max_chars": limits["max_chars"],
            "remind_agent_ref": None,
            "author_slides": None,
            "reader_menu_items": [],
            "cadence_choices": [],
            "backing_accounts": [],
            "other_service_accounts": 0,
            "remote_tables_available": False,
            "viewer_authors": None,
        }
    chat_switch = artifact_chat_enabled()
    options = chat_agent_options(user, decorated, level, chat_switch)
    remind_ref = (pub.get("expiry_reminder_agent_id") or None) if lifecycle.status_enabled() else None
    if remind_ref:
        try:
            agent = agents_repo().get_by_id(remind_ref) or {}
            remind_ref = agent.get("slug") or remind_ref
        except Exception:
            logger.exception("artifact settings: reminder agent lookup failed for artifact=%s", pub.get("id"))
    author_slides = None
    if pub.get("head_version"):
        from src.artifacts.errors import ArtifactError
        from src.artifacts.slides import author_slide_count

        try:
            author_slides = author_slide_count(svc.read_html_text(pub["id"])) or 0
        except (ArtifactError, KeyError, OSError):
            author_slides = None
    accounts = artifact_backing_accounts()
    mark_unreadable_tables(accounts, svc, pub)
    from src.artifacts.viewer_authors import AUTHORS_GROUP, authors_group_id, is_approved_author

    viewer_authors = {
        "approved": is_approved_author(me),
        "group": AUTHORS_GROUP,
        "group_id": authors_group_id() if page_admin else None,
    }
    from app.instance_config import get_instance_brand_short

    brand = get_instance_brand_short()
    return {
        "reach": reach,
        "public_links": public_links,
        "chat_switch": chat_switch,
        "chat_agent_options": options,
        "chat_questions_max": limits["max"],
        "chat_question_max_chars": limits["max_chars"],
        "remind_agent_ref": remind_ref,
        "author_slides": author_slides,
        "reader_menu_items": reader_menu_items_context(decorated, brand),
        "cadence_choices": [{"value": str(v), "label": label} for v, label in ARTIFACT_CADENCE_CHOICES],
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
        "viewer_authors": viewer_authors,
    }
