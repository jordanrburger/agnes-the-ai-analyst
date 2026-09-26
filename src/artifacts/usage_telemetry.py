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
import re
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)

#: Cap on how much of the collector's response body we bother reading — see
#: ``app.chat.webhook_delivery``'s identical cap for the identical reason
#: (only the status code is ever used).
_MAX_RESPONSE_BYTES_READ = 8 * 1024

#: The vault row auth headers for a send are read from.
VAULT_HEADERS_KEY = "artifacts/usage_telemetry_headers"

#: RFC 7230 `token` — the grammar an HTTP header *name* must match.
_HEADER_NAME_RE = re.compile(r"^[!#$%&'*+\-.^_`|~0-9A-Za-z]+$")

#: C0 controls (incl. CR/LF/NUL) plus DEL — never legal in a header name or
#: value; a value containing these is exactly the CRLF-injection /
#: error-message-echoes-the-secret shape this module guards against.
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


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
    token or any name/value contains a control character. Never echoes the
    checked key or value — see the module docstring."""
    for key, value in headers.items():
        if not _HEADER_NAME_RE.match(key) or _CONTROL_CHARS_RE.search(key):
            raise InvalidHeaders()
        if not isinstance(value, str) or _CONTROL_CHARS_RE.search(value):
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
    other runtime-editable setting, CLAUDE.md's "New configuration values"
    rule), never cached, so a config save or vault rotation reaches the very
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
        status_code = _post_otlp(endpoint, headers, payload)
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
    return {"status_code": status_code, "ok": ok, "error": error, "duration_ms": duration_ms}


def _post_otlp(url: str, headers: dict[str, str], payload: dict[str, Any]) -> int:
    """Resolve-and-pin ``url`` (module docstring C10 — see
    ``app.chat.webhook_delivery``) and POST ``payload`` with ``headers``
    added on top of ``Content-Type``/``Host``. No redirects, a bounded
    response read, the timeout ``app.chat.webhook_delivery._delivery_
    timeout_s()`` resolves (no separate usage-telemetry timeout setting).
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
            for chunk in resp.iter_bytes():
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
    return status
