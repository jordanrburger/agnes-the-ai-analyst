from __future__ import annotations

import unicodedata
from collections.abc import Iterable

ALWAYS_LOCAL_PATHS: tuple[str, ...] = (
    ".scout-logs/",
    ".scout-cache/",
    ".claude/",
    ".venv/",
    ".obsidian/",
    ".pytest_cache/",
    ".mcp.json",
    ".env*",
    ".scout-state/",
)

ALWAYS_SYNCED_STATE_FILES: frozenset[str] = frozenset(
    {".scout-state/schedule.yaml", ".scout-state/id-map.json", ".scout-state/privacy-policy.json"}
)

_MAX_ENTRY_CHARS = 512


class InvalidLocalOnlyPath(ValueError):
    pass


def normalize_entry(raw: object) -> str:
    if not isinstance(raw, str):
        raise InvalidLocalOnlyPath("a Local-Only Path is a string")
    entry = raw.strip().replace("\\", "/")
    while entry.startswith("./"):
        entry = entry[2:]
    if not entry or len(entry) > _MAX_ENTRY_CHARS:
        raise InvalidLocalOnlyPath("a Local-Only Path is a non-empty relative path")
    if entry.startswith("/") or any(ch in entry for ch in ("\x00", "\n", "\r")):
        raise InvalidLocalOnlyPath("a Local-Only Path is relative to the repository root")
    if entry.endswith("/**"):
        entry = entry[:-2]
    folder = entry.endswith("/")
    parts = entry.rstrip("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InvalidLocalOnlyPath("a Local-Only Path has no empty, '.' or '..' segment")
    return "/".join(parts) + ("/" if folder else "")


def normalize_entries(raw: Iterable[object]) -> list[str]:
    return list(dict.fromkeys(normalize_entry(item) for item in raw))


def valid_entries(raw: Iterable[object]) -> list[str]:
    kept: list[str] = []
    for item in raw:
        try:
            kept.append(normalize_entry(item))
        except InvalidLocalOnlyPath:
            continue
    return list(dict.fromkeys(kept))


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _matches(path: str, entry: str) -> bool:
    entry = _fold(entry)
    if entry.endswith("*"):
        return path.startswith(entry[:-1])
    if entry.endswith("/"):
        return path.startswith(entry)
    return path == entry or path.startswith(entry + "/")


def is_local_only(path: str, entries: Iterable[str]) -> bool:
    folded = _fold(path)
    if any(_matches(folded, entry) for entry in entries):
        return True
    if folded in ALWAYS_SYNCED_STATE_FILES:
        return False
    return any(_matches(folded, entry) for entry in ALWAYS_LOCAL_PATHS)


def is_secret_file(path: str) -> bool:
    segments = _fold(path).split("/")
    name = segments[-1]
    return (
        ".scout-secrets" in segments[:-1]
        or name == ".mcp.json"
        or name.startswith(".env")
        or name.endswith(".pem")
        or name.startswith("id_rsa")
    )


def top_folder(path: str) -> str:
    head, sep, _ = path.partition("/")
    return f"{head}/" if sep else head
