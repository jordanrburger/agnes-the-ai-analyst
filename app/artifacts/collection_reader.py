from __future__ import annotations

from urllib.parse import quote, urlencode

from fastapi import Request

from app.artifacts.reader_auth import ReaderChallenge, ReaderContext, resolve_reader_context
from src.artifacts.errors import ArtifactError


def project_reader_index(
    request: Request,
    ctx: ReaderContext,
    collection: dict,
    memberships: list[dict],
    *,
    limit: int,
    offset: int,
    q: str = "",
) -> dict:
    from src.artifacts.collection_index import project_index
    from src.artifacts.covers import cover_extension
    from src.repositories import artifacts_repo

    artifacts = artifacts_repo()
    share = str(ctx.artifact["share_id"])

    def resolve(member_id: str) -> dict | None:
        artifact = artifacts.get(member_id)
        if artifact is None or not artifact.get("share_id"):
            return None
        try:
            member = resolve_reader_context(request, str(artifact["share_id"]), allow_password_header=False)
        except (ReaderChallenge, ArtifactError):
            return None
        head = member.artifact.get("head_version")
        version = artifacts.get_version(member_id, int(head)) if head is not None else None
        if version is None or version.get("state") != "live":
            return None
        cover = {"head_cover_key": version.get("cover_key")}
        cover_url = f"/p/{member.artifact['share_id']}/cover.{cover_extension(cover)}"
        return {**member.artifact, "summary": version.get("summary"), "cover_url": cover_url}

    def member_url(member: dict) -> str:
        return (
            "/p/"
            + quote(str(member["share_id"]), safe="")
            + "?"
            + urlencode(
                {
                    "collection": share,
                    "collection_offset": offset,
                    "collection_limit": limit,
                    **({"collection_q": q} if q else {}),
                }
            )
        )

    return project_index(
        collection,
        ctx.artifact,
        memberships,
        resolve,
        member_url,
        limit=limit,
        offset=offset,
        q=q,
    )


def index_url(
    share_id: str,
    *,
    limit: int,
    offset: int,
    representation: str = "html",
    parent: dict[str, str] | None = None,
    q: str = "",
) -> str:
    query: dict[str, str | int] = {"limit": limit, "offset": offset}
    if q:
        query["q"] = q
    if representation != "html":
        query["representation"] = representation
    if parent is not None:
        query["collection"] = parent["share_id"]
        for name in ("position", "offset", "limit", "q"):
            if name in parent:
                query["collection_" + name] = parent[name]
    return "/p/" + quote(share_id, safe="") + "?" + urlencode(query)
