from __future__ import annotations

import logging
import re
import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.chat.sandbox_uploads import UploadEntry, has_convertible_extension
from app.chat.workdir import UPLOADS_OBJECTS_DIRNAME
from app.instance_config import get_value
from app.switches import switch_value
from src.audit_helpers import log_safe
from src.ingest.convert import (
    ConversionError,
    ExternalReferenceRefused,
    is_scanned_for_external_references,
    network_isolation_available,
    refuse_external_references,
    refuse_oversized_office_markup,
)
from src.job_priority import PERSON_WAITING
from src.repository_errors import RequiresPostgresBackend

logger = logging.getLogger(__name__)

JOB_KIND = "chat-upload-pdf-convert"

DEFAULT_MAX_INPUT_BYTES = 48 * 1024 * 1024
DEFAULT_TIMEOUT_S = 120
MAX_TIMEOUT_S = 600
DEFAULT_MAX_OUTPUT_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_PENDING_PER_USER = 3

RECONCILE_GRACE = timedelta(minutes=2)
ISOLATION_RETRY_AFTER = timedelta(minutes=10)
ERROR_ISOLATION_UNAVAILABLE = "network_isolation_unavailable"

STATUS_PENDING = "pending"
STATUS_READY = "ready"
STATUS_FAILED = "failed"
STATUS_REFUSED = "refused"
STATUS_UNAVAILABLE = "unavailable"

_OLE_SIGNATURE = bytes.fromhex("d0cf11e0a1b11ae1")
_ZIP_SIGNATURE = b"PK\x03\x04"
_HEADER_CHECKED = {
    ".doc": (_OLE_SIGNATURE, _ZIP_SIGNATURE, b"{\\rtf", b"<"),
    ".ppt": (_OLE_SIGNATURE, _ZIP_SIGNATURE),
    ".rtf": (b"{\\rtf",),
    ".odt": (_ZIP_SIGNATURE,),
    ".odp": (_ZIP_SIGNATURE,),
}

_UPLOAD_ID_RE = re.compile(r"^cup_[0-9a-f]{16}$")


@dataclass(frozen=True)
class PdfConversionSettings:
    enabled: bool
    max_input_bytes: int
    timeout_s: int
    max_output_bytes: int
    max_pending_per_user: int


def _positive_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return number if number > 0 else default


def settings() -> PdfConversionSettings:
    return PdfConversionSettings(
        enabled=bool(switch_value("chat_pdf_conversion")),
        max_input_bytes=_positive_int(
            get_value("chat", "pdf_conversion", "max_input_bytes", default=None), DEFAULT_MAX_INPUT_BYTES
        ),
        timeout_s=min(
            _positive_int(get_value("chat", "pdf_conversion", "timeout_s", default=None), DEFAULT_TIMEOUT_S),
            MAX_TIMEOUT_S,
        ),
        max_output_bytes=_positive_int(
            get_value("chat", "pdf_conversion", "max_output_bytes", default=None), DEFAULT_MAX_OUTPUT_BYTES
        ),
        max_pending_per_user=_positive_int(
            get_value("chat", "pdf_conversion", "max_pending_per_user", default=None), DEFAULT_MAX_PENDING_PER_USER
        ),
    )


def upload_id_for(path: Path) -> str | None:
    if path.parent.parent.name != UPLOADS_OBJECTS_DIRNAME or not _UPLOAD_ID_RE.fullmatch(path.parent.name):
        return None
    return path.parent.name


def derived_pdf_name(filename: str) -> str:
    return f"{filename}.pdf"


def idempotency_key(upload_id: str, size: int, mtime_ns: int) -> str:
    return f"chat-pdf:{upload_id}:{size}:{mtime_ns}"


def soffice_available() -> bool:
    return shutil.which("soffice") is not None


def _has_expected_header(path: Path, filename: str) -> bool:
    expected = _HEADER_CHECKED.get(Path(filename).suffix.lower())
    if expected is None:
        return True
    try:
        with path.open("rb") as handle:
            head = handle.read(4096).lstrip(b"\xef\xbb\xbf \t\r\n")
    except OSError:
        return False
    return head.startswith(expected)


def check_source(path: Path, filename: str, cfg: PdfConversionSettings) -> tuple[str, str] | None:
    try:
        size = path.stat().st_size
    except OSError:
        return STATUS_FAILED, "source_missing"
    if size > cfg.max_input_bytes:
        return STATUS_REFUSED, "input_too_large"
    if not _has_expected_header(path, filename):
        return STATUS_REFUSED, "invalid_format"
    try:
        refuse_oversized_office_markup(path, filename)
    except ConversionError as exc:
        if "unreadable OOXML archive" in str(exc):
            return STATUS_REFUSED, "invalid_archive"
        return STATUS_REFUSED, "markup_too_large"
    try:
        refuse_external_references(path, filename)
    except ExternalReferenceRefused:
        return STATUS_REFUSED, "external_references"
    except ConversionError:
        return STATUS_REFUSED, "invalid_archive"
    return None


def isolation_blocks(path: Path, filename: str) -> bool:
    return not is_scanned_for_external_references(path, filename) and not network_isolation_available()


def record_outcome(
    owner_email: str, upload_id: str, filename: str, status: str, error_class: str | None = None
) -> None:
    user_id = None
    try:
        from src.repositories import users_repo

        user = users_repo().get_by_email(owner_email)
        user_id = str(user["id"]) if user else None
    except Exception:
        logger.debug("pdf_conversion: could not resolve the audit actor", exc_info=True)
    log_safe(
        user_id=user_id,
        action="chat_upload.pdf_conversion",
        resource=f"chat_upload:{upload_id}",
        params={
            "upload_id": upload_id,
            "status": status,
            "error_class": error_class,
            "extension": Path(filename).suffix.lower(),
        },
        result="success" if status == STATUS_READY else f"{status}:{error_class or 'unknown'}",
    )


@dataclass(frozen=True)
class ConversionOutcome:
    kind: str
    derived: UploadEntry | None = None


UNSUPPORTED = ConversionOutcome("unsupported")
PENDING = ConversionOutcome("pending")
DEFERRED = ConversionOutcome("deferred")
BLOCKED = ConversionOutcome("blocked")


def _derived_entry(entry: UploadEntry, derived_name: str | None) -> UploadEntry | None:
    if derived_name != derived_pdf_name(entry.name):
        return None
    path = entry.path.parent / derived_name
    try:
        if path.is_symlink() or not path.is_file():
            return None
        stat = path.stat()
    except OSError:
        return None
    return UploadEntry(name=derived_name, path=path, size=stat.st_size, mtime_ns=stat.st_mtime_ns, inode=stat.st_ino)


def _enqueue(owner_email: str, chat_id: str, upload_id: str, entry: UploadEntry) -> None:
    from src.repositories import jobs_repo

    try:
        jobs_repo().enqueue(
            JOB_KIND,
            {"upload_id": upload_id, "owner_email": owner_email, "chat_id": chat_id},
            priority=PERSON_WAITING,
            idempotency_key=idempotency_key(upload_id, entry.size, entry.mtime_ns),
        )
    except Exception:
        logger.warning("pdf_conversion: could not enqueue %s for %s", JOB_KIND, upload_id, exc_info=True)


def _job_is_live(upload_id: str) -> bool:
    from src.repositories import jobs_repo

    live = jobs_repo().list_by_idempotency_prefix(f"chat-pdf:{upload_id}:", statuses=("queued", "running"))
    return bool(live)


def reconcile_row(repo, owner_email: str, row: dict) -> bool:
    updated_at = row.get("updated_at")
    if updated_at is not None:
        if updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        if datetime.now(UTC) - updated_at < RECONCILE_GRACE:
            return False
    upload_id = row["upload_id"]
    if _job_is_live(upload_id):
        return False
    if not repo.fail_if_pending(upload_id, "job_lost"):
        return False
    record_outcome(owner_email, upload_id, "", STATUS_FAILED, "job_lost")
    return True


def reconcile_pending(repo, owner_email: str) -> None:
    for row in repo.pending_rows(owner_email):
        reconcile_row(repo, owner_email, row)


def _unavailable_is_retryable(row: dict) -> bool:
    if row.get("error_class") != ERROR_ISOLATION_UNAVAILABLE:
        return soffice_available()
    updated_at = row.get("updated_at")
    if updated_at is None:
        return True
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)
    return datetime.now(UTC) - updated_at >= ISOLATION_RETRY_AFTER


class UploadConversions:
    def __init__(self, owner_email: str, chat_id: str) -> None:
        self._owner_email = owner_email
        self._chat_id = chat_id

    def resolve(self, entry: UploadEntry) -> ConversionOutcome:
        upload_id = upload_id_for(entry.path)
        if upload_id is None or not has_convertible_extension(entry.name):
            return UNSUPPORTED
        cfg = settings()
        if not cfg.enabled:
            return UNSUPPORTED
        try:
            from src.repositories import chat_upload_conversions_repo

            repo = chat_upload_conversions_repo()
        except RequiresPostgresBackend:
            return UNSUPPORTED
        try:
            return self._resolve(repo, cfg, upload_id, entry)
        except Exception:
            logger.warning("pdf_conversion: could not resolve conversion of %s", entry.name, exc_info=True)
            return UNSUPPORTED

    def retry_due(self, entry: UploadEntry) -> bool:
        upload_id = upload_id_for(entry.path)
        if upload_id is None or not has_convertible_extension(entry.name):
            return False
        try:
            from src.repositories import chat_upload_conversions_repo

            row = chat_upload_conversions_repo().get(upload_id)
        except Exception:
            logger.debug("pdf_conversion: could not check whether a retry is due for %s", entry.name, exc_info=True)
            return False
        return row is not None and row["status"] == STATUS_UNAVAILABLE and _unavailable_is_retryable(row)

    def _resolve(self, repo, cfg: PdfConversionSettings, upload_id: str, entry: UploadEntry) -> ConversionOutcome:
        row = repo.get(upload_id)
        if row is not None:
            status = row["status"]
            if status == STATUS_READY:
                derived = _derived_entry(entry, row.get("derived_name"))
                if derived is not None:
                    return ConversionOutcome(STATUS_READY, derived)
                if not self._reenter(repo, cfg, upload_id, status):
                    return DEFERRED
                row = repo.get(upload_id)
                status = STATUS_PENDING
            elif status == STATUS_UNAVAILABLE and _unavailable_is_retryable(row):
                if not self._reenter(repo, cfg, upload_id, status):
                    return DEFERRED
                row = repo.get(upload_id)
                status = STATUS_PENDING
            if status == STATUS_PENDING:
                if row is not None and self._reconcile_row(repo, row):
                    return BLOCKED
                _enqueue(self._owner_email, self._chat_id, upload_id, entry)
                return PENDING
            return BLOCKED
        refusal = check_source(entry.path, entry.name, cfg)
        if refusal is None and not soffice_available():
            refusal = (STATUS_UNAVAILABLE, "soffice_missing")
        if refusal is not None:
            repo.start(upload_id=upload_id, owner_email=self._owner_email, chat_id=self._chat_id)
            if repo.finish(upload_id, refusal[0], error_class=refusal[1]):
                record_outcome(self._owner_email, upload_id, entry.name, refusal[0], refusal[1])
            return BLOCKED
        self._reconcile_pending(repo)
        started = repo.try_start(
            upload_id=upload_id,
            owner_email=self._owner_email,
            chat_id=self._chat_id,
            max_pending=cfg.max_pending_per_user,
        )
        if not started:
            return DEFERRED
        _enqueue(self._owner_email, self._chat_id, upload_id, entry)
        return PENDING

    def _reenter(self, repo, cfg: PdfConversionSettings, upload_id: str, expected_status: str) -> bool:
        self._reconcile_pending(repo)
        return repo.enter_pending(
            upload_id,
            owner_email=self._owner_email,
            expected_status=expected_status,
            max_pending=cfg.max_pending_per_user,
        )

    def _reconcile_pending(self, repo) -> None:
        reconcile_pending(repo, self._owner_email)

    def _reconcile_row(self, repo, row: dict) -> bool:
        return reconcile_row(repo, self._owner_email, row)


def conversion_statuses(owner_email: str, upload_ids: list[str]) -> dict[str, str]:
    try:
        from src.repositories import chat_upload_conversions_repo

        repo = chat_upload_conversions_repo()
        statuses = repo.statuses(owner_email, upload_ids)
        if STATUS_PENDING in statuses.values():
            reconcile_pending(repo, owner_email)
            statuses = repo.statuses(owner_email, upload_ids)
        return statuses
    except Exception:
        logger.debug("pdf_conversion: could not read conversion statuses", exc_info=True)
        return {}
