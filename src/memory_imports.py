from __future__ import annotations

import re

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_IMPORT = re.compile(r"(?:^|(?<=\s))@((?:[^\s\\]|\\ )+)")
_CODE_SPAN = re.compile(r"(`+)(?:(?!\1).)+?\1")
_COMMENT = re.compile(r"<!--.*?-->", re.S)


def strip_comments(text: str) -> str:
    lines = text.splitlines(keepends=True)
    out: list[str] = []
    fence: str | None = None
    index = 0
    while index < len(lines):
        line = lines[index]
        opened = _FENCE.match(line)
        if fence is not None:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence):
                fence = None
            out.append(line)
            index += 1
            continue
        if opened:
            fence = opened.group(1)
        if fence is not None or not line.startswith("<!--"):
            out.append(line)
            index += 1
            continue
        end = index
        while end < len(lines) and "-->" not in (lines[end][4:] if end == index else lines[end]):
            end += 1
        if end == len(lines):
            out.extend(lines[index:])
            break
        residual = _COMMENT.sub("", "".join(lines[index : end + 1]))
        if residual.strip():
            out.append(residual)
        index = end + 1
    return "".join(out)


def import_targets(text: str) -> list[str]:
    segments: list[list[str]] = [[]]
    fence: str | None = None
    for line in text.splitlines():
        opened = _FENCE.match(line)
        if fence is not None:
            if opened and opened.group(1)[0] == fence[0] and len(opened.group(1)) >= len(fence):
                fence = None
            continue
        if opened:
            fence = opened.group(1)
            segments.append([])
            continue
        segments[-1].append(_CODE_SPAN.sub(" ", line))
    targets: list[str] = []
    for segment in segments:
        for line in _COMMENT.sub(" ", "\n".join(segment)).splitlines():
            targets.extend(match.group(1).replace("\\ ", " ") for match in _IMPORT.finditer(line))
    return targets
