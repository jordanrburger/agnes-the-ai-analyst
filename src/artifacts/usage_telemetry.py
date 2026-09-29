"""Workspace usage telemetry (OTLP/HTTP logs) — spec §2.

Shared between the admin "Send test" endpoint (Task 4) and the emit/flush
pipeline (Task 5): :func:`build_otlp_payload` turns a list of internal
records into the stable OTLP 1.x JSON encoding
(``ExportLogsServiceRequest``: ``resourceLogs``/``scopeLogs``/
``logRecords``, typed ``AnyValue`` attributes), and :func:`send_batch` POSTs
one such payload to the admin-configured endpoint.

``send_batch`` reuses the exact SSRF hardening
``app.chat.webhook_delivery`` already proved out for artifact change
webhooks (module docstring there, C10/C11): resolve-and-pin the hostname to
a concrete public IP (never hand the hostname to the HTTP client's own
resolver), connect to that pinned IP with the TLS SNI/``Host`` header still
set to the original hostname, and never follow a redirect. It differs from
a webhook delivery in one way — the auth is a caller-supplied header dict
(the vault's ``artifacts/usage_telemetry_headers``, ``k1=v1,k2=v2`` form),
not an Agnes-minted HMAC signature — so it builds its own request rather
than calling ``post_signed_once``. The send timeout is
``app.chat.webhook_delivery._delivery_timeout_s()`` (``AGNES_WEBHOOK_
DELIVERY_TIMEOUT_S``, same knob every webhook delivery already reads) —
there is no separate usage-telemetry timeout setting.

**Header-value safety (no secret leak).** A vault header value the admin
pastes in can legally contain almost anything, including characters that
have no business in an HTTP header (CR, LF, NUL, ...) — e.g. a copy-paste
that kept a percent-encoded ``%0D%0A``, which
``src.observability.otel.parse_otlp_headers`` faithfully decodes back to a
real CRLF. Handed to an HTTP client as-is, that becomes a CRLF-injection
attempt AND, worse, the client's OWN validation error (h11/httpx raise
``LocalProtocolError`` quoting the offending header) then contains the
secret value verbatim — which this module would otherwise return from
``send_batch`` and the admin API would put in ``/test``'s response,
``/status``'s ``last_error``, and the admin page. Two independent guards
close this: :func:`validate_headers` rejects a non-token key or a
control-character key/value BEFORE anything is stored (the PUT endpoint
calls it) and AGAIN immediately before every send (:func:`_post_otlp`), and
:func:`send_batch` never lets a transport-layer exception's own message
(which could still quote header text on some other malformed-header path
the pre-check didn't anticipate) reach its caller — it is replaced with the
fixed string ``"invalid auth header in vault"``.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import urlparse
from uuid import NAMESPACE_URL, uuid4, uuid5

import httpx

logger = logging.getLogger(__name__)

#: Cap on how much of the collector's response body we read. The body is
#: only ever parsed for an OTLP ``partialSuccess`` (see
#: :func:`parse_partial_success`), which is small; anything larger is
#: truncated and then simply fails to parse as JSON.
_MAX_RESPONSE_BYTES_READ = 8 * 1024

#: Longest collector ``errorMessage`` kept in the telemetry state.
MAX_REJECTION_MESSAGE_CHARS = 300

#: The vault row auth headers for a send are read from.
VAULT_HEADERS_KEY = "artifacts/usage_telemetry_headers"

#: RFC 7230 `token` — the grammar an HTTP header *name* must match.
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")

#: C0 controls (incl. CR/LF/NUL) plus DEL — never legal in a header name or
#: value; a value containing these is exactly the CRLF-injection /
#: error-message-echoes-the-secret shape this module guards against.
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

#: Printable ASCII with no leading or trailing space. An HTTP client that
#: refuses a value quotes it in its own error (``requests`` does for a leading
#: space, e.g. a pasted ``%20Bearer ...``), and the OTLP SDK logs that error.
_HEADER_VALUE_RE = re.compile(r"(?:[\x21-\x7e](?:[\x20-\x7e]*[\x21-\x7e])?)?")


class InvalidHeaders(ValueError):
    """A header name/value failed :func:`validate_headers`.

    The message is ALWAYS the fixed, generic text below — never the
    checked key or value — so this exception is safe to surface directly
    in an API response or an audit/log line.
    """

    def __init__(self, reason: str = "invalid auth header in vault") -> None:
        super().__init__(reason)


def validate_headers(headers: dict[str, str]) -> None:
    """Raise :class:`InvalidHeaders` when any header name is not an HTTP
    token or any value is not printable ASCII without leading or trailing
    space. Never echoes the checked key or value — see the module docstring."""
    for key, value in headers.items():
        if not _HEADER_NAME_RE.match(key) or _CONTROL_CHARS_RE.search(key):
            raise InvalidHeaders()
        if not isinstance(value, str) or not _HEADER_VALUE_RE.fullmatch(value):
            raise InvalidHeaders()


# ---------------------------------------------------------------------------
# OTLP payload
# ---------------------------------------------------------------------------


#: OTLP `SeverityNumber` for `SEVERITY_NUMBER_INFO` — every record this
#: module emits is informational (usage telemetry, not an error channel),
#: so this is a constant rather than a per-record parameter.
_SEVERITY_NUMBER_INFO = 9


def _any_value(value: Any) -> dict[str, Any]:
    """One OTLP ``AnyValue`` for a Python scalar/list. ``bool`` is checked
    before ``int`` — ``isinstance(True, int)`` is ``True`` in Python, so a
    bare ``isinstance(value, int)`` first would encode every boolean as
    ``intValue``."""
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        # OTLP JSON encodes int64 fields as strings (they don't fit a JS
        # number losslessly) — the stable JSON mapping, not a choice here.
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, (list, tuple)):
        return {"arrayValue": {"values": [_any_value(v) for v in value]}}
    return {"stringValue": "" if value is None else str(value)}


def _attributes(attrs: dict[str, Any] | None) -> list[dict[str, Any]]:
    """``{key: value}`` -> OTLP's ``[{key, value: AnyValue}]`` list, in
    insertion order, dropping ``None`` values entirely (an absent attribute,
    not a null one — the golden shape has no null-valued entries)."""
    if not attrs:
        return []
    return [{"key": key, "value": _any_value(value)} for key, value in attrs.items() if value is not None]


#: The Unix epoch, timezone-aware — the fixed point :func:`_nano` measures
#: every timestamp from using exact integer arithmetic (see there for why).
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def _nano(ts: datetime) -> str:
    """A ``datetime`` as OTLP's ``timeUnixNano`` — a decimal STRING (int64
    doesn't fit a JS number losslessly, same reasoning as ``intValue``
    above).

    Computed with exact integer arithmetic on ``timedelta``'s
    ``days``/``seconds``/``microseconds`` fields (all exact integers),
    never ``datetime.timestamp()`` — that returns a ``float``, and
    multiplying it by ``1_000_000_000`` can lose or fabricate low-order
    digits of a timestamp that is otherwise exact to the microsecond.
    """
    aware = ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)
    delta = aware - _EPOCH
    micros = delta.days * 86_400_000_000 + delta.seconds * 1_000_000 + delta.microseconds
    return str(micros * 1000)


def build_otlp_payload(records: list[dict[str, Any]], resource: dict[str, Any]) -> dict[str, Any]:
    """One ``ExportLogsServiceRequest`` (OTLP 1.x JSON, logs signal) for
    ``records`` under one shared ``resource`` (``service.name=agnes`` plus
    whatever else the caller passes — ``service.version``,
    ``deployment.environment``, ``agnes.instance`` per spec §2 Records).

    Each entry of ``records`` is a dict with:

    - ``timestamp`` (``datetime``, required) — becomes ``timeUnixNano``;
    - ``observed_timestamp`` (``datetime``, optional, defaults to
      ``timestamp``) — becomes ``observedTimeUnixNano``;
    - ``body`` (``str``, required) — the short human-readable summary;
    - ``severity_text`` (``str``, optional, defaults to ``"INFO"``);
    - ``attributes`` (``dict``, optional) — ``event.name``,
      ``agnes.artifact.id``, etc. per spec §2 Records.

    Every record's severity is informational (``severityText: "INFO"``,
    ``severityNumber: 9`` — OTLP's `SEVERITY_NUMBER_INFO`); this is a
    usage-telemetry channel, not an error-reporting one.

    A single scope (``agnes.artifacts.usage_telemetry``) carries every log
    record — the spec draws no distinction between event kinds at the scope
    level, only via each record's ``event.name`` attribute.
    """
    log_records = []
    for record in records:
        timestamp = record["timestamp"]
        observed = record.get("observed_timestamp", timestamp)
        log_records.append(
            {
                "timeUnixNano": _nano(timestamp),
                "observedTimeUnixNano": _nano(observed),
                "severityText": record.get("severity_text") or "INFO",
                "severityNumber": _SEVERITY_NUMBER_INFO,
                "body": {"stringValue": record["body"]},
                "attributes": _attributes(record.get("attributes")),
            }
        )
    return {
        "resourceLogs": [
            {
                "resource": {"attributes": _attributes(resource)},
                "scopeLogs": [
                    {
                        "scope": {"name": "agnes.artifacts.usage_telemetry"},
                        "logRecords": log_records,
                    }
                ],
            }
        ]
    }


# ---------------------------------------------------------------------------
# Delivery
# ---------------------------------------------------------------------------


def _vault_headers() -> dict[str, str]:
    """Auth headers from the vault row (never returned or logged in clear).
    Absent/unset resolves to no extra headers — a receiver that needs none
    (an internal collector on a private network with no auth) is a valid
    configuration, not an error. Validated here too (not just at write
    time in the admin PUT endpoint): a row written before this check
    existed, or written directly against the vault, must not reach a send
    unchecked."""
    from src.observability.otel import parse_otlp_headers
    from src.repositories import system_secrets_repo

    raw = system_secrets_repo().get(VAULT_HEADERS_KEY)
    if not raw:
        return {}
    headers = parse_otlp_headers(raw)
    validate_headers(headers)
    return headers


def _resolve_send_target() -> tuple[str, dict[str, str]] | None:
    """``(endpoint, headers)`` for the admin-configured OTLP endpoint, or
    ``None`` when none is configured — read fresh on every call (like every
    other runtime-editable setting, docs/CONFIGURATION.md → "Adding a
    configuration value or secret"), never cached, so a config save or vault rotation reaches the very
    next send."""
    from app.instance_config import artifacts_config

    cfg = artifacts_config()
    telemetry = cfg.get("usage_telemetry") or {}
    endpoint = str(telemetry.get("endpoint") or "").strip()
    if not endpoint:
        return None
    return endpoint, _vault_headers()


def send_batch(payload: dict[str, Any]) -> dict[str, Any]:
    """POST one OTLP payload to the configured endpoint. Returns
    ``{status_code, ok, error, duration_ms}`` — a refused/unreachable/erroring
    receiver is part of the answer, never an exception the caller must catch
    (mirrors ``ArtifactsService.send_test_webhook``'s contract).

    Deliberately does NOT check ``usage_telemetry.enabled`` — the admin
    "Send test" button must work while an admin is still setting the feature
    up, before flipping it on. The scheduled flush (Task 5) is the caller
    that gates on ``enabled``.

    ``error`` is NEVER the raw text of an invalid-header exception — see
    the module docstring's header-value-safety note. ``InvalidHeaders`` is
    caught before the generic ``ValueError`` branch below specifically so
    its already-fixed message is used as-is, never wrapped in the
    "endpoint refused: …" phrasing that branch uses for a bad URL.
    ``_resolve_send_target()`` (which re-validates a vault row that could
    have been written before this check existed) is INSIDE the same
    ``try`` for exactly that reason — it can itself raise
    ``InvalidHeaders``.
    """
    started = time.monotonic()
    try:
        target = _resolve_send_target()
        if target is None:
            return {
                "status_code": None,
                "ok": False,
                "error": "usage_telemetry endpoint not configured",
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
        endpoint, headers = target
        status_code, body = _post_otlp(endpoint, headers, payload)
    except InvalidHeaders as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        return {"status_code": None, "ok": False, "error": str(exc), "duration_ms": duration_ms}
    except ValueError as exc:
        duration_ms = int((time.monotonic() - started) * 1000)
        return {"status_code": None, "ok": False, "error": f"endpoint refused: {exc}", "duration_ms": duration_ms}
    except Exception as exc:  # noqa: BLE001 — the receiver failing IS the answer, never a 500
        duration_ms = int((time.monotonic() - started) * 1000)
        return {"status_code": None, "ok": False, "error": str(exc) or type(exc).__name__, "duration_ms": duration_ms}
    duration_ms = int((time.monotonic() - started) * 1000)
    ok = 200 <= status_code < 300
    error = None if ok else f"the receiver answered HTTP {status_code}"
    result: dict[str, Any] = {"status_code": status_code, "ok": ok, "error": error, "duration_ms": duration_ms}
    if ok:
        # OTLP partial success: the request was accepted but some records
        # were not. Still ``ok`` (the OTLP spec says rejected records MUST
        # NOT be retried) but reported, so the admin can see why.
        rejected, message = parse_partial_success(body)
        if rejected:
            result["rejected_records"] = rejected
            result["rejection_error"] = _rejection_error(rejected, message, headers)
    return result


def parse_partial_success(body: bytes) -> tuple[int, str | None]:
    """``(rejected_log_records, error_message)`` from an OTLP/HTTP 2xx
    response body. An empty, non-JSON or unexpected body is ``(0, None)``;
    a collector need not send one. OTLP/JSON encodes the int64 count as a
    string; a plain number is accepted too."""
    try:
        doc = json.loads(body.decode("utf-8")) if body else None
    except (UnicodeDecodeError, ValueError):
        return 0, None
    partial = doc.get("partialSuccess") if isinstance(doc, dict) else None
    if not isinstance(partial, dict):
        return 0, None
    try:
        rejected = int(partial.get("rejectedLogRecords") or 0)
    except (TypeError, ValueError):
        return 0, None
    if rejected <= 0:
        return 0, None
    message = partial.get("errorMessage")
    return rejected, (str(message) if message else None)


def _rejection_error(rejected: int, message: str | None, headers: dict[str, str]) -> str:
    """The fixed-prefix, bounded ``last_error`` text for a partial success.
    The collector's message is untrusted: control characters are removed,
    any configured header value it echoes is scrubbed (auth header material
    is never stored), and it is truncated."""
    text = f"the collector rejected {rejected} record(s)"
    if not message:
        return text
    clean = _CONTROL_CHARS_RE.sub(" ", message)
    for value in headers.values():
        if len(value) >= 4:
            clean = clean.replace(value, "[redacted]")
    if len(clean) > MAX_REJECTION_MESSAGE_CHARS:
        clean = clean[:MAX_REJECTION_MESSAGE_CHARS] + "…"
    return f"{text}: {clean}"


def _post_otlp(url: str, headers: dict[str, str], payload: dict[str, Any]) -> tuple[int, bytes]:
    """Resolve-and-pin ``url`` (module docstring C10 — see
    ``app.chat.webhook_delivery``) and POST ``payload`` with ``headers``
    added on top of ``Content-Type``/``Host``. No redirects, a bounded
    response read, the timeout ``app.chat.webhook_delivery._delivery_
    timeout_s()`` resolves (no separate usage-telemetry timeout setting).
    Returns ``(status_code, body_prefix)``: at most
    :data:`_MAX_RESPONSE_BYTES_READ` bytes of the body.
    Raises ``ValueError`` when the URL is refused (bad scheme,
    private/forbidden address); raises :class:`InvalidHeaders` (never the
    library's own exception text — see module docstring) when ``headers``
    is unsafe to send, either because :func:`validate_headers` catches it
    up front or because the underlying HTTP client refuses to build the
    request over it (``httpx.LocalProtocolError``/``UnicodeEncodeError``,
    the two shapes h11's own header validation raises through httpx); lets
    any other transport error propagate to the caller.
    """
    from app.chat.webhook_delivery import _delivery_timeout_s, _host_header, _pinned_url, validate_and_resolve

    # Re-validate immediately before use — see module docstring. A row
    # written before this check existed, or a defect elsewhere, must not
    # reach the HTTP client with unsafe header text.
    validate_headers(headers)

    pinned_ip = validate_and_resolve(url)
    parsed = urlparse(url)
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    request_headers = {"Host": _host_header(parsed), "Content-Type": "application/json"}
    # Vault headers are applied AFTER the fixed ones so an operator cannot
    # accidentally clobber Host/Content-Type via a header they configure.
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
                if read >= _MAX_RESPONSE_BYTES_READ:
                    break
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"usage-telemetry response body exceeded the {timeout_s:.1f}s send deadline")
    except (httpx.LocalProtocolError, UnicodeEncodeError):
        # h11/httpx's own header validation rejected something
        # `validate_headers` above did not anticipate. Their exception text
        # quotes the offending header verbatim — never let it propagate.
        raise InvalidHeaders() from None
    return status, b"".join(chunks)[:_MAX_RESPONSE_BYTES_READ]


# ---------------------------------------------------------------------------
# Emission (Task 5) — spec §2 "Records" + "Pipeline"
# ---------------------------------------------------------------------------

EVENT_READ = "agnes.artifact.read"
EVENT_VERSION = "agnes.artifact.version"
EVENT_COMMENT = "agnes.artifact.comment"
EVENT_SHARING = "agnes.artifact.sharing"
EVENT_LIFECYCLE = "agnes.artifact.lifecycle"
EVENT_DATA_REFRESH = "agnes.artifact.data_refresh"
EVENT_DAILY = "agnes.artifact.usage.daily"

#: The short human-readable ``body`` each record carries (spec §2 Records).
_BODIES: dict[str, str] = {
    EVENT_READ: "artifact opened",
    EVENT_VERSION: "artifact version changed",
    EVENT_COMMENT: "artifact comment activity",
    EVENT_SHARING: "artifact sharing changed",
    EVENT_LIFECYCLE: "artifact lifecycle changed",
    EVENT_DATA_REFRESH: "artifact live data refreshed",
    EVENT_DAILY: "artifact daily usage",
}

#: Events the daily summary counts from the outbox, with the action (if any)
#: that makes one count. While the live event stream is off
#: (``events: false``) these are still recorded — already marked sent, never
#: delivered on their own — because the daily summary stays on and counts
#: only the outbox (each event carries the data mode it happened under,
#: which the summary groups by). Every other event is simply not written.
_DAILY_SOURCE_EVENTS: dict[str, tuple[str, frozenset[str]] | None] = {
    EVENT_READ: None,
    EVENT_DATA_REFRESH: None,
    EVENT_COMMENT: ("agnes.comment.action", frozenset({"create", "reply"})),
    EVENT_VERSION: ("agnes.version.action", frozenset({"publish"})),
}


def _counts_toward_daily(event_name: str, attributes: dict[str, Any] | None) -> bool:
    if event_name not in _DAILY_SOURCE_EVENTS:
        return False
    rule = _DAILY_SOURCE_EVENTS[event_name]
    if rule is None:
        return True
    key, actions = rule
    return str((attributes or {}).get(key)) in actions


#: Same window as readership (``src.artifacts.service.READ_WINDOW_SECONDS``),
#: applied to every artifact while telemetry is on, whatever its
#: ``readership_enabled``.
READ_DEDUPE_SECONDS = 900

#: The reader key every anonymous read of one artifact shares. A public-link
#: visitor has no identity, and none is invented for them (no IP, no cookie,
#: no hash of either): all anonymous opens of an artifact inside one window
#: collapse onto this key — exactly how ``artifact_reads`` counts them — so
#: ``anonymous_opens`` counts anonymous 15-minute windows, not people.
ANONYMOUS_READER_KEY = "anon"

#: Internal attributes (reader key, reader id) live under a ``_`` prefix in
#: the outbox and are stripped before a record leaves the instance.
_INTERNAL_PREFIX = "_"

#: Attributes that identify a person. Added at emit time only while
#: ``include_identity`` is on, and removed again at SEND time when it has been
#: turned off since — a record queued before the switch never leaves with them.
_IDENTITY_PREFIX = "user."
_IDENTITY_KEYS = frozenset({"agnes.usage.users", "agnes.sharing.added_user_emails"})


def _is_identity_key(key: str) -> bool:
    return key.startswith(_IDENTITY_PREFIX) or key in _IDENTITY_KEYS


def _telemetry_config() -> dict[str, Any]:
    """``artifacts.usage_telemetry`` — read fresh on every call."""
    from app.instance_config import artifacts_config

    return dict(artifacts_config().get("usage_telemetry") or {})


def _repo() -> Any:
    from src.repositories import artifacts_repo

    return artifacts_repo()


def _use_pg() -> bool:
    from src.repositories import use_pg

    return use_pg()


def _lookup_user(user_id: str) -> dict | None:
    from src.repositories import users_repo

    return users_repo().get_by_id(user_id)


def in_scope(scope: str | None, data_mode: str | None) -> bool:
    """The scope filter (spec §2), against the artifact's ``data_mode`` at
    event time: ``live`` = ``shared``/``viewer``, ``static`` = ``none``."""
    live = (data_mode or "none") != "none"
    if scope == "live":
        return live
    if scope == "static":
        return not live
    return True


def _actor_user_id(actor: Any) -> str | None:
    """The signed-in account behind ``actor`` (a person, or the person an
    agent/co-session/data-app principal acts for), or ``None``."""
    if actor is None:
        return None
    try:
        from app.artifacts.access import human_id

        if isinstance(actor, dict):
            uid = actor.get("id") or actor.get("user_id")
            return str(uid) if uid else None
        return human_id(actor) or None
    except Exception:
        return None


def is_human(actor: Any) -> bool:
    """A signed-in person acting as themself — not an agent, co-session or
    data-app viewer principal (``ArtifactsService._restricted``'s rule)."""
    from app.auth.session_principal import PRINCIPAL_TYPES

    if actor is None or isinstance(actor, PRINCIPAL_TYPES):
        return False
    if isinstance(actor, dict) and actor.get("principal") is not None:
        return False
    return _actor_user_id(actor) is not None


def _identity_attributes(user_id: str) -> dict[str, Any]:
    user = _lookup_user(user_id) or {}
    return {"user.id": user_id, "user.email": user.get("email"), "user.full_name": user.get("name")}


def _artifact_row(artifact: Any) -> dict | None:
    if isinstance(artifact, dict):
        return artifact
    return _repo().get(str(artifact))


def emit(
    event_name: str,
    artifact: Any,
    *,
    actor: Any = None,
    attributes: dict[str, Any] | None = None,
    conn: Any = None,
) -> str | None:
    """Queue one usage event for ``artifact`` (a row dict or an id); returns
    the outbox id, or ``None`` when nothing was written.

    A no-op unless telemetry is enabled on the Postgres backend; applies the
    scope filter and the ``events`` toggle; adds ``user.id``/``user.email``/
    ``user.full_name`` only when ``include_identity`` is on AND ``actor`` is
    a signed-in person. A read is deduplicated per ``(artifact, reader)``
    over :data:`READ_DEDUPE_SECONDS` BEFORE any identity lookup; its kind is
    ``user`` (a person), ``agent`` (an agent / co-session / data-app
    principal — it resolves to a person, but is neither that person nor a
    unique reader, so it carries no ``_user`` and no identity) or
    ``anonymous`` (never any identity).

    With ``conn`` the event is written in the caller's transaction, under a
    SAVEPOINT, so it commits or rolls back with the triggering write while
    its own failure cannot abort it. Never raises: a hook must not break
    the request it rides on.
    """
    try:
        cfg = _telemetry_config()
        if not cfg.get("enabled") or not _use_pg():
            return None
        record_only = not cfg.get("events", True)
        if record_only and not _counts_toward_daily(event_name, attributes):
            return None
        row = _artifact_row(artifact)
        if row is None:
            return None
        data_mode = str(row.get("data_mode") or "none")
        if not in_scope(cfg.get("scope"), data_mode):
            return None
        attrs: dict[str, Any] = {
            "event.name": event_name,
            "agnes.event.id": str(uuid4()),
            "agnes.artifact.id": str(row["id"]),
            "agnes.artifact.data_mode": data_mode,
            "agnes.artifact.live_data": data_mode != "none",
            "agnes.artifact.status": row.get("status"),
        }
        attrs.update({k: v for k, v in (attributes or {}).items() if v is not None})
        user_id = _actor_user_id(actor)
        human = user_id is not None and is_human(actor)
        identity = bool(human and cfg.get("include_identity"))
        reader_key = ANONYMOUS_READER_KEY
        if event_name == EVENT_READ:
            if human:
                attrs["agnes.read.kind"], attrs["_user"], reader_key = "user", user_id, f"u:{user_id}"
            elif user_id:
                attrs["agnes.read.kind"], reader_key = "agent", f"p:{user_id}"
            else:
                attrs["agnes.read.kind"] = "anonymous"
        elif identity:
            attrs.update(_identity_attributes(str(user_id)))
        repo = _repo()
        common = {
            "event_name": event_name,
            "artifact_id": str(row["id"]),
            "data_mode": data_mode,
            "occurred_at": datetime.now(UTC),
            "attributes": attrs,
            "record_only": record_only,
        }
        if event_name == EVENT_READ:
            if identity:
                # Resolved only once the dedupe window check passed.
                common["attributes"] = lambda: {**attrs, **_identity_attributes(str(user_id))}
            return repo.append_read_event_deduped(reader_key=reader_key, window_s=READ_DEDUPE_SECONDS, **common)
        if conn is not None:
            with conn.begin_nested():
                return repo.append_usage_event(conn, **common)
        return repo.append_usage_event(None, **common)
    except Exception:
        logger.warning("usage telemetry: could not record %s", event_name, exc_info=True)
        return None


def added_user_emails(user_ids: list[str]) -> list[str]:
    """Emails for ``agnes.sharing.added_user_emails`` (identity on only)."""
    out = []
    for uid in user_ids:
        user = _lookup_user(uid) or {}
        if user.get("email"):
            out.append(str(user["email"]))
    return sorted(out)


def identity_enabled() -> bool:
    try:
        cfg = _telemetry_config()
        return bool(cfg.get("enabled") and cfg.get("include_identity"))
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Delivery pipeline — ``artifacts-usage-telemetry-flush``
# ---------------------------------------------------------------------------

#: Records per OTLP request (spec: at most 100).
FLUSH_BATCH = 100
#: How long an event is retried before it is dropped (spec: 24 h).
RETRY_WINDOW = timedelta(hours=24)
#: Backoff: ``BASE * 2**attempts`` seconds, capped, times a jitter factor in
#: ``[0.5, 1.0)`` so a fleet of instances does not retry in lockstep.
BACKOFF_BASE_S = 60
BACKOFF_MAX_S = 3600
#: Consecutive failed sends (flush ticks whose batch did not go through)
#: before the flush pauses itself.
PAUSE_AFTER_EXHAUSTED = 5
#: While paused, one batch is retried this often; a success resumes delivery.
PAUSED_PROBE_INTERVAL_S = 3600
#: Outbox retention, enforced by the daily job.
RETENTION_DAYS = 30
#: ``last_error`` a dropped event carries.
DROPPED = "dropped after 24 h of failed delivery"
#: ``last_error`` a queued live event carries when the flush takes it out of
#: the queue unsent because ``events`` was turned off after it was queued.
WITHHELD = "not sent: the live event stream is off"
#: How long a flush holds its claim on a batch (well above one send's
#: timeout); a claim whose worker died becomes due again after it.
CLAIM_LEASE_S = 300


def resource_attributes() -> dict[str, Any]:
    """The resource every usage-telemetry payload carries —
    ``service.name``/``service.version``/``deployment.environment`` mirror
    ``src.observability.otel._build_resource`` (same resolvers) so a
    receiver correlates these records with the instance's other OTLP
    exports; ``agnes.instance`` is the operator-facing instance name."""
    from app.instance_config import get_instance_name
    from src.observability.otel import _app_version, _deployment_env

    return {
        "service.name": "agnes",
        "service.version": _app_version(),
        "deployment.environment": _deployment_env(),
        "agnes.instance": get_instance_name(),
    }


def _utc(value: Any) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def record_from_event(event: dict[str, Any], *, observed: datetime, include_identity: bool = True) -> dict[str, Any]:
    """One outbox row -> one :func:`build_otlp_payload` record. Internal
    ``_``-prefixed attributes never leave; with ``include_identity`` off (the
    CURRENT setting, read at send time) neither do the identity attributes a
    record picked up while it was on. ``event.name`` comes first and the rest
    are sorted, so the encoding does not depend on JSONB key order."""
    raw = dict(event.get("attributes") or {})
    name = str(raw.pop("event.name", None) or event["event_name"])
    public = {
        k: v
        for k, v in raw.items()
        if not str(k).startswith(_INTERNAL_PREFIX) and (include_identity or not _is_identity_key(str(k)))
    }
    attrs = {"event.name": name, **dict(sorted(public.items()))}
    return {
        "timestamp": _utc(event["occurred_at"]),
        "observed_timestamp": observed,
        "body": _BODIES.get(name, name),
        "attributes": attrs,
    }


def _strip_identity(payload: dict[str, Any]) -> None:
    """Remove every identity attribute from an already-built OTLP payload,
    in place."""
    for resource_logs in payload.get("resourceLogs") or []:
        for scope_logs in resource_logs.get("scopeLogs") or []:
            for record in scope_logs.get("logRecords") or []:
                record["attributes"] = [
                    a for a in record.get("attributes") or [] if not _is_identity_key(str(a.get("key")))
                ]


def _backoff_seconds(attempts: int, rand: float) -> float:
    return min(BACKOFF_MAX_S, BACKOFF_BASE_S * 2 ** max(0, attempts)) * (0.5 + rand / 2)


def resume() -> None:
    """Un-pause the flush and reset its failed-send count — on an admin
    config save or a passing "Send test". Best-effort."""
    try:
        if _use_pg():
            _repo().set_usage_telemetry_state(paused=False, consecutive_exhausted_batches=0)
    except Exception:
        logger.warning("usage telemetry: could not resume the flush", exc_info=True)


def flush(*, now: datetime | None = None, rand: Any = random.random) -> dict[str, Any]:
    """Send one batch of due events. Returns a summary; never raises for a
    failing receiver.

    The batch is CLAIMED (``claim_usage_events``), so a concurrent flush
    cannot send the same rows. Events older than :data:`RETRY_WINDOW` are
    dropped before sending (``sent_at`` set, ``last_error`` =
    :data:`DROPPED`) — a week-old backlog is not delivered after a resume.
    A failed send defers the batch with exponential backoff and jitter and
    counts one consecutive failure; :data:`PAUSE_AFTER_EXHAUSTED` in a row
    pause the flush — shown on the admin page. A paused flush retries ONE
    batch every :data:`PAUSED_PROBE_INTERVAL_S` and resumes when it goes
    through; a config save or a passing test (:func:`resume`) resumes it at
    once. Any successful send resets the count. Identity attributes are
    stripped at send time when ``include_identity`` is now off. There is no
    admin-alert channel to notify beyond the admin page.
    """
    cfg = _telemetry_config()
    if not cfg.get("enabled"):
        return {"status": "skipped", "reason": "disabled"}
    if not _use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    repo = _repo()
    state = repo.usage_telemetry_state()
    now = now or datetime.now(UTC)
    has_endpoint = bool(str(cfg.get("endpoint") or "").strip())
    # A paused tick with nothing due must not spend the hourly probe: the
    # first event queued after it would otherwise wait up to another hour.
    if state.get("paused") and not (
        has_endpoint
        and repo.has_due_usage_events(now=now)
        and repo.claim_usage_telemetry_probe(now=now, interval_s=PAUSED_PROBE_INTERVAL_S)
    ):
        return {"status": "skipped", "reason": "paused"}
    if not has_endpoint:
        return {"status": "skipped", "reason": "endpoint_not_configured"}
    claimed = repo.claim_usage_events(limit=FLUSH_BATCH, now=now, lease_s=CLAIM_LEASE_S)
    # ``events: false`` must also stop what was queued while it was still on:
    # every individual record is taken out of the queue unsent. The rows stay
    # in the outbox (until the 30-day prune), which is all the daily summary
    # counts from — only its own records are still delivered.
    withheld: list[str] = []
    if not cfg.get("events", True):
        withheld = [e["id"] for e in claimed if e["event_name"] != EVENT_DAILY]
        if withheld:
            repo.drop_usage_events(withheld, error=WITHHELD)
            claimed = [e for e in claimed if e["event_name"] == EVENT_DAILY]
    expired = [e["id"] for e in claimed if _utc(e["occurred_at"]) <= now - RETRY_WINDOW]
    if expired:
        repo.drop_usage_events(expired, error=DROPPED)
    batch = [e for e in claimed if e["id"] not in set(expired)]
    if not batch:
        out: dict[str, Any] = {"status": "ok", "sent": 0}
        if expired:
            out["dropped"] = len(expired)
        if withheld:
            out["withheld"] = len(withheld)
        return out
    identity = bool(cfg.get("include_identity"))
    payload = build_otlp_payload(
        [record_from_event(e, observed=now, include_identity=identity) for e in batch], resource_attributes()
    )
    # Re-read the opt-out immediately before the send: an admin who turns
    # identity off while this batch was being built must win. A request
    # already on the wire cannot be recalled — this closes the window up to
    # the send, not after it.
    if identity and not _telemetry_config().get("include_identity"):
        _strip_identity(payload)
    result = send_batch(payload)
    ids = [e["id"] for e in batch]
    if result["ok"]:
        repo.mark_usage_events_sent(ids)
        rejected = int(result.get("rejected_records") or 0)
        if rejected:
            # OTLP partialSuccess: the batch is delivered and the rejected
            # records are NOT retried (the OTLP spec forbids it; a resend
            # would be rejected again). Count them and keep the collector's
            # reason as ``last_error`` instead of clearing it.
            repo.record_usage_telemetry_rejected(count=rejected, error=str(result.get("rejection_error") or ""))
        repo.set_usage_telemetry_state(
            last_success_at=now, clear_error=not rejected, consecutive_exhausted_batches=0, paused=False
        )
        out = {"status": "ok", "sent": len(ids)}
        if rejected:
            out["rejected"] = rejected
        if expired:
            out["dropped"] = len(expired)
        if withheld:
            out["withheld"] = len(withheld)
        return out
    error = str(result.get("error") or "delivery failed")
    attempts = max(int(e.get("attempts") or 0) for e in batch)
    repo.defer_usage_events(ids, error=error, next_at=now + timedelta(seconds=_backoff_seconds(attempts, rand())))
    # Incremented in SQL, never from the ``state`` read above: a concurrent
    # flush may have failed since, and a read-then-write would lose its count.
    stored = repo.record_usage_telemetry_failure(error=error, pause_after=PAUSE_AFTER_EXHAUSTED)
    paused = bool(stored.get("paused"))
    return {"status": "failed", "deferred": len(ids), "dropped": len(expired), "paused": paused}


# ---------------------------------------------------------------------------
# Daily summary — ``artifacts-usage-daily``
# ---------------------------------------------------------------------------


def daily_event_id(artifact_id: str, day: date, data_mode: str) -> str:
    """Stable per (artifact, day, event-time data mode): a re-run of the
    daily job produces the same ``agnes.event.id``, which is what receivers
    dedupe on."""
    return str(uuid5(NAMESPACE_URL, f"agnes:artifact-usage-daily:{artifact_id}:{day.isoformat()}:{data_mode}"))


def run_daily(*, now: datetime | None = None) -> dict[str, Any]:
    """Queue one ``agnes.artifact.usage.daily`` record per artifact per data
    mode it had activity under on the previous UTC day (in scope) — at most
    one per (artifact, day, mode), however often it runs — and prune outbox
    rows older than :data:`RETENTION_DAYS`. An artifact that switched between
    live and static during the day yields one record per mode, each counting
    only what happened under that mode, and the scope filter applies to each
    record's own mode. Always on while telemetry is enabled, whatever the
    ``events`` toggle.

    The retention prune runs even while telemetry is disabled — it is the
    only thing that bounds the outbox, and turning telemetry off must not
    leave rows (identity attributes included) behind forever. Nothing else
    runs then."""
    now = now or datetime.now(UTC)
    cfg = _telemetry_config()
    if not cfg.get("enabled"):
        if not _use_pg():
            return {"status": "skipped", "reason": "disabled"}
        pruned = _repo().prune_usage_events(before=now - timedelta(days=RETENTION_DAYS))
        return {"status": "skipped", "reason": "disabled", "pruned": pruned}
    if not _use_pg():
        return {"status": "skipped", "reason": "requires_postgres_backend"}
    day = (now.astimezone(UTC) - timedelta(days=1)).date()
    repo = _repo()
    identity = bool(cfg.get("include_identity"))
    queued = 0
    for row in repo.usage_counts_for_day(day):
        data_mode = str(row.get("data_mode") or "none")
        if not in_scope(cfg.get("scope"), data_mode):
            continue
        attrs: dict[str, Any] = {
            "event.name": EVENT_DAILY,
            "agnes.event.id": daily_event_id(row["artifact_id"], day, data_mode),
            "agnes.artifact.id": row["artifact_id"],
            "agnes.artifact.data_mode": data_mode,
            "agnes.artifact.live_data": data_mode != "none",
            "agnes.artifact.status": row.get("status"),
            "agnes.usage.day": day.isoformat(),
            "agnes.usage.opens": row["opens"],
            "agnes.usage.unique_users": row["unique_users"],
            "agnes.usage.anonymous_opens": row["anonymous_opens"],
            "agnes.usage.agent_opens": row["agent_opens"],
            "agnes.usage.data_refreshes": row["data_refreshes"],
            "agnes.usage.comments": row["comments"],
            "agnes.usage.versions": row["versions"],
        }
        if identity:
            attrs["agnes.usage.users"] = list(row.get("user_emails") or [])
        # Once per (artifact, day, mode): a re-run for the same day finds the
        # record it queued the first time and adds nothing.
        if repo.append_usage_event_once(
            event_name=EVENT_DAILY,
            artifact_id=row["artifact_id"],
            data_mode=data_mode,
            occurred_at=now,
            attributes=attrs,
        ):
            queued += 1
    pruned = repo.prune_usage_events(before=now - timedelta(days=RETENTION_DAYS))
    return {"status": "ok", "day": day.isoformat(), "queued": queued, "pruned": pruned}
