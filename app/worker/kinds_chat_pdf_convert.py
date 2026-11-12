from __future__ import annotations

import contextlib
import logging
import os
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.chat import pdf_conversion
from app.chat.workdir import contained_upload_path, user_uploads_dir
from app.worker.registry import Deferred
from src.ingest.convert import ConversionBusy, ConversionError, convert_office_to_pdf
from src.repositories import chat_upload_conversions_repo, chat_uploads_repo
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

BUSY_RETRY_AFTER = timedelta(seconds=30)


def _skipped(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "reason": reason}


def _finish(
    repo,
    owner_email: str,
    upload_id: str,
    filename: str,
    status: str,
    error_class: str | None = None,
    derived_name: str | None = None,
) -> dict[str, Any]:
    applied = repo.finish(upload_id, status, error_class=error_class, derived_name=derived_name)
    if not applied:
        return {"status": "superseded", "upload_id": upload_id}
    pdf_conversion.record_outcome(owner_email, upload_id, filename, status, error_class)
    return {"status": status, "error_class": error_class, "upload_id": upload_id}


def _fd_path(fd: int) -> Path:
    try:
        return Path(os.readlink(f"/proc/self/fd/{fd}"))
    except OSError:
        import fcntl

        try:
            raw = fcntl.fcntl(fd, fcntl.F_GETPATH, b"\0" * 1024)
        except (OSError, AttributeError) as exc:
            raise OSError("cannot resolve the upload directory") from exc
        return Path(raw.split(b"\0", 1)[0].decode())


def _install_derived(converted: Path, parent: Path, name: str, root: Path) -> None:
    partial = f".{name}.{uuid.uuid4().hex}.part"
    dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        opened = os.fstat(dir_fd)
        expected = os.stat(parent)
        if (opened.st_dev, opened.st_ino) != (expected.st_dev, expected.st_ino):
            raise OSError("upload directory changed during conversion")
        if not _fd_path(dir_fd).resolve().is_relative_to(root):
            raise OSError("upload directory left the upload tree during conversion")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(partial, flags, 0o600, dir_fd=dir_fd)
        try:
            with os.fdopen(fd, "wb") as out, converted.open("rb") as src:
                shutil.copyfileobj(src, out)
            os.replace(partial, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(partial, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)


def run_chat_upload_pdf_convert(payload: dict) -> dict:
    upload_id = str(payload.get("upload_id") or "")
    owner_email = str(payload.get("owner_email") or "")
    if not upload_id or not owner_email:
        return _skipped("payload incomplete")
    try:
        repo = chat_upload_conversions_repo()
        uploads = chat_uploads_repo()
    except RequiresPostgresBackend:
        return _skipped("requires the Postgres app-state backend")
    row = repo.get(upload_id)
    if row is None or row["status"] != pdf_conversion.STATUS_PENDING or row["owner_email"] != owner_email:
        return _skipped("no pending conversion")
    upload = uploads.get(upload_id)
    source = contained_upload_path(owner_email, upload) if upload and upload["owner_email"] == owner_email else None
    if upload is None or source is None or not source.is_file():
        return _finish(repo, owner_email, upload_id, "", pdf_conversion.STATUS_FAILED, "source_missing")
    filename = str(upload["filename"])
    cfg = pdf_conversion.settings()
    if not cfg.enabled:
        return _finish(repo, owner_email, upload_id, filename, pdf_conversion.STATUS_UNAVAILABLE, "disabled")
    refusal = pdf_conversion.check_source(source, filename, cfg)
    if refusal is not None:
        return _finish(repo, owner_email, upload_id, filename, *refusal)
    if not pdf_conversion.soffice_available():
        return _finish(repo, owner_email, upload_id, filename, pdf_conversion.STATUS_UNAVAILABLE, "soffice_missing")
    if pdf_conversion.isolation_blocks(source, filename):
        return _finish(
            repo,
            owner_email,
            upload_id,
            filename,
            pdf_conversion.STATUS_UNAVAILABLE,
            pdf_conversion.ERROR_ISOLATION_UNAVAILABLE,
        )
    converted: Path | None = None
    try:
        converted = convert_office_to_pdf(
            source, filename, timeout=cfg.timeout_s, isolate_network=True, wait_for_lock=False
        )
        if converted.stat().st_size > cfg.max_output_bytes:
            return _finish(repo, owner_email, upload_id, filename, pdf_conversion.STATUS_FAILED, "output_too_large")
        derived_name = pdf_conversion.derived_pdf_name(filename)
        latest = repo.get(upload_id)
        if latest is None or latest["status"] != pdf_conversion.STATUS_PENDING:
            return _skipped("conversion no longer pending")
        current = contained_upload_path(owner_email, upload)
        if current is None or current.parent != source.parent:
            return _finish(repo, owner_email, upload_id, filename, pdf_conversion.STATUS_FAILED, "store_failed")
        _install_derived(converted, current.parent, derived_name, user_uploads_dir(owner_email).resolve())
    except ConversionBusy:
        return Deferred(run_after=datetime.now(UTC) + BUSY_RETRY_AFTER)
    except ConversionError as exc:
        return _finish(
            repo,
            owner_email,
            upload_id,
            filename,
            pdf_conversion.STATUS_FAILED,
            exc.error_class or "conversion_error",
        )
    except OSError:
        logger.warning("chat pdf conversion: could not store the derived PDF for %s", upload_id, exc_info=True)
        return _finish(repo, owner_email, upload_id, filename, pdf_conversion.STATUS_FAILED, "store_failed")
    finally:
        if converted is not None:
            shutil.rmtree(converted.parent, ignore_errors=True)
    return _finish(
        repo,
        owner_email,
        upload_id,
        filename,
        pdf_conversion.STATUS_READY,
        None,
        derived_name=derived_name,
    )
