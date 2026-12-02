from __future__ import annotations

import shlex
import subprocess
import sys


def quote_launcher(path: str) -> str:
    if sys.platform == "win32":
        return subprocess.list2cmdline([path])
    return shlex.quote(path)


def unquote_launcher(text: str) -> str | None:
    if sys.platform == "win32":
        return text.strip('"')
    try:
        tokens = shlex.split(text)
    except ValueError:
        return None
    return tokens[0] if len(tokens) == 1 else None
