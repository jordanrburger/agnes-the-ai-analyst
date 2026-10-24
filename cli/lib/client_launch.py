from __future__ import annotations

import shutil
import sys

_WINDOWS_LAUNCHABLE = (".exe", ".cmd", ".bat")


def _is_windows() -> bool:
    return sys.platform == "win32"


def resolve_client(name: str) -> str | None:
    if not _is_windows():
        return shutil.which(name)
    for ext in _WINDOWS_LAUNCHABLE:
        found = shutil.which(name + ext)
        if found:
            return found
    return None
