"""FastAPI router for the aggregated marketplace endpoint.

Three GET routes:
  - /marketplace/info                    → JSON summary (diagnostic / admin / UI package list)
  - /marketplace.zip                     → ZIP download with ETag / If-None-Match
  - /marketplace/cowork/{name}.zip       → single plugin repackaged for Cowork upload

Both gated by the existing `get_current_user` dependency (Bearer PAT or cookie).
The git smart-HTTP channel lives in git_router.py and is mounted separately
because it needs raw WSGI I/O that FastAPI doesn't model natively.

Every handler here is a plain ``def``, deliberately: their bodies are pure
blocking work — walking plugin trees, SHA-256 hashing every file, reading
hundreds of MB and running ZIP_DEFLATED — with not a single ``await``. As
``async def`` they ran that work directly on the single uvicorn event loop,
so one large-plugin build froze the whole process (health checks, every
other user, and the download itself when queued behind another build) for
the build's duration — observed as a Cowork package download that hangs on
instances with a big plugin. Plain ``def`` makes FastAPI run them in the
anyio thread pool (PR #188's event-loop offload convention; pinned by
``tests/test_event_loop_offload_guard.py``).
"""

from __future__ import annotations

import logging
import re
import time

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from app.auth.dependencies import _get_db, get_current_user
from app.marketplace_server import cowork_packager, packager
from src import marketplace_filter
from src.audit_helpers import identity_for_audit, log_safe

logger = logging.getLogger(__name__)

router = APIRouter(tags=["marketplace"])

# A Cowork zip build above this many seconds is worth a WARNING on its own —
# it walks + hashes + deflates a plugin's whole tree synchronously in the
# request thread, so a slow build is felt directly by the caller.
SLOW_BUILD_THRESHOLD_SECONDS = 2.0

# Bound on the raw, user-supplied path param logged on the 404 branch — it
# reaches the log before any DB/regex validation, so it must never be logged
# unbounded (log injection / log-flooding via an absurdly long path).
_MAX_LOGGED_NAME_CHARS = 200


def _safe_log_name(raw: str) -> str:
    """Bound + strip control characters from an untrusted path param before
    it reaches a log line."""
    cleaned = re.sub(r"[\r\n\t\x00-\x1f]", "", raw)[:_MAX_LOGGED_NAME_CHARS]
    return cleaned


@router.get("/marketplace/info")
def marketplace_info(
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> JSONResponse:
    start = time.monotonic()
    user_id, _email = identity_for_audit(user)
    info = packager.build_info(conn, user)
    logger.info(
        "marketplace_info served",
        extra={
            "user_id": user_id,
            "status": 200,
            "build_ms": round((time.monotonic() - start) * 1000, 1),
            "plugin_count": info.get("plugin_count"),
        },
    )
    return JSONResponse(info)


@router.get("/marketplace.zip")
def marketplace_zip(
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> Response:
    start = time.monotonic()
    user_id, _email = identity_for_audit(user)
    if_none_match = request.headers.get("if-none-match", "").strip().strip('"')
    # Resolve the etag first — this lets a 304 short-circuit before we read
    # every plugin file off disk and run ZIP_DEFLATED. Hot path on every
    # Claude Code SessionStart.
    etag, plugins = packager.compute_etag_for_user(conn, user)
    if if_none_match and if_none_match == etag:
        logger.info(
            "marketplace_zip not modified",
            extra={
                "user_id": user_id,
                "status": 304,
                "build_ms": round((time.monotonic() - start) * 1000, 1),
            },
        )
        return Response(status_code=304, headers={"ETag": f'"{etag}"'})

    data, _ = packager.build_zip(conn, user, plugins=plugins, etag=etag)
    log_safe(
        user_id=user_id,
        action="marketplace.bundle_download",
        resource="marketplace.zip",
        params={"plugin_count": len(plugins)},
    )
    logger.info(
        "marketplace_zip served",
        extra={
            "user_id": user_id,
            "status": 200,
            "build_ms": round((time.monotonic() - start) * 1000, 1),
            "bytes": len(data),
        },
    )
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "ETag": f'"{etag}"',
            "Content-Disposition": 'attachment; filename="agnes-marketplace.zip"',
        },
    )


@router.get("/marketplace/cowork/{prefixed_name}.zip")
def cowork_plugin_zip(
    prefixed_name: str,
    request: Request,
    user: dict = Depends(get_current_user),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> Response:
    """Download a single plugin packaged for Claude Desktop's Cowork upload.

    Cowork expects one plugin per zip, at the zip root (no marketplace.json
    wrapper) and run through a stricter validator than Claude Code's — see
    ``cowork_packager`` for the transforms. RBAC is enforced implicitly:
    ``resolve_user_marketplace`` only returns plugins the caller is granted,
    so an unknown / ungranted ``prefixed_name`` is simply absent → 404.
    """
    start = time.monotonic()
    user_id, _email = identity_for_audit(user)
    safe_requested_name = _safe_log_name(prefixed_name)

    plugins = marketplace_filter.resolve_user_marketplace(conn, user)
    match = next((p for p in plugins if p["prefixed_name"] == prefixed_name), None)
    if match is None:
        # len(plugins) distinguishes an RBAC gap (caller granted nothing, or
        # granted other plugins) from a simple wrong/misspelled name.
        logger.info(
            "cowork_plugin_zip not found",
            extra={
                "prefixed_name": safe_requested_name,
                "user_id": user_id,
                "status": 404,
                "plugin_count": len(plugins),
                "build_ms": round((time.monotonic() - start) * 1000, 1),
            },
        )
        raise HTTPException(status_code=404, detail="plugin_not_found")

    build_start = time.monotonic()
    try:
        data, etag, cache_hit = cowork_packager.get_cowork_zip_with_stats(match)
    except cowork_packager.CoworkZipError as exc:
        # Plugin can't fit Cowork's file-count / size caps even after the
        # data/ concat — tell the caller rather than serve a zip the upload
        # validator will silently reject. The exception message already
        # names the exceeded cap; log it bounded rather than a full body.
        reason = str(exc)[:_MAX_LOGGED_NAME_CHARS]
        logger.info(
            "cowork_plugin_zip build rejected",
            extra={
                "prefixed_name": match["prefixed_name"],
                "user_id": user_id,
                "status": 422,
                "reason": reason,
                "build_ms": round((time.monotonic() - build_start) * 1000, 1),
            },
        )
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    build_ms = round((time.monotonic() - build_start) * 1000, 1)
    if build_ms / 1000.0 > SLOW_BUILD_THRESHOLD_SECONDS:
        logger.warning(
            "cowork_plugin_zip slow build",
            extra={
                "prefixed_name": match["prefixed_name"],
                "user_id": user_id,
                "build_ms": build_ms,
                "cache_hit": cache_hit,
            },
        )

    if_none_match = request.headers.get("if-none-match", "").strip().strip('"')
    if if_none_match and if_none_match == etag:
        logger.info(
            "cowork_plugin_zip not modified",
            extra={
                "prefixed_name": match["prefixed_name"],
                "user_id": user_id,
                "status": 304,
                "build_ms": build_ms,
                "cache_hit": cache_hit,
            },
        )
        return Response(status_code=304, headers={"ETag": f'"{etag}"'})

    # Filename from the matched (DB-sourced, regex-safe) prefixed_name — never
    # the raw path param — and control chars stripped so it can't inject
    # response headers via Content-Disposition.
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "", match["prefixed_name"]) or "plugin"
    log_safe(
        user_id=user_id,
        action="marketplace.bundle_download",
        resource=f"marketplace:cowork:{prefixed_name}",
    )
    logger.info(
        "cowork_plugin_zip served",
        extra={
            "prefixed_name": match["prefixed_name"],
            "user_id": user_id,
            "status": 200,
            "build_ms": build_ms,
            "bytes": len(data),
            "cache_hit": cache_hit,
        },
    )
    return Response(
        content=data,
        media_type="application/zip",
        headers={
            "ETag": f'"{etag}"',
            "Content-Disposition": f'attachment; filename="{safe_name}.zip"',
        },
    )
