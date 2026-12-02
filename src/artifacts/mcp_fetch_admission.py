from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any

from cachetools import TTLCache

from src import refresh_auth_cache
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import Fetch, Manifest, resolve_fetch_arguments

if TYPE_CHECKING:
    from src.schema_evaluation import Verdict

SWITCH = "artifact_mcp_live_data"
PASSTHROUGH = "passthrough"
MAX_SCHEMA_MESSAGE_CHARS = 300
SCHEMA_UNAVAILABLE = "fetch_tool_schema_unavailable"
SCHEMA_UNEVALUABLE = "fetch_tool_schema_unevaluable"
SCHEMA_CHECK_UNAVAILABLE = "fetch_schema_check_unavailable"
VERDICT_CACHE_SIZE = 1024
VERDICT_TTL_S = 24 * 3600
TIMEOUT_TTL_S = 60

_verdicts: TTLCache[str, Verdict] = TTLCache(maxsize=VERDICT_CACHE_SIZE, ttl=VERDICT_TTL_S)
_timeouts: TTLCache[str, Verdict] = TTLCache(maxsize=VERDICT_CACHE_SIZE, ttl=TIMEOUT_TTL_S)
_verdicts_lock = threading.Lock()
_verdicts_in_flight: dict[str, threading.Lock] = {}


@dataclass(frozen=True, slots=True)
class Admission:
    name: str
    code: str | None = None
    message: str | None = None
    tool: dict[str, Any] | None = None
    source: dict[str, Any] | None = None
    schema_checked: bool = False

    @property
    def admitted(self) -> bool:
        return self.code is None

    def as_finding(self, index: int) -> dict[str, Any]:
        return {"index": index, "name": self.name, "kind": "fetch", "code": self.code, "error": self.message}


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def disabled_error() -> ArtifactError:
    return ArtifactError(
        "fetches_disabled",
        422,
        "MCP tool fetches in artifact live data are turned off on this instance",
        hint="remove fetches and the queries over them, or ask an admin to turn on artifact_mcp_live_data",
    )


def require_enabled() -> None:
    if not enabled():
        raise disabled_error()


class FetchNeedsViewerMode(ArtifactError):
    def __init__(self) -> None:
        super().__init__(
            "fetch_needs_viewer_mode",
            409,
            "fetches run as each reader with their own sign-in, so they need the viewer data mode",
            hint="use the viewer data mode, or remove the fetches before switching to shared",
        )


class InputNeedsViewerMode(ArtifactError):
    def __init__(self, names: list[str]) -> None:
        super().__init__(
            "input_needs_viewer_mode",
            409,
            "certified queries with MCP inputs run as each reader with their own sign-in, "
            f"so they need the viewer data mode: {', '.join(names)}",
            hint="use the viewer data mode, or remove these entries before switching to shared",
        )


class CertifiedInputsDisabled(ArtifactError):
    def __init__(self) -> None:
        from src.semantic.certified_query_inputs import SWITCH

        super().__init__(
            "feature_disabled",
            422,
            "MCP inputs of certified queries are turned off on this instance",
            hint=f"remove the entries that read them, or ask an admin to turn on {SWITCH}",
        )


def certified_input_entries(manifest: Manifest | None, conn: Any = None) -> list[str]:
    from src.artifacts.certified_entries import locked_current, reads_inputs

    if manifest is not None and conn is not None:
        states = locked_current(conn, [q for q in manifest.queries if q.certified is not None])
        return [name for name, state in states.items() if state.has_inputs]
    return [q.name for q in manifest.queries if reads_inputs(q)] if manifest is not None else []


def require_certified_inputs(data_mode: str | None, names: list[str]) -> None:
    from src.semantic.certified_query_inputs import enabled as inputs_enabled

    if not names:
        return
    if not inputs_enabled():
        raise CertifiedInputsDisabled()
    if data_mode == "shared":
        raise InputNeedsViewerMode(names)


def needs_viewer_mode_error() -> ArtifactError:
    return FetchNeedsViewerMode()


def require_fetch_mode(data_mode: str | None, manifest: Manifest | None) -> None:
    if data_mode == "shared" and manifest is not None and manifest.fetches:
        raise needs_viewer_mode_error()


def require_viewer_mode(data_mode: str | None, manifest: Manifest | None, conn: Any = None) -> None:
    require_fetch_mode(data_mode, manifest)
    if data_mode == "shared":
        names = certified_input_entries(manifest, conn)
        if names:
            raise InputNeedsViewerMode(names)


def allowed_tools() -> frozenset[str]:
    from app.instance_config import artifacts_mcp_fetch_tools

    return artifacts_mcp_fetch_tools()


def today() -> date:
    return datetime.now(UTC).date()


def first_page_arguments(fetch: Fetch, day: date | None = None) -> dict[str, Any]:
    arguments = resolve_fetch_arguments(fetch.arguments, today() if day is None else day)
    paging = fetch.paging or {}
    if "page_arg" in paging:
        arguments[paging["page_arg"]] = int(paging["start"])
    return arguments


def admit_all(
    fetches: Sequence[Fetch],
    *,
    switch_on: bool | None = None,
    allowlist: Iterable[str] | None = None,
    sources_repo: Any = None,
    tools_repo: Any = None,
) -> list[Admission]:
    if not fetches:
        return []
    on = enabled() if switch_on is None else bool(switch_on)
    if not on:
        error = disabled_error()
        return [Admission(fetch.name, error.code, error.message) for fetch in fetches]
    allowed = allowed_tools() if allowlist is None else frozenset(allowlist)
    if sources_repo is None:
        from src.repositories import mcp_sources_repo

        sources_repo = mcp_sources_repo()
    if tools_repo is None:
        from src.repositories import tool_registry_repo

        tools_repo = tool_registry_repo()
    return [_admit(fetch, allowed, sources_repo, tools_repo) for fetch in fetches]


def first_refusal(fetches: Sequence[Fetch], **kwargs: Any) -> Admission | None:
    return next((a for a in admit_all(fetches, **kwargs) if not a.admitted), None)


def require_admitted(fetches: Sequence[Fetch], **kwargs: Any) -> list[Admission]:
    admissions = admit_all(fetches, **kwargs)
    refused = [(index, a) for index, a in enumerate(admissions) if not a.admitted]
    if not refused:
        return admissions
    _index, first = refused[0]
    if first.code == SCHEMA_CHECK_UNAVAILABLE:
        status, hint = 503, "try again in a moment"
    else:
        status, hint = (
            422,
            "an admin lists the tool in artifacts.mcp_fetch_tools; only read-only passthrough tools of a source "
            "with per-person sign-in are admitted",
        )
    raise ArtifactError(
        str(first.code),
        status,
        str(first.message),
        hint=hint,
        extra={"findings": [a.as_finding(index) for index, a in refused]},
    )


def require_publishable(manifest: Manifest) -> None:
    from src.artifacts.queries import InvalidQueries, fetch_limit_error

    require_enabled()
    error = fetch_limit_error(manifest)
    if error is not None:
        raise InvalidQueries([], message=error)
    require_admitted(manifest.fetches)


class PublishGate:
    def require_enabled(self) -> None:
        require_enabled()

    def admit(self, manifest: Manifest) -> None:
        require_admitted(manifest.fetches)


PUBLISH_GATE = PublishGate()


def _admit(fetch: Fetch, allowed: frozenset[str], sources_repo: Any, tools_repo: Any) -> Admission:
    ref = fetch.tool_ref
    if ref not in allowed:
        return Admission(fetch.name, "fetch_tool_not_allowed", f"{ref} is not on this instance's list of fetch tools")
    source = refresh_auth_cache.mcp_source_by_name(sources_repo, fetch.source)
    if source is None or not source.get("enabled", True):
        return Admission(fetch.name, "fetch_source_unavailable", f"the MCP source {fetch.source} is not available")
    if str(source.get("scope") or "shared").lower() != "per_user":
        return Admission(
            fetch.name,
            "fetch_source_not_per_user",
            f"the MCP source {fetch.source} does not sign in each person with their own account",
            source=source,
        )
    candidates = [
        t
        for t in refresh_auth_cache.tools_for_source(tools_repo, source["id"]) or []
        if t.get("original_name") == fetch.tool
    ]
    tool = next((t for t in candidates if t.get("mode") == PASSTHROUGH), candidates[0] if candidates else None)
    if tool is None or tool.get("mode") != PASSTHROUGH or not tool.get("enabled", True):
        return Admission(fetch.name, "fetch_tool_unavailable", f"{ref} is not an enabled tool", source=source)
    if tool.get("mutating") is not False:
        return Admission(
            fetch.name, "fetch_tool_mutating", f"{ref} can change data, and a fetch may only read", tool, source
        )
    code, message = _schema_refusal(fetch, tool.get("input_schema"))
    if code is not None:
        return Admission(fetch.name, code, message, tool, source)
    return Admission(fetch.name, tool=tool, source=source, schema_checked=True)


def _names_unknown_dialect(schema: Any) -> bool:
    if not isinstance(schema, dict) or "$schema" not in schema:
        return False
    from jsonschema.validators import validator_for

    try:
        return validator_for(schema, default=None) is None
    except (AttributeError, TypeError, ValueError):
        return True


def _evaluated(arguments: dict[str, Any], schema: Any, ignored: list[list[Any]]) -> Verdict:
    from src.schema_evaluation import evaluate, submit

    if ignored:
        return submit(evaluate, arguments, schema, ignored).result()
    return submit(evaluate, arguments, schema).result()


def _verdict_key(arguments: dict[str, Any], schema: Any, ignored: list[list[Any]]) -> str | None:
    try:
        pair = json.dumps([schema, arguments, ignored], sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError):
        return None
    return hashlib.sha256(pair.encode("utf-8")).hexdigest()


def _remembered(key: str) -> Verdict | None:
    verdict = _verdicts.get(key)
    return verdict if verdict is not None else _timeouts.get(key)


def _remember(key: str, verdict: Verdict | None) -> None:
    from src.schema_evaluation import wall_clock_timeout

    if verdict is None:
        return
    if verdict.kind == "unevaluable" and verdict.message == wall_clock_timeout():
        _timeouts[key] = verdict
        return
    _timeouts.pop(key, None)
    _verdicts[key] = verdict


def _release_in_flight(key: str, lock: threading.Lock) -> None:
    lock.release()
    with _verdicts_lock:
        if _verdicts_in_flight.get(key) is lock:
            del _verdicts_in_flight[key]


def _settle_prefetch(key: str, lock: threading.Lock, future: Any) -> None:
    try:
        verdict = future.result()
    except Exception:  # noqa: BLE001
        verdict = None
    try:
        with _verdicts_lock:
            _remember(key, verdict)
    finally:
        _release_in_flight(key, lock)


def prefetch_verdicts(checks: Iterable[tuple[dict[str, Any], Any, Collection[tuple[Any, ...]]]]) -> int:
    from src.schema_evaluation import _EVALUATION_WORKERS, EvaluatorUnavailable, evaluate, submit

    pending: list[tuple[str, threading.Lock, Any]] = []
    submitted = 0
    for arguments, schema, ignored_paths in checks:
        while len(pending) >= _EVALUATION_WORKERS:
            _settle_prefetch(*pending.pop(0))
        ignored = sorted(list(path) for path in ignored_paths)
        key = _verdict_key(arguments, schema, ignored)
        if key is None:
            continue
        with _verdicts_lock:
            if _remembered(key) is not None or key in _verdicts_in_flight:
                continue
            lock = threading.Lock()
            lock.acquire()
            _verdicts_in_flight[key] = lock
        try:
            future = submit(evaluate, arguments, schema, ignored) if ignored else submit(evaluate, arguments, schema)
        except EvaluatorUnavailable:
            _release_in_flight(key, lock)
            break
        pending.append((key, lock, future))
        submitted += 1
    for entry in pending:
        _settle_prefetch(*entry)
    return submitted


def _verdict(arguments: dict[str, Any], schema: Any, ignored_paths: Collection[tuple[Any, ...]] = ()) -> Verdict:
    ignored = sorted(list(path) for path in ignored_paths)
    key = _verdict_key(arguments, schema, ignored)
    if key is None:
        return _evaluated(arguments, schema, ignored)
    with _verdicts_lock:
        key_lock = _verdicts_in_flight.setdefault(key, threading.Lock())
    try:
        with key_lock:
            with _verdicts_lock:
                verdict = _remembered(key)
            if verdict is None:
                verdict = _evaluated(arguments, schema, ignored)
                with _verdicts_lock:
                    _remember(key, verdict)
            return verdict
    finally:
        with _verdicts_lock:
            if _verdicts_in_flight.get(key) is key_lock:
                del _verdicts_in_flight[key]


def _schema_refusal(
    fetch: Fetch, schema: Any, ignored_paths: Collection[tuple[Any, ...]] = ()
) -> tuple[str | None, str | None]:
    if not isinstance(schema, (dict, bool)):
        return SCHEMA_UNAVAILABLE, f"{fetch.tool_ref} has no stored input schema, so its arguments cannot be checked"
    try:
        arguments = first_page_arguments(fetch)
    except ValueError as exc:
        return "fetch_arguments_invalid", str(exc)
    except Exception:  # noqa: BLE001
        return "fetch_arguments_invalid", f"the arguments of fetch {fetch.name} cannot be resolved"
    if _names_unknown_dialect(schema):
        return (
            SCHEMA_UNAVAILABLE,
            f"the stored input schema of {fetch.tool_ref} names a JSON Schema dialect Agnes does not know",
        )
    from src.schema_evaluation import EvaluatorUnavailable

    try:
        verdict = _verdict(arguments, schema, ignored_paths)
    except EvaluatorUnavailable as exc:
        return (
            SCHEMA_CHECK_UNAVAILABLE,
            f"the arguments of {fetch.tool_ref} could not be checked against its input schema now: {exc}",
        )
    if verdict.kind == "ok":
        return None, None
    if verdict.kind == "mismatch":
        return (
            "fetch_arguments_invalid",
            f"arguments do not match the inputs of {fetch.tool_ref}: {verdict.message[:MAX_SCHEMA_MESSAGE_CHARS]}",
        )
    if verdict.kind == "schema":
        return (
            SCHEMA_UNAVAILABLE,
            f"the stored input schema of {fetch.tool_ref} is not valid, so its arguments cannot be checked",
        )
    return (
        SCHEMA_UNEVALUABLE,
        f"the stored input schema of {fetch.tool_ref} cannot be checked: {verdict.message[:MAX_SCHEMA_MESSAGE_CHARS]}",
    )
