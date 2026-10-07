from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path


def _path() -> Path:
    from cli.config import _config_dir

    return _config_dir() / "telemetry.json"


def load() -> dict | None:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) and data.get("token") else None


def save(record: dict) -> None:
    target = _path()
    fd, tmp_str = tempfile.mkstemp(prefix=".telemetry.", dir=str(target.parent))
    tmp_path = Path(tmp_str)
    try:
        try:
            os.write(fd, json.dumps(record, indent=2).encode("utf-8"))
            try:
                os.fchmod(fd, 0o600)
            except (AttributeError, NotImplementedError, OSError):
                pass
        finally:
            os.close(fd)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def clear() -> None:
    _path().unlink(missing_ok=True)
