from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from pathlib import Path
from typing import Any


class TomlEditError(Exception):
    pass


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
    return _parse(_read_text(path), path)


def _dig(data: dict, header: str) -> Any:
    node: Any = data
    for part in header.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def table(path: Path, header: str) -> dict | None:
    found = _dig(read_toml(path), header)
    return found if isinstance(found, dict) else None


def _headers(lines: list[str]) -> list[tuple[int, str, bool]]:
    out = []
    for i, line in enumerate(lines):
        m = _HEADER_RE.match(line)
        if m:
            out.append((i, m.group(2).strip(), m.group(1) == "[["))
    return out


def _span(lines: list[str], header: str) -> tuple[int, int] | None:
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
    tail = end
    while tail - 1 > start and (not lines[tail - 1].strip() or lines[tail - 1].lstrip().startswith("#")):
        tail -= 1
    return tail


def _same_table(actual: Any, expected: Any) -> bool:
    if not isinstance(actual, dict) or not isinstance(expected, dict):
        return False
    return all(actual.get(k) == v for k, v in expected.items()) and all(
        isinstance(v, dict) for k, v in actual.items() if k not in expected
    )


def replace_table(path: Path, header: str, body: str) -> None:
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


def remove_table(path: Path, header: str, *, exact: bool = False) -> bool:
    original = _read_text(path)
    _parse(original, path)
    lines = original.splitlines(keepends=True)
    hdrs = _headers(lines)
    prefix = header + "."
    spans = [
        (idx, hdrs[n + 1][0] if n + 1 < len(hdrs) else len(lines))
        for n, (idx, name, _is_array) in enumerate(hdrs)
        if name == header or (not exact and name.startswith(prefix))
    ]
    if not spans:
        return False
    for start, end in reversed(spans):
        if end == len(lines):
            lines = lines[:start]
            while lines and not lines[-1].strip():
                lines.pop()
        else:
            lines = lines[:start] + lines[_tail(lines, start, end) :]
    new = "".join(lines)
    parsed = _parse(new, path)
    remaining = _dig(parsed, header)
    if exact:
        if isinstance(remaining, dict) and any(not isinstance(v, dict) for v in remaining.values()):
            raise TomlEditError(f"{path}: [{header}] is still defined after removal")
    elif remaining is not None:
        raise TomlEditError(f"{path}: [{header}] is still defined after removal")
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
    return f"[{header}]\n{_render_body(values)}"


_DELETE = object()


def _rerender(path: Path, header: str, key: str, update) -> None:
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
    def update(existing):
        merged = list(existing or [])
        for v in values:
            if v not in merged:
                merged.append(v)
        return merged

    _rerender(path, header, key, update)


def merge_inline_map(path: Path, header: str, key: str, items: dict[str, str]) -> None:
    _rerender(path, header, key, lambda existing: {**(existing or {}), **items})


def set_value(path: Path, header: str, key: str, value: Any) -> None:
    _rerender(path, header, key, lambda _existing: value)


def remove_list_values(path: Path, header: str, key: str, values: list[str]) -> None:
    if (table(path, header) or {}).get(key) is None:
        return

    def update(existing):
        kept = [v for v in (existing or []) if v not in values]
        return kept or _DELETE

    _rerender(path, header, key, update)


def remove_map_keys(path: Path, header: str, key: str, names: list[str]) -> None:
    if (table(path, header) or {}).get(key) is None:
        return

    def update(existing):
        kept = {k: v for k, v in (existing or {}).items() if k not in names}
        return kept or _DELETE

    _rerender(path, header, key, update)


def remove_key(path: Path, header: str, key: str) -> None:
    if (table(path, header) or {}).get(key) is None:
        return
    _rerender(path, header, key, lambda _existing: _DELETE)


def _top_level_span(lines: list[str], key: str) -> tuple[int, int] | None:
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


def _insert_top_level(lines: list[str], line: str) -> list[str]:
    first_header = next((i for i, ln in enumerate(lines) if _HEADER_RE.match(ln)), None)
    if first_header is None:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += "\n"
        return lines + ([] if not lines else ["\n"]) + [line]
    pos = first_header
    while pos > 0 and (not lines[pos - 1].strip() or lines[pos - 1].lstrip().startswith("#")):
        pos -= 1
    return lines[:pos] + [line, "\n"] + lines[pos:]


def set_top_level_value(path: Path, key: str, value: Any) -> None:
    original = _read_text(path)
    lines = original.splitlines(keepends=True)
    line = f"{key} = {_render_value(value)}\n"
    if key in _parse(original, path):
        span = _top_level_span(lines, key)
        if span is None:
            raise TomlEditError(f"{path}: cannot locate top-level {key}")
        new_lines = lines[: span[0]] + [line] + lines[span[1] :]
    else:
        new_lines = _insert_top_level(lines, line)
    new = "".join(new_lines)
    if _parse(new, path).get(key) != value:
        raise TomlEditError(f"{path}: {key} did not round-trip")
    _atomic_write(path, new)


def remove_top_level_key(path: Path, key: str) -> bool:
    original = _read_text(path)
    lines = original.splitlines(keepends=True)
    span = _top_level_span(lines, key) if key in _parse(original, path) else None
    if span is None:
        return False
    start, end = span
    if end < len(lines) and not lines[end].strip():
        end += 1
    elif end == len(lines) and start > 0 and not lines[start - 1].strip():
        start -= 1
    new = "".join(lines[:start] + lines[end:])
    if key in _parse(new, path):
        raise TomlEditError(f"{path}: {key} is still set after removal")
    _atomic_write(path, new)
    return True


def ensure_top_level_list_values(path: Path, key: str, values: list[str], *, default: list[str] | None = None) -> None:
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
        new_lines = _insert_top_level(lines, f"{key} = {_render_value(merged)}\n")
    new = "".join(new_lines)
    if _parse(new, path).get(key) != merged:
        raise TomlEditError(f"{path}: {key} did not round-trip")
    _atomic_write(path, new)


def remove_top_level_list_values(path: Path, key: str, values: list[str], *, drop_if: list[str] | None = None) -> bool:
    original = _read_text(path)
    existing = _parse(original, path).get(key)
    if not isinstance(existing, list) or not any(v in existing for v in values):
        return False
    if not all(isinstance(v, str) for v in existing):
        raise TomlEditError(f"{path}: {key} is not a list of strings")
    remaining = [v for v in existing if v not in values]
    if drop_if is not None and remaining == drop_if:
        return remove_top_level_key(path, key)
    lines = original.splitlines(keepends=True)
    span = _top_level_span(lines, key)
    if span is None:
        raise TomlEditError(f"{path}: cannot locate top-level {key}")
    new = "".join(lines[: span[0]] + [f"{key} = {_render_value(remaining)}\n"] + lines[span[1] :])
    if _parse(new, path).get(key) != remaining:
        raise TomlEditError(f"{path}: {key} did not round-trip")
    _atomic_write(path, new)
    return True
