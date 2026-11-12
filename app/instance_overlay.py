from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Self

from fastapi import HTTPException

from src.overlay_merge import deep_merge

logger = logging.getLogger(__name__)


class OverlayWriteLock:
    def __init__(self) -> None:
        self._thread_lock = threading.Lock()
        self._fd: int | None = None

    def locked(self) -> bool:
        return self._thread_lock.locked()

    def __enter__(self) -> Self:
        import fcntl

        from app.secrets import _state_dir

        self._thread_lock.acquire()
        try:
            lock_path = _state_dir() / "instance.yaml.lock"
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
            except BaseException:
                os.close(fd)
                raise
            self._fd = fd
        except BaseException:
            self._thread_lock.release()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        import fcntl

        fd, self._fd = self._fd, None
        try:
            if fd is not None:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
        finally:
            self._thread_lock.release()


overlay_write_lock = OverlayWriteLock()


def overlay_path() -> Path:
    from app.secrets import _state_dir

    return _state_dir() / "instance.yaml"


def load_raw_overlay() -> dict:
    import yaml

    path = overlay_path()
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text())
    except Exception as e:
        logger.exception("server-config/overlay: refusing to read corrupt overlay at %s", path)
        raise HTTPException(
            status_code=500,
            detail=f"cannot read the instance.yaml overlay at {path}: {e}",
        ) from e
    from app.instance_config import normalize_renamed_feature_keys

    return normalize_renamed_feature_keys(data) if isinstance(data, dict) else {}


def write_overlay_sections(config_path: Path, sections: dict[str, dict[str, Any]]) -> None:
    import yaml

    overlay_payload: dict[str, Any] = {}
    if config_path.exists():
        try:
            overlay_payload = yaml.safe_load(config_path.read_text()) or {}
        except Exception as e:
            logger.exception("server-config: refusing to overwrite corrupt overlay at %s", config_path)
            raise HTTPException(
                status_code=500,
                detail=f"refusing to overwrite corrupt overlay at {config_path} ({e}); "
                "back up and remove the file, or fix it by hand",
            ) from e
    from app.instance_config import normalize_renamed_feature_keys

    overlay_payload = deep_merge(
        normalize_renamed_feature_keys(overlay_payload), normalize_renamed_feature_keys(sections)
    )

    tmp_path = config_path.with_suffix(config_path.suffix + ".tmp")
    tmp_path.write_text(yaml.dump(overlay_payload, default_flow_style=False, sort_keys=False))
    os.chmod(tmp_path, 0o600)
    os.replace(tmp_path, config_path)
