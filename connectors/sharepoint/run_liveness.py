from __future__ import annotations

STALL_AFTER_S = 900


def stall_after_s() -> int:
    from app.instance_config import get_value

    value = get_value("extraction", "stall_after_s", default=STALL_AFTER_S)
    try:
        resolved = int(value)
    except (TypeError, ValueError, OverflowError):
        return STALL_AFTER_S
    return resolved if resolved > 0 else STALL_AFTER_S


def is_stalled(checkpoint_age_s: float | None) -> bool:
    return checkpoint_age_s is not None and checkpoint_age_s > stall_after_s()
