from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

SWITCH = "better_search"
RATE_LIMIT = "30/minute"


class SimilarRefused(Exception):
    def __init__(self, status: int, error: str) -> None:
        super().__init__(error)
        self.status = status
        self.error = error


@dataclass
class SimilarReader:
    artifact: dict
    user: dict

    @property
    def user_id(self) -> str:
        return str(self.user["id"])


def switch_on() -> bool:
    from app.artifacts.access import artifacts_enabled
    from app.switches import switch_value

    return artifacts_enabled() and bool(switch_value(SWITCH))


def offered(ctx: Any, page: dict | None, version: Any) -> bool:
    from app.artifacts.access import at_least, effective_level
    from app.artifacts.reader_auth import _without_admin

    if page is not None or ctx.actor is None or ctx.read_only or ctx.user is None:
        return False
    if not isinstance(ctx.binding, dict) or not str(ctx.actor.get("id") or ""):
        return False
    head = ctx.artifact.get("head_version")
    if head is None or version is None or int(version) != int(head):
        return False
    current = getattr(ctx, "current_version", None)
    if current is not None and int(current) != int(head):
        return False
    if not switch_on():
        return False
    return at_least(effective_level(_without_admin(ctx.user), ctx.artifact), "read")


def token_for(ctx: Any, page: dict | None, version: Any) -> str | None:
    from app.artifacts.reader_auth import data_token_ttl
    from src.artifacts.secrets import SIMILAR_TOKEN_TTL_SECONDS, mint_similar_token

    if not offered(ctx, page, version):
        return None
    return mint_similar_token(
        ctx.artifact,
        user_id=str(ctx.actor["id"]),
        binding=ctx.binding,
        ttl_s=data_token_ttl(ctx.binding, SIMILAR_TOKEN_TTL_SECONDS),
    )


def verify(authorization: str, share_id: str) -> SimilarReader:
    from app.artifacts.access import at_least
    from app.artifacts.presence import access_holds
    from app.artifacts.reader_auth import _without_admin
    from src.artifacts.code_review import as_seen_at
    from src.artifacts.secrets import read_similar_token
    from src.repositories import artifacts_repo

    if not switch_on():
        raise SimilarRefused(404, "not_found")
    if not authorization.lower().startswith("bearer "):
        raise SimilarRefused(403, "sign_in_required")
    claims = read_similar_token(authorization.split(" ", 1)[1].strip())
    if claims is None or not claims.get("usr") or not isinstance(claims.get("bnd"), dict):
        raise SimilarRefused(403, "invalid_similar_token")
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed":
        raise SimilarRefused(404, "not_found")
    if str(claims.get("art") or "") != str(artifact["id"]) or str(claims.get("shr") or "") != share_id:
        raise SimilarRefused(403, "invalid_similar_token")
    binding = claims["bnd"]
    admin = str(binding.get("sadm") or "")
    if binding.get("sb") == "cookie" and admin and admin != str(claims["usr"]):
        raise SimilarRefused(403, "view_as_read_only")
    held = access_holds(artifact, claims)
    if held is None:
        raise SimilarRefused(403, "access_ended")
    if not at_least(held["level"], "read"):
        raise SimilarRefused(403, "access_ended")
    seen = as_seen_at(artifact, held["level"])
    if seen.get("head_version") != artifact.get("head_version"):
        raise SimilarRefused(403, "version_held")
    return SimilarReader(artifact=seen, user=_without_admin(held["user"]))


def reader_path(artifact: dict, page_id: str | None) -> str:
    path = "/p/" + quote(str(artifact["share_id"]), safe="")
    if page_id:
        path += "/pages/" + quote(str(page_id), safe="")
    return path


def results(reader: SimilarReader, quote_text: str, revision: int) -> dict[str, Any]:
    from app.api.artifacts import _list_filters
    from app.artifacts.access import at_least, effective_level, human_id
    from app.artifacts.knowledge import enabled as pages_enabled
    from app.artifacts.reader_auth import _without_admin, space_reader_enabled
    from src.artifacts import nearby_passage
    from src.repositories import artifact_search_sections_repo, artifacts_repo

    repo = artifacts_repo()
    user = _without_admin(reader.user)
    filters = _list_filters(user, view="all", tag=None, keyword=None, watching=False, made_by_agents=False)
    pages_reachable = space_reader_enabled()
    body = nearby_passage.find_similar(
        repo,
        artifact_search_sections_repo(),
        uid=human_id(user),
        scope=filters,
        artifact=reader.artifact,
        quote=quote_text,
        revision=revision,
        pages_on=pages_enabled(),
    )
    shown = []
    for item in body["data"]:
        target = repo.get(item["artifact_id"])
        if target is None or target.get("status") == "trashed":
            continue
        if item["page_id"] and not pages_reachable:
            continue
        if not at_least(effective_level(user, target), "read"):
            continue
        shown.append(
            {
                "title": item["title"],
                "page_title": item["page_title"] if item["page_id"] else None,
                "heading": item["heading"],
                "snippet": item["snippet"],
                "url": reader_path(target, item["page_id"]),
            }
        )
    return {**body, "data": shown}


__all__ = ["RATE_LIMIT", "SimilarReader", "SimilarRefused", "offered", "results", "token_for", "verify"]
