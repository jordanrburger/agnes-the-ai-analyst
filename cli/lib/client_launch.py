from __future__ import annotations

import os
import shutil

_WINDOWS_LAUNCHABLE = (".exe", ".cmd", ".bat")
_WINDOWS_SHELL_SCRIPTS = (".cmd", ".bat")


def resolve_client(name: str) -> str | None:
    if os.name != "nt":
        return shutil.which(name)
    for ext in _WINDOWS_LAUNCHABLE:
        found = shutil.which(name + ext)
        if found:
            return found
    return None


def client_argv(name: str) -> list[str] | None:
    found = resolve_client(name)
    if found is None:
        return None
    if os.name == "nt" and found.lower().endswith(_WINDOWS_SHELL_SCRIPTS):
        return ["cmd", "/c", found]
    return [found]
