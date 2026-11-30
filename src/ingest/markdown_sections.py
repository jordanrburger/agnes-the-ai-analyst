from __future__ import annotations

import re

_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.*)$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_COMMENT = re.compile(r"^\s*<!--.*-->\s*$")
LINE_BREAK = re.compile(r"\r\n|\r|\n")
PATH_SEPARATOR = " > "
SECTION_VERSION = 1


def _title(raw: str) -> str:
    title = raw.rstrip(" \t")
    closed = title.rstrip("#")
    if closed != title and (not closed or closed[-1] in " \t"):
        title = closed.rstrip(" \t")
    return title.strip("*_ \t")


def heading(line: str) -> tuple[int, str] | None:
    match = _HEADING.match(line)
    if match is None:
        return None
    title = _title(match.group(2))
    return (len(match.group(1)), title) if title else None


def _closes(line: str, fence: tuple[str, int]) -> bool:
    char, size = fence
    stripped = line.strip()
    return len(stripped) >= size and set(stripped) == {char}


def _leading_comments(lines: list[str]) -> int:
    start = len(lines)
    for index in range(len(lines) - 1, -1, -1):
        if _COMMENT.match(lines[index]):
            start = index
        elif lines[index].strip():
            break
    return len(lines) - start


def markdown_sections(text: str) -> list[tuple[str | None, str]]:
    trail: list[tuple[int, str]] = []
    sections: list[tuple[str | None, str]] = []
    current: list[str] = []
    fence: tuple[str, int] | None = None

    def flush() -> None:
        body = "\n".join(current).strip()
        if body:
            sections.append((PATH_SEPARATOR.join(title for _, title in trail) or None, body))

    for line in LINE_BREAK.split(text):
        if fence is not None:
            current.append(line)
            if _closes(line, fence):
                fence = None
            continue
        opener = _FENCE.match(line)
        if opener:
            fence = (opener.group(1)[0], len(opener.group(1)))
            current.append(line)
            continue
        if found := heading(line):
            level, title = found
            carried = _leading_comments(current)
            opening = current[len(current) - carried :]
            del current[len(current) - carried :]
            flush()
            current = [*opening, line]
            trail = [(lvl, name) for lvl, name in trail if lvl < level]
            trail.append((level, title))
            continue
        current.append(line)
    flush()
    return sections


def heading_elements(text: str) -> list[tuple[str | None, str]]:
    sections = markdown_sections(text)
    return sections if any(path for path, _ in sections) else []
