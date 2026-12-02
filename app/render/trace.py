from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any

from src.artifacts.number_trace import BindingInvalid, answer, parse_binding

logger = logging.getLogger(__name__)

STATES = frozenset({"collected", "unstable", "unobservable"})
RUNNER_WITHOUT_TRACE = "runner_without_trace"
RENDER = "render"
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


def _bytes(value: Any) -> int:
    return len(json.dumps(value).encode("utf-8"))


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
    parsed: list[dict[str, Any]] = []
    dropped = 0
    for item in items:
        try:
            parsed.append(parse_binding(item).descriptor())
        except (BindingInvalid, TypeError, ValueError):
            dropped += 1
    total = max(_count(raw.get("total")), len(parsed) + dropped)
    envelope: dict[str, Any] = {
        "state": raw["state"],
        "reason": None,
        "generation_at_trace": _generation(raw.get("generation_at_trace")),
        "generation_at_screenshot": _generation(raw.get("generation_at_screenshot")),
        "total": total,
        "hidden": _count(raw.get("hidden")),
        "untraced": _count(raw.get("untraced")),
        "dropped": dropped,
        "truncated": True,
        "elements": [],
    }
    size = _bytes({**envelope, "truncated": False})
    kept: list[dict[str, Any]] = []
    for piece in parsed[:max_elements]:
        extra = _bytes(piece) + (len(", ") if kept else 0)
        if size + extra > max_bytes:
            break
        kept.append(piece)
        size += extra
    envelope["elements"] = kept
    envelope["truncated"] = raw.get("truncated") is True or len(kept) < len(parsed) or total > len(parsed) + dropped
    while kept and _bytes(envelope) > max_bytes:
        kept.pop()
        envelope["truncated"] = True
    return envelope


def resolve_report(
    report: list[dict[str, Any]],
    artifact: dict | None,
    reader: Any,
    *,
    version: int | None,
    observed_at: datetime | None,
) -> list[dict[str, Any]]:
    from src.artifacts import number_trace

    places: list[tuple[int, int]] = []
    bindings = []
    for at, item in enumerate(report):
        trace = item.get("trace")
        for index, raw in enumerate(trace.get("elements") or [] if isinstance(trace, dict) else []):
            try:
                bindings.append(parse_binding(raw))
            except (BindingInvalid, TypeError, ValueError):
                continue
            places.append((at, index))
    if artifact is None or reader is None:
        answers = [answer(b, "refused", "access_changed", observed_by=RENDER) for b in bindings]
    else:
        try:
            answers = number_trace.resolve(
                artifact, bindings, reader, version=version, observed_at=observed_at, observed_by=RENDER
            )
        except Exception:
            logger.warning("render: a trace could not be resolved", exc_info=True)
            answers = [answer(b, "refused", "unavailable", observed_by=RENDER) for b in bindings]
    resolved: dict[int, list[dict[str, Any]]] = {}
    for (at, _index), item in zip(places, answers, strict=True):
        resolved.setdefault(at, []).append(item)
    out = []
    for at, item in enumerate(report):
        trace = item.get("trace")
        if not isinstance(trace, dict):
            out.append(item)
            continue
        cells = resolved.get(at, [])
        verdicts = [c["verdict"] for c in cells]
        out.append(
            {
                **item,
                "trace": {
                    **trace,
                    "elements": cells,
                    "verified": verdicts.count("verified"),
                    "mismatch": verdicts.count("mismatch"),
                    "unverified": verdicts.count("unverified"),
                },
            }
        )
    return out


def summary(report: list[dict[str, Any]]) -> dict[str, int] | None:
    traces = [item["trace"] for item in report if isinstance(item.get("trace"), dict)]
    if not traces:
        return None
    return {key: sum(int(t.get(key) or 0) for t in traces) for key in ("verified", "mismatch", "unverified")}
