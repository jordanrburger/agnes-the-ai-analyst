from __future__ import annotations

import json
from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.media_scan import splice

MAX_SOURCE_CANDIDATES = 20
_PUNCTUATION = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
_ENTITIES = {"&": "&amp;", "<": "&lt;", ">": "&gt;", "[": "&#91;", "]": "&#93;", "$": "&#36;", "\\": "&#92;"}
_BACKSLASHED = frozenset("`*_|~")
_IGNORED_ATTRS = frozenset({("heading_open", "id")})

Structure = tuple[list[tuple[Any, ...]], list[str], str]


def conflict(index: int, reason: str, message: str) -> ArtifactError:
    return ArtifactError(
        "companion_conflict",
        409,
        f"Replacement {index + 1}: {message}; nothing was published",
        hint=(
            "the page keeps a Markdown companion (source.md) that agents read; change the text so it matches once "
            "in the companion's plain text, or ask the person how to proceed"
        ),
        extra={"replacement": index, "reason": reason},
    )


def escape_plain(value: str) -> str:
    return "".join(
        _ENTITIES[char] if char in _ENTITIES else "\\" + char if char in _BACKSLASHED else char for char in value
    )


def escape_strict(value: str) -> str:
    body = value.strip(" \t")
    lead = value[: len(value) - len(value.lstrip(" \t"))]
    trail = value[len(lead) + len(body) :]

    def entity(char: str) -> str:
        return f"&#{ord(char)};"

    escaped = "".join(entity(char) if char in _PUNCTUATION else char for char in body)
    return "".join(entity(char) for char in lead) + escaped + "".join(entity(char) for char in trail)


def structure(text: str) -> Structure:
    from src.artifacts.builder import make_markdown

    env: dict[str, Any] = {}
    tokens = make_markdown(math=True).parse(text, env)
    shape: list[tuple[Any, ...]] = []
    texts: list[str] = []

    def walk(sequence: list[Any], depth: int) -> None:
        for token in sequence:
            if token.type == "text":
                shape.append(("text", depth))
                texts.append(token.content)
            else:
                attrs = tuple(
                    sorted(
                        (str(key), str(value))
                        for key, value in (token.attrs or {}).items()
                        if (token.type, key) not in _IGNORED_ATTRS
                    )
                )
                content = None if token.type == "inline" else token.content
                shape.append((token.type, token.tag, token.nesting, token.markup, token.info, attrs, content, depth))
            if token.children:
                walk(token.children, depth + 1)

    walk(tokens, 0)
    return shape, texts, json.dumps(env.get("references", {}), sort_keys=True, default=str)


def occurrences(text: str, needle: str) -> list[int]:
    found: list[int] = []
    position = text.find(needle)
    while position >= 0:
        found.append(position)
        position = text.find(needle, position + 1)
    return found


def _expected(texts: list[str], pairs: list[tuple[str, str]]) -> list[str] | None:
    located: dict[int, list[tuple[int, int, str]]] = {}
    for old, new in pairs:
        hits = [(index, position) for index, content in enumerate(texts) for position in occurrences(content, old)]
        if len(hits) != 1:
            return None
        index, position = hits[0]
        located.setdefault(index, []).append((position, position + len(old), new))
    result = list(texts)
    for index, edits in located.items():
        ordered = sorted(edits)
        for previous, current in zip(ordered, ordered[1:]):
            if current[0] < previous[1]:
                return None
        result[index] = splice(result[index], ordered)
    return result


def _changed_as_expected(before: Structure, after: Structure, pairs: list[tuple[str, str]]) -> bool:
    if before[0] != after[0] or before[2] != after[2]:
        return False
    expected = _expected(before[1], pairs)
    return expected is not None and expected == after[1]


def patch_companion(text: str, pairs: list[tuple[str, str]]) -> str:
    before = structure(text)
    chosen: list[tuple[int, int, str, int]] = []
    for index, (old, new) in enumerate(pairs):
        if "\n" in new or "\r" in new:
            raise conflict(index, "line_break", "a new_text with a line break cannot be patched into it")
        hits = sum(len(occurrences(content, old)) for content in before[1])
        sources = occurrences(text, old)
        if hits == 0:
            if sources:
                raise conflict(
                    index, "unsupported", "the text appears in the companion only inside code, a link, math or markup"
                )
            raise conflict(index, "missing", "the text does not appear in the Markdown companion's plain text")
        if hits > 1:
            raise conflict(index, "ambiguous", f"the text appears {hits} times in the Markdown companion")
        if len(sources) > MAX_SOURCE_CANDIDATES:
            raise conflict(index, "ambiguous", "the text appears too often in the Markdown companion to place safely")
        passing: list[tuple[int, str]] = []
        for position in sources:
            for value in (escape_plain(new), escape_strict(new)):
                trial = text[:position] + value + text[position + len(old) :]
                if _changed_as_expected(before, structure(trial), [(old, new)]):
                    passing.append((position, value))
                    break
        if not passing:
            raise conflict(
                index, "structure_changed", "the change would alter the companion's structure, not only its text"
            )
        if len(passing) > 1:
            raise conflict(index, "ambiguous", "the text can be placed in more than one spot of the Markdown companion")
        position, value = passing[0]
        chosen.append((position, position + len(old), value, index))
    ordered = sorted(chosen)
    for previous, current in zip(ordered, ordered[1:]):
        if current[0] < previous[1]:
            raise conflict(current[3], "overlapping", "two replacements overlap in the Markdown companion")
    result = splice(text, [(start, end, value) for start, end, value, _ in chosen])
    if not _changed_as_expected(before, structure(result), pairs):
        raise conflict(0, "structure_changed", "the changes together would alter the companion's structure")
    return result
