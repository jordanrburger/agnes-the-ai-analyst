from __future__ import annotations

import json
from typing import Any

from app.instance_config import get_value

LOG_TAIL_MAX_BYTES = 64 * 1024
LOG_TAIL_LINES = 500
ERROR_MAX_CHARS = 500
NOTE_MAX_CHARS = 500
SHA_MAX_CHARS = 64
DEPLOY_CHECK_MAX_FINDINGS = 20
DEPLOY_CHECK_MAX_BYTES = 16 * 1024
DEFAULT_KEEP = 50
LIST_DEFAULT_LIMIT = 20
LIST_MAX_LIMIT = 200

STATES = ("deploying", "succeeded", "failed", "superseded")
APPROVAL_STATES = ("draft", "final")
TRIGGERS = ("manual", "rollback", "wake-redeploy", "publish")
MODES = ("prod", "dev")


def keep_limit() -> int:
    raw = get_value("data_apps", "deployments_keep", default=DEFAULT_KEEP)
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        return DEFAULT_KEEP
    return raw


def cap_log_tail(text: str | None) -> str:
    if not text:
        return ""
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= LOG_TAIL_MAX_BYTES:
        return text
    return encoded[-LOG_TAIL_MAX_BYTES:].decode("utf-8", errors="ignore")


def cap_sha(text: str | None) -> str:
    return (text or "")[:SHA_MAX_CHARS]


def cap_error(text: str | None) -> str:
    return (text or "")[:ERROR_MAX_CHARS]


def summarize_deploy_check(report: dict[str, Any] | None) -> dict[str, Any] | None:
    if not report:
        return None
    findings = report.get("findings") or []
    summary: dict[str, Any] = {
        "status": report.get("status"),
        "finding_count": len(findings),
        "rule_ids": sorted({f.get("rule_id") for f in findings if f.get("rule_id")}),
        "findings": findings[:DEPLOY_CHECK_MAX_FINDINGS],
    }
    if report.get("reason"):
        summary["reason"] = report["reason"]
    while len(json.dumps(summary, default=str)) > DEPLOY_CHECK_MAX_BYTES and summary["findings"]:
        summary["findings"] = summary["findings"][: len(summary["findings"]) // 2]
    summary["truncated"] = len(summary["findings"]) < len(findings)
    return summary


def failure_text(exc: BaseException) -> str:
    detail = getattr(exc, "detail", None)
    if isinstance(detail, dict):
        detail = detail.get("error") or json.dumps(detail, default=str)
    return cap_error(str(detail if detail else exc) or type(exc).__name__)


def serialize(item: dict[str, Any], *, full: bool = False) -> dict[str, Any]:
    def _iso(value: Any) -> str | None:
        return value.isoformat() if value is not None else None

    out: dict[str, Any] = {
        "id": item["id"],
        "sha": item["sha"],
        "mode": item["mode"],
        "ref": item["ref"],
        "trigger": item["trigger"],
        "triggered_by": item["triggered_by"],
        "started_at": _iso(item["started_at"]),
        "finished_at": _iso(item["finished_at"]),
        "state": item["state"],
        "error": item["error"],
        "rollback_of": item["rollback_of"],
        "approval_state": item.get("approval_state", "draft"),
        "note": item.get("note") or "",
    }
    if full:
        out["deploy_check"] = item.get("deploy_check")
        out["log_tail"] = item.get("log_tail") or ""
    return out
