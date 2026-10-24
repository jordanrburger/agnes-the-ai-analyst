from __future__ import annotations

import os
import shutil
import sys

_WINDOWS_LAUNCHABLE = (".exe", ".cmd", ".bat")


def _is_windows() -> bool:
    return sys.platform == "win32"


def resolve_client(name: str) -> str | None:
    if not _is_windows():
        return shutil.which(name)
    directories = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    for ext in _WINDOWS_LAUNCHABLE:
        for directory in directories:
            candidate = os.path.join(directory, name + ext)
            if os.path.isfile(candidate):
                return candidate
    return None
