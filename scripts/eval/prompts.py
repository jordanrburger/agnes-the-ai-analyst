from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Prompt:
    id: str
    category: str
    service_line: str
    text: str
    tests: str
    why_baselines_struggle: str
    traps: str
    key_elements: str
    source_ref: str
    gradeable: bool
    built_by: str
    date_built: str
