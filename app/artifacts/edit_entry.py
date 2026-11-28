from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from app.artifacts import pages
from app.artifacts.access import at_least, human_id
from app.artifacts.headers import main_origin
from src.artifacts.editor_editability import REASON_TEXT
from src.artifacts.errors import ArtifactError
from src.artifacts.store_probe import is_store_failure

EDIT_PROMPT_TEMPLATE = "I want to edit the artifact \u201c{title}\u201d ({url}). Read its current version first, then ask me what to change."
EDIT_PAGE_PROMPT_TEMPLATE = "I want to edit the page \u201c{page_title}\u201d of the artifact \u201c{title}\u201d ({url}). Read that page first, then ask me what to change."
MAX_PROMPT_TITLE = 120


@dataclass(frozen=True)
class EditEntry:
    state: str
    route: str = "editor"
    reason: str | None = None
    agnes_url: str | None = None
    draft_saved_at: str | None = None


def prompt_title(title: object) -> str:
    cleaned = re.sub(r'["“”„]', "", re.sub(r"\s+", " ", str(title or ""))).strip()
    return cleaned[:MAX_PROMPT_TITLE]


def edit_chat_path(title: object, artifact_id: str, page: dict | None = None) -> str:
    path = f"/artifacts/{quote(str(artifact_id), safe='')}"
    if page is None:
        prompt = EDIT_PROMPT_TEMPLATE.format(title=prompt_title(title), url=f"{main_origin()}{path}")
    else:
        url = f"{main_origin()}{path}?page={quote(str(page['id']), safe='')}"
        prompt = EDIT_PAGE_PROMPT_TEMPLATE.format(
            page_title=prompt_title(page.get("title")), title=prompt_title(title), url=url
        )
    return "/chat?q=" + quote(prompt, safe="")


def sheet_editor_path(artifact_id: str) -> str:
    return f"/artifacts/sheet/{quote(str(artifact_id), safe='')}"


def _sheets_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("artifact_sheets"))


def _sheet_entry(artifact: dict, page: dict | None) -> EditEntry | None:
    from app.switches import switch_value

    if page is not None or not _sheets_enabled():
        return None
    if artifact.get("status") == "final" and not switch_value("artifact_settings_redesign"):
        return EditEntry(state="final", route="sheet")
    return EditEntry(state="edit", route="sheet")


def page_edit_entry(
    app: Any,
    user: Any,
    artifact: dict,
    level: str | None,
    page_id: str,
    *,
    may_start_chat: Callable[[], bool] | None = None,
) -> EditEntry | None:
    from src.repositories import artifact_pages_repo

    if not at_least(level, "manage"):
        return None
    page = artifact_pages_repo().get(artifact["id"], page_id)
    if page is None or page.get("trashed_at") is not None or page.get("head_version") is None:
        return None
    return edit_entry(app, user, artifact, level, page, may_start_chat=may_start_chat)


def edit_entry(
    app: Any,
    user: Any,
    artifact: dict,
    level: str | None,
    page: dict | None = None,
    *,
    may_start_chat: Callable[[], bool] | None = None,
) -> EditEntry | None:
    from app.api.chat import user_may_start_chat
    from app.instance_config import artifact_chat_enabled
    from app.switches import switch_value
    from src.artifacts.working_copies import working_copies

    if not at_least(level, "manage") or artifact.get("status") == "trashed":
        return None
    if artifact.get("content_kind") == "sheet":
        return _sheet_entry(artifact, page)
    if not bool(switch_value("artifact_web_editor")):
        return None
    if artifact.get("status") == "final" and not switch_value("artifact_settings_redesign"):
        return EditEntry(state="final")
    try:
        route, reason, draft_at = working_copies().edit_route(
            human_id(user), artifact, None if page is None else str(page["id"])
        )
    except Exception as exc:
        if not (isinstance(exc, (ArtifactError, OSError)) or is_store_failure(exc)):
            raise
        route, reason, draft_at = "agnes", None, None
    if route == "none":
        return None
    if route == "editor":
        return EditEntry(state="edit", draft_saved_at=_iso(draft_at))
    if not (may_start_chat() if may_start_chat is not None else user_may_start_chat(app, user)):
        return None
    if artifact_chat_enabled() and artifact.get("chat_enabled"):
        named = None if page is None else {"id": page["id"], "title": prompt_title(page.get("title"))}
        agnes_url = pages.ask_page_path(str(artifact["share_id"]), None, named)
    else:
        agnes_url = edit_chat_path(artifact.get("title"), str(artifact["id"]), page)
    return EditEntry(state="edit", route="agnes", reason=REASON_TEXT.get(reason or ""), agnes_url=agnes_url)


def _iso(value: object) -> str | None:
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)
