from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_BINDING = r"\(\$bindings\.([a-z][a-z0-9_]*)\)"
_STAGE = re.compile(rf"^(none|agent|person)(?:{_BINDING})?(?: or (person)(?:{_BINDING})?)?$")


@dataclass(frozen=True)
class Stage:
    mode: str
    binding: str | None = None
    or_person: bool = False
    or_binding: str | None = None


def parse_stage(text: Any) -> Stage | None:
    match = _STAGE.match(text) if isinstance(text, str) else None
    if match is None:
        return None
    mode, binding, or_mode, or_binding = match.group(1), match.group(2), match.group(3), match.group(4)
    if or_mode is not None and mode != "agent":
        return None
    return Stage(mode, binding, or_mode is not None, or_binding)


def parse_policy(raw: Any) -> list[Stage]:
    items = raw if isinstance(raw, list) else ([raw] if raw is not None else [])
    stages = [parse_stage(item) for item in items]
    return [stage for stage in stages if stage is not None and stage.mode != "none"]


def uses_escalation(raw: Any) -> bool:
    return any(stage.or_person for stage in parse_policy(raw))
