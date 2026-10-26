from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable

FOLDER_DOMAIN = "agnes-folder-v1:"
FINGERPRINT_LENGTH = 32
_WINDOWS = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\)")
_DRIVE_ROOT = re.compile(r"[a-z]:")
_FINGERPRINT = re.compile(rf"[0-9a-f]{{{FINGERPRINT_LENGTH}}}")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _normalise(path: str) -> str:
    if _WINDOWS.match(path):
        path = path.replace("\\", "/").translate(_ASCII_LOWER)
    stripped = path.rstrip("/")
    if not stripped or _DRIVE_ROOT.fullmatch(stripped):
        return stripped + "/"
    return stripped


def folder_fingerprint(path: str | None) -> str | None:
    if not path or not path.strip():
        return None
    data = (FOLDER_DOMAIN + _normalise(path)).encode("utf-8", "surrogateescape")
    return hashlib.sha256(data).hexdigest()[:FINGERPRINT_LENGTH]


def parse_fingerprint(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value if _FINGERPRINT.fullmatch(value) else None


def folder_counts(
    sessions: Iterable[tuple[str, str | None, bool]], cwds: Iterable[tuple[str, str | None]]
) -> tuple[int, int]:
    rows = list(sessions)
    folders_by_session = {session_file: {folder} if folder else set() for session_file, folder, _ in rows}
    for session_file, cwd in cwds:
        found = folders_by_session.get(session_file)
        fingerprint = folder_fingerprint(cwd)
        if found is not None and fingerprint:
            found.add(fingerprint)
    folders = set().union(*folders_by_session.values())
    return len(folders), sum(1 for session_file, _, counted in rows if counted and folders_by_session[session_file])
