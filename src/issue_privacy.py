from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

from src.session_analysis.failure_issues import SIGNALS_SURFACE as SESSION_ANALYSIS_SIGNALS_SURFACE
from src.session_analysis.failure_issues import SOURCE_SURFACE as SESSION_ANALYSIS_SURFACE

TRANSCRIPT_RIGHT = "transcript_access"
RESTRICTED_REPORT_LINE = "Restricted report: it was filed from a page that needs a right. Open it in Agnes."
AUDIT_RIGHT = "audit_log_access"
SIGNALS_TRACKER_SWITCH = "support_session_analysis_reports"

RESTRICTED_PAGES: tuple[tuple[str, str], ...] = (
    ("/admin/sessions", TRANSCRIPT_RIGHT),
    ("/admin/session-analysis", TRANSCRIPT_RIGHT),
    ("/admin/chat/", TRANSCRIPT_RIGHT),
    ("/admin/improvement/questions", TRANSCRIPT_RIGHT),
    ("/admin/activity", AUDIT_RIGHT),
)


def page_right(page_url: str | None) -> str | None:
    try:
        path = urlsplit(page_url or "").path
    except ValueError:
        return None
    return next((right for prefix, right in RESTRICTED_PAGES if path.startswith(prefix)), None)


def issue_right(row: Mapping[str, Any]) -> str | None:
    if row.get("source_surface") == SESSION_ANALYSIS_SURFACE:
        return TRANSCRIPT_RIGHT
    return page_right(row.get("page_url"))


def restricted_page_sql(rights: tuple[str, ...], column: str = "page_url") -> str:
    matches = [
        f"position('{prefix}' in CAST({column} AS VARCHAR)) > 0" for prefix, right in RESTRICTED_PAGES if right in rights
    ]
    return "(" + " OR ".join(matches) + ")" if matches else "FALSE"


def withheld_from_sinks(row: Mapping[str, Any]) -> bool:
    if issue_right(row) is None and row.get("source_surface") != SESSION_ANALYSIS_SIGNALS_SURFACE:
        return False
    from app.auth.super_admin import super_admin_mode

    return super_admin_mode()


def withheld_from_tracker(row: Mapping[str, Any]) -> bool:
    if row.get("source_surface") == SESSION_ANALYSIS_SIGNALS_SURFACE:
        from app.switches import switch_value

        policy = switch_value(SIGNALS_TRACKER_SWITCH)
        if policy != "auto":
            return policy == "withhold"
    return withheld_from_sinks(row)
