"""Text-level TOML table editor for client config files we do not own.

A client's own config (e.g. Codex's ``config.toml``) holds the user's settings
and comments alongside the one table Agnes manages. Round-tripping it through a
parser would drop the comments, so the editor works on the text: it locates a
table by its header line, replaces or appends only that table, and validates
with ``tomllib`` before and after. Everything outside the table stays
byte-identical. An unparsable file is never rewritten.

Headers are matched by their literal dotted name (``mcp_servers.agnes``);
quoted key segments are not supported.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from pathlib import Path
from typing import Any


class TomlEditError(Exception):
    """The file cannot be parsed, or the edit would produce an invalid file."""


_HEADER_RE = re.compile(r"^\s*(\[\[?)\s*([^\[\]]+?)\s*\]\]?\s*(#.*)?$")
_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def _parse(text: str, path: Path) -> dict:
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise TomlEditError(f"{path}: not valid TOML ({exc})") from exc


def _read_text(path: Path) -> str:
    try:
        with path.open(encoding="utf-8", newline="") as fh:
            return fh.read()
    except FileNotFoundError:
        return ""


def read_toml(path: Path) -> dict:
    """Parsed file; ``{}`` when missing; ``TomlEditError`` when unparsable."""
    return _parse(_read_text(path), path)


def _dig(data: dict, header: str) -> Any:
    node: Any = data
    for part in header.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def table(path: Path, header: str) -> dict | None:
    """The parsed table at ``header`` or ``None``."""
    found = _dig(read_toml(path), header)
    return found if isinstance(found, dict) else None


def _headers(lines: list[str]) -> list[tuple[int, str, bool]]:
    """``(line index, dotted name, is_array)`` for every header line."""
    out = []
    for i, line in enumerate(lines):
        m = _HEADER_RE.match(line)
        if m:
            out.append((i, m.group(2).strip(), m.group(1) == "[["))
    return out


def _span(lines: list[str], header: str) -> tuple[int, int] | None:
    """``[start, end)`` line range of the table, header line included."""
    hdrs = _headers(lines)
    for n, (idx, name, is_array) in enumerate(hdrs):
        if name == header and not is_array:
            end = hdrs[n + 1][0] if n + 1 < len(hdrs) else len(lines)
            return idx, end
    return None


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        try:
            os.write(fd, text.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _tail(lines: list[str], start: int, end: int) -> int:
    """Index where the blank/comment block ending the table begins.

    Those lines sit above the next header, so they belong to what follows
    (a comment introducing the next table) and are kept when this one changes.
    """
    tail = end
    while tail - 1 > start and (not lines[tail - 1].strip() or lines[tail - 1].lstrip().startswith("#")):
        tail -= 1
    return tail


def _same_table(actual: Any, expected: Any) -> bool:
    """``actual`` holds ``expected``'s keys unchanged; any further key is a sub-table."""
    if not isinstance(actual, dict) or not isinstance(expected, dict):
        return False
    return all(actual.get(k) == v for k, v in expected.items()) and all(
        isinstance(v, dict) for k, v in actual.items() if k not in expected
    )


def replace_table(path: Path, header: str, body: str) -> None:
    """Replace (or append) the ``[header]`` table with ``body``.

    ``body`` is key/value lines without the header line.
    """
    original = _read_text(path)
    _parse(original, path)
    expected = _dig(_parse(f"[{header}]\n{body}", path), header)
    if body and not body.endswith("\n"):
        body += "\n"
    lines = original.splitlines(keepends=True)
    span = _span(lines, header)
    new_table = f"[{header}]\n{body}"
    if span is None:
        if original and not original.endswith("\n"):
            original += "\n"
        sep = "\n" if original else ""
        new = original + sep + new_table
    else:
        start, end = span
        tail = _tail(lines, start, end)
        new = "".join(lines[:start]) + new_table + "".join(lines[tail:])
    if not _same_table(_dig(_parse(new, path), header), expected):
        raise TomlEditError(f"{path}: [{header}] did not round-trip")
    _atomic_write(path, new)


def remove_table(path: Path, header: str) -> bool:
    """Drop the ``[header]`` table; ``True`` when it existed."""
    original = _read_text(path)
    _parse(original, path)
    lines = original.splitlines(keepends=True)
    span = _span(lines, header)
    if span is None:
        return False
    start, end = span
    if end == len(lines):
        kept = lines[:start]
        while kept and not kept[-1].strip():
            kept.pop()
    else:
        kept = lines[:start] + lines[_tail(lines, start, end) :]
    new = "".join(kept)
    _parse(new, path)
    _atomic_write(path, new)
    return True


def _render_key(key: str) -> str:
    return key if _BARE_KEY_RE.match(key) else json.dumps(key)


def _render_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list) and all(isinstance(v, str) for v in value):
        return "[" + ", ".join(json.dumps(v) for v in value) + "]"
    if isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items()):
        if not value:
            return "{}"
        return "{ " + ", ".join(f"{json.dumps(k)} = {json.dumps(v)}" for k, v in value.items()) + " }"
    raise TypeError(f"cannot render {type(value).__name__} as TOML")


def _render_body(values: dict) -> str:
    return "".join(f"{_render_key(k)} = {_render_value(v)}\n" for k, v in values.items())


def render_table(header: str, values: dict) -> str:
    """Deterministic TOML for str/int/bool/list[str]/dict[str, str] values."""
    return f"[{header}]\n{_render_body(values)}"


_DELETE = object()


def _rerender(path: Path, header: str, key: str, update) -> None:
    """Re-render one table from its parsed values with ``values[key]`` updated.

    Keys that have their own ``[header.key]`` table are left out (they are
    separate tables in the file). Comments inside the table are lost.
    ``update`` may return ``_DELETE`` to drop the key; a table left with no
    keys of its own is removed.
    """
    lines = _read_text(path).splitlines(keepends=True)
    sub_names = {name for _, name, _ in _headers(lines)}
    current = table(path, header) or {}
    values = {k: v for k, v in current.items() if f"{header}.{k}" not in sub_names}
    new_value = update(values.get(key))
    if new_value is _DELETE:
        values.pop(key, None)
    else:
        values[key] = new_value
    if values or any(name.startswith(f"{header}.") for name in sub_names):
        replace_table(path, header, _render_body(values))
    else:
        remove_table(path, header)


def append_list_values(path: Path, header: str, key: str, values: list[str]) -> None:
    """Append ``values`` to a list-of-strings key, deduped, order kept."""

    def update(existing):
        merged = list(existing or [])
        for v in values:
            if v not in merged:
                merged.append(v)
        return merged

    _rerender(path, header, key, update)


def merge_inline_map(path: Path, header: str, key: str, items: dict[str, str]) -> None:
    """Merge ``items`` into an inline-map key (``domains = { ... }``)."""
    _rerender(path, header, key, lambda existing: {**(existing or {}), **items})


def set_value(path: Path, header: str, key: str, value: Any) -> None:
    """Set ``key`` in ``[header]`` to a str/int/bool/list[str]/dict[str, str] value."""
    _rerender(path, header, key, lambda _existing: value)


def remove_list_values(path: Path, header: str, key: str, values: list[str]) -> None:
    """Drop ``values`` from a list key; the key goes when it ends up empty. No-op when absent."""
    if (table(path, header) or {}).get(key) is None:
        return

    def update(existing):
        kept = [v for v in (existing or []) if v not in values]
        return kept or _DELETE

    _rerender(path, header, key, update)


def remove_map_keys(path: Path, header: str, key: str, names: list[str]) -> None:
    """Drop ``names`` from an inline-map key; the key goes when it ends up empty. No-op when absent."""
    if (table(path, header) or {}).get(key) is None:
        return

    def update(existing):
        kept = {k: v for k, v in (existing or {}).items() if k not in names}
        return kept or _DELETE

    _rerender(path, header, key, update)


def remove_key(path: Path, header: str, key: str) -> None:
    """Drop one key of ``[header]``; the table goes when it ends up empty. No-op when absent."""
    if (table(path, header) or {}).get(key) is None:
        return
    _rerender(path, header, key, lambda _existing: _DELETE)


def _top_level_span(lines: list[str], key: str) -> tuple[int, int] | None:
    """``[start, end)`` lines of a top-level ``key = ...`` assignment (may span lines)."""
    first_header = next((i for i, line in enumerate(lines) if _HEADER_RE.match(line)), len(lines))
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    for i in range(first_header):
        if not pattern.match(lines[i]):
            continue
        for j in range(i + 1, min(first_header, i + 200) + 1):
            try:
                tomllib.loads("".join(lines[i:j]))
            except tomllib.TOMLDecodeError:
                continue
            return i, j
        return None
    return None


def ensure_top_level_list_values(path: Path, key: str, values: list[str], *, default: list[str] | None = None) -> None:
    """Make the top-level ``key = [...]`` list contain ``values`` (appended, deduped).

    When the key is absent it is created as ``default + values`` (deduped).
    Everything else in the file stays byte-identical; an unparsable file is refused.
    """
    original = _read_text(path)
    data = _parse(original, path)
    existing = data.get(key)
    if existing is not None and not (isinstance(existing, list) and all(isinstance(v, str) for v in existing)):
        raise TomlEditError(f"{path}: {key} is not a list of strings")
    lines = original.splitlines(keepends=True)
    if existing is not None:
        merged = list(existing) + [v for v in values if v not in existing]
        if merged == existing:
            return
        span = _top_level_span(lines, key)
        if span is None:
            raise TomlEditError(f"{path}: cannot locate top-level {key}")
        new_lines = lines[: span[0]] + [f"{key} = {_render_value(merged)}\n"] + lines[span[1] :]
    else:
        merged = list(dict.fromkeys([*(default or []), *values]))
        line = f"{key} = {_render_value(merged)}\n"
        first_header = next((i for i, ln in enumerate(lines) if _HEADER_RE.match(ln)), None)
        if first_header is None:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            new_lines = lines + ([] if not lines else ["\n"]) + [line]
        else:
            pos = first_header
            while pos > 0 and (not lines[pos - 1].strip() or lines[pos - 1].lstrip().startswith("#")):
                pos -= 1
            new_lines = lines[:pos] + [line, "\n"] + lines[pos:]
    new = "".join(new_lines)
    if _parse(new, path).get(key) != merged:
        raise TomlEditError(f"{path}: {key} did not round-trip")
    _atomic_write(path, new)
