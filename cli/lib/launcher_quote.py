from __future__ import annotations

import shlex
import subprocess
import sys


def quote_launcher(path: str) -> str:
    if sys.platform == "win32":
        return subprocess.list2cmdline([path])
    return shlex.quote(path)
