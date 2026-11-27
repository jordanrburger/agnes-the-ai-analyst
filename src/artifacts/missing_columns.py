from __future__ import annotations


def qualified(missing: dict[str, list[str]] | None) -> list[str]:
    return [f"{name}.{column}" for name, columns in (missing or {}).items() for column in columns]


def sentence(missing: dict[str, list[str]]) -> str:
    names = qualified(missing)
    noun, verb = ("column", "is") if len(names) == 1 else ("columns", "are")
    return f"Input {noun} {', '.join(names)} {verb} missing in every row."
