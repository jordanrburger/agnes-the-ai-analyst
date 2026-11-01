from __future__ import annotations

import html
import json
import re
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import Request

from app.artifacts.reader_auth import ReaderContext, resolve_collection_context, resolve_collection_members
from src.artifacts.collection_map import MapAccess
from src.artifacts.errors import InvalidContent

ENTRY = "src/islands/collection-map/main.tsx"
STATIC = Path(__file__).resolve().parents[1] / "web" / "static"
SAFE_ASSET = re.compile(r"assets/[A-Za-z0-9_.-]+\.(?:js|css|woff2|svg|png)$")


def bundle() -> tuple[str, set[str]]:
    try:
        manifest = json.loads((STATIC / "spa" / ".vite" / "manifest.json").read_text())
        visited: set[str] = set()
        assets: set[str] = set()
        styles: set[str] = set()

        def visit(key: str) -> None:
            if key in visited:
                return
            visited.add(key)
            row = manifest[key]
            for name in [row["file"], *row.get("css", []), *row.get("assets", [])]:
                if not isinstance(name, str) or not SAFE_ASSET.fullmatch(name):
                    raise ValueError("Invalid map asset")
                assets.add(name)
            styles.update(row.get("css", []))
            for child in [*row.get("imports", []), *row.get("dynamicImports", [])]:
                visit(child)

        visit(ENTRY)
        tags = "".join(f'<link rel="stylesheet" href="/static/spa/{name}">' for name in sorted(styles))
        tags += f'<script type="module" src="/static/spa/{manifest[ENTRY]["file"]}"></script>'
        return tags, assets
    except (OSError, ValueError, KeyError, TypeError):
        return '<p role="alert">The collection map is unavailable. Please try again after the next update.</p>', set()


def _path(request: Request, name: str) -> list[str] | None:
    values = request.query_params.getlist(name)
    if not values:
        return None
    if len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]+(?:,[A-Za-z0-9_-]+){0,7}", values[0]):
        raise InvalidContent("Use a collection path of at most eight artifacts")
    return values[0].split(",")


def _number(request: Request, name: str, default: int, maximum: int) -> int:
    values = request.query_params.getlist(name)
    value = values[0] if values else str(default)
    if len(values) > 1 or not re.fullmatch(r"[0-9]{1,6}", value) or int(value) > maximum:
        raise InvalidContent("Use bounded map pagination")
    return int(value)


def _authorize(request: Request, ctx: ReaderContext) -> Callable[[dict[str, dict]], dict[str, MapAccess]]:
    from app.artifacts.access import effective_levels, human_id, role_name
    from app.artifacts.reader_auth import _without_admin
    from app.instance_config import artifacts_config
    from src.artifacts.secrets import password_active
    from src.repositories import artifacts_repo

    repo = artifacts_repo()

    def authorize(metadata: dict[str, dict]) -> dict[str, MapAccess]:
        resolved = resolve_collection_members(request, ctx, metadata, repo=repo)
        if ctx.artifact_id in metadata and metadata[ctx.artifact_id].get("share_id") == ctx.share_id:
            resolved[ctx.artifact_id] = ctx
        levels = effective_levels(_without_admin(ctx.user), metadata, repo=repo) if ctx.user is not None else {}
        output = {}
        for key, artifact in metadata.items():
            member = resolved.get(key)
            if member is not None:
                owner = isinstance(ctx.user, dict) and human_id(ctx.user) == str(artifact.get("owner_user_id"))
                output[key] = MapAccess(True, "Owner" if owner else role_name(member.level) or "Reader")
            else:
                level = levels.get(key)
                public = artifact.get("visibility") == "public" and artifacts_config().get("external_access") != "deny"
                reason = (
                    "password"
                    if password_active(artifact) and (level or public)
                    else "sign_in"
                    if ctx.user is None
                    else "no_access"
                )
                output[key] = MapAccess(False, reason=reason)
        return output

    return authorize


def _choices(request: Request, ctx: ReaderContext, *, page_id: str | None, version: int | None) -> dict | None:
    from src.repositories import artifact_collections_repo, artifacts_repo

    offset = _number(request, "parents_offset", 0, 100000)
    repo = artifacts_repo()
    rows, more = artifact_collections_repo().navigation_collections(ctx.artifact_id, limit=50, offset=offset)
    metadata = repo.get_many_with_heads([row["collection_artifact_id"] for row in rows])
    readable = resolve_collection_members(request, ctx, metadata, repo=repo)
    path = "/p/" + quote(ctx.share_id, safe="")
    if page_id:
        path += "/pages/" + quote(page_id, safe="")
    if version is not None:
        path += "/v/" + str(version)
    choices = [
        {
            "title": str(member.artifact["title"]),
            "share_id": member.share_id,
            "url": "/p/"
            + quote(ctx.share_id, safe="")
            + "/map?"
            + urlencode(
                {
                    "collection": member.share_id,
                    "collection_path": member.share_id,
                    **({"current_page_id": page_id} if page_id else {}),
                    **({"current_version": version} if version is not None else {}),
                }
            ),
        }
        for member in readable.values()
    ]

    def url(start: int) -> str:
        query: dict[str, str | int] = {"choose_collection": "1", "parents_offset": start}
        if page_id:
            query["current_page_id"] = page_id
        if version is not None:
            query["current_version"] = version
        return "/p/" + quote(ctx.share_id, safe="") + "/map?" + urlencode(query)

    return {
        "choices": choices,
        "choices_next_url": url(offset + 50) if more else None,
        "choices_previous_url": url(max(0, offset - 50)) if offset else None,
        "current_url": path,
        "initially_open": request.query_params.get("collection_map") == "open",
        "nodes": [],
        "root": None,
    }


def project(
    request: Request,
    ctx: ReaderContext,
    *,
    page_id: str | None = None,
    version: int | None = None,
    native: bool = False,
) -> dict | None:
    from src.artifacts.collection_map import map_enabled, snapshot
    from src.repositories import artifact_collections_repo, artifacts_repo

    if not map_enabled():
        return None
    repo = artifacts_repo()
    collections = artifact_collections_repo()
    authorize = _authorize(request, ctx)
    rebased = False
    if native and request.query_params.get("choose_collection") == "1":
        return _choices(
            request,
            ctx,
            page_id=request.query_params.get("current_page_id"),
            version=_number(request, "current_version", 0, 100000) or None,
        )
    if native:
        current_path = _path(request, "current_path")
        focus_path = _path(request, "focus_path")
        page_id = request.query_params.get("current_page_id")
        version = _number(request, "current_version", 0, 100000) or None
    else:
        current_path = focus_path = None
    if native and (current_path is not None or focus_path is not None):
        root = ctx.artifact
    else:
        parent = resolve_collection_context(request, ctx)
        if parent:
            ancestor_path = str(parent.get("path") or parent["share_id"]).split(",")
            root = repo.get_by_share_id(ancestor_path[0])
            if root is None:
                return None
            current_path = ancestor_path + [ctx.share_id]
            if len(current_path) > 8:
                current_path = [ancestor_path[-1], ctx.share_id]
                root = repo.get_by_share_id(ancestor_path[-1])
                rebased = True
        elif collections.get(ctx.artifact_id) is not None:
            root = ctx.artifact
            current_path = [ctx.share_id]
        else:
            choices = _choices(request, ctx, page_id=page_id, version=version)
            if choices is None or len(choices["choices"]) != 1 or choices["choices_next_url"]:
                return choices
            root = repo.get_by_share_id(choices["choices"][0]["share_id"])
            if root is None:
                return None
            current_path = [str(root["share_id"]), ctx.share_id]
        focus_path = current_path
    offset = _number(request, "offset", 0, 100000) if native else 0
    limit = _number(request, "limit", 50, 100) if native else 30
    value = snapshot(
        user=ctx.user,
        root=root,
        authorize=authorize,
        focus_path=focus_path,
        current_path=current_path,
        current_page_id=page_id,
        current_version=version,
        offset=offset,
        limit=limit,
        include_links=native and request.query_params.get("include_links") in {"1", "true"},
    )
    from app.artifacts.headers import main_origin
    from src.artifacts import access_requests

    if ctx.read_only:
        value["root"]["settings_url"] = None
    for node in value["nodes"]:
        if ctx.read_only:
            node["settings_url"] = None
        if not node.get("locked"):
            continue
        reason = node.get("access_reason")
        if reason in {"password", "sign_in"}:
            node["access_url"] = node["url"]
            node["action_label"] = "Unlock" if reason == "password" else "Sign in"
        elif ctx.user is not None and not ctx.read_only and ctx.binding and ctx.binding.get("sb") == "cookie":
            artifact = repo.get_by_share_id(node["share_id"])
            if artifact is not None and access_requests.request_eligible(artifact, ctx.user):
                node["request_access_url"] = (
                    f"{main_origin()}/artifacts-access?share={quote(node['share_id'], safe='')}"
                )
                node["access_url"] = node["request_access_url"]
                node["action_label"] = "Request access"
    if rebased:
        value["root_rebased"] = True
    hint = request.query_params.get("collection_map")
    if hint in {"open", "closed"}:
        value["initially_open"] = hint == "open"
    return value


def script(request: Request, ctx: ReaderContext, *, page_id: str | None = None, version: int | None = None) -> bytes:
    from src.artifacts.collection_map import map_enabled

    if not map_enabled():
        return b""
    query: dict[str, str | int] = {}
    for name, pattern in (
        ("collection", r"[A-Za-z0-9_-]{1,128}"),
        ("collection_path", r"[A-Za-z0-9_-]{1,128}(?:,[A-Za-z0-9_-]{1,128}){0,7}"),
    ):
        values = request.query_params.getlist(name)
        if len(values) == 1 and re.fullmatch(pattern, values[0]):
            query[name] = values[0]
    if page_id is not None:
        query["current_page_id"] = page_id
    if version is not None:
        query["current_version"] = version
    url = "/p/" + quote(ctx.share_id, safe="") + "/map"
    if query:
        url += "?" + urlencode(query)
    return (
        '<script src="/_static/collection-map.js" data-collection-map-url="'
        + html.escape(url, quote=True)
        + '" defer></script>'
    ).encode()


def native_html(value: dict) -> str:
    tags, _ = bundle()
    payload = json.dumps(value, separators=(",", ":")).replace("<", "\\u003c")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Collection map</title>'
        + tags
        + '</head><body><div class="container container--full"><main id="agnes-spa"></main></div><script id="collection-map-data" type="application/json">'
        + payload
        + "</script></body></html>"
    )
