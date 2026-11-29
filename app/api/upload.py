"""Upload endpoints — sessions, artifacts, CLAUDE.local.md, client-reported
audit events."""

import json
import logging
import re
import shutil
import tempfile
import uuid
import zlib
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from app.auth.dependencies import get_current_user
from app.auth.rate_limit import limiter as _rate_limiter
from app.instance_config import local_md_max_bytes
from app.services.activity_summary import drop_user_activity_cache
from app.utils import get_data_dir as _get_data_dir
from app.utils import local_md_filename as _local_md_filename
from app.utils import uploaded_local_md_dir as _uploaded_local_md_dir
from services.session_pipeline.runner import process_single_session
from src.audit_helpers import client_kind_from_user, log_safe
from src.filenames import fit_filename, has_control_chars
from src.repositories import (
    audit_repo,
    client_sessions_repo,
)
from src.repositories.client_sessions_pg import PrivateMark
from src.repository_errors import RequiresPostgresBackend
from src.session_purge import PurgeReport, purge_session_analysis, purge_session_files

logger = logging.getLogger(__name__)

_FILENAME_RE = re.compile(r"^[A-Za-z0-9._\-]{1,200}$")
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_\-]{1,150}$")
_MEMORY_MANIFEST_MAX_CHARS = 262_144
_BOOKKEEPING_TYPES = frozenset(
    {
        "agent-name",
        "ai-title",
        "atis-latch",
        "bridge-session",
        "cost-state",
        "custom-title",
        "file-history-snapshot",
        "last-prompt",
        "mode",
        "permission-mode",
        "summary",
    }
)


def _holds_no_conversation(path: Path) -> bool:
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                return False
            if not isinstance(entry, dict) or entry.get("type") not in _BOOKKEEPING_TYPES:
                return False
    return True


def _peek_session_id(path: Path) -> str | None:
    with path.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"sessionId"' not in line and '"session_meta"' not in line:
                continue
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(entry, dict):
                continue
            payload = entry.get("payload")
            if entry.get("type") == "session_meta" and isinstance(payload, dict) and payload.get("id"):
                return str(payload["id"])
            if entry.get("sessionId"):
                return str(entry["sessionId"])
    return None


def _private_session_of(user_id: str, filename: str, transcript: Path) -> str | None:
    try:
        repo = client_sessions_repo()
    except RequiresPostgresBackend:
        return None
    names = (filename.removesuffix(".jsonl"), _peek_session_id(transcript))
    return repo.private_session_of(user_id, [i for i in names if i and _SESSION_ID_RE.match(i)])


router = APIRouter(prefix="/api/upload", tags=["upload"])

MAX_UPLOAD_SIZE = 50 * 1024 * 1024  # 50 MB
_CHUNK_SIZE = 64 * 1024  # 64 KB read chunks for streaming size check
_MAX_DECOMP_STEP = 1024 * 1024  # cap bytes produced per decompress() call (bounds peak memory)


async def _stream_to_temp(file: UploadFile) -> tuple[tempfile.NamedTemporaryFile, int]:
    """Stream-upload with cumulative size check. Returns (tempfile, size).

    Aborts once total > MAX_UPLOAD_SIZE — avoids buffering the entire
    body in memory before the size cap rejects it (OOM prevention).
    """
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".tmp")
    total = 0
    try:
        while True:
            chunk = await file.read(_CHUNK_SIZE)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_SIZE:
                tmp.close()
                Path(tmp.name).unlink(missing_ok=True)
                raise HTTPException(
                    status_code=413,
                    detail=f"File too large (max {MAX_UPLOAD_SIZE // 1024 // 1024}MB)",
                )
            tmp.write(chunk)
        tmp.flush()
    except HTTPException:
        raise
    except BaseException:
        tmp.close()
        Path(tmp.name).unlink(missing_ok=True)
        raise
    tmp.seek(0)
    return tmp, total


async def _stream_to_temp_gunzip(file: UploadFile) -> tuple[tempfile.NamedTemporaryFile, int]:
    """Stream-decompress a gzip upload with the size cap on DECOMPRESSED bytes.

    Zip-bomb guard: `MAX_UPLOAD_SIZE` binds on the decompressor's output, not
    the transfer size — a few KB on the wire must not expand into gigabytes
    on disk. The raw-transfer counter stays as a second bound. Corrupt or
    truncated streams (zlib error, or EOF before the gzip trailer) are a 400
    `invalid_gzip`: deterministic, so the client files them as permanent
    failures instead of retrying.
    """
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".tmp")
    decomp = zlib.decompressobj(wbits=31)  # 31 = gzip container
    total = 0  # decompressed bytes (the capped quantity)
    raw_total = 0  # compressed transfer bytes (secondary bound)
    try:
        while True:
            chunk = await file.read(_CHUNK_SIZE)
            if not chunk:
                break
            raw_total += len(chunk)
            if raw_total > MAX_UPLOAD_SIZE:
                raise HTTPException(
                    status_code=413,
                    detail=f"File too large (max {MAX_UPLOAD_SIZE // 1024 // 1024}MB)",
                )
            if decomp.eof:
                raise HTTPException(status_code=400, detail="invalid_gzip")
            buf = chunk
            while buf:
                try:
                    out = decomp.decompress(buf, _MAX_DECOMP_STEP)
                except zlib.error as exc:
                    raise HTTPException(status_code=400, detail="invalid_gzip") from exc
                total += len(out)
                if total > MAX_UPLOAD_SIZE:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Decompressed content too large (max {MAX_UPLOAD_SIZE // 1024 // 1024}MB)",
                    )
                if decomp.unused_data:
                    raise HTTPException(status_code=400, detail="invalid_gzip")
                tmp.write(out)
                buf = decomp.unconsumed_tail
        try:
            out = decomp.flush()
        except zlib.error as exc:
            raise HTTPException(status_code=400, detail="invalid_gzip") from exc
        total += len(out)
        if total > MAX_UPLOAD_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"Decompressed content too large (max {MAX_UPLOAD_SIZE // 1024 // 1024}MB)",
            )
        tmp.write(out)
        if not decomp.eof:
            # Stream ended before the gzip trailer — truncated upload.
            raise HTTPException(status_code=400, detail="invalid_gzip")
        tmp.flush()
    except BaseException:
        tmp.close()
        Path(tmp.name).unlink(missing_ok=True)
        raise
    tmp.seek(0)
    return tmp, total


@router.post("/sessions")
async def upload_session(
    background: BackgroundTasks,
    file: UploadFile = File(...),
    memory_manifest: str | None = Form(None, max_length=_MEMORY_MANIFEST_MAX_CHARS),
    user: dict = Depends(get_current_user),
):
    """Upload a Claude session transcript (JSONL).

    The stored file is handed to the usage processor immediately (background
    task), so its tokens show up in usage data seconds after the push instead
    of on the next ten-minute sweep. The sweep stays as the catch-up path for
    collector-ingested files and for one-shots that fail here.

    ``memory_manifest`` is optional: a JSON list of ``{"id", "revision"}``, the
    corporate-memory items the workspace's bundle carried when the session
    started. Items the caller can still receive are recorded as delivered to
    the session's conversation, and the response reports how many as
    ``memory_delivered``. A malformed manifest records nothing and never fails
    the upload.

    A session the caller has marked private (``PUT /private-sessions/{id}``)
    is neither stored nor processed: the answer is 200 with ``skipped:
    "private"`` and the matched ``session_id``, so a client records it as
    skipped and does not retry.
    """
    user_id = user["id"]

    if not _FILENAME_RE.match(file.filename or ""):
        raise HTTPException(
            status_code=400,
            detail="filename must match [A-Za-z0-9._-]{1,200}",
        )

    # A `.gz` suffix means the body is gzip-compressed (client capability
    # `session-gzip`). The stored name strips the suffix so the on-disk
    # corpus stays plain JSONL for every downstream reader.
    filename = file.filename  # already validated by regex above
    is_gzip = filename.endswith(".gz")
    if is_gzip:
        filename = filename[: -len(".gz")]
        if not _FILENAME_RE.match(filename):
            raise HTTPException(
                status_code=400,
                detail="filename must match [A-Za-z0-9._-]{1,200} before .gz",
            )

    sessions_dir = _get_data_dir() / "user_sessions" / user_id
    sessions_dir.mkdir(parents=True, exist_ok=True)
    target = sessions_dir / filename

    if is_gzip:
        tmp, size = await _stream_to_temp_gunzip(file)
    else:
        tmp, size = await _stream_to_temp(file)
    try:
        tmp.close()
        private = await run_in_threadpool(_private_session_of, user_id, filename, Path(tmp.name))
        if private is not None:
            Path(tmp.name).unlink(missing_ok=True)
            log_safe(
                user_id=user_id,
                action="session.upload_refused",
                params={"filename": filename[:256], "session_id": private, "reason": "private"},
                result="denied",
                client_kind=client_kind_from_user(user),
            )
            return {"status": "ok", "filename": filename, "size": size, "skipped": "private", "session_id": private}
        if not target.exists() and await run_in_threadpool(_holds_no_conversation, Path(tmp.name)):
            Path(tmp.name).unlink(missing_ok=True)
            return {"status": "ok", "filename": filename, "size": size, "skipped": "no_conversation"}
        shutil.move(tmp.name, str(target))
    except Exception:
        Path(tmp.name).unlink(missing_ok=True)
        raise
    await run_in_threadpool(drop_user_activity_cache, user_id)

    # audit_repo() is factory-routed (honors use_pg()) and opens its own
    # backend connection — no system-DB handle needed here, and opening one on
    # a Postgres instance is forbidden (would create a stale system.duckdb).
    try:
        audit_repo().log(
            user_id=user_id,
            action="session.upload",
            params={"filename": filename[:256], "bytes": size},
            result="success",
            client_kind=client_kind_from_user(user),
        )
    except Exception:
        logger.exception("audit_log write failed for session.upload; continuing")

    # Realtime usage ingest. Scheduled rather than awaited so the uploader
    # never waits on (or fails because of) telemetry: the one-shot returns
    # False instead of raising, and the ten-minute sweep re-reads any file it
    # could not process. Re-processing is a no-op either way — both paths
    # share the `session_processor_state` hash ledger.
    background.add_task(process_single_session, user_id, filename)

    response: dict = {"status": "ok", "filename": filename, "size": size}
    if memory_manifest is not None:
        response["memory_delivered"] = await run_in_threadpool(_record_memory_manifest, user, target, memory_manifest)
    return response


def _record_memory_manifest(user: dict, transcript: Path, memory_manifest: str) -> int:
    from services.session_pipeline.lib import parse_jsonl, thread_id_of
    from src.corporate_memory.usage import record_analyst_delivered

    try:
        manifest = json.loads(memory_manifest)
        thread_id = thread_id_of(parse_jsonl(transcript))
        return record_analyst_delivered(user, thread_id, manifest) if thread_id else 0
    except Exception:
        logger.exception("memory manifest: could not record delivery for %s", transcript.name)
        return 0


def _purge_own_analyst_usage(report: PurgeReport, user_id: str, filename: str) -> None:
    from src.corporate_memory.usage import ANALYST_SOURCE
    from src.repositories import company_decision_usage_repo, memory_item_usage_repo

    session_id = filename.removesuffix(".jsonl")
    keys = [(ANALYST_SOURCE, session_id)]
    try:
        report.memory_usage += memory_item_usage_repo().delete_threads(keys, user_id=user_id)
    except RequiresPostgresBackend:
        pass
    except Exception:
        logger.exception("session retract: could not purge memory usage for %s", filename)
        if "memory_item_usage" not in report.failed:
            report.failed.append("memory_item_usage")
    try:
        report.decision_usage += company_decision_usage_repo().delete_threads(keys, user_id=user_id)
    except RequiresPostgresBackend:
        pass
    except Exception:
        logger.exception("session retract: could not purge decision usage for %s", filename)
        if "company_decision_usage" not in report.failed:
            report.failed.append("company_decision_usage")


class SessionRetractResponse(BaseModel):
    status: str
    filename: str
    removed: dict[str, int]
    failed: list[str]


@router.delete("/sessions/{filename}", response_model=SessionRetractResponse)
def retract_session(
    filename: str,
    user: dict = Depends(get_current_user),
) -> SessionRetractResponse:
    """Delete one of the caller's own uploaded session transcripts.

    Removes the stored file and everything derived from it (facets, usage
    turns, processor state, annotations, usage events). Idempotent: a
    transcript that is not there answers 200 with zero counts. Only the
    caller's own directory is ever touched.
    """
    if not _FILENAME_RE.match(filename) or filename.startswith("."):
        raise HTTPException(
            status_code=400,
            detail="filename must match [A-Za-z0-9._-]{1,200}",
        )
    user_id = user["id"]
    report = purge_session_files([f"{user_id}/{filename}"])
    _purge_own_analyst_usage(report, user_id, filename)
    drop_user_activity_cache(user_id)
    removed = {key: value for key, value in report.as_params().items() if isinstance(value, int)}
    log_safe(
        user_id=user_id,
        action="session.retract",
        params={"filename": filename[:256], "transcript_files": report.transcript_files},
        result="error" if report.failed else "success",
        client_kind=client_kind_from_user(user),
    )
    return SessionRetractResponse(status="ok", filename=filename, removed=removed, failed=list(report.failed))


class PrivateSessionResponse(BaseModel):
    status: str
    session_id: str
    removed: dict[str, int]
    failed: list[str]


def _queue_batch_purge(session_id: str, user_id: str, mark: PrivateMark | None) -> bool:
    if mark is None or mark.batches_since is None:
        return True
    from app.worker.kinds_private_batch_purge import enqueue_batch_purge

    try:
        enqueue_batch_purge(session_id, user_id, mark.batches_since)
    except Exception:
        logger.warning("private session %s: could not queue the raw-batch purge", session_id, exc_info=True)
        return False
    return True


@router.put("/private-sessions/{session_id}", response_model=PrivateSessionResponse)
def mark_session_private(
    session_id: str,
    user: dict = Depends(get_current_user),
) -> PrivateSessionResponse:
    """Mark one of the caller's own Claude Code or Codex sessions private.

    The session stays listed with its token counts, models, timing and which
    tools, skills and subagents it called; its content goes. The person's
    messages, the agent's replies and the tool inputs and outputs already
    received as live session telemetry are erased, the raw export batches that
    carry them are deleted, the analysis derived from them (facets, memory
    signals, improvement-proposal evidence) is deleted, and telemetry that
    arrives later is stored the same way. The raw batches are deleted
    asynchronously by a background job, one session at a time per instance,
    so `removed.batches` is 0; when the job cannot be queued, the response
    lists `telemetry_batches` in `failed` and the client retries. Idempotent; a
    session id the server has not seen yet is recorded too and applies only to
    telemetry that arrives attributed to the caller. Answers 404 when a stored
    copy of the session is not attributed to the caller.
    """
    if not _SESSION_ID_RE.match(session_id):
        raise HTTPException(status_code=400, detail="session_id must match [A-Za-z0-9_-]{1,150}")
    user_id = user["id"]
    mark = client_sessions_repo().mark_private(session_id, user_id)
    queued = _queue_batch_purge(session_id, user_id, mark)
    analysis = purge_session_analysis([session_id, *mark.legacy_keys]) if mark is not None else None
    failed = [*(analysis.failed if analysis else ()), *([] if queued else ["telemetry_batches"])]
    log_safe(
        user_id=user_id,
        action="session.private",
        params={"session_id": session_id, "found": mark is not None},
        result="denied" if mark is None else "error" if failed else "success",
        client_kind=client_kind_from_user(user),
    )
    if mark is None or analysis is None:
        raise HTTPException(status_code=404, detail={"error": "session_not_found"})
    return PrivateSessionResponse(
        status="ok",
        session_id=session_id,
        removed={
            "sessions": mark.sessions,
            "events": mark.events,
            "batches": 0,
            "facets": analysis.facets,
            "memory_signals": analysis.memory_signals,
        },
        failed=failed,
    )


@router.post("/artifacts")
async def upload_artifact(
    file: UploadFile = File(...),
    user: dict = Depends(get_current_user),
):
    """Upload an artifact (HTML report, PNG chart, etc.)."""
    user_id = user["id"]
    artifacts_dir = _get_data_dir() / "user_artifacts" / user_id
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    raw_name = file.filename or f"artifact_{uuid.uuid4().hex[:8]}"
    if has_control_chars(raw_name):
        raise HTTPException(status_code=400, detail="invalid_filename")
    filename = Path(raw_name).name  # Strips directory traversal components
    if not filename or filename.startswith("."):
        filename = f"upload_{uuid.uuid4().hex[:8]}"
    filename = fit_filename(filename)
    target = artifacts_dir / filename

    tmp, size = await _stream_to_temp(file)
    try:
        tmp.close()
        shutil.move(tmp.name, str(target))
    except Exception:
        Path(tmp.name).unlink(missing_ok=True)
        raise
    log_safe(
        user_id=user_id,
        action="artifact.upload",
        params={"filename": filename[:256], "bytes": size},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return {"status": "ok", "filename": filename, "size": size}


class LocalMdRequest(BaseModel):
    content: str


@router.post("/local-md")
async def upload_local_md(
    request: LocalMdRequest,
    user: dict = Depends(get_current_user),
):
    """Upload CLAUDE.local.md content for corporate memory processing."""
    limit = local_md_max_bytes()
    size = len(request.content.encode("utf-8"))
    if size > limit:
        raise HTTPException(
            status_code=422,
            detail={"error": "local_md_too_large", "max_bytes": limit, "bytes": size},
        )
    user_email = user["email"]
    md_dir = _uploaded_local_md_dir()
    md_dir.mkdir(parents=True, exist_ok=True)

    # Hashed filename — stable per user, no charset surprises from email.
    # Derived via the shared helper so the corporate-memory collector, which
    # reads these files back in another process, cannot drift from the name
    # (or the directory) written here.
    target = md_dir / _local_md_filename(user_email)
    target.write_text(request.content, encoding="utf-8")
    log_safe(
        user_id=user.get("id"),
        action="local_md.upload",
        params={"bytes": size},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return {
        "status": "ok",
        "user": user_email,
        "size": size,
    }


# ---------------------------------------------------------------------------
# Client-reported CLI audit events (F3 — audit-full-coverage plan, Task 9)
# ---------------------------------------------------------------------------

# The server-side allowlist of actions a client is permitted to self-report.
# NOT the same as `src.audit_events.CATALOG` (which is "every action Agnes
# ever writes") — this is a narrower "actions a client may MINT" gate. A
# client can never write an arbitrary action string; only these two, both
# emitted for offline local-DuckDB runs the CLI itself could not audit
# server-side (`cli/lib/audit_spool.py`).
CLIENT_REPORTED_ACTIONS = frozenset({"query.local_offline", "explore.local_offline"})

_MAX_AUDIT_EVENTS_PER_BATCH = 500
_MAX_AUDIT_EVENT_PARAMS_BYTES = 2048


class AuditEventIn(BaseModel):
    action: str
    params: dict = Field(default_factory=dict)
    observed_at: str


class AuditEventsUploadRequest(BaseModel):
    events: list[AuditEventIn]


@router.post("/audit-events")
@_rate_limiter.limit("30/minute")
async def upload_audit_events(
    request: Request,
    body: AuditEventsUploadRequest,
    user: dict = Depends(get_current_user),
):
    """Batch-ingest client-reported audit events from `agnes push`.

    The server never trusts the client's chosen action string: only actions
    in `CLIENT_REPORTED_ACTIONS` are accepted; anything else is REJECTED
    (counted, not raised) so one bad event in a batch doesn't drop the rest.
    Oversized params (>2KB serialized) are rejected the same way — content
    never crosses this endpoint by construction, the CLI spool only ever
    writes metadata (see `cli/lib/audit_spool.py`), but the cap still bounds
    a misbehaving or future client.
    """
    if len(body.events) > _MAX_AUDIT_EVENTS_PER_BATCH:
        raise HTTPException(
            status_code=400,
            detail=f"at most {_MAX_AUDIT_EVENTS_PER_BATCH} events per batch",
        )

    user_id = user.get("id") if isinstance(user, dict) else None
    accepted = 0
    rejected = 0
    for event in body.events:
        if event.action not in CLIENT_REPORTED_ACTIONS:
            rejected += 1
            continue
        try:
            params_size = len(json.dumps(event.params, default=str).encode("utf-8"))
        except (TypeError, ValueError):
            rejected += 1
            continue
        if params_size > _MAX_AUDIT_EVENT_PARAMS_BYTES:
            rejected += 1
            continue
        log_safe(
            user_id=user_id,
            action=event.action,
            params={**event.params, "observed_at": event.observed_at, "client_reported": True},
            result="success",
            client_kind="cli",
        )
        accepted += 1

    # One extra row for the batch itself — lets an admin see "a CLI pushed
    # N offline-query events" without counting individual rows.
    log_safe(
        user_id=user_id,
        action="audit_events.upload",
        params={"accepted": accepted, "rejected": rejected},
        result="success",
        client_kind="cli",
    )
    return {"accepted": accepted, "rejected": rejected}


class RestrictedSessionBody(BaseModel):
    restricted: bool
    source: Literal["analyst", "chat"] = "analyst"


class RestrictedSessionResponse(BaseModel):
    session_id: str
    restricted: bool
    source: Literal["analyst", "chat"] = "analyst"


@router.put("/restricted-sessions/{session_id}", response_model=RestrictedSessionResponse)
def mark_session_restricted(
    session_id: str,
    body: RestrictedSessionBody,
    user: dict = Depends(get_current_user),
) -> RestrictedSessionResponse:
    """Restrict one of the caller's own analyst sessions or a chat they take part in, or remove that restriction.

    A restricted session stays stored but only its participants and a super admin
    can read it, and the analysis built from it leaves the shared aggregates. The
    restriction only adds to the rating's decision: it never lowers a decision
    a rating or a super admin made. ``source`` is ``analyst`` (default) or
    ``chat``; a chat's restriction is add-only, so releasing one answers 409.
    Answers 404 when the session is not the caller's own analyst
    session or a chat the caller takes part in.
    """
    if not _SESSION_ID_RE.match(session_id):
        raise HTTPException(status_code=400, detail="session_id must match [A-Za-z0-9_-]{1,150}")
    from app.instance_config import get_session_sensitivity_config
    from src.repositories import session_classification_repo

    if get_session_sensitivity_config() is None:
        raise HTTPException(status_code=404, detail={"error": "session_sensitivity_disabled"})
    repo = session_classification_repo()
    if body.source == "chat" and not body.restricted:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "chat_restriction_is_add_only",
                "message": "A chat's restriction cannot be removed by a participant; only a super admin can change "
                "its decision.",
            },
        )
    if body.source == "chat":
        from app.auth.session_sensitivity import chat_participant

        changed = chat_participant(user, session_id) and repo.restrict_chat(session_id)
    else:
        changed = repo.set_owner_restricted("analyst", session_id, str(user["id"]), body.restricted)
    if changed and body.restricted:
        from src.session_purge import withdraw_held_signals

        withdraw_held_signals([session_id], body.source)
    log_safe(
        user_id=user["id"],
        action="session.restricted_by_owner",
        resource=f"{body.source}/{session_id}",
        params={"restricted": body.restricted},
        result="success" if changed else "denied",
        client_kind=client_kind_from_user(user),
    )
    if not changed:
        raise HTTPException(status_code=404, detail={"error": "session_not_found"})
    return RestrictedSessionResponse(session_id=session_id, restricted=body.restricted, source=body.source)
