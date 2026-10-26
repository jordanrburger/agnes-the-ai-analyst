from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path


def holds_text(path: Path, text: str) -> bool:
    try:
        return path.read_text(encoding="utf-8") == text
    except (OSError, UnicodeError):
        return False


def write_private(target: Path, data: bytes, mode: int) -> None:
    fd, tmp_str = tempfile.mkstemp(prefix=f".{target.stem}.", dir=str(target.parent))
    tmp_path = Path(tmp_str)
    try:
        try:
            os.write(fd, data)
            try:
                os.fchmod(fd, mode)
            except (AttributeError, NotImplementedError, OSError):
                pass
        finally:
            os.close(fd)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _holds_with_mode(target: Path, data: bytes, mode: int) -> bool:
    try:
        if target.read_bytes() != data:
            return False
        if sys.platform != "win32" and stat.S_IMODE(target.stat().st_mode) != mode:
            os.chmod(target, mode)
    except OSError:
        return False
    return True


def write_private_if_changed(target: Path, data: bytes, mode: int) -> None:
    if not _holds_with_mode(target, data, mode):
        write_private(target, data, mode)
