from __future__ import annotations

from typing import Any

from src.artifacts.errors import ArtifactError

CODE = "row_cap_exceeded"
BYTES_CODE = "result_too_large"
HINT = (
    "aggregate in SQL, add a reader filter (a date parameter), use ORDER BY ... LIMIT N for a top-N list, "
    "or build a hosted data App"
)
BYTES_HINT = "aggregate in SQL, return fewer columns or add a reader filter (a date parameter)"


class PartialResult(ArtifactError):
    pass


def exceeded(name: str, cap: int) -> PartialResult:
    return PartialResult(
        CODE, 422, f"query '{name}' returns more than {cap} rows; live data is never shown in part", hint=HINT
    )


def cut_by_bytes(name: str, budget: int) -> PartialResult:
    return PartialResult(
        BYTES_CODE,
        413,
        f"query '{name}' reached the {budget} byte result limit before it was complete; "
        "live data is never shown in part",
        hint=BYTES_HINT,
    )


def check(name: str, row_count: int, truncated: bool, cap: int, byte_budget: int) -> None:
    if not truncated:
        return
    if row_count >= cap:
        raise exceeded(name, cap)
    raise cut_by_bytes(name, byte_budget)


def legacy(name: str) -> ArtifactError:
    return ArtifactError(
        CODE, 422, f"query '{name}' exceeded its row limit; live data is never shown in part", hint=HINT
    )


def refusal(message: str) -> ArtifactError:
    return ArtifactError(CODE, 422, message, hint=HINT)


def stored_refusal(name: str, stored: Any) -> ArtifactError | None:
    if not isinstance(stored, dict) or not stored.get("truncated"):
        return None
    text = stored.get("last_error") if "last_error" in stored else stored.get("error")
    marker = not stored.get("object_key") and not stored.get("result_id") and not stored.get("rows")
    if marker and isinstance(text, str) and text:
        return refusal(text)
    return legacy(name)


def refused_snapshot(snapshot: Any) -> ArtifactError | None:
    if not isinstance(snapshot, dict) or snapshot.get("error_code") != CODE:
        return None
    return refusal(str(snapshot.get("last_error") or snapshot.get("error") or ""))


__all__ = [
    "BYTES_CODE",
    "CODE",
    "HINT",
    "PartialResult",
    "check",
    "cut_by_bytes",
    "exceeded",
    "legacy",
    "refusal",
    "refused_snapshot",
    "stored_refusal",
]
