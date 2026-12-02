from __future__ import annotations

import re
from typing import Any

QUERY_STATES = frozenset({"ready", "failed", "refused", "timed_out", "pending", "not_requested"})
STATE_RANK = {
    "not_applicable": 0,
    "ready": 1,
    "unobservable": 2,
    "partial": 3,
    "unstable": 3,
    "timed_out": 4,
    "failed": 5,
    "refused": 6,
}
CLEAN_STATES = frozenset({"ready", "not_applicable"})
MAX_QUERIES = 50
RUNNER_WITHOUT_LIVE_DATA = "runner_without_live_data"
MAX_TEXT = 64


_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _text(value: Any) -> str | None:
    if value is None:
        return None
    return _CONTROL.sub("", str(value))[:MAX_TEXT] or None


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _count(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _query(item: Any, timed_out: bool) -> dict[str, Any] | None:
    if not isinstance(item, dict) or not _text(item.get("name")):
        return None
    state = item.get("state") if item.get("state") in QUERY_STATES else "failed"
    reason = _text(item.get("reason"))
    if state == "pending":
        state = "timed_out" if timed_out else "pending"
        reason = "still_running"
    return {
        "name": _text(item.get("name")),
        "state": state,
        "reason": reason,
        "rows": _count(item.get("rows")),
        "generation": _count(item.get("generation")),
    }


def summarize(raw: Any, *, applicable: bool) -> dict[str, Any]:
    if not applicable:
        return {"state": "not_applicable", "queries": []}
    if isinstance(raw, dict) and raw.get("no_time"):
        return {"state": "timed_out", "reason": "no_time_to_check", "queries": []}
    if not isinstance(raw, dict) or not raw.get("runtime"):
        return {"state": "unobservable", "reason": "no_live_data_runtime", "queries": []}
    observed = _dict(raw.get("observed"))
    if not observed.get("has_data"):
        return {"state": "not_applicable", "queries": []}
    timed_out = bool(raw.get("timed_out"))
    items = observed.get("queries")
    items = items if isinstance(items, list) else []
    queries = [q for q in (_query(item, timed_out) for item in items[:MAX_QUERIES]) if q is not None]
    requested = [q for q in queries if q["state"] != "not_requested"]
    missing = [q for q in requested if q["state"] != "ready"]
    manifest = _dict(observed.get("manifest"))
    manifest_state = manifest.get("state")
    result: dict[str, Any] = {"queries": queries}
    if timed_out:
        result["state"] = "timed_out"
    elif manifest_state in ("refused", "failed"):
        result["state"] = manifest_state
        result["reason"] = _text(manifest.get("reason"))
    elif raw.get("unstable"):
        result["state"] = "unstable"
    elif not missing:
        result["state"] = "ready"
    elif len(missing) < len(requested):
        result["state"] = "partial"
    elif all(q["state"] == "refused" for q in missing):
        result["state"] = "refused"
    elif any(q["state"] == "failed" for q in missing):
        result["state"] = "failed"
    else:
        result["state"] = "timed_out"
    return result


def for_viewport(raw: Any, *, applicable: bool, unbound: bool, reported: bool) -> dict[str, Any]:
    if not applicable:
        return summarize(raw, applicable=False)
    if unbound:
        return {"state": "refused", "reason": "credential_not_bindable", "queries": []}
    if not reported:
        return {"state": "unobservable", "reason": RUNNER_WITHOUT_LIVE_DATA, "queries": []}
    return summarize(raw, applicable=True)


def summary_sentence(live: dict[str, Any]) -> str | None:
    state = live.get("state")
    if state in CLEAN_STATES:
        return None
    if live.get("reason") == RUNNER_WITHOUT_LIVE_DATA:
        return "live data was not checked: the render runner is older than this server"
    if live.get("reason") == "credential_not_bindable":
        return "live data was not checked: a render asked for with a Storage API token cannot follow its revocation"
    if state == "unobservable":
        return "live data could not be observed on this page"
    if state == "unstable":
        return "live data kept changing while the page was captured"
    requested = [q for q in live.get("queries") or [] if q.get("state") != "not_requested"]
    missing = [q for q in requested if q.get("state") != "ready"]
    if not requested:
        return "live data did not load"
    still = [q for q in missing if q.get("reason") == "still_running"]
    sentence = f"live data did not load for {len(missing)} of {len(requested)} queries"
    return sentence + (f"; {len(still)} still running" if still else "")


def overall(viewports: list[dict[str, Any]]) -> dict[str, Any] | None:
    seen = [vp["live_data"] for vp in viewports if isinstance(vp.get("live_data"), dict)]
    if not seen:
        return None
    worst = max(seen, key=lambda live: STATE_RANK.get(str(live.get("state")), 0))
    return {**worst, "summary": summary_sentence(worst)}


def is_finding(item: dict[str, Any]) -> bool:
    live = item.get("live_data")
    if not isinstance(live, dict) or live.get("state") in CLEAN_STATES:
        return False
    return live.get("reason") != RUNNER_WITHOUT_LIVE_DATA
