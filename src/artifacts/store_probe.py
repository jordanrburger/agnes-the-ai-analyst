from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit, urlunsplit

from src.artifacts.store import ArtifactsStoreUnavailable, resolve_store

if TYPE_CHECKING:
    from app.instance_config import ArtifactsStoreCredentials
    from src.object_store import ObjectStore

PROBE_TIMEOUT_S = 5.0
PROBE_CACHE_TTL_S = 45.0

WRITE_PROBE_PREFIX = "_probe/"
_WRITE_PROBE_BODY = b"agnes artifacts store write probe\n"

ERROR_CODES = ("auth", "not_found", "timeout", "unreachable", "misconfigured", "unknown")

_AUTH_MARKERS = (
    "accessdenied",
    "forbidden",
    "unauthorized",
    "invalidaccesskeyid",
    "signaturedoesnotmatch",
    "invalidclienttokenid",
    "expiredtoken",
    "nocredentials",
    "credentialserror",
    "refresherror",
    "partialcredentials",
)
_NOT_FOUND_MARKERS = ("nosuchbucket", "notfound", "nosuchkey")
_TIMEOUT_MARKERS = ("timeout",)
_UNREACHABLE_MARKERS = ("endpointconnection", "connectionerror", "connectionclosed", "sslerror", "proxyconnection")

_lock = threading.Lock()
_cached: dict[str, Any] | None = None
_cached_at = 0.0
_cached_key: tuple | None = None
_inflight: dict[tuple | None, threading.Event] = {}


def _provider_codes(exc: BaseException) -> list[str]:
    codes: list[str] = []
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        error = response.get("Error") or {}
        if isinstance(error, dict) and error.get("Code") is not None:
            codes.append(str(error["Code"]))
        status = (response.get("ResponseMetadata") or {}).get("HTTPStatusCode")
        if status is not None:
            codes.append(str(status))
    code = getattr(exc, "code", None)
    if isinstance(code, int):
        codes.append(str(code))
    return codes


def classify_error(exc: BaseException) -> str:
    if isinstance(exc, ArtifactsStoreUnavailable):
        return "misconfigured"
    if isinstance(exc, PermissionError):
        return "auth"
    if isinstance(exc, FileNotFoundError):
        return "not_found"
    if isinstance(exc, TimeoutError):
        return "timeout"
    codes = _provider_codes(exc)
    names = [c.lower() for c in codes] + [cls.__name__.lower() for cls in type(exc).__mro__]
    if "401" in codes or "403" in codes or any(m in n for n in names for m in _AUTH_MARKERS):
        return "auth"
    if "404" in codes or any(m in n for n in names for m in _NOT_FOUND_MARKERS):
        return "not_found"
    if any(m in n for n in names for m in _TIMEOUT_MARKERS):
        return "timeout"
    if isinstance(exc, ConnectionError) or any(m in n for n in names for m in _UNREACHABLE_MARKERS):
        return "unreachable"
    if isinstance(exc, (ValueError, TypeError)):
        return "misconfigured"
    return "unknown"


_PROVIDER_MODULES = (
    "botocore.",
    "boto3.",
    "s3transfer.",
    "google.api_core.",
    "google.auth.",
    "google.cloud.",
    "google.resumable_media.",
    "urllib3.",
    "requests.",
)


def is_store_failure(exc: BaseException) -> bool:
    if isinstance(exc, (ArtifactsStoreUnavailable, OSError)):
        return True
    return any(f"{cls.__module__}.".startswith(_PROVIDER_MODULES) for cls in type(exc).__mro__)


def redact_endpoint(endpoint: object) -> str | None:
    if not endpoint:
        return None
    raw = str(endpoint)
    try:
        parts = urlsplit(raw)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return None
    if "@" not in parts.netloc:
        return raw
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port is not None else host
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


class WriteProbeMismatch(RuntimeError):
    pass


def _write_round_trip(store: ObjectStore) -> None:
    key = f"{WRITE_PROBE_PREFIX}{secrets.token_hex(8)}"
    store.put_bytes(key, _WRITE_PROBE_BODY, hashlib.md5(_WRITE_PROBE_BODY, usedforsecurity=False).hexdigest())
    try:
        if store.get_bytes(key) != _WRITE_PROBE_BODY:
            raise WriteProbeMismatch("the object read back differs from the one written")
    finally:
        store.delete_object(key)


def _configured_backend() -> str | None:
    from app.instance_config import artifacts_object_store_backend

    try:
        return artifacts_object_store_backend()
    except Exception:  # noqa: BLE001
        return None


def _result(
    snapshot: Any,
    *,
    ok: bool,
    error_code: str | None,
    error_class: str | None,
    started: float,
    credential_source: str | None = None,
    write_checked: bool = False,
) -> dict[str, Any]:
    settings = dict(snapshot.settings) if snapshot is not None else {}
    if credential_source is None:
        credential_source = snapshot.credentials.source if snapshot is not None else "not_configured"
    return {
        "ok": ok,
        "backend": snapshot.backend if snapshot is not None else _configured_backend(),
        "endpoint": redact_endpoint(settings.get("endpoint_url")),
        "bucket": settings.get("bucket"),
        "credential_source": credential_source,
        "error": error_code,
        "error_class": error_class,
        "latency_ms": int((time.monotonic() - started) * 1000),
        "checked_at": datetime.now(UTC).isoformat(),
        "write_checked": write_checked,
    }


def probe_store(
    open_store: Callable[[dict, ArtifactsStoreCredentials], ObjectStore] | None = None,
    *,
    write: bool = False,
) -> dict[str, Any]:
    started = time.monotonic()
    snapshot = None
    try:
        snapshot, backend = resolve_store()
        if snapshot.credentials.source == "invalid":
            return _result(
                snapshot,
                ok=False,
                error_code="misconfigured",
                error_class="ArtifactsStoreUnavailable",
                started=started,
                write_checked=write,
            )
        settings = {**dict(snapshot.settings), "timeout_s": PROBE_TIMEOUT_S}
        store = (open_store or backend.build)(settings, snapshot.credentials)
        next(iter(store.list_keys("")), None)
        if write:
            _write_round_trip(store)
        identity = getattr(store, "identity", None)
        source = f"adc:{identity}" if isinstance(identity, str) and identity else None
        return _result(
            snapshot,
            ok=True,
            error_code=None,
            error_class=None,
            started=started,
            credential_source=source,
            write_checked=write,
        )
    except Exception as exc:  # noqa: BLE001
        return _result(
            snapshot,
            ok=False,
            error_code=classify_error(exc),
            error_class=type(exc).__name__,
            started=started,
            write_checked=write,
        )


def _cache_key() -> tuple:
    try:
        snapshot, _ = resolve_store()
    except ArtifactsStoreUnavailable:
        return ("unresolved", _configured_backend())
    return (snapshot.backend, snapshot.settings, snapshot.credentials)


def _fresh_cached(key: tuple | None) -> dict[str, Any] | None:
    if _cached is not None and key == _cached_key and (time.monotonic() - _cached_at) < PROBE_CACHE_TTL_S:
        return dict(_cached)
    return None


def cached_probe_store() -> dict[str, Any]:
    global _cached, _cached_at, _cached_key
    key = _cache_key()
    while True:
        with _lock:
            hit = _fresh_cached(key)
            if hit is not None:
                return hit
            pending = _inflight.get(key)
            if pending is None:
                done = threading.Event()
                _inflight[key] = done
                break
        pending.wait(PROBE_TIMEOUT_S * 3)
        with _lock:
            if _cached is not None and key == _cached_key:
                return dict(_cached)
    try:
        result = probe_store()
        with _lock:
            _cached, _cached_at, _cached_key = result, time.monotonic(), key
        return dict(result)
    finally:
        with _lock:
            _inflight.pop(key, None)
        done.set()


def reset_probe_cache() -> None:
    global _cached, _cached_at, _cached_key
    with _lock:
        _cached, _cached_at, _cached_key = None, 0.0, None
