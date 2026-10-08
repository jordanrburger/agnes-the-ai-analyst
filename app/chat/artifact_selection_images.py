from __future__ import annotations

import logging
import re
import secrets
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.chat.workdir import (
    SESSION_UPLOADS_LINKED,
    SESSION_UPLOADS_NO_SESSION,
    UPLOADS_DIRNAME,
    link_session_uploads,
    session_dir_for,
    user_uploads_dir,
)

logger = logging.getLogger(__name__)

__all__ = [
    "PLACEHOLDER_NAME",
    "PLACEHOLDER_PATH",
    "SelectionImageStaging",
    "discard_staged",
]

PLACEHOLDER_NAME = "artifact-selection-00000000-000000-00000000-0.png"
PLACEHOLDER_PATH = f"{UPLOADS_DIRNAME}/{PLACEHOLDER_NAME}"
_STAGED_NAME_RE = re.compile(r"^artifact-selection-\d{8}-\d{6}-[0-9a-f]{8}-\d\.png$")


def _image_name(stamp: str, token: str, index: int) -> str:
    return f"artifact-selection-{stamp}-{token}-{index}.png"


def _remove(user_email: str, chat_id: str, names: list[str], repo: Any) -> None:
    uploads = user_uploads_dir(user_email)
    try:
        session_uploads: Path | None = session_dir_for(user_email, chat_id) / UPLOADS_DIRNAME
    except ValueError:
        session_uploads = None
    for name in names:
        if not _STAGED_NAME_RE.match(name or ""):
            continue
        candidates = [uploads / name, uploads / f".{name}.part"]
        if session_uploads is not None:
            candidates.append(session_uploads / name)
        for path in candidates:
            try:
                if path.is_symlink() or path.is_file():
                    path.unlink(missing_ok=True)
            except OSError:
                logger.warning("selection images: could not remove %s", path, exc_info=True)
        if repo is None:
            continue
        try:
            repo.delete_by_filename(user_email, name)
        except Exception:
            logger.warning("selection images: could not unscope %s", name, exc_info=True)


def _uploads_repo() -> Any:
    from src.repositories import chat_uploads_repo

    return chat_uploads_repo()


def discard_staged(user_email: str, chat_id: str, names: list[str]) -> None:
    if not names:
        return
    try:
        repo = _uploads_repo()
    except Exception:
        logger.warning("selection images: uploads repository unavailable while discarding", exc_info=True)
        repo = None
    _remove(user_email, chat_id, list(names), repo)


def _write(user_email: str, chat_id: str, pngs: list[bytes]) -> list[str | None]:
    try:
        session_dir_for(user_email, chat_id)
        repo = _uploads_repo()
        uploads = user_uploads_dir(user_email)
        uploads.mkdir(parents=True, exist_ok=True)
    except Exception:
        logger.warning("selection images: cannot stage for chat %r; images dropped", chat_id, exc_info=True)
        return [None] * len(pngs)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    token = secrets.token_hex(4)
    slots: list[str | None] = []
    for index, png in enumerate(pngs, start=1):
        name = _image_name(stamp, token, index)
        try:
            part = uploads / f".{name}.part"
            part.write_bytes(png)
            part.replace(uploads / name)
            repo.record_upload(owner_email=user_email, chat_id=chat_id, filename=name)
        except Exception:
            logger.warning("selection images: could not stage %s for chat %s", name, chat_id, exc_info=True)
            _remove(user_email, chat_id, [name], repo)
            slots.append(None)
            continue
        slots.append(name)
    written = [name for name in slots if name]
    if not written:
        return slots
    try:
        outcome = link_session_uploads(user_email, chat_id, written)
        if outcome not in (SESSION_UPLOADS_LINKED, SESSION_UPLOADS_NO_SESSION):
            raise OSError(f"unexpected exposure outcome {outcome!r}")
    except Exception:
        logger.warning("selection images: could not expose images to the session of %s", chat_id, exc_info=True)
        _remove(user_email, chat_id, written, repo)
        return [None] * len(pngs)
    return slots


class SelectionImageStaging:
    def __init__(self, user_email: str, chat_id: str) -> None:
        self.user_email = user_email
        self.chat_id = chat_id
        self._lock = threading.Lock()
        self._names: list[str] = []
        self._closed = False
        self._kept = False

    @property
    def names(self) -> list[str]:
        with self._lock:
            return list(self._names)

    def stage(self, pngs: list[bytes]) -> list[str | None]:
        if not pngs:
            return []
        with self._lock:
            if self._closed:
                return [None] * len(pngs)
            slots = _write(self.user_email, self.chat_id, list(pngs))
            self._names.extend(name for name in slots if name)
        return [f"{UPLOADS_DIRNAME}/{name}" if name else None for name in slots]

    def keep(self) -> None:
        with self._lock:
            self._kept = True

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            names = [] if self._kept else list(self._names)
            self._names = [] if not self._kept else self._names
        if names:
            discard_staged(self.user_email, self.chat_id, names)
