from __future__ import annotations

import hashlib
import json
import logging
import threading
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_futures
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

from src.redaction import scrub

logger = logging.getLogger(__name__)

RECORD_TIMEOUT_MS = 500
MESSAGE_LIMIT = 200

REACHABLE = "reachable"
UNREACHABLE = "unreachable"
TIMEOUT = "timeout"
AUTH_REJECTED = "auth_rejected"
ENDPOINT_ERROR = "endpoint_error"

PHASE_LOCAL = "local"
PHASE_CONNECT = "connect"
PHASE_HANDSHAKE = "handshake"
PHASE_CALL = "call"
PHASE_RESPONSE = "response"

ALLOWED_ERROR_CLASSES = frozenset(
    {
        "ConnectError",
        "ConnectTimeout",
        "ReadTimeout",
        "ReadError",
        "gaierror",
        "SSLError",
        "SSLCertVerificationError",
        "HTTPStatusError",
        "MCPError",
        "FileNotFoundError",
        "RemoteProtocolError",
        "TimeoutError",
    }
)
_CONNECT_CLASSES = frozenset(
    {"ConnectError", "ConnectTimeout", "gaierror", "SSLError", "SSLCertVerificationError", "FileNotFoundError"}
)
_TIMEOUT_CLASSES = frozenset({"ReadTimeout", "WriteTimeout", "PoolTimeout", "TimeoutError"})
_UNSTORED_MESSAGE_CLASSES = frozenset({"MCPError", "Other"})
_PERSONAL_ORIGINS = frozenset({"user", "agent"})
_LOCAL_CLASSES = frozenset(
    {"DestinationRefused", "SourceUrlRefused", "AgentCredentialUnavailable", "PerUserCredentialUnavailable"}
)


@dataclass(frozen=True)
class Diag:
    outcome: str | None
    phase: str
    error_class: str
    http_status: int | None = None
    mcp_code: int | None = None
    message: str | None = None
    personal_credential: bool = False
    credential_unavailable: bool = False
    retry_after: float | None = None
    fresh_credential_refused: bool = False
    agent_credential: bool = False

    def stored(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "error_class": self.error_class,
            "http_status": self.http_status,
            "message": None if self.error_class in _UNSTORED_MESSAGE_CLASSES else self.message,
        }


def failure_leaf(exc: BaseException) -> BaseException | None:
    import asyncio

    if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit, GeneratorExit)):
        return None
    subs = getattr(exc, "exceptions", None)
    if isinstance(exc, BaseExceptionGroup) and subs:
        for sub in subs:
            leaf = failure_leaf(sub)
            if leaf is not None:
                return leaf
        return None
    return exc


def _leaf_name(leaf: BaseException) -> str:
    name = type(leaf).__name__
    if name == "UpstreamFailure":
        return str(getattr(leaf, "kind", "") or "Other")
    if name == "UpstreamRpcError":
        return "MCPError"
    if name == "McpError":
        return "MCPError"
    return name


def _http_status(leaf: BaseException) -> int | None:
    response = getattr(leaf, "response", None)
    status = getattr(response, "status_code", None)
    return status if isinstance(status, int) else None


def _mcp_code(leaf: BaseException) -> int | None:
    code = getattr(leaf, "code", None)
    if code is None:
        code = getattr(getattr(leaf, "error", None), "code", None)
    return code if isinstance(code, int) else None


def _leaf_message(leaf: BaseException) -> str:
    if type(leaf).__name__ == "UpstreamRpcError":
        raw = str(getattr(leaf, "detail", "") or "")
    elif _leaf_name(leaf) == "MCPError" and isinstance(getattr(leaf, "message", None), str):
        raw = leaf.message  # type: ignore[attr-defined]
    else:
        raw = str(leaf)
    lines = raw.strip().splitlines()
    return lines[0] if lines else ""


def parse_retry_after(value: Any, now: datetime | None = None) -> float | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if text.isascii() and text.isdigit():
        return float(text)
    try:
        at = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError):
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    return max(0.0, (at - (now or datetime.now(UTC))).total_seconds())


def diagnose(
    exc: BaseException,
    phase: str | None = None,
    secrets: Iterable[str] = (),
    *,
    personal_credential: bool = False,
    agent_credential: bool = False,
    fresh_credential_refused: bool = False,
    http_status: int | None = None,
    credential_failure: bool = False,
    retry_after: float | None = None,
) -> Diag | None:
    leaf = failure_leaf(exc)
    if leaf is None or type(leaf).__name__ == "_CallerAbort":
        return None
    name = _leaf_name(leaf)
    error_class = name if name in ALLOWED_ERROR_CLASSES else "Other"
    status = _http_status(leaf) or http_status
    code = _mcp_code(leaf) if error_class == "MCPError" else None
    effective = phase or PHASE_CALL
    if name in _LOCAL_CLASSES:
        effective = PHASE_LOCAL
    elif name == "ResponseTooLarge":
        effective = PHASE_RESPONSE
    message = None
    if error_class != "Other" or effective == PHASE_RESPONSE:
        message = scrub(_leaf_message(leaf), secrets, limit=MESSAGE_LIMIT) or None
    outcome: str | None
    personal = False
    if effective == PHASE_LOCAL:
        outcome = None
    elif effective == PHASE_RESPONSE:
        outcome = REACHABLE
    elif name in _CONNECT_CLASSES:
        outcome, effective = UNREACHABLE, PHASE_CONNECT
    elif name in _TIMEOUT_CLASSES:
        outcome = TIMEOUT
    elif status in (401, 403):
        personal = personal_credential
        outcome = None if personal else AUTH_REJECTED
    elif status is not None or error_class in ("MCPError", "RemoteProtocolError"):
        outcome = ENDPOINT_ERROR
    elif effective == PHASE_CONNECT:
        outcome = UNREACHABLE
    elif phase is None:
        outcome = None
    else:
        outcome = ENDPOINT_ERROR
    unavailable = effective == PHASE_LOCAL and credential_failure
    return Diag(
        outcome=outcome,
        phase=effective,
        error_class=error_class,
        http_status=status,
        mcp_code=code,
        message=message,
        personal_credential=personal,
        credential_unavailable=unavailable,
        retry_after=retry_after if status == 429 else None,
        fresh_credential_refused=personal and fresh_credential_refused,
        agent_credential=personal and agent_credential,
    )


def http_status_of(exc: BaseException) -> int | None:
    leaf = failure_leaf(exc)
    return _http_status(leaf) if leaf is not None else None


def is_auth_failure(exc: BaseException) -> bool:
    leaf = failure_leaf(exc)
    return leaf is not None and _http_status(leaf) in (401, 403)


def fingerprint(source: dict[str, Any]) -> str:
    args = source.get("args")
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except (json.JSONDecodeError, TypeError):
            args = [args]
    env = source.get("env")
    if isinstance(env, str):
        try:
            env = json.loads(env)
        except (json.JSONDecodeError, TypeError):
            env = {}
    payload = {
        "transport": (source.get("transport") or "").lower(),
        "url": source.get("url") or None,
        "command": source.get("command") or None,
        "args": list(args or []),
        "env": sorted((str(k), str(v)) for k, v in env.items()) if isinstance(env, dict) else [],
        "auth_method": (source.get("auth_method") or "").lower() or None,
        "auth_secret_env": source.get("auth_secret_env") or None,
        "scope": (source.get("scope") or "shared").lower(),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="mcp-source-status")
_PENDING: set[Future[Any]] = set()
_PENDING_LOCK = threading.Lock()


def _status_repo() -> Any | None:
    from src.repositories import RequiresPostgresBackend, mcp_source_status_repo

    try:
        return mcp_source_status_repo()
    except RequiresPostgresBackend:
        return None
    except Exception as exc:  # noqa: BLE001
        logger.warning("mcp source status store unavailable (%s)", type(exc).__name__)
        return None


def _write_observation(
    repo: Any,
    source_id: str,
    fp: str | None,
    at: datetime,
    outcome: str,
    diag: Diag | None,
    started_at: datetime | None,
) -> None:
    try:
        repo.record_observation(
            source_id,
            fp,
            at,
            outcome,
            diag.stored() if diag is not None and outcome != REACHABLE else None,
            started_at=started_at,
            timeout_ms=RECORD_TIMEOUT_MS,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not record the last check of mcp source %s (%s)", source_id, type(exc).__name__)


def record_observation(
    source_id: str | None,
    fp: str | None,
    outcome: str | None,
    diag: Diag | None = None,
    *,
    observed_at: datetime | None = None,
    started_at: datetime | None = None,
) -> None:
    if not source_id or outcome is None:
        return
    repo = _status_repo()
    if repo is None:
        return
    at = observed_at or datetime.now(UTC)
    try:
        future = _EXECUTOR.submit(_write_observation, repo, source_id, fp, at, outcome, diag, started_at)
    except RuntimeError:
        return
    with _PENDING_LOCK:
        _PENDING.add(future)
    future.add_done_callback(_forget)


def _forget(future: Future[Any]) -> None:
    with _PENDING_LOCK:
        _PENDING.discard(future)


def wait_for_pending(timeout: float = 2.0) -> None:
    with _PENDING_LOCK:
        pending = list(_PENDING)
    if pending:
        wait_futures(pending, timeout=timeout)


def record_creator(source_id: str, kind: str, creator_id: str | None, *, funded_by: str | None = None) -> None:
    if not source_id or not creator_id:
        return
    repo = _status_repo()
    if repo is None:
        return
    try:
        repo.record_creator(source_id, kind, creator_id, funded_by, timeout_ms=RECORD_TIMEOUT_MS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not record the creator of mcp source %s (%s)", source_id, type(exc).__name__)


def reset_for(source_id: str, previous: dict[str, Any] | None = None) -> None:
    from src.repositories import mcp_sources_repo

    try:
        current = mcp_sources_repo().get(source_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not read mcp source %s to reset its last check (%s)", source_id, type(exc).__name__)
        return
    if current is None:
        return
    fp = fingerprint(current)
    if previous is not None and fingerprint(previous) == fp:
        return
    repo = _status_repo()
    if repo is None:
        return
    try:
        repo.reset_observations(source_id, fp, datetime.now(UTC))
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not reset the last check of mcp source %s (%s)", source_id, type(exc).__name__)


def status_for(source_ids: Iterable[str]) -> dict[str, Any]:
    repo = _status_repo()
    if repo is None:
        return {"available": False, "rows": {}}
    try:
        rows = repo.get_many(list(source_ids), timeout_ms=RECORD_TIMEOUT_MS)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not read mcp source status (%s)", type(exc).__name__)
        return {"available": False, "rows": {}}
    return {"available": True, "rows": rows}


def last_ok_at(source_id: str | None) -> tuple[bool, datetime | None]:
    if not source_id:
        return False, None
    status = status_for([source_id])
    if not status["available"]:
        return False, None
    row = status["rows"].get(source_id) or {}
    return True, row.get("last_ok_at")


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return str(value)


def last_check_payload(row: dict[str, Any] | None, *, available: bool) -> dict[str, Any]:
    if not available:
        return {"available": False, "checked_at": None, "outcome": None, "ok_at": None, "error": None}
    row = row or {}
    error = None
    if row.get("last_error_at") is not None:
        error = {
            "at": _iso(row.get("last_error_at")),
            "phase": row.get("last_error_phase"),
            "class": row.get("last_error_class"),
            "http_status": row.get("last_error_http_status"),
            "message": row.get("last_error_message"),
        }
    return {
        "available": True,
        "checked_at": _iso(row.get("last_checked_at")),
        "outcome": row.get("last_outcome"),
        "ok_at": _iso(row.get("last_ok_at")),
        "error": error,
    }


def system_label(creator_id: str) -> str:
    path = creator_id.split(":", 1)[1] if creator_id.startswith("system:") else creator_id
    return f"Agnes ({path})" if path else "Agnes"


def created_by_payload(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if not row or not row.get("created_by_kind"):
        return None
    kind = row["created_by_kind"]
    creator_id = row.get("created_by_id") or ""
    label = system_label(creator_id) if kind == "system" else None
    funded = None
    if row.get("funded_by_user_id"):
        funded = {"id": row["funded_by_user_id"], "display": row.get("funded_by_display") or row["funded_by_user_id"]}
    return {
        "kind": kind,
        "id": creator_id,
        "display": label or row.get("created_by_display") or creator_id,
        "label": label,
        "funded_by": funded,
    }


def health_fields(source_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    ids = list(source_ids)
    status = status_for(ids)
    available = status["available"]
    rows = status["rows"]
    return {
        sid: {
            "last_check": last_check_payload(rows.get(sid), available=available),
            "created_by": created_by_payload(rows.get(sid)) if available else None,
        }
        for sid in ids
    }
