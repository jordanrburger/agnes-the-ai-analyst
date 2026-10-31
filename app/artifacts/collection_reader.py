from __future__ import annotations

from urllib.parse import quote, urlencode

from fastapi import Request

from app.artifacts.reader_auth import ReaderContext, resolve_collection_members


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
    from src.artifacts.collection_index import project_index, validate_memberships
    from src.artifacts.covers import cover_extension
    from src.repositories import artifacts_repo

    artifacts = artifacts_repo()
    share = str(ctx.artifact["share_id"])
    validate_memberships(memberships)
    metadata = artifacts.get_many_with_heads([row["member_artifact_id"] for row in memberships])
    authorized = resolve_collection_members(request, ctx, metadata, repo=artifacts)

    def resolve(member_id: str) -> dict | None:
        member = authorized.get(member_id)
        if member is None or member.artifact.get("index_head_state") != "live":
            return None
        artifact = member.artifact
        cover = {**artifact, "head_cover_key": artifact.get("index_head_cover_key")}
        cover_url = f"/p/{artifact['share_id']}/cover.{cover_extension(cover)}"
        return {**artifact, "summary": artifact.get("index_summary"), "cover_url": cover_url}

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
