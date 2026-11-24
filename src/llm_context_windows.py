from __future__ import annotations

CONTEXT_WINDOWS: dict[str, int] = {
    "claude-haiku-4-5": 200000,
    "claude-haiku-5-5": 1000000,
    "claude-sonnet-5-5": 1000000,
    "claude-sonnet-5": 1000000,
    "claude-sonnet-4-6": 1000000,
    "claude-opus-4-6": 1000000,
    "claude-opus-4-7": 1000000,
    "claude-opus-4-8": 1000000,
    "claude-opus-5-5": 1000000,
    "claude-opus-5": 1000000,
    "claude-fable-5": 1000000,
}


def context_window(model: str) -> int | None:
    matches = [key for key in CONTEXT_WINDOWS if model.startswith(key)]
    return CONTEXT_WINDOWS[max(matches, key=len)] if matches else None
