from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

MAX_CHARS = 500

_ADMIN = "Ask your Agnes administrator."
_AUTHOR = "Running the query directly in Agnes shows the source's own reason; ask the artifact's author."
_UPSTREAM = "The data source could not run this query. Ask the artifact's author or your Agnes administrator."
_RAW_UPSTREAM = re.compile(r"://|googleapis\.com", re.IGNORECASE)


def _bigquery_text(kind: str, detail: Mapping[str, Any]) -> str | None:
    billing = detail.get("billing_project")
    data = detail.get("data_project")
    if kind == "cross_project_forbidden":
        where = f" in project {billing}" if isinstance(billing, str) and billing else ""
        return (
            f"Agnes's BigQuery service account may not run queries{where}: it needs "
            f"roles/serviceusage.serviceUsageConsumer there. {_ADMIN}"
        )
    if kind == "bq_forbidden":
        where = f" in project {data}" if isinstance(data, str) and data else ""
        return f"BigQuery refused Agnes access to the data this query reads{where}. {_ADMIN}"
    return {
        "auth_failed": f"Agnes could not sign in to BigQuery. {_ADMIN}",
        "not_configured": f"BigQuery is not set up on this Agnes instance. {_ADMIN}",
        "bq_lib_missing": f"BigQuery support is not installed on this Agnes instance. {_ADMIN}",
        "bq_response_too_large": f"This query's result is too large for BigQuery to return. {_AUTHOR}",
        "bq_bad_request": f"BigQuery rejected this query. {_AUTHOR}",
        "remote_estimate_failed": f"BigQuery rejected this query while estimating its cost. {_AUTHOR}",
        "bq_upstream_error": "BigQuery could not run this query right now. Try again later.",
    }.get(kind)


_REASON_TEXT = {
    "remote_scan_too_large": f"This query would scan more data than this instance allows. {_AUTHOR}",
    "concurrent_scans_exceeded": "Too many queries are running at once. Try again in a moment.",
    "concurrent_slot_exceeded": "Too many queries are running at once. Try again in a moment.",
    "daily_byte_cap_exceeded": "The daily limit on data scanned has been reached. Try again tomorrow.",
}

_REFUSAL_TEXT = {
    "credential_missing": "This data is read with your own account. Connect it in Agnes, then reload this page.",
    "credential_expired": "Your connection to this data has expired. Connect it again in Agnes, then reload this page.",
    "passthrough_path_unsupported": f"This data cannot be read this way. {_AUTHOR}",
    "local_copy_forbidden": f"This data cannot be read this way. {_AUTHOR}",
}


def _first_line(text: str) -> str:
    return next((part.strip() for part in text.splitlines() if part.strip()), "")


def one_line(text: str) -> str:
    line = _first_line(text)
    if not line:
        return _UPSTREAM
    if len(line) <= MAX_CHARS:
        return line
    cut = line[: MAX_CHARS - 1].rsplit(" ", 1)[0].rstrip(" ,;:")
    return f"{cut}…"


def _untrusted_line(text: str) -> str:
    return _UPSTREAM if _RAW_UPSTREAM.search(_first_line(text)) else one_line(text)


def _dict_text(detail: Mapping[str, Any]) -> str:
    kind = detail.get("kind")
    if isinstance(kind, str):
        text = _bigquery_text(kind, detail)
        if text is not None:
            return text
    reason = detail.get("reason")
    if isinstance(reason, str) and reason in _REASON_TEXT:
        return _REASON_TEXT[reason]
    from src.source_access.refusals import REASONS

    hint = detail.get("hint")
    if reason in REASONS and isinstance(hint, str) and hint:
        return one_line(hint)
    message = detail.get("message")
    if isinstance(message, str) and message:
        return _untrusted_line(message)
    return _UPSTREAM


def _refusal_text(refusal: Any) -> str:
    if not refusal.hint and refusal.reason in _REFUSAL_TEXT:
        return _REFUSAL_TEXT[refusal.reason]
    return one_line(refusal.to_detail()["hint"])


def reader_text(exc: BaseException) -> str:
    from connectors.bigquery.access import BqAccessError
    from src.source_access.refusals import SourceAccessRefusal

    if isinstance(exc, SourceAccessRefusal):
        return _refusal_text(exc)
    if isinstance(exc, BqAccessError):
        return _dict_text({"kind": exc.kind, "message": exc.message, **(exc.details or {})})
    detail = getattr(exc, "detail", None)
    if isinstance(detail, Mapping):
        return _dict_text(detail)
    return _untrusted_line(str(detail if detail is not None else exc))
