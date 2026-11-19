from __future__ import annotations

from urllib.parse import quote, urlencode

from fastapi import Request

from app.artifacts.reader_auth import ReaderContext, resolve_space_context, resolve_space_members


def project_reader_index(
    request: Request,
    ctx: ReaderContext,
    space: dict,
    memberships: list[dict],
    *,
    limit: int,
    offset: int,
    q: str = "",
) -> dict:
    from src.artifacts.space_index import project_index, validate_memberships
    from src.artifacts.covers import cover_extension
    from src.artifacts.previews import MEMBER, PUBLIC, apply_rendered
    from src.repositories import artifacts_repo

    artifacts = artifacts_repo()
    share = str(ctx.artifact["share_id"])
    validate_memberships(memberships)
    metadata = artifacts.get_many_with_heads([row["member_artifact_id"] for row in memberships])
    authorized = resolve_space_members(request, ctx, metadata, repo=artifacts)
    audience = MEMBER if ctx.guest is None and (ctx.actor or {}).get("id") else PUBLIC

    def resolve(member_id: str) -> dict | None:
        member = authorized.get(member_id)
        if member is None or member.artifact.get("index_head_state") != "live":
            return None
        artifact = {k: v for k, v in member.artifact.items() if not k.startswith("preview_cover_")}
        cover = apply_rendered(
            {**member.artifact, "head_cover_key": member.artifact.get("index_head_cover_key")}, audience=audience
        )
        cover_url = f"/p/{artifact['share_id']}/cover.{cover_extension(cover)}"
        return {**artifact, "summary": artifact.get("index_summary"), "cover_url": cover_url}

    parent = resolve_space_context(request, ctx)
    chain = (str(parent.get("path") or parent["share_id"]).split(",") if parent else []) + [share]
    if len(chain) > 8:
        chain = [share]

    def member_url(member: dict) -> str:
        return (
            "/p/"
            + quote(str(member["share_id"]), safe="")
            + "?"
            + urlencode(
                {
                    "space": share,
                    "space_path": ",".join(chain),
                    "space_offset": offset,
                    "space_limit": limit,
                    **({"space_q": q} if q else {}),
                }
            )
        )

    projection = project_index(
        space,
        ctx.artifact,
        memberships,
        resolve,
        member_url,
        limit=limit,
        offset=offset,
        q=q,
    )
    projection["navigation_enabled"] = bool(space.get("navigation_enabled", True))
    return projection


def index_url(
    share_id: str,
    *,
    limit: int,
    offset: int,
    representation: str = "html",
    parent: dict | None = None,
    q: str = "",
) -> str:
    query: dict[str, str | int] = {"limit": limit, "offset": offset}
    if q:
        query["q"] = q
    if representation != "html":
        query["representation"] = representation
    if parent is not None:
        from app.artifacts.pages import space_context_query

        query.update(space_context_query(parent))
    return "/p/" + quote(share_id, safe="") + "?" + urlencode(query)
