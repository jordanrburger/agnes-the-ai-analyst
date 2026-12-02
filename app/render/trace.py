from __future__ import annotations

import json
import logging
import re
from typing import Any

from src.artifacts.number_trace import BindingInvalid, answer, parse_binding

logger = logging.getLogger(__name__)

STATES = frozenset({"collected", "unstable", "unobservable"})
RUNNER_WITHOUT_TRACE = "runner_without_trace"
MAX_SELECTOR = 300
MAX_REASON = 64
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _generation(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _reason(value: Any) -> str | None:
    if value is None:
        return None
    return _CONTROL.sub("", str(value))[:MAX_REASON] or None


def valid_selector(selector: Any) -> bool:
    return isinstance(selector, str) and 0 < len(selector) <= MAX_SELECTOR and not _CONTROL.search(selector)


def _empty(state: str, reason: str | None) -> dict[str, Any]:
    return {
        "state": state,
        "reason": reason,
        "generation_at_trace": None,
        "generation_at_screenshot": None,
        "total": 0,
        "hidden": 0,
        "untraced": 0,
        "dropped": 0,
        "truncated": False,
        "elements": [],
    }


def stored(raw: Any, *, reported: bool, max_elements: int, max_bytes: int) -> dict[str, Any]:
    if not reported:
        return _empty("unobservable", RUNNER_WITHOUT_TRACE)
    if not isinstance(raw, dict) or raw.get("state") not in STATES:
        return _empty("unobservable", "no_trace_runtime")
    if raw["state"] == "unobservable":
        return _empty("unobservable", _reason(raw.get("reason")))
    if raw.get("scope_found") is False:
        return _empty("unobservable", "selector_not_found")
    listed = raw.get("elements")
    items: list[Any] = listed if isinstance(listed, list) else []
    kept: list[dict[str, Any]] = []
    dropped = 0
    size = 2
    cut = False
    for item in items:
        if len(kept) >= max_elements:
            cut = True
            break
        try:
            piece = parse_binding(item).descriptor()
        except BindingInvalid:
            dropped += 1
            continue
        size += len(json.dumps(piece, ensure_ascii=False)) + 1
        if size > max_bytes:
            cut = True
            break
        kept.append(piece)
    total = max(_count(raw.get("total")), len(kept) + dropped)
    return {
        "state": raw["state"],
        "reason": None,
        "generation_at_trace": _generation(raw.get("generation_at_trace")),
        "generation_at_screenshot": _generation(raw.get("generation_at_screenshot")),
        "total": total,
        "hidden": _count(raw.get("hidden")),
        "untraced": _count(raw.get("untraced")),
        "dropped": dropped,
        "truncated": cut or raw.get("truncated") is True or total > len(kept) + dropped,
        "elements": kept,
    }


def for_reader(entry: dict[str, Any], artifact: dict | None, viewer: Any) -> dict[str, Any]:
    from src.artifacts import number_trace

    bindings = []
    for item in entry.get("elements") or []:
        try:
            bindings.append(parse_binding(item))
        except BindingInvalid:
            continue
    if artifact is None:
        answers = [answer(b, "not_found", "artifact_unavailable") for b in bindings]
    else:
        try:
            answers = number_trace.resolve(artifact, bindings, viewer) if bindings else []
        except Exception:
            logger.warning("render: a trace could not be resolved", exc_info=True)
            answers = [answer(b, "refused", "unavailable") for b in bindings]
    verdicts = [a["verdict"] for a in answers]
    return {
        **entry,
        "elements": answers,
        "verified": verdicts.count("verified"),
        "mismatch": verdicts.count("mismatch"),
        "unverified": verdicts.count("unverified"),
    }
