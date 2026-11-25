from __future__ import annotations

import asyncio
import logging
import re
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import quote

from fastapi import Request
from fastapi.responses import Response, StreamingResponse

from app.artifacts import reader_auth
from app.artifacts.access import public_link_active
from app.artifacts.headers import apply_asset_headers
from app.artifacts.reader_auth import ReaderChallenge, ReaderContext
from src.artifacts import asset_refs
from src.artifacts.errors import ArtifactError
from src.artifacts.secrets import (
    ASSET_TOKEN_TYPE,
    HOST_CLAIM,
    read_asset_token,
)

log = logging.getLogger(__name__)

ASSET_TOKEN_TTL_SECONDS = 12 * 60 * 60
INLINE_TYPES = {
    "image": frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"}),
    "video": frozenset({"video/mp4", "video/webm"}),
    "audio": frozenset({"audio/mpeg", "audio/ogg"}),
}
_RANGE = re.compile(r"bytes=([0-9]{0,18})-([0-9]{0,18})", re.IGNORECASE)


def mint(
    artifact: dict,
    *,
    sha256: str,
    page_id: str,
    revision: int,
    user_id: str | None,
    binding: dict | None,
    read_only: bool = False,
    guest: dict | None = None,
) -> str:
    from app.auth.jwt import create_access_token

    claims: dict[str, Any] = {
        HOST_CLAIM: reader_auth._artifacts_host(),
        "art": str(artifact["id"]),
        "h": sha256,
        "pg": page_id,
        "rev": int(revision),
        "gen": int(artifact.get("share_generation") or 0),
        "pep": int(artifact.get("password_epoch") or 0),
    }
    ttl_s = ASSET_TOKEN_TTL_SECONDS
    if binding:
        claims["bnd"] = dict(binding)
        ttl_s = reader_auth.data_token_ttl(binding, ttl_s)
    elif guest:
        claims["gst"] = dict(guest)
    if read_only:
        claims["vas"] = True
    return create_access_token(
        str(user_id or ""), "", timedelta(seconds=ttl_s), typ=ASSET_TOKEN_TYPE, extra_claims=claims
    )


def guest_binding(principal: Any) -> dict:
    return {
        "gid": str(principal.guest_id),
        "gsid": str(principal.session_id),
        "gen": int(principal.generation),
        "gep": int(principal.epoch),
        "sexp": int(principal.session_expires_s or 0),
        "iexp": int(principal.expires_at.timestamp()),
    }


def anonymously_readable(artifact: dict) -> bool:
    from app.instance_config import artifacts_config

    return public_link_active(artifact) and artifacts_config().get("external_access") != "deny"


def delivery_url(share_id: str, sha256: str, token: str) -> str:
    return f"/p/{quote(share_id, safe='')}/assets/{sha256}?t={token}"


def delivered(stream: Iterator[bytes], ctx: ReaderContext, *, page_id: str, revision: int | None) -> Iterator[bytes]:
    if revision is None or not asset_refs.switch_on():
        return stream
    repo = asset_refs.assets_repo()
    known = set(repo.ref_hashes(ctx.artifact_id, page_id, int(revision))) if repo is not None else set()
    if not known:
        return stream
    binding = ctx.binding or ctx.asset_binding
    if ctx.actor is not None and not binding:
        return stream
    user_id = str(ctx.actor["id"]) if ctx.actor is not None and ctx.actor.get("id") else None
    guest = guest_binding(ctx.guest) if ctx.actor is None and ctx.guest is not None else None
    cache: dict[str, str] = {}

    def resolve(sha256: str) -> str | None:
        if sha256 not in known:
            return None
        if sha256 not in cache:
            token = mint(
                ctx.artifact,
                sha256=sha256,
                page_id=page_id,
                revision=int(revision),
                user_id=user_id,
                binding=binding,
                read_only=ctx.read_only,
                guest=guest,
            )
            cache[sha256] = delivery_url(ctx.share_id, sha256, token)
        return cache[sha256]

    return asset_refs.rewrite_stream(stream, resolve)


@dataclass
class Plan:
    artifact: dict
    row: dict


def _account(subject: str) -> dict | None:
    from src.repositories import users_repo

    user = users_repo().get_by_id(subject)
    if user is None or not bool(user.get("active", True)) or user.get("deactivated_at"):
        return None
    return user


def _may_edit(ctx: ReaderContext) -> bool:
    from src.artifacts.content_access import ArtifactContentAccess
    from src.artifacts.service import service

    actor = {**(ctx.actor or {}), "principal": ctx.user}
    return ArtifactContentAccess(service()).may_edit(actor, ctx.artifact)


def _by_session(request: Request, share_id: str, sha256: str) -> dict | None:
    from app.artifacts.access import at_least
    from src.repositories import artifact_assets_repo

    dest = request.headers.get("sec-fetch-dest")
    if dest is not None and dest.strip().lower() != "document":
        return None
    ctx = reader_auth.resolve_reader_context(request, share_id, need="read")
    editor = ctx.actor is not None and (at_least(ctx.level, "manage") or _may_edit(ctx))
    if not editor and not artifact_assets_repo().readable(ctx.artifact_id, sha256):
        return None
    return ctx.artifact


def _guest_holds(request: Request, artifact: dict, guest: Any) -> bool:
    from app.artifacts.access import at_least
    from app.artifacts.guest_auth import guest_claims
    from src.artifacts.guests import live_principal

    if not isinstance(guest, dict):
        return False
    guest_id, session_id = guest.get("gid"), guest.get("gsid")
    if not (isinstance(guest_id, str) and guest_id and isinstance(session_id, str) and session_id):
        return False
    try:
        generation, epoch = int(guest["gen"]), int(guest["gep"])
        ends = [int(guest.get(key) or 0) for key in ("sexp", "iexp")]
    except (KeyError, TypeError, ValueError):
        return False
    if any(moment and time.time() >= moment for moment in ends):
        return False
    held = guest_claims(request)
    if held is not None and (held.guest_id != guest_id or held.session_id != session_id):
        return False
    if reader_auth.reader_session_ended(session_id):
        return False
    principal = live_principal(
        artifact,
        guest_id=guest_id,
        artifact_id=str(artifact["id"]),
        generation=generation,
        epoch=epoch,
        session_id=session_id,
    )
    return principal is not None and at_least(principal.level, "read")


def _by_token(request: Request, share_id: str, sha256: str, token: str) -> dict | None:
    from app.artifacts.access import at_least
    from src.repositories import artifact_assets_repo, artifacts_repo

    claims = read_asset_token(token, reader_auth._artifacts_host())
    if claims is None:
        return None
    artifact = artifacts_repo().get_by_share_id(share_id)
    if artifact is None or artifact.get("status") == "trashed" or artifact.get("share_id") != share_id:
        return None
    if str(claims.get("art") or "") != str(artifact["id"]) or str(claims.get("h") or "") != sha256:
        return None
    if int(claims.get("gen", -1)) != int(artifact.get("share_generation") or 0):
        return None
    subject = str(claims.get("sub") or "")
    level: str | None = None
    if subject:
        user = _account(subject)
        if user is None:
            return None
        if not reader_auth._binding_holds(claims, subject):
            return None
        binding = claims.get("bnd")
        if isinstance(binding, dict) and binding.get("sb") == "render":
            from app.render.grants import binding_level

            level = binding_level(str(binding.get("job") or ""), subject, artifact)
        else:
            level = reader_auth.reader_level(user, artifact)
        if not at_least(level, "read"):
            return None
    elif isinstance(claims.get("bnd"), dict) and claims["bnd"].get("sb") == "preview":
        from app.render.grants import preview_binding_holds

        if not preview_binding_holds(claims["bnd"], artifact):
            return None
    elif isinstance(claims.get("bnd"), dict) and claims["bnd"].get("sb") == "read_aloud":
        from app.render.grants import read_aloud_binding_holds

        if not read_aloud_binding_holds(claims["bnd"], artifact):
            return None
    else:
        if claims.get("bnd") is not None:
            return None
        public = anonymously_readable(artifact)
        guest = claims.get("gst")
        if not public and (guest is None or not _guest_holds(request, artifact, guest)):
            return None
    if not at_least(level, "manage") and int(claims.get("pep", -1)) != int(artifact.get("password_epoch") or 0):
        return None
    page_id = str(claims.get("pg") or "")
    revision = claims.get("rev")
    if not page_id or not isinstance(revision, int):
        return None
    if not artifact_assets_repo().readable(str(artifact["id"]), sha256, page_id=page_id, revision=revision):
        return None
    return artifact


def authorize(request: Request, share_id: str, sha256: str) -> Plan | None:
    from src.repositories import artifact_assets_repo

    if not asset_refs.HASH.fullmatch(sha256) or not asset_refs.switch_on() or asset_refs.assets_repo() is None:
        return None
    token = request.query_params.get("t")
    try:
        if token is not None:
            artifact = _by_token(request, share_id, sha256, token)
        else:
            artifact = _by_session(request, share_id, sha256)
    except (ReaderChallenge, ArtifactError):
        return None
    if artifact is None:
        return None
    row = artifact_assets_repo().get(str(artifact["id"]), sha256)
    if row is None or row["state"] != "ready":
        return None
    return Plan(artifact=artifact, row=row)


def _object_present(row: dict) -> bool:
    from app.api.artifacts_reader import _service

    try:
        return _service().store.last_modified(row["object_key"]) is not None
    except Exception:
        log.warning("artifact asset object could not be checked: %s", row["object_key"], exc_info=True)
        return False


def not_found() -> Response:
    response = Response(status_code=404)
    apply_asset_headers(response)
    return response


def etag_of(sha256: str) -> str:
    return f'"{sha256}"'


def choose_range(header: str | None, if_range: str | None, size: int, sha256: str) -> tuple[str, int, int]:
    full = ("full", 0, max(size - 1, 0))
    if not header or size <= 0:
        return full
    if if_range is not None and if_range.strip() != etag_of(sha256):
        return full
    match = _RANGE.fullmatch(header.strip())
    if match is None:
        return full
    first, last = match.group(1), match.group(2)
    if not first and not last:
        return full
    if not first:
        length = int(last)
        if length == 0:
            return ("unsatisfiable", 0, 0)
        return ("partial", max(0, size - length), size - 1)
    start = int(first)
    if last and int(last) < start:
        return full
    if start >= size:
        return ("unsatisfiable", 0, 0)
    end = min(int(last), size - 1) if last else size - 1
    return ("partial", start, end)


def inline_type(row: dict) -> str | None:
    media_class = str(row.get("media_class") or "")
    media_type = str(row.get("media_type") or "")
    if media_type in INLINE_TYPES.get(media_class, frozenset()):
        return media_type
    return None


def disposition(filename: str | None) -> str:
    name = filename or "download"
    fallback = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:120] or "download"
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


def is_navigation(request: Request) -> bool:
    return (request.headers.get("sec-fetch-dest") or "").strip().lower() == "document"


def base_headers(row: dict, sha256: str, *, navigation: bool = False) -> dict[str, str]:
    served = inline_type(row)
    headers = {
        "content-type": served or "application/octet-stream",
        "accept-ranges": "bytes",
        "etag": etag_of(sha256),
    }
    if served is None or (navigation and str(row.get("media_class") or "") in ("video", "audio")):
        headers["content-disposition"] = disposition(row.get("filename"))
    return headers


def _next_chunk(iterator: Iterator[bytes]) -> bytes | None:
    return next(iterator, None)


class _Slot:
    def __init__(self, semaphore: asyncio.Semaphore) -> None:
        self._semaphore = semaphore
        self._lock = threading.Lock()
        self._held = True

    def release(self) -> None:
        with self._lock:
            if not self._held:
                return
            self._held = False
        self._semaphore.release()

    def __del__(self) -> None:
        try:
            self.release()
        except Exception:
            log.debug("asset stream slot release failed", exc_info=True)


class _SlotStream:
    def __init__(self, iterator: Iterator[bytes], first: bytes | None, slot: _Slot) -> None:
        self._iterator = iterator
        self._first = first
        self._slot = slot
        self._pending: asyncio.Future[bytes | None] | None = None
        self._closed = False

    def __aiter__(self) -> _SlotStream:
        return self

    async def read(self) -> bytes | None:
        future: asyncio.Future[bytes | None] = asyncio.ensure_future(asyncio.to_thread(_next_chunk, self._iterator))
        self._pending = future
        try:
            chunk = await asyncio.shield(future)
        except BaseException:
            self._finish()
            raise
        self._pending = None
        if chunk is None:
            self._finish()
        return chunk

    async def __anext__(self) -> bytes:
        if self._first is not None:
            head, self._first = self._first, None
            return head
        chunk = await self.read()
        if chunk is None:
            raise StopAsyncIteration
        return chunk

    def _close_now(self) -> None:
        if self._closed:
            return
        self._closed = True
        close = getattr(self._iterator, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                log.debug("asset stream close failed", exc_info=True)
        self._slot.release()

    def _finish(self) -> None:
        future = self._pending
        if future is not None and not future.done():
            future.add_done_callback(self._after_read)
        else:
            self._close_now()

    def _after_read(self, future: asyncio.Future[bytes | None]) -> None:
        if not future.cancelled():
            future.exception()
        self._close_now()

    async def aclose(self) -> None:
        self._finish()

    def __del__(self) -> None:
        self._finish()


async def serve(request: Request, share_id: str, sha256: str) -> Response:
    plan = await asyncio.to_thread(authorize, request, share_id, sha256)
    if plan is None:
        return not_found()
    return await respond(request, plan.row, sha256)


async def respond(request: Request, row: dict, sha256: str) -> Response:
    size = int(row["size"])
    headers = base_headers(row, sha256, navigation=is_navigation(request))
    head_request = request.method == "HEAD" or bool(request.scope.get("agnes_head"))
    kind, start, end = choose_range(
        None if head_request else request.headers.get("range"),
        None if head_request else request.headers.get("if-range"),
        size,
        sha256,
    )
    if size == 0:
        kind = "full"
    if (head_request or kind == "unsatisfiable") and not await asyncio.to_thread(_object_present, row):
        return not_found()
    if kind == "unsatisfiable":
        response = Response(status_code=416, headers={**headers, "content-range": f"bytes */{size}"})
        response.headers["content-length"] = "0"
        apply_asset_headers(response)
        return response
    status = 206 if kind == "partial" else 200
    length = 0 if size == 0 else end - start + 1
    headers["content-length"] = str(length)
    if kind == "partial":
        headers["content-range"] = f"bytes {start}-{end}/{size}"
    if head_request or size == 0:
        response = Response(status_code=status, headers=headers)
        apply_asset_headers(response)
        return response
    from app.api.artifacts_reader import _service, _stream_semaphore

    semaphore = _stream_semaphore()
    if semaphore.locked():
        busy = Response(status_code=503, headers={"retry-after": "2"})
        apply_asset_headers(busy)
        return busy
    await semaphore.acquire()
    slot = _Slot(semaphore)
    try:
        stream = _SlotStream(_service().store.iter_range(row["object_key"], start, end), None, slot)
        first = await stream.read()
    except KeyError:
        slot.release()
        log.warning("artifact asset object is missing: %s", row["object_key"])
        return not_found()
    if first is None:
        return not_found()
    stream._first = first
    response = StreamingResponse(stream, status_code=status, headers=headers)
    apply_asset_headers(response)
    return response
