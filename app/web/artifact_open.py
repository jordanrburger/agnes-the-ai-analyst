from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from urllib.parse import quote, urlencode, urlsplit

from fastapi import HTTPException, Request

from src.artifacts.utm import parse_utm, utm_query
from src.audit_helpers import log_safe

log = logging.getLogger(__name__)

ROUTE: Final = "/artifacts/{artifact_id}"
_LANG_RE: Final = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}")
_SPACE_CANDIDATES: Final = 20
_RETURN_RE: Final = re.compile(r"/artifacts(?:[?#]|$)")
_SPECULATIVE_HEADERS: Final = ("sec-purpose", "purpose", "x-purpose", "x-moz")


class _NotPrepared(Exception):
    pass


def prepare_artifact_open(request: Request, user: Any, framed: bool) -> dict[str, Any] | None:
    try:
        return _prepare(request, user, framed)
    except Exception as exc:
        log.warning("artifact open: nothing prepared (%s)", type(exc).__name__)
        return None


def _prepare(request: Request, user: Any, framed: bool) -> dict[str, Any] | None:
    from app.artifacts.reader_auth import interactive_self
    from app.auth.identity_fingerprint import fingerprint
    from app.switches import switch_value

    artifact_id = str((request.scope.get("path_params") or {}).get("artifact_id") or "")
    if (
        not artifact_id
        or request.method != "GET"
        or framed
        or request.headers.get("authorization")
        or not _browser_navigation(request)
        or interactive_self(request, user) is None
    ):
        return None
    identity = fingerprint(user)
    if identity is None:
        return None
    plain = _plain_query(request)
    viewer = bool(switch_value("artifact_viewer"))
    include = "?include=viewer" if viewer else ""
    return {
        "path": f"/api/artifacts/{quote(artifact_id, safe='')}{include}",
        "settings": "/api/page-data/artifacts" if viewer else None,
        "identity": identity,
        "artifact": artifact_id,
        "plain": plain,
        "frame": _early_frame(request, user, artifact_id) if plain else None,
    }


def _browser_navigation(request: Request) -> bool:
    if any(request.headers.get(name) for name in _SPECULATIVE_HEADERS):
        return False
    return (request.headers.get("sec-fetch-dest") or "document").lower() == "document"


def _plain_query(request: Request) -> bool:
    items = request.query_params.multi_items()
    names = [name for name, _value in items]
    return len(set(names)) == len(names) and all(
        name.startswith("utm_")
        or (name == "lang" and _LANG_RE.fullmatch(value) is not None)
        or (name == "return" and _RETURN_RE.match(value) is not None)
        for name, value in items
    )


def _early_frame(request: Request, user: Any, artifact_id: str) -> dict[str, Any] | None:
    try:
        return _mint_early_frame(request, user, artifact_id)
    except (_NotPrepared, HTTPException):
        return None
    except Exception as exc:
        log.warning("artifact open: no early frame (%s)", type(exc).__name__)
        return None


def _mint_early_frame(request: Request, user: Any, artifact_id: str) -> dict[str, Any]:
    from app.api.artifacts import authorize_and_mint_embed_codes, viewer_last_read
    from app.artifacts.access import human_id
    from app.instance_config import artifacts_config
    from src.artifacts.code_review import as_seen_at
    from src.artifacts.service import reader_urls_for, service

    levels: list[str] = []
    earlier_reads: list[dict | None] = []

    def head_for_reader(pub: dict, level: str) -> list[int]:
        levels.append(level)
        seen = as_seen_at(pub, level)
        if (
            not _opens_on_head(seen, artifact_id)
            or _opens_on_working_copy(user, pub, level)
            or _opens_under_a_banner(user, seen, level)
        ):
            raise _NotPrepared
        earlier_reads.append(viewer_last_read(service(), user, pub))
        return [int(seen["head_version"])]

    minted = authorize_and_mint_embed_codes(request, user, artifact_id, head_for_reader, purpose="view")
    log_safe(
        user_id=human_id(user),
        action="artifact.embed_code.create",
        resource=artifact_id,
        params={"via": "page_open"},
    )
    pub = minted.artifact
    ((version, code),) = minted.codes.items()
    lang = request.query_params.get("lang")
    query = [
        urlencode({"c": code, "view": "1"}),
        utm_query(parse_utm(request.query_params)),
        urlencode({"lang": lang}) if lang else "",
    ]
    base = reader_urls_for(pub, artifacts_config() or {})["url"]
    return {
        "version": int(version),
        "lang": lang,
        "origin": "{0.scheme}://{0.netloc}".format(urlsplit(base)),
        "src": f"{base}/v/{version}/embed?{'&'.join(part for part in query if part)}",
        "ticket": minted.frames[version],
        "last_read": _as_json(earlier_reads[-1]),
        "contents": _opens_with_contents(user, pub, levels[-1]),
        "title": f"{pub.get('title') or 'Untitled artifact'}, version {version}",
    }


def _as_json(last_read: dict | None) -> dict | None:
    return None if last_read is None else {"version": last_read["version"], "at": str(last_read["at"])}


def _opens_on_head(pub: dict, artifact_id: str) -> bool:
    from src.artifacts.secrets import password_active
    from src.artifacts.spaces import reader_enabled
    from src.repositories import artifact_spaces_repo

    if (
        str(pub.get("id")) != artifact_id
        or pub.get("head_version") is None
        or pub.get("open_as") == "full_page"
        or password_active(pub)
    ):
        return False
    if not reader_enabled():
        return True
    space = artifact_spaces_repo().get(artifact_id)
    return space is None or space["home_mode"] != "index"


def _opens_with_contents(user: Any, pub: dict, level: str) -> bool:
    try:
        return _has_contents(user, pub, level)
    except Exception as exc:
        log.warning("artifact open: contents unknown (%s)", type(exc).__name__)
        return False


def _has_contents(user: Any, pub: dict, level: str) -> bool:
    from app.artifacts.access import at_least, effective_levels
    from app.switches import switch_value
    from src.artifacts import spaces
    from src.repositories import artifact_pages_repo, artifact_spaces_repo, artifacts_repo

    if not switch_value("artifact_knowledge_spaces"):
        return False
    if artifact_pages_repo().has_any(pub["id"]):
        return True
    if not spaces.reader_enabled():
        return False
    space = artifact_spaces_repo().get(pub["id"])
    if space is not None:
        return at_least(level, "manage") or bool(space["navigation_enabled"])
    candidates = artifact_spaces_repo().list_spaces(pub["id"], limit=_SPACE_CANDIDATES)
    found = artifacts_repo().get_many([row["space_artifact_id"] for row in candidates])
    reachable = {key: row for key, row in found.items() if row.get("status") != "trashed"}
    return any(level is not None for level in effective_levels(user, reachable).values())


def _opens_under_a_banner(user: Any, pub: dict, level: str) -> bool:
    from app.artifacts.access import at_least
    from app.instance_config import artifacts_config

    from src.artifacts.lifecycle import status_enabled

    config = artifacts_config() or {}
    manage = at_least(level, "manage")
    status_on = status_enabled()
    if status_on and not manage and pub.get("status") == "draft" and config.get("status_bars_draft_mode") == "full":
        return True
    return (
        (status_on and _expiry_is_close(pub, config))
        or _offered_ownership(user, pub, level)
        or (manage and _unpublished(user, pub))
    )


def _expiry_is_close(pub: dict, config: dict) -> bool:
    from app.switches import switch_value
    from src.artifacts.service import service

    expires = pub.get("expires_at")
    if not expires:
        return False
    redesigned = bool(switch_value("artifact_settings_redesign"))
    if not redesigned and pub.get("status") != "final":
        return False
    if not isinstance(expires, datetime):
        expires = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    warning = config.get("status_bars_expiry_warning_days")
    days = service().effective_reminder_days(pub) if redesigned else 14 if warning is None else int(warning)
    return expires - datetime.now(UTC) <= timedelta(days=days)


def _offered_ownership(user: Any, pub: dict, level: str) -> bool:
    from app.artifacts.access import at_least
    from src.artifacts import ownership_offers
    from src.repositories import RequiresPostgresBackend

    if at_least(level, "owner"):
        return False
    try:
        return ownership_offers.detail_for(pub, user) is not None
    except RequiresPostgresBackend:
        return False


def _unpublished(user: Any, pub: dict) -> bool:
    from app.artifacts.access import human_id
    from app.switches import switch_value
    from src.artifacts.markdown_agnes_edits import MarkdownAgnesEdits
    from src.artifacts.service import service

    if not switch_value("artifact_web_editor"):
        return False
    return MarkdownAgnesEdits(service()).pending({"id": human_id(user)}, pub["id"]) is not None


def _opens_on_working_copy(user: Any, pub: dict, level: str) -> bool:
    from app.artifacts.access import at_least, human_id
    from src.artifacts import html_working_copies
    from src.artifacts.agnes_working_copy import AgnesWorkingCopies
    from src.artifacts.service import service

    if not at_least(level, "manage") or not html_working_copies.enabled():
        return False
    return AgnesWorkingCopies(service()).has_changes(actor={"id": human_id(user)}, artifact_id=pub["id"])
