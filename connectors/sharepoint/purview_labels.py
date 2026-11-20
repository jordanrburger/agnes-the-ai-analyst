from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Dict, List, Optional, Tuple

import httpx

from connectors.sharepoint import graph_client
from src.repositories import use_pg

logger = logging.getLogger(__name__)

MODES = ("off", "audit", "enforce")
ON_UNREADABLE = ("keep", "skip")
GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
SKIP_REASON_TYPE = "sensitivity_label"
UNREAD_REASON_TYPE = "label_unread"
MAX_READ_ATTEMPTS = 3
MAX_RETRY_WAIT_S = 30.0
READ_TIMEOUT_S = 30.0
EXTENSION_PATTERN = re.compile(r"^[a-z0-9]{1,16}$")
UNREADABLE_CODES = frozenset(
    {"notSupported", "fileDoubleKeyEncrypted", "fileDecryptionNotSupported", "fileDecryptionDeferred"}
)


class LabelOutcome(StrEnum):
    LABELLED = "labelled"
    NO_LABEL = "no_label"
    UNREADABLE_ENCRYPTED = "unreadable_encrypted"
    UNSUPPORTED_TYPE = "unsupported_type"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    THROTTLED = "throttled"
    ERROR = "error"


class LabelDecision(StrEnum):
    KEEP = "keep"
    SKIP_LABEL = "skip_label"
    SKIP_UNREADABLE = "skip_unreadable"
    SKIP_UNREAD = "skip_unread"
    AUDIT_ONLY = "audit_only"


PURGES = (LabelDecision.SKIP_LABEL, LabelDecision.SKIP_UNREADABLE)
UNREAD_OUTCOMES = frozenset(
    {LabelOutcome.THROTTLED, LabelOutcome.ERROR, LabelOutcome.FORBIDDEN, LabelOutcome.NOT_FOUND}
)


@dataclass(frozen=True)
class LabelFilterSettings:
    mode: str
    excluded_label_ids: frozenset
    connection_ids: frozenset
    max_reads_per_run: int
    on_unreadable: str

    def applies_to(self, connection_id: str) -> bool:
        return self.mode != "off" and (not self.connection_ids or connection_id in self.connection_ids)


@dataclass(frozen=True)
class Reading:
    outcome: LabelOutcome
    status: Optional[int]
    code: str
    label_ids: Tuple[str, ...]
    latency_ms: int


def _string_list(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        return []
    return [entry.strip() for entry in raw if isinstance(entry, str) and entry.strip()]


def configured_settings() -> LabelFilterSettings:
    from app.instance_config import get_value
    from app.switches import switch_value

    mode = switch_value("sharepoint_label_filter_mode")
    on_unreadable = get_value("sharepoint", "label_filter", "on_unreadable", default="keep")
    max_reads = get_value("sharepoint", "label_filter", "max_reads_per_run", default=0)
    bounded = isinstance(max_reads, int) and not isinstance(max_reads, bool) and mode == "audit"
    return LabelFilterSettings(
        mode=mode,
        excluded_label_ids=frozenset(
            entry.lower()
            for entry in _string_list(get_value("sharepoint", "label_filter", "excluded_label_ids", default=[]))
        ),
        connection_ids=frozenset(_string_list(get_value("sharepoint", "label_filter", "connection_ids", default=[]))),
        max_reads_per_run=max(0, max_reads) if bounded else 0,
        on_unreadable=on_unreadable if on_unreadable in ON_UNREADABLE else "keep",
    )


def label_filter_settings() -> LabelFilterSettings:
    from app.switches import switch_value

    if switch_value("sharepoint_label_filter_mode") == "off" or not use_pg():
        return LabelFilterSettings("off", frozenset(), frozenset(), 0, "keep")
    return configured_settings()


def validate_label_filter_patch(config: Dict[str, Any]) -> List[str]:
    patch = {key: value for key, value in config.items() if value is not None}
    errors: List[str] = []
    if "mode" in patch and patch["mode"] not in MODES:
        errors.append(f"mode must be one of {', '.join(MODES)}")
    if "on_unreadable" in patch and patch["on_unreadable"] not in ON_UNREADABLE:
        errors.append(f"on_unreadable must be one of {', '.join(ON_UNREADABLE)}")
    if "max_reads_per_run" in patch:
        value = patch["max_reads_per_run"]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            errors.append("max_reads_per_run must be a whole number, 0 or more")
    if (
        patch.get("mode") == "enforce"
        and isinstance(patch.get("max_reads_per_run"), int)
        and patch["max_reads_per_run"] > 0
    ):
        errors.append("max_reads_per_run applies to audit only: a capped enforce run would store files it did not read")
    for key in ("excluded_label_ids", "connection_ids"):
        if key not in patch:
            continue
        entries = patch[key]
        if not isinstance(entries, list) or not all(isinstance(entry, str) and entry.strip() for entry in entries):
            errors.append(f"{key} must be a list of non-empty strings")
        elif key == "excluded_label_ids":
            bad = [entry for entry in entries if not GUID_RE.match(entry.strip())]
            if bad:
                errors.append(
                    f"excluded_label_ids holds {len(bad)} entr{'y' if len(bad) == 1 else 'ies'} that is not a GUID"
                )
    return errors


def _error_code(body: Any) -> str:
    error = body.get("error") if isinstance(body, dict) else None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) else ""


def _label_ids(body: Any) -> Tuple[str, ...]:
    labels = body.get("labels") if isinstance(body, dict) else None
    if not isinstance(labels, list):
        return ()
    ids = {
        entry["sensitivityLabelId"].lower()
        for entry in labels
        if isinstance(entry, dict) and isinstance(entry.get("sensitivityLabelId"), str)
    }
    return tuple(sorted(ids))


def classify(status: Optional[int], body: Any) -> LabelOutcome:
    code = _error_code(body)
    if status == 200:
        if not isinstance(body, dict) or not isinstance(body.get("labels"), list):
            return LabelOutcome.ERROR
        return LabelOutcome.LABELLED if _label_ids(body) else LabelOutcome.NO_LABEL
    if status == 415:
        if code in UNREADABLE_CODES:
            return LabelOutcome.UNREADABLE_ENCRYPTED
        return LabelOutcome.UNSUPPORTED_TYPE if code == "unsupportedMediaType" else LabelOutcome.ERROR
    if status == 423:
        return LabelOutcome.UNREADABLE_ENCRYPTED
    if status == 403:
        return LabelOutcome.FORBIDDEN
    if status == 404:
        return LabelOutcome.NOT_FOUND
    if status == 429:
        return LabelOutcome.THROTTLED
    return LabelOutcome.ERROR


def decide(settings: LabelFilterSettings, reading: Reading) -> LabelDecision:
    if settings.mode == "off":
        return LabelDecision.KEEP
    if reading.outcome is LabelOutcome.LABELLED and settings.excluded_label_ids.intersection(reading.label_ids):
        wanted = LabelDecision.SKIP_LABEL
    elif reading.outcome is LabelOutcome.UNREADABLE_ENCRYPTED and settings.on_unreadable == "skip":
        wanted = LabelDecision.SKIP_UNREADABLE
    elif reading.outcome in UNREAD_OUTCOMES:
        wanted = LabelDecision.SKIP_UNREAD
    else:
        return LabelDecision.KEEP
    if settings.mode == "enforce":
        return wanted
    return LabelDecision.KEEP if wanted is LabelDecision.SKIP_UNREAD else LabelDecision.AUDIT_ONLY


class FixedTokenAuth:
    def __init__(self, token: str) -> None:
        self._token = token

    async def token(self) -> str:
        return self._token

    async def refresh_stale(self, observed: Optional[str]) -> str:
        return self._token


def label_url(drive_id: str, item_id: str) -> str:
    return f"{graph_client.GRAPH_BASE}/drives/{drive_id}/items/{item_id}/extractSensitivityLabels"


def _parsed(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _retry_wait(response: httpx.Response, attempt: int) -> float:
    try:
        wait = float(response.headers.get("Retry-After", ""))
    except ValueError:
        wait = float(2**attempt)
    return max(0.0, min(wait, MAX_RETRY_WAIT_S))


async def read_labels(
    auth: Any, drive_id: str, item_id: str, *, stats: Any = None, sleep: Any = None, limiter: Any = None
) -> Reading:
    from connectors.sharepoint import crawler

    pause = sleep or crawler._sleep
    refreshed = False
    status: Optional[int] = None
    body: Any = None
    latency_ms = 0
    attempt = 0
    while attempt < MAX_READ_ATTEMPTS:
        attempt += 1
        token = await auth.token()
        if limiter is not None:
            await limiter.acquire(1)
        if stats is not None:
            stats.add(requests=1)
        started = time.perf_counter()
        try:
            async with graph_client._http_client() as client:
                response = await client.post(
                    label_url(drive_id, item_id),
                    headers={"Authorization": f"Bearer {token}"},
                    content=b"",
                    timeout=READ_TIMEOUT_S,
                )
        except (httpx.TransportError, httpx.TimeoutException):
            status, body, latency_ms = None, None, int((time.perf_counter() - started) * 1000)
            if attempt < MAX_READ_ATTEMPTS:
                await pause(float(2**attempt))
            continue
        status, body = response.status_code, _parsed(response)
        latency_ms = int((time.perf_counter() - started) * 1000)
        if status == 401 and not refreshed:
            refreshed = True
            await auth.refresh_stale(token)
            attempt -= 1
            continue
        if status == 429 or (status is not None and status >= 500):
            wait = _retry_wait(response, attempt)
            if status == 429 and limiter is not None:
                limiter.on_throttle(wait)
            if attempt < MAX_READ_ATTEMPTS:
                if stats is not None and status == 429:
                    stats.add(http_429=1, throttle_wait_s=wait)
                await pause(wait)
            continue
        break
    return Reading(classify(status, body), status, _error_code(body), _label_ids(body), latency_ms)


def _extension(name: str) -> str:
    suffix = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return suffix if EXTENSION_PATTERN.match(suffix) else ""


def observation_row(
    item: Dict[str, Any],
    *,
    connection_id: str,
    scope_id: str,
    drive_id: str,
    reading: Reading,
    decision: LabelDecision,
    purged: bool,
) -> Dict[str, Any]:
    return {
        "connection_id": connection_id,
        "item_id": str(item.get("id") or ""),
        "scope_id": scope_id,
        "drive_id": drive_id,
        "outcome": reading.outcome.value,
        "label_ids": list(reading.label_ids),
        "http_status": reading.status,
        "error_code": reading.code,
        "latency_ms": reading.latency_ms,
        "ext": _extension(str(item.get("name") or "")),
        "size_bytes": int(item.get("size") or 0),
        "ctag": item.get("cTag"),
        "etag": item.get("eTag"),
        "decision": decision.value,
        "purged": purged,
    }


def _record_skip(stats: Any, *, item_id: str, drive_id: str, suffix: str, decision: LabelDecision) -> None:
    from connectors.sharepoint.crawler import _FAILED_ITEMS_CAP

    reason_type = UNREAD_REASON_TYPE if decision is LabelDecision.SKIP_UNREAD else SKIP_REASON_TYPE
    stats.add(label_skips=1)
    with stats._lock:
        stats._skipped_items_seen += 1
        stats.skipped_items.append(
            {
                "path": None,
                "item_id": item_id,
                "drive_id": drive_id,
                "reason_type": reason_type,
                "reason": decision.value,
                "suffix": suffix,
            }
        )
        del stats.skipped_items[_FAILED_ITEMS_CAP:]


def _persist(row: Dict[str, Any]) -> None:
    from src import repositories

    try:
        repositories.sharepoint_label_observations_repo().record(row)
    except Exception as exc:  # noqa: BLE001
        logger.warning("sharepoint label observation not recorded: %s", type(exc).__name__)


async def _purge(
    item_id: str, drive_id: str, ctx: Any, ingestor: Any, pool: Any, state: Dict[str, Any]
) -> Tuple[bool, bool]:
    from connectors.sharepoint import crawler

    stable_id = f"graph:{item_id}"
    purged = failed = False
    for candidate in ctx.candidate_collection_ids(drive_id):
        try:
            purged = bool(await crawler._run_blocking(pool, ingestor.delete, candidate, stable_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("sharepoint label purge failed: %s", type(exc).__name__)
            failed = True
            continue
        if purged:
            break
    with crawler._state_lock:
        state["ctags"].pop(stable_id, None)
    crawler._clear_retry(state, stable_id)
    crawler._clear_empty(state, stable_id)
    return purged, failed and not purged


def _queue_retry(
    item: Dict[str, Any], target: Any, stats: Any, state: Dict[str, Any], reading: Reading, purge_failed: bool
) -> None:
    from connectors.sharepoint import crawler
    from connectors.sharepoint.drive_paths import drive_relative_path
    from src.ingest.convert import ERROR_CLASS_DOWNLOAD_ERROR

    path = drive_relative_path(item.get("parentReference") or {}, str(item.get("name") or ""))
    crawler._note_retry(
        state,
        stats,
        f"graph:{item['id']}",
        target=target,
        item=item,
        path=path,
        error_class=ERROR_CLASS_DOWNLOAD_ERROR,
        detail=(
            "stored copy not removed"
            if purge_failed
            else f"sensitivity label not read: {reading.outcome.value} {reading.status or ''} {reading.code}".strip()
        ),
    )


async def _read(transport: Any, target: Any, item_id: str, stats: Any) -> Reading:
    try:
        return await read_labels(
            transport.auth, target.drive_id, item_id, stats=stats, limiter=getattr(transport, "limiter", None)
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("sharepoint label read failed: %s", type(exc).__name__)
        return Reading(LabelOutcome.ERROR, None, "read_exception", (), 0)


async def screen(
    item: Dict[str, Any],
    target: Any,
    ctx: Any,
    transport: Any,
    ingestor: Any,
    pool: Any,
    stats: Any,
    state: Dict[str, Any],
) -> bool:
    from connectors.sharepoint import crawler

    settings = label_filter_settings()
    if not settings.applies_to(ctx.connection_id):
        return False
    if settings.max_reads_per_run and stats.label_reads >= settings.max_reads_per_run:
        return False
    stats.add(label_reads=1)
    item_id = str(item["id"])
    reading = await _read(transport, target, item_id, stats)
    decision = decide(settings, reading)
    purged, purge_failed = (
        await _purge(item_id, target.drive_id, ctx, ingestor, pool, state) if decision in PURGES else (False, False)
    )
    if decision is LabelDecision.SKIP_UNREAD or purge_failed:
        _queue_retry(item, target, stats, state, reading, purge_failed)
    row = observation_row(
        item,
        connection_id=ctx.connection_id,
        scope_id=ctx.source_scope_id,
        drive_id=target.drive_id,
        reading=reading,
        decision=decision,
        purged=purged,
    )
    await crawler._run_blocking(pool, _persist, row)
    if decision in (LabelDecision.KEEP, LabelDecision.AUDIT_ONLY):
        return False
    suffix = f".{row['ext']}" if row["ext"] else ""
    _record_skip(stats, item_id=item_id, drive_id=target.drive_id, suffix=suffix, decision=decision)
    return True
