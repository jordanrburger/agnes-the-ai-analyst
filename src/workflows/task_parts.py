from __future__ import annotations

import re
from typing import Any

from src.workflows.engine.evaluate import EvaluationError, Expansion, Scope
from src.workflows.expressions import REFERENCE_PATTERN

MAX_LABEL_CHARS = 40
_LABEL = rf"[^\s$:\-*+#>|\[][^$:\n]{{0,{MAX_LABEL_CHARS - 1}}}"
_ROW = re.compile(rf"^\s*(?P<label>{_LABEL}):[ \t]+(?P<value>\S.*?)\s*$")
_HEAD = re.compile(rf"^\s*(?P<label>{_LABEL}):\s*$")
_FENCE = re.compile(r"^\s{0,3}(?P<fence>`{3,}|~{3,})")


def split_task(template: Any) -> list[dict[str, str]] | None:
    if not isinstance(template, str) or REFERENCE_PATTERN.search(template) is None:
        return None
    lines = template.split("\n")
    parts: list[dict[str, str]] = []
    text: list[str] = []

    def flush() -> None:
        joined = "\n".join(text).strip("\n")
        if joined.strip():
            parts.append({"text": joined})
        text.clear()

    def starts_part(at: int) -> bool:
        row = _ROW.match(lines[at])
        return bool(row and REFERENCE_PATTERN.search(row["value"])) or bool(
            _HEAD.match(lines[at]) and at + 1 < len(lines) and REFERENCE_PATTERN.search(lines[at + 1])
        )

    fence = ""
    index = 0
    while index < len(lines):
        line = lines[index]
        mark = _FENCE.match(line)
        if fence or mark:
            if not fence and mark:
                fence = mark["fence"]
            elif (
                mark
                and mark["fence"][0] == fence[0]
                and len(mark["fence"]) >= len(fence)
                and not line.strip()[len(mark["fence"]) :].strip()
            ):
                fence = ""
            text.append(line)
            index += 1
            continue
        row = _ROW.match(line)
        if row and REFERENCE_PATTERN.search(row["value"]):
            flush()
            parts.append({"label": row["label"].strip(), "value": row["value"]})
            index += 1
            continue
        head = _HEAD.match(line)
        if head and index + 1 < len(lines) and REFERENCE_PATTERN.search(lines[index + 1]):
            end = index + 2
            while end < len(lines) and lines[end].strip() and not starts_part(end) and not _FENCE.match(lines[end]):
                end += 1
            flush()
            parts.append({"label": head["label"].strip(), "value": "\n".join(lines[index + 1 : end])})
            index = end
            continue
        text.append(line)
        index += 1
    flush()
    return parts if any("label" in part for part in parts) else None


def task_parts(template: Any, scope: Scope) -> list[dict[str, str]] | None:
    parts = split_task(template)
    if parts is None:
        return None
    expansion = Expansion(scope)

    def fill(value: str) -> str:
        return REFERENCE_PATTERN.sub(lambda match: expansion.text(match.group(0)), value)

    try:
        return [
            {"label": part["label"], "value": fill(part["value"])} if "label" in part else {"text": fill(part["text"])}
            for part in parts
        ]
    except EvaluationError:
        return None


def parts_fit(parts: Any, limit: int) -> bool:
    if not isinstance(parts, list):
        return False
    values = [value for part in parts if isinstance(part, dict) for value in part.values()]
    if not all(isinstance(value, str) for value in values):
        return False
    return sum(len(value) for value in values) <= limit and not any("\x00" in value for value in values)
