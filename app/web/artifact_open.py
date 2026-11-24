from __future__ import annotations

import logging
import re
from typing import Any, Final
from urllib.parse import quote, urlencode, urlsplit

from fastapi import HTTPException, Request

from src.artifacts.utm import parse_utm, utm_query
from src.audit_helpers import log_safe

log = logging.getLogger(__name__)

ROUTE: Final = "/artifacts/{artifact_id}"
_LANG_RE: Final = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8}){0,3}")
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
    return {
        "path": f"/api/artifacts/{quote(artifact_id, safe='')}?include=viewer",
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
    from app.api.artifacts import authorize_and_mint_embed_codes
    from app.artifacts.access import human_id
    from app.instance_config import artifacts_config
    from src.artifacts.code_review import as_seen_at
    from src.artifacts.service import reader_urls_for

    levels: list[str] = []

    def head_for_reader(pub: dict, level: str) -> list[int]:
        levels.append(level)
        seen = as_seen_at(pub, level)
        if not _opens_on_head(seen, artifact_id) or _opens_on_working_copy(user, pub, level):
            raise _NotPrepared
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
        "contents": _opens_with_contents(user, pub, levels[-1]),
        "title": f"{pub.get('title') or 'Untitled artifact'}, version {version}",
    }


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
    from app.artifacts.access import at_least
    from app.switches import switch_value
    from src.artifacts import spaces
    from src.repositories import artifact_pages_repo, artifact_spaces_repo

    if not switch_value("artifact_knowledge_spaces"):
        return False
    if artifact_pages_repo().list(pub["id"]):
        return True
    if not spaces.reader_enabled():
        return False
    space = artifact_spaces_repo().get(pub["id"])
    if space is not None:
        return at_least(level, "manage") or bool(space["navigation_enabled"])
    rows, _partial, _locked = spaces.service().list_spaces(user=user, artifact_id=pub["id"])
    return bool(rows)


def _opens_on_working_copy(user: Any, pub: dict, level: str) -> bool:
    from app.artifacts.access import at_least, human_id
    from src.artifacts import html_working_copies
    from src.artifacts.agnes_working_copy import AgnesWorkingCopies
    from src.artifacts.service import service

    if not at_least(level, "manage") or not html_working_copies.enabled():
        return False
    return AgnesWorkingCopies(service()).has_changes(actor={"id": human_id(user)}, artifact_id=pub["id"])
