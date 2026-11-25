from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from connectors.bigquery.access import SERVICE_USAGE_ROLE, BqAccessError
from src.source_access.refusals import _DEFAULT_HINT, REASONS, SourceAccessRefusal

MAX_CHARS = 500

_ADMIN = "Ask your Agnes administrator."
_AUTHOR = "Running the query directly in Agnes shows the source's own reason; ask the artifact's author."
_UPSTREAM = "The data source could not run this query. Ask the artifact's author or your Agnes administrator."
_BUSY = "Too many queries are running at once. Try again in a moment."
_UNREADABLE = f"This data cannot be read this way. {_AUTHOR}"
_RAW_UPSTREAM = re.compile(r"://|googleapis\.com", re.IGNORECASE)

_KIND_TEXT = {
    "auth_failed": f"Agnes could not sign in to BigQuery. {_ADMIN}",
    "not_configured": f"BigQuery is not set up on this Agnes instance. {_ADMIN}",
    "bq_lib_missing": f"BigQuery support is not installed on this Agnes instance. {_ADMIN}",
    "bq_response_too_large": f"This query's result is too large for BigQuery to return. {_AUTHOR}",
    "bq_bad_request": f"BigQuery rejected this query. {_AUTHOR}",
    "remote_estimate_failed": f"BigQuery rejected this query while estimating its cost. {_AUTHOR}",
    "bq_upstream_error": (
        "BigQuery could not run this query: a table it reads may be missing, or BigQuery may be briefly "
        "unavailable. Try again later; if it keeps failing, ask the artifact's author."
    ),
}

_REASON_TEXT = {
    "remote_scan_too_large": f"This query would scan more data than this instance allows. {_AUTHOR}",
    "concurrent_scans_exceeded": _BUSY,
    "concurrent_slot_exceeded": _BUSY,
    "daily_byte_cap_exceeded": "The daily limit on data scanned has been reached. Try again tomorrow.",
}

_REFUSAL_TEXT = {
    "credential_missing": "This data is read with your own account. Connect it in Agnes, then reload this page.",
    "credential_expired": "Your connection to this data has expired. Connect it again in Agnes, then reload this page.",
    "passthrough_path_unsupported": _UNREADABLE,
    "local_copy_forbidden": _UNREADABLE,
}


def _str(detail: Mapping[str, Any], key: str) -> str:
    value = detail.get(key)
    return value if isinstance(value, str) else ""


def _bigquery_text(kind: str, detail: Mapping[str, Any]) -> str | None:
    if kind == "cross_project_forbidden":
        billing = _str(detail, "billing_project")
        where = f" in project {billing}" if billing else ""
        return f"Agnes's BigQuery service account may not run queries{where}: it needs {SERVICE_USAGE_ROLE} there. {_ADMIN}"
    if kind == "bq_forbidden":
        return f"BigQuery refused Agnes's service account permission to run this query. {_ADMIN}"
    return _KIND_TEXT.get(kind)


def _first_line(text: str) -> str:
    return next((part.strip() for part in text.splitlines() if part.strip()), "")


def _clip(line: str) -> str:
    if not line:
        return _UPSTREAM
    if len(line) <= MAX_CHARS:
        return line
    cut = line[: MAX_CHARS - 1].rsplit(" ", 1)[0].rstrip(" ,;:")
    return f"{cut}…"


def one_line(text: str) -> str:
    return _clip(_first_line(text))


def _untrusted_line(text: str) -> str:
    line = _first_line(text)
    return _UPSTREAM if _RAW_UPSTREAM.search(line) else _clip(line)


def _dict_text(detail: Mapping[str, Any]) -> str:
    text = _bigquery_text(_str(detail, "kind"), detail)
    if text is not None:
        return text
    reason = _str(detail, "reason")
    if reason in _REASON_TEXT:
        return _REASON_TEXT[reason]
    if reason in REASONS:
        return _refusal_text(reason, _str(detail, "hint"))
    message = _first_line(_str(detail, "message"))
    hint = _first_line(_str(detail, "hint"))
    if _RAW_UPSTREAM.search(message):
        message = "" if hint else _UPSTREAM
    text = " ".join(_sentence(part) for part in (message, hint) if part)
    return _clip(text) if text else _UPSTREAM


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _refusal_text(reason: str, hint: str | None) -> str:
    if reason in _REFUSAL_TEXT and hint in (None, "", _DEFAULT_HINT[reason]):
        return _REFUSAL_TEXT[reason]
    return one_line(hint or _DEFAULT_HINT[reason])


def _own_text(exc: BaseException) -> str:
    detail = getattr(exc, "detail", None)
    if detail is None and isinstance(exc, SourceAccessRefusal):
        detail = exc.to_detail()
    return str(detail if detail is not None else exc)


def raw_text(exc: BaseException) -> str:
    cause = exc.__cause__
    return f"{_own_text(exc)} (cause: {cause})" if cause is not None else _own_text(exc)


def reader_text(exc: BaseException) -> str:
    if isinstance(exc, SourceAccessRefusal):
        return _refusal_text(exc.reason, exc.hint)
    if isinstance(exc, BqAccessError):
        return _dict_text({"kind": exc.kind, "message": exc.message, **exc.details})
    detail = getattr(exc, "detail", None)
    if isinstance(detail, Mapping):
        return _dict_text(detail)
    return _untrusted_line(_own_text(exc))
