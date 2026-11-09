from __future__ import annotations

import hashlib
import json
import logging
import random
import re
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote, urlparse, urlsplit, urlunsplit
from uuid import uuid4

import httpx

from src.product_events.schema import SCHEMA_VERSION

logger = logging.getLogger(__name__)

AUTH_HEADER_SECRET = "product_events/auth_header"
ENDPOINT_SECRET = "product_events/endpoint_secret"

FLUSH_LEASE_S = 300
BACKOFF_BASE_S = 60
BACKOFF_MAX_S = 3600
PAUSE_AFTER_EXHAUSTED = 5
PAUSED_PROBE_INTERVAL_S = 3600
MAX_BODY_BYTES = 1 << 20
MAX_RESPONSE_BYTES_READ = 8 * 1024
MIN_REDACTED_LENGTH = 4
RETRYABLE_CLIENT_STATUSES = frozenset({401, 403, 408, 429})

INSTANCE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")
_HEADER_VALUE_RE = re.compile(r"(?:[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?)?")

INT_SETTINGS: dict[str, tuple[int, int, int]] = {
    "batch_size": (200, 1, 1000),
    "flush_interval_s": (300, 60, 3600),
    "retention_days": (90, 7, 365),
}

DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "endpoint": "",
    "instance_slug": "",
    "crm_account_id": "",
    "domain_accounts": {},
    "include_person": True,
    **{key: spec[0] for key, spec in INT_SETTINGS.items()},
}

WIRE_COLUMNS = (
    "event_id",
    "occurred_at",
    "recorded_at",
    "instance",
    "crm_account_id",
    "person_id",
    "email_domain",
    "actor_kind",
    "section",
    "event",
    "client_kind",
    "client_name",
    "object_id",
    "agent_slug",
    "tool_name",
    "duration_ms",
    "ok",
    "error_type",
    "trigger",
    "attrs",
    "schema_version",
)


class InvalidHeaders(ValueError):
    def __init__(self, reason: str = "invalid auth header in vault") -> None:
        super().__init__(reason)


def validate_headers(headers: dict[str, str]) -> None:
    for key, value in headers.items():
        if not _HEADER_NAME_RE.match(key) or CONTROL_CHARS_RE.search(key):
            raise InvalidHeaders()
        if not isinstance(value, str) or not _HEADER_VALUE_RE.fullmatch(value):
            raise InvalidHeaders()


def parse_header_line(value: str) -> dict[str, str]:
    line = value.strip() if isinstance(value, str) else ""
    if not line or "\n" in line or "\r" in line:
        raise InvalidHeaders()
    name, separator, header_value = line.partition(":")
    name, header_value = name.strip(), header_value.strip()
    if not separator or not name or not header_value:
        raise InvalidHeaders()
    headers = {name: header_value}
    validate_headers(headers)
    return headers


def post_json(url: str, headers: dict[str, str], payload: Any) -> tuple[int, bytes]:
    from app.chat.webhook_delivery import _delivery_timeout_s, _host_header, _pinned_url, validate_and_resolve

    validate_headers(headers)

    pinned_ip = validate_and_resolve(url)
    parsed = urlparse(url)
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request_headers = {"Host": _host_header(parsed), "Content-Type": "application/json"}
    for key, value in headers.items():
        if key.lower() in ("host", "content-type"):
            continue
        request_headers[key] = value
    target_url = _pinned_url(url, pinned_ip)
    timeout_s = _delivery_timeout_s()
    deadline = time.monotonic() + timeout_s
    try:
        with (
            httpx.Client(timeout=timeout_s, trust_env=False) as client,
            client.stream(
                "POST",
                target_url,
                content=body,
                headers=request_headers,
                extensions={"sni_hostname": parsed.hostname},
                follow_redirects=False,
            ) as resp,
        ):
            status = resp.status_code
            read = 0
            chunks: list[bytes] = []
            for chunk in resp.iter_bytes():
                chunks.append(chunk)
                read += len(chunk)
                if read >= MAX_RESPONSE_BYTES_READ:
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"response body exceeded the {timeout_s:.1f}s send deadline")
    except (httpx.LocalProtocolError, UnicodeEncodeError):
        raise InvalidHeaders() from None
    return status, b"".join(chunks)[:MAX_RESPONSE_BYTES_READ]


def _use_pg() -> bool:
    from src.repositories import use_pg

    return use_pg()


def _repo() -> Any:
    from src.repositories import product_events_repo

    return product_events_repo()


def _text(key: str) -> str:
    from app.instance_config import get_value

    return str(get_value("product_events", key, default="") or "").strip()


def _bounded(raw: Any, default: int, low: int, high: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def _utc(moment: datetime) -> datetime:
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _iso(value: Any) -> Any:
    if not isinstance(value, datetime):
        return value
    return _utc(value).astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def settings() -> dict[str, Any]:
    from app.instance_config import coerce_flag_value, get_value
    from src.product_events import emit

    by_domain = get_value("product_events", "domain_accounts", default={})
    domain_accounts = (
        {
            str(domain).strip().lower(): str(account).strip()
            for domain, account in by_domain.items()
            if str(domain).strip() and str(account).strip()
        }
        if isinstance(by_domain, Mapping)
        else {}
    )
    out: dict[str, Any] = {
        "enabled": emit.enabled(),
        "endpoint": _text("endpoint"),
        "instance_slug": _text("instance_slug").lower(),
        "crm_account_id": _text("crm_account_id"),
        "domain_accounts": domain_accounts,
        "include_person": coerce_flag_value(
            get_value("product_events", "include_person", default=None), DEFAULTS["include_person"]
        ),
    }
    for key, (default, low, high) in INT_SETTINGS.items():
        out[key] = _bounded(get_value("product_events", key, default=default), default, low, high)
    return out


def _setting(cfg: Mapping[str, Any], key: str) -> Any:
    return cfg[key] if key in cfg else DEFAULTS[key]


def _instance(cfg: Mapping[str, Any]) -> str:
    from src.product_events import emit

    return str(_setting(cfg, "instance_slug") or "") or emit.instance_slug()


def instance_slug_configured() -> bool:
    if _setting(settings(), "instance_slug"):
        return True
    from app.auth.public_url import pinned_public_base_url

    host = urlparse(pinned_public_base_url() or "").hostname
    return bool(host) and host != "localhost"


def _scrub(text: str, secrets: Sequence[str]) -> str:
    for secret in secrets:
        if len(secret) >= MIN_REDACTED_LENGTH:
            text = text.replace(secret, "[redacted]")
    return text


def _resolve() -> tuple[str, dict[str, str], list[str]] | None:
    from src.repositories import system_secrets_repo

    cfg = settings()
    endpoint = str(_setting(cfg, "endpoint") or "")
    if not endpoint:
        return None
    vault = system_secrets_repo()
    url = endpoint
    redact: list[str] = []
    secret = vault.get(ENDPOINT_SECRET)
    if secret:
        encoded = quote(secret, safe="")
        parts = urlsplit(endpoint)
        url = urlunsplit(parts._replace(path=parts.path.rstrip("/") + "/" + encoded))
        redact += [secret, encoded]
    headers: dict[str, str] = {}
    line = vault.get(AUTH_HEADER_SECRET)
    if line:
        headers.update(parse_header_line(line))
        redact += list(headers.values())
    headers["X-Agnes-Instance"] = _instance(cfg)
    headers["X-Agnes-Schema-Version"] = str(SCHEMA_VERSION)
    validate_headers(headers)
    return url, headers, redact


def resolve_endpoint() -> tuple[str, dict[str, str]] | None:
    resolved = _resolve()
    return None if resolved is None else (resolved[0], resolved[1])


def wire_row(row: Mapping[str, Any], *, include_person: bool) -> dict[str, Any]:
    wire = {column: row.get(column) for column in WIRE_COLUMNS}
    wire["occurred_at"] = _iso(wire["occurred_at"])
    wire["recorded_at"] = _iso(wire["recorded_at"])
    attrs = row.get("attrs")
    wire["attrs"] = dict(attrs) if isinstance(attrs, Mapping) else {}
    wire["schema_version"] = int(wire["schema_version"] or SCHEMA_VERSION)
    if not include_person:
        wire["person_id"] = None
        wire["email_domain"] = None
        if str(wire["event"] or "").startswith("user."):
            wire["object_id"] = None
        if "driven_by" in wire["attrs"]:
            wire["attrs"]["driven_by"] = None
    return wire


def split_batch(rows: list[dict[str, Any]], max_bytes: int = MAX_BODY_BYTES) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    size = 2
    for row in rows:
        row_size = len(json.dumps(row, separators=(",", ":")).encode("utf-8")) + 1
        if current and size + row_size > max_bytes:
            batches.append(current)
            current, size = [], 2
        current.append(row)
        size += row_size
    if current:
        batches.append(current)
    return batches


def backoff_seconds(attempts: int, rand: float) -> float:
    return min(BACKOFF_MAX_S, BACKOFF_BASE_S * 2 ** max(0, attempts)) * (0.5 + rand / 2)


def send_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    started = time.monotonic()

    def answer(status_code: int | None, ok: bool, error: str | None) -> dict[str, Any]:
        return {
            "status_code": status_code,
            "ok": ok,
            "error": error,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    redact: list[str] = []
    try:
        resolved = _resolve()
        if resolved is None:
            return answer(None, False, "product_events endpoint not configured")
        url, headers, redact = resolved
        if not instance_slug_configured():
            return answer(None, False, "instance_slug missing")
        status_code, _ = post_json(url, headers, rows)
    except InvalidHeaders as exc:
        return answer(None, False, str(exc))
    except ValueError as exc:
        return answer(None, False, _scrub(f"endpoint refused: {exc}", redact))
    except Exception as exc:  # noqa: BLE001
        return answer(None, False, _scrub(str(exc) or type(exc).__name__, redact))
    ok = 200 <= status_code < 300
    return answer(status_code, ok, None if ok else f"the receiver answered HTTP {status_code}")


def send_test() -> dict[str, Any]:
    from src.product_events import emit

    now = datetime.now(UTC)
    instance = _instance(settings())
    material = f"{instance}\x1fproduct.test\x1f{uuid4().hex}"
    row = {
        "event_id": hashlib.sha256(material.encode("utf-8")).hexdigest()[:32],
        "occurred_at": now,
        "recorded_at": now,
        "instance": instance,
        "crm_account_id": emit.crm_account_for(None),
        "actor_kind": "system",
        "section": "system",
        "event": "product.test",
        "client_kind": "system",
        "attrs": {},
        "schema_version": SCHEMA_VERSION,
    }
    return send_rows([wire_row(row, include_person=False)])


def mark_live(now: datetime | None = None) -> None:
    try:
        if _use_pg():
            _repo().set_state(live_since=now or datetime.now(UTC))
    except Exception:
        logger.warning("product events: could not record the go-live time", exc_info=True)


def resume() -> None:
    try:
        if _use_pg():
            _repo().set_state(paused=False, consecutive_exhausted_batches=0)
    except Exception:
        logger.warning("product events: could not resume the flush", exc_info=True)


def flush(*, now: datetime | None = None, rand: Any = random.random) -> dict[str, Any]:
    from src.audit_helpers import log_safe
    from src.product_events import emit

    if not emit.enabled():
        return {"status": "skipped", "reason": "disabled" if _use_pg() else "requires_postgres_backend"}
    repo = _repo()
    now = now or datetime.now(UTC)
    state = repo.state()
    if state.get("live_since") is None:
        mark_live(now)
    if not instance_slug_configured():
        return {"status": "skipped", "reason": "instance_slug_missing"}
    cfg = settings()
    has_endpoint = bool(_setting(cfg, "endpoint"))
    if not has_endpoint:
        return {"status": "skipped", "reason": "endpoint_not_configured"}
    repo.set_state(last_flush_at=now)
    if state.get("paused") and not (
        repo.has_due(now=now) and repo.claim_probe(now=now, interval_s=PAUSED_PROBE_INTERVAL_S)
    ):
        return {"status": "skipped", "reason": "paused"}
    claimed = repo.claim(limit=int(_setting(cfg, "batch_size")), now=now, lease_s=FLUSH_LEASE_S)
    claimed_until = now + timedelta(seconds=FLUSH_LEASE_S)
    by_id = {row["event_id"]: row for row in claimed}
    sent = deferred = dropped = 0
    failed = paused = False
    for group in split_batch([wire_row(row, include_person=True) for row in claimed]):
        ids = [wire["event_id"] for wire in group]
        include_person = bool(_setting(settings(), "include_person"))
        result = send_rows([wire_row(by_id[event_id], include_person=include_person) for event_id in ids])
        status_code = result.get("status_code")
        if result["ok"]:
            repo.mark_sent(ids, lease=claimed_until)
            repo.set_state(last_success_at=now, clear_error=True, consecutive_exhausted_batches=0, paused=False)
            sent += len(ids)
            continue
        if isinstance(status_code, int) and 400 <= status_code < 500 and status_code not in RETRYABLE_CLIENT_STATUSES:
            error = f"receiver answered HTTP {status_code}"
            repo.drop(ids, error=error, lease=claimed_until)
            repo.record_rejected(count=len(ids), error=error)
            log_safe(
                user_id=None,
                action="product_events.rejected",
                resource="product_events",
                params={"count": len(ids), "status_code": status_code},
                client_kind="scheduler",
            )
            dropped += len(ids)
            continue
        error = str(result.get("error") or "delivery failed")
        attempts = max(int(by_id[event_id].get("attempts") or 0) for event_id in ids)
        repo.defer(
            ids, error=error, next_at=now + timedelta(seconds=backoff_seconds(attempts, rand())), lease=claimed_until
        )
        stored = repo.record_failure(error=error, pause_after=PAUSE_AFTER_EXHAUSTED)
        deferred += len(ids)
        paused = bool(stored.get("paused"))
        failed = True
        break
    if sent or dropped:
        log_safe(
            user_id=None,
            action="product_events.flush",
            resource="product_events",
            params={"sent": sent, "deferred": deferred, "dropped": dropped},
            client_kind="scheduler",
        )
    return {
        "status": "failed" if failed else "ok",
        "sent": sent,
        "deferred": deferred,
        "dropped": dropped,
        "paused": paused,
    }


def prune(*, now: datetime | None = None) -> dict[str, Any]:
    from src.audit_helpers import log_safe

    if not _use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    now = now or datetime.now(UTC)
    retention_days = int(_setting(settings(), "retention_days"))
    cutoff = now - timedelta(days=retention_days)
    pruned = _repo().prune(before=cutoff)
    pruned["client_names"] = _repo().prune_client_names(before=cutoff)
    if pruned["unsent"] > 0:
        log_safe(
            user_id=None,
            action="product_events.dropped",
            resource="product_events",
            params={"count": pruned["unsent"]},
            client_kind="scheduler",
        )
    return {"status": "ok", **pruned}


def delivery_status(
    state: Mapping[str, Any], backlog: Mapping[str, Any], flush_interval_s: int, now: datetime
) -> tuple[str, str | None]:
    if not instance_slug_configured():
        return "stalled", "instance_slug_missing"
    oldest = backlog.get("oldest_pending_at")
    if oldest is not None and not _setting(settings(), "endpoint"):
        from src.ops_export import product_events as ops_export_events

        reason = ops_export_events.undelivered_reason(_utc(oldest), _utc(now))
        return ("stalled", reason) if reason else ("ok", None)
    if oldest is not None:
        oldest = _utc(oldest)
        if oldest < _utc(now) - timedelta(seconds=2 * flush_interval_s):
            last_flush = state.get("last_flush_at")
            if last_flush is None or _utc(last_flush) < oldest:
                return "stalled", "no_worker"
    return "ok", None
