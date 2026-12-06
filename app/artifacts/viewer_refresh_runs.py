from __future__ import annotations

import contextvars
import json
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from src.artifacts import refresh_timing
from src.artifacts.errors import ArtifactError

log = logging.getLogger(__name__)

LEASE_S = 45
MAX_ACTIVE = 32
MAX_ACTIVE_PER_READER = 3
RETAIN_S = 300
MAX_RETAINED = 256
POLL_AFTER_MS = 750
AUTHORITY_RECHECK_S = 5.0

_META = ("generation", "refreshed", "refreshed_at", "next_allowed_at")

_LOCK = threading.Lock()
_ACTIVE: dict[tuple, ViewerRun] = {}
_EXECUTING: dict[str, ViewerRun] = {}
_RUNS: OrderedDict[str, ViewerRun] = OrderedDict()


@dataclass
class ViewerRun:
    id: str
    key: tuple
    reader_id: str
    lease_until: float
    status: str = "running"
    stopping: bool = False
    names: list[str] = field(default_factory=list)
    error: dict | None = None
    refusal: dict | None = None
    meta: dict = field(default_factory=dict)
    ended_at: float | None = None
    token_exp: float = 0.0
    lock: threading.Lock = field(default_factory=threading.Lock)

    def saw(self, claims: dict | None) -> None:
        try:
            exp = float((claims or {}).get("exp") or 0)
        except (TypeError, ValueError):
            return
        with self.lock:
            self.token_exp = max(self.token_exp, exp)

    def token_expired(self) -> bool:
        with self.lock:
            return _wall() >= self.token_exp

    def join(self) -> bool:
        with self.lock:
            now = time.monotonic()
            if self.status != "running" or self.stopping:
                return False
            if now >= self.lease_until:
                self.stopping = True
                return False
            self.lease_until = now + LEASE_S
            return True

    def touch(self) -> None:
        if self.expired():
            return
        with self.lock:
            if self.status == "running":
                self.lease_until = time.monotonic() + LEASE_S

    def expired(self) -> bool:
        with self.lock:
            if not self.stopping and time.monotonic() >= self.lease_until:
                self.stopping = True
                log.info("artifacts: viewer refresh %s lost its reader and stops scheduling work", self.id)
            return self.stopping

    def committed(self, name: str) -> None:
        with self.lock:
            if name not in self.names:
                self.names.append(name)

    def refused(self, error: dict) -> None:
        with self.lock:
            self.stopping = True
            if self.refusal is None:
                self.refusal = error

    def finish(self, status: str, *, names: Any = (), meta: dict | None = None, error: dict | None = None) -> None:
        with self.lock:
            for name in names:
                if name not in self.names:
                    self.names.append(name)
            self.status = status
            self.meta = {key: (meta or {}).get(key) for key in _META}
            self.error = error
            self.ended_at = time.monotonic()

    def progress(self, after: int) -> dict:
        with self.lock:
            done = len(self.names)
            terminal = self.status != "running"
            start = min(max(after, 0), done)
            return {
                "run_id": self.id,
                "status": self.status,
                "sequence": done + (1 if terminal else 0),
                "completed": list(self.names[start:]),
                "error": self.error,
                **(self.meta if terminal else dict.fromkeys(_META)),
            }


class _Watch:
    def __init__(self, run: ViewerRun, ctx: Any, live: Any, request: Any) -> None:
        self.run = run
        self.ctx = ctx
        self.live = live
        self.request = request
        self._lock = threading.Lock()
        self._checked_at: float | None = None
        self._refusal: dict | None = None

    def proceed(self) -> bool:
        return not self.run.expired() and self.holds()

    def stopped(self) -> bool:
        return self.run.expired()

    def holds(self) -> bool:
        return self._verdict(fresh=False)

    def confirm(self) -> bool:
        return self._verdict(fresh=True)

    def _verdict(self, *, fresh: bool) -> bool:
        refusal = _expired_token() if self.run.token_expired() else self._session() or self._authority(fresh)
        if refusal is None:
            return True
        self.run.refused(refusal)
        return False

    def _session(self) -> dict | None:
        from app.artifacts.reader_auth import binding_holds
        from src.refresh_auth_cache import without_refresh_cache
        from src.request_memo import without_request_memo

        claims = self.ctx.claims or {}
        binding = claims.get("bnd")
        try:
            with without_refresh_cache(), without_request_memo():
                live = isinstance(binding, dict) and binding_holds(binding, str(claims.get("sub") or ""))
        except Exception:
            log.warning("artifacts: a viewer refresh could not confirm its reader session", exc_info=True)
            live = False
        return None if live else _session_ended()

    def _authority(self, fresh: bool) -> dict | None:
        with self._lock:
            if self._refusal is not None:
                return self._refusal
            checked = self._checked_at
            if not fresh and checked is not None and time.monotonic() - checked < AUTHORITY_RECHECK_S:
                return None
        refusal = authority_refusal(self.ctx, self.live, self.request)
        with self._lock:
            self._checked_at = time.monotonic()
            if refusal is not None and self._refusal is None:
                self._refusal = refusal
            return self._refusal

    def committed(self, name: str) -> None:
        self.run.committed(name)


def _wall() -> float:
    return datetime.now(UTC).timestamp()


def _session_ended() -> dict:
    return {
        "status": 403,
        "body": {
            "error": "invalid_data_token",
            "message": "the reader session this data token was issued under has ended",
            "hint": "reload the document to get a fresh token",
        },
    }


def _expired_token() -> dict:
    return {
        "status": 403,
        "body": {
            "error": "invalid_data_token",
            "message": "the data token of this page expired before the refresh finished",
            "hint": "reload the document to get a fresh token",
        },
    }


def authority_refusal(ctx: Any, live: Any, request: Any) -> dict | None:
    from src.refresh_auth_cache import without_refresh_cache
    from src.request_memo import without_request_memo

    with without_refresh_cache(), without_request_memo():
        return _authority_refusal(ctx, live, request)


def _authority_refusal(ctx: Any, live: Any, request: Any) -> dict | None:
    from app.artifacts.reader_auth import reverify_data_context
    from src.artifacts import code_review

    try:
        fresh = reverify_data_context(ctx)
        if (fresh.artifact.get("data_mode") or "none") != "viewer":
            raise ArtifactError("data_disabled", 409, "this artifact does not have per-reader data")
        hold = code_review.viewer_hold(fresh.artifact, ctx.claims.get("ver"))
        if hold:
            raise code_review.hold_error(hold)
        live.refuse_view_as_passthrough(fresh.artifact, fresh.user)
        live.require_person_session(fresh.artifact, fresh.user, request)
    except Exception as exc:
        return error_answer(exc)
    return None


def error_answer(exc: BaseException) -> dict:
    from src.source_access.refusals import SourceAccessRefusal

    if isinstance(exc, ArtifactError):
        return {"status": exc.status, "body": exc.as_dict()}
    if isinstance(exc, SourceAccessRefusal):
        return {"status": exc.status_code, "body": {"detail": exc.to_detail()}}
    log.warning("artifacts: a viewer refresh check failed", exc_info=exc)
    return {
        "status": 403,
        "body": {"error": "refresh_stopped", "message": "this refresh could not confirm your access, so it stopped"},
    }


def _key(ctx: Any) -> tuple:
    claims = ctx.claims or {}
    return (
        ctx.artifact_id,
        ctx.user_id,
        str(claims.get("qh") or ""),
        str(claims.get("ver")),
        str(claims.get("gen")),
        bool(claims.get("vas")),
        json.dumps(claims.get("bnd"), sort_keys=True, default=str),
    )


def _prune(now: float) -> None:
    for run_id, run in list(_RUNS.items()):
        if run.ended_at is not None and now - run.ended_at > RETAIN_S:
            del _RUNS[run_id]
    ended = [run_id for run_id, run in _RUNS.items() if run.ended_at is not None]
    for run_id in ended[: max(0, len(_RUNS) - MAX_RETAINED)]:
        del _RUNS[run_id]


def _release(run: ViewerRun) -> None:
    with _LOCK:
        _EXECUTING.pop(run.id, None)
        if _ACTIVE.get(run.key) is run:
            del _ACTIVE[run.key]


def start(ctx: Any, live: Any, request: Any, entered: float | None = None) -> ViewerRun | None:
    key = _key(ctx)
    now = time.monotonic()
    with _LOCK:
        _prune(now)
        running = _ACTIVE.get(key)
        if running is not None and running.join():
            running.saw(ctx.claims)
            return running
        mine = sum(1 for other in _EXECUTING.values() if other.reader_id == ctx.user_id)
        if len(_EXECUTING) >= MAX_ACTIVE or mine >= MAX_ACTIVE_PER_READER:
            return None
        executing = len(_EXECUTING)
        run = ViewerRun(id=uuid4().hex, key=key, reader_id=ctx.user_id, lease_until=now + LEASE_S)
        run.saw(ctx.claims)
        _ACTIVE[key] = run
        _EXECUTING[run.id] = run
        _RUNS[run.id] = run
    watch = _Watch(run, ctx, live, request)
    timing = None
    context = contextvars.copy_context()
    try:
        timing = _timing(ctx, request, run, entered, executing)
        threading.Thread(
            target=context.run,
            args=(_execute, run, watch, timing, refresh_timing.clock()),
            name="artifact-viewer-refresh",
            daemon=True,
        ).start()
    except BaseException as exc:
        run.finish("failed", error=error_answer(exc))
        _release(run)
        refresh_timing.finish(timing, status=run.status, error_type=refresh_timing.error_code(exc))
        raise
    return run


def _timing(ctx: Any, request: Any, run: ViewerRun, entered: float | None, executing: int) -> Any:
    origin = refresh_timing.clock() if entered is None else entered
    timing = refresh_timing.begin(
        "progressive",
        user_id=ctx.user_id,
        share_id=str((ctx.artifact or {}).get("share_id") or ""),
        entered=origin,
        request=request,
        run_id=run.id,
    )
    if timing is not None:
        timing.put("runs_executing", executing)
        refresh_timing.admitted(timing, origin)
    return timing


def _execute(run: ViewerRun, watch: _Watch, timing: Any = None, spawned: float | None = None) -> None:
    if timing is not None and spawned is not None:
        timing.took("thread_start_ms", spawned)
    try:
        with refresh_timing.active(timing):
            _run(run, watch)
    finally:
        _release(run)
        status = "failed" if run.status == "running" else run.status
        refresh_timing.finish(timing, status=status, error_type=refresh_timing.answer_code(run.error))


def _run(run: ViewerRun, watch: _Watch) -> None:
    from src.request_memo import without_request_memo

    try:
        with without_request_memo():
            answer = watch.live.refresh_viewer(
                watch.ctx.artifact, viewer=watch.ctx.user, http_request=watch.request, watch=watch
            )
    except Exception as exc:
        run.finish("failed", error=run.refusal or error_answer(exc))
    else:
        status = "stopped" if run.expired() else "done"
        if status == "done":
            from src.artifacts import prepared_numbers

            with refresh_timing.phase("keep_ms"):
                prepared_numbers.keep_after_open(
                    watch.live, watch.ctx.artifact, watch.ctx.user, watch.ctx.claims, watch.request
                )
        run.finish(status, names=list((answer or {}).get("results") or {}), meta=answer)


def find(run_id: str, ctx: Any) -> ViewerRun:
    with _LOCK:
        run = _RUNS.get(run_id)
    if run is None or run.key != _key(ctx):
        raise ArtifactError(
            "refresh_run_unknown",
            404,
            "no such refresh for this page, or it ended long ago",
            hint="refresh again",
        )
    return run
