"""Chat workspace file upload endpoint.

POST /api/chat/uploads
  Auth: any user with chat access (require_chat_access — the same
  ResourceType.CHAT gate the rest of the chat API uses; Admin short-circuits).
  Accepts a multipart file upload plus metadata fields:
    - kind: "data" | "image" | "document"
    - chat_id: the chat this upload is attached to (required)
    - register_as_table: optional "true"/"false" (data files only)
    - table_name: optional name for the registered table

  Writes the file into the caller's per-user workspace under an ``uploads/``
  subdirectory (this endpoint enforces a per-file size cap), at a path derived
  from the upload id (``uploads/.objects/<id>/<filename>``) so two chats can
  each hold their own file of the same name. The original file name is what
  the chat sees: the sandbox path is always ``uploads/<filename>``. Uploading
  the same name again into the SAME chat replaces that chat's file; another
  chat's file of that name is never touched. ``chat_id`` is what makes the
  file DELIVERED only to the sandbox of the chat it was uploaded into
  (TEAG-212): ``src/repositories/chat_uploads_pg.py`` records the owning chat,
  and ``app/chat/sandbox_uploads.py`` filters every delivery path by it.
  Making the same upload visible in ANOTHER of the caller's own chats is a
  distinct, explicit action — see ``POST /api/chat/uploads/{upload_id}/attach``
  below.

  When register_as_table=true on a data file (CSV/parquet/XLSX), the file is
  also registered as a workspace-local queryable table by writing/refreshing
  an extract.duckdb under the workspace uploads area following the connector
  _meta contract.  The server-side admin table_registry is NOT mutated — the
  admin gate on /api/admin/register-table is unchanged.

GET /api/chat/uploads
  The caller's own uploads across every one of their own chats — the
  candidate list for "attach an existing upload" in another chat. Never
  another user's files.

POST /api/chat/uploads/{upload_id}/attach
  Adds ``chat_id`` (body) to an upload's visibility set. No file is copied —
  one physical file, a growing set of chats allowed to see it. RBAC: the
  upload must be owned by the caller, and ``chat_id`` must be one of the
  caller's OWN chats; either mismatch is a 404, never a 403, so this cannot be
  used to probe for the existence of another user's chat or upload. A chat
  that already has a different file of the same name refuses the attach with
  a 409.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shutil
import tempfile
from enum import Enum
from pathlib import Path

import duckdb
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from app.auth.access import require_chat_access
from app.chat.pdf_conversion import conversion_statuses
from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES, has_text_sidecar_extension
from app.chat.workdir import (
    UPLOAD_STORAGE_BY_ID,
    UPLOADS_DIRNAME,
    contained_upload_path,
    new_upload_id,
    remove_upload_storage,
    upload_storage_path,
    user_uploads_dir,
)
from app.corpus_ingest import create_single_file_artefact
from app.instance_config import get_instance_brand_short
from src.chat_upload_types import (
    SNIFFABLE_EXTENSIONS,
    accepted_extensions,
    content_signature_ok,
    describe_sniffed_mismatch,
    describe_unsupported,
    extension_of,
    is_accepted,
)
from src.corpus_allowlist import library_refusal
from src.ingest.csv_types import csv_relation
from src.ingest.spreadsheet import (
    LEGACY_XLS_REFUSAL,
    TEXT_COLUMNS_NOTE,
    ExcelExtensionUnavailable,
    SpreadsheetUnreadable,
    is_legacy_xls,
    open_xlsx,
)
from src.repository_errors import RequiresPostgresBackend
from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat", tags=["chat"])

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Per-file cap for chat uploads.  Set well under the 100 MB workspace sync
# ceiling so a single upload cannot saturate the sync budget.
MAX_CHAT_UPLOAD_BYTES: int = 20 * 1024 * 1024  # 20 MB

_CHUNK_SIZE = 64 * 1024  # 64 KB read chunks

# KB used in the delivery_warning wording — derived, never a literal, so a
# future change to MAX_TURN_UPLOAD_BYTES cannot leave the message stale.
_MID_CONVERSATION_CEILING_KB = MAX_TURN_UPLOAD_BYTES // 1024

# What an upload may be — see src/chat_upload_types.py for why the allowlist
# and the "does this qualify" decision live there rather than here: it is the
# single source this endpoint's validation, this endpoint's rejection message,
# the browse dialog's `accept` and the agent-facing prompt
# (app/chat/agent_profile.py) all read.

# Extensions that qualify as data files for table registration.
_DATA_EXTENSIONS: frozenset[str] = frozenset({".csv", ".parquet", ".xlsx"})

# Safe filename: alphanumeric, dot, dash, underscore.  No path separators,
# no leading dots (hidden files), no double-dots (traversal).
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,199}$")


# ---------------------------------------------------------------------------
# Request / response models
# ---------------------------------------------------------------------------


class UploadKind(str, Enum):
    data = "data"
    image = "image"
    document = "document"


class ChatUploadResponse(BaseModel):
    filename: str
    upload_id: str | None = None
    workspace_path: str
    size_bytes: int
    kind: str
    table_name: str | None = None
    registration_error: str | None = None
    # Slug of the single-file artifact this upload was also saved as, when the
    # file is a document/image (data files stay workspace-only). None when no
    # artifact was created. Reachable at /library/{artefact_slug}.
    artefact_slug: str | None = None
    hint: str
    delivery_warning: str | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _user_uploads_dir(email: str) -> Path:
    """Return (and ensure) the uploads sub-directory in the user workspace.

    The path itself comes from ``app.chat.workdir`` because that module is
    what makes this directory REACHABLE — it symlinks it into every chat
    session dir and the kai-agent provider delivers it into an engine
    sandbox — so the writer and every reader must resolve one directory or an
    upload lands somewhere no agent can see. This function adds only the
    "ensure it exists" half, which is the writer's business alone.
    """
    uploads = user_uploads_dir(email)
    uploads.mkdir(parents=True, exist_ok=True)
    return uploads


def _validate_filename(raw: str | None) -> str:
    """Sanitize and validate an uploaded filename.

    Raises HTTPException(400) if the name is missing, empty, contains path
    separators, traversal sequences, or double-dots.
    """
    if not raw:
        raise HTTPException(status_code=400, detail="filename is required and must not be empty")
    # Strip any directory components supplied by the browser.
    name = Path(raw).name
    if not name or name != raw.replace("/", "").replace("\\", ""):
        # The browser-supplied name had directory components — likely traversal.
        raise HTTPException(
            status_code=400,
            detail=(
                f"filename '{raw}' contains path separators or directory components. "
                "Upload a plain filename without directory prefixes."
            ),
        )
    if ".." in name:
        raise HTTPException(
            status_code=400,
            detail=(f"filename '{name}' contains '..'. Choose a filename without traversal sequences."),
        )
    if not _SAFE_FILENAME_RE.match(name):
        raise HTTPException(
            status_code=400,
            detail=(
                f"filename '{name}' contains disallowed characters. "
                "Use only letters, digits, dots, dashes, and underscores."
            ),
        )
    return name


def _derive_table_name(stem: str) -> str:
    """Derive a safe DuckDB table name from a filename stem."""
    # Replace any non-identifier character with underscore.
    clean = re.sub(r"[^A-Za-z0-9_]", "_", stem)
    # Collapse consecutive underscores.
    clean = re.sub(r"_+", "_", clean).strip("_")
    # Ensure starts with a letter or underscore (not a digit).
    if clean and clean[0].isdigit():
        clean = "t_" + clean
    return clean or "upload"


# Plural noun per upload kind, for the "Supported for …" half of a rejection.
_KIND_NOUNS: dict[str, str] = {"data": "data files", "image": "images", "document": "documents"}

# Extension -> actionable next step, for the handful of unsupported shapes
# (TEAG-213) where "supported for documents: doc, docx, …" is worse advice
# than just saying what to do.
_ACTIONABLE_HINTS: dict[str, str] = {
    "heic": "Export as JPG or PNG and try again.",
    "heif": "Export as JPG or PNG and try again.",
}


#: Bytes read for a magic-byte signature check (TEAG-213). Deliberately
#: generous for SVG, which is XML text rather than a fixed binary signature:
#: a real file's ``<?xml ...?>`` prolog plus a DOCTYPE can push the ``<svg``
#: root tag past a tight window (Devin Review) — 512 B comfortably covers
#: that while staying tiny next to a 20 MB upload.
_SNIFF_HEAD_BYTES = 512


async def _read_head(path: Path, n: int) -> bytes:
    """Read up to ``n`` bytes from the start of ``path`` without loading the
    whole file into memory, off the event loop (Devin Review: the prior
    version read the ENTIRE upload — up to 20 MiB — into memory just to look
    at the first few bytes)."""

    def _read() -> bytes:
        with path.open("rb") as fh:
            return fh.read(n)

    return await asyncio.to_thread(_read)


def _rejection_detail(
    kind: UploadKind, safe_name: str, *, sniff_label: str | None = None, content_mismatch: bool = False
) -> str:
    """Plain-language 415 detail for an unsupported or content-mismatched
    upload — no ``kind=``, no "rename the file", in the reader's own words.

    ``sniff_label`` is set when a magic-byte check (not the extension) is
    what caught this (a HEIC renamed to ``.jpg``, an executable renamed to
    ``.pdf``): it names what the bytes actually look like, in place of
    whatever the claimed extension says.

    ``content_mismatch`` is set for a sniff failure whose real bytes aren't
    one of the named impostors either — unrecognized garbage claiming to be
    a PDF, say. That case must NOT fall through to the generic "Supported
    for documents: ..., pdf, ..." message: naming `pdf` as accepted right
    next to a refused `.pdf` reads as a contradiction (the format IS
    accepted — this specific file's bytes just aren't it), so it gets its
    own wording instead.
    """
    brand = get_instance_brand_short()
    label = sniff_label or describe_unsupported(safe_name)
    if label is not None:
        supported = f"Supported for {_KIND_NOUNS[kind.value]}: {', '.join(accepted_extensions(kind.value))}."
        action = _ACTIONABLE_HINTS.get(extension_of(safe_name))
        return f"{brand} can't read {label} yet. {action or supported}"
    if content_mismatch:
        ext = extension_of(safe_name).upper()
        return f"{brand} can't read this file — its contents don't look like a valid {ext}. Check the export and try again."
    supported = f"Supported for {_KIND_NOUNS[kind.value]}: {', '.join(accepted_extensions(kind.value))}."
    return f"{brand} can't read this kind of file yet. {supported}"


async def _stream_to_temp(file: UploadFile) -> tuple[Path, int]:
    """Stream upload into a temp file enforcing the per-file cap.

    Returns (temp_path, total_bytes).  Raises HTTPException(413) if the file
    exceeds MAX_CHAT_UPLOAD_BYTES.  The caller is responsible for unlinking
    the temp path.
    """
    with tempfile.NamedTemporaryFile(delete=False, suffix=".tmp") as tmp:
        tmp_path = Path(tmp.name)
        total = 0
        try:
            while True:
                chunk = await file.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_CHAT_UPLOAD_BYTES:
                    tmp_path.unlink(missing_ok=True)
                    raise HTTPException(
                        status_code=413,
                        detail=(
                            f"File exceeds the {MAX_CHAT_UPLOAD_BYTES // 1024 // 1024} MB "
                            "per-file chat upload limit. "
                            "For large files use `agnes pull` / the data sync pipeline."
                        ),
                    )
                tmp.write(chunk)
            tmp.flush()
        except HTTPException:
            raise
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
    return tmp_path, total


_UPLOAD_TABLE_READERS = {
    ".csv": "read_csv_auto",
    ".parquet": "read_parquet",
    ".xlsx": "read_xlsx",
}


class UnreadableUpload(Exception):
    pass


def _unreadable_upload_message(filename: str) -> str:
    return (
        f"'{filename}' could not be read as a table. Check that the file is valid, or upload a different export of it."
    )


def _contained_upload_file(uploads_dir: Path, file_path: Path) -> Path:
    try:
        resolved = file_path.resolve(strict=True)
        inside = resolved.is_file() and resolved.is_relative_to(uploads_dir.resolve(strict=True))
    except (OSError, RuntimeError):
        inside = False
    if not inside:
        raise HTTPException(status_code=400, detail="The uploaded file is not in this workspace's uploads folder.")
    return resolved


def _register_workspace_table(
    uploads_dir: Path,
    file_path: Path,
    table_name: str,
) -> bool:
    """Register a data file as a workspace-local queryable table.

    Writes/refreshes an ``extract.duckdb`` under ``uploads_dir`` following
    the connector _meta contract so `agnes query` sees it in-session.  The
    data is **materialized** into a real DuckDB table (not a view over the
    source file) so the ``extract.duckdb`` is self-contained: when the
    workspace syncs into the chat sandbox, the table travels with it and
    stays queryable regardless of where the source file lands (a view over
    an absolute file path would dangle after the sync).  Chat uploads are
    capped at 20 MB, so materializing is cheap.

    This intentionally does NOT mutate the server-side admin table_registry.
    """
    import time

    from src.duckdb_conn import _open_duckdb

    source = _contained_upload_file(uploads_dir, file_path)
    suffix = file_path.suffix.lower()
    if is_legacy_xls(suffix):
        raise UnreadableUpload(LEGACY_XLS_REFUSAL)
    if suffix not in _DATA_EXTENSIONS:
        raise HTTPException(status_code=422, detail="Table registration requires a .csv, .xlsx or .parquet file.")
    reader = _UPLOAD_TABLE_READERS[suffix]
    extract_db_path = uploads_dir / "extract.duckdb"
    # Route through _open_duckdb so the session timezone is pinned to UTC
    # (enforced by tests/test_duckdb_session_tz.py — no bare duckdb.connect).
    conn = _open_duckdb(str(extract_db_path))
    try:
        # Ensure _meta table exists (connector _meta contract).
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS _meta (
                table_name VARCHAR,
                description VARCHAR,
                rows BIGINT,
                size_bytes BIGINT,
                extracted_at VARCHAR,
                query_mode VARCHAR
            )
            """
        )
        source_relation = f"{reader}(?)"
        source_params: list = [str(source)]
        if reader == "read_csv_auto":
            try:
                source_relation, source_params = csv_relation(conn, source)
            except duckdb.Error as exc:
                raise UnreadableUpload(_unreadable_upload_message(file_path.name)) from exc
        columns_read_as_text = False
        if reader == "read_xlsx":
            try:
                xlsx = open_xlsx(conn, source)
            except ExcelExtensionUnavailable as exc:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "Reading Excel files requires the DuckDB 'excel' extension, "
                        f"which is unavailable on this server ({exc}). "
                        "Upload the data as CSV or Parquet instead."
                    ),
                ) from exc
            except SpreadsheetUnreadable as exc:
                raise UnreadableUpload(str(exc)) from exc
            source_relation = xlsx.relation
            source_params = []
            columns_read_as_text = xlsx.columns_read_as_text

        # Drop any prior object of the same name first. CREATE OR REPLACE TABLE
        # refuses to replace an object of a different type — e.g. a pre-fix
        # extract.duckdb where this name was a VIEW — so clear both types.
        conn.execute("BEGIN TRANSACTION")
        try:
            if conn.execute(
                "SELECT COUNT(*) FROM duckdb_views() WHERE database_name = current_database() AND view_name = ?",
                [table_name],
            ).fetchone()[0]:
                conn.execute(f"DROP VIEW {quote_ident(table_name)}")
            conn.execute(f"DROP TABLE IF EXISTS {quote_ident(table_name)}")
            try:
                row_count = conn.execute(
                    f"CREATE TABLE {quote_ident(table_name)} AS SELECT * FROM {source_relation}", source_params
                ).fetchone()[0]
            except duckdb.Error as exc:
                raise UnreadableUpload(_unreadable_upload_message(file_path.name)) from exc

            size_bytes = file_path.stat().st_size
            now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            conn.execute("DELETE FROM _meta WHERE table_name = ?", [table_name])
            conn.execute(
                "INSERT INTO _meta VALUES (?, ?, ?, ?, ?, ?)",
                [table_name, f"Uploaded file: {file_path.name}", row_count, size_bytes, now_iso, "local"],
            )
            conn.commit()
        except BaseException:
            with contextlib.suppress(Exception):
                conn.rollback()
            raise
    finally:
        conn.close()
    return columns_read_as_text


def _engine_provider_active(request: Request, chat_id: str | None = None) -> bool:
    """Whether the active ``chat.provider`` is the kai-agent engine.

    Reads ``request.app.state.chat_config`` — the one instance ``app/main.py``
    loads at startup and every provider-branching decision in the chat manager
    reads (``getattr(config, "provider", "") != "kai-agent"``, e.g.
    ``app/chat/manager.py``) — so this never re-derives the provider from a
    second config path that could disagree with the one actually running
    sessions. A harness that mounts this router without app state (as this
    module's own tests do) falls back to re-reading the same overlay file the
    real app loads from, mirroring ``app/api/chat.py::_chat_config_for_delivery``.
    """
    cfg = getattr(request.app.state, "chat_config", None)
    if cfg is None:
        from app.chat.config import load_chat_config
        from app.secrets import _state_dir

        cfg = load_chat_config(_state_dir() / "instance.yaml")
    from app.api.chat_session_files import _files_source

    repo = getattr(request.app.state, "chat_repo", None)
    session = repo.get_session(chat_id) if repo is not None and chat_id else None
    return _files_source(cfg, getattr(session, "sandbox_id", None)) == "engine"


async def _mid_conversation_delivery_warning(
    request: Request, size_bytes: int, chat_id: str | None, filename: str = ""
) -> str | None:
    """Warn the user, at upload time, when a file cannot ride an engine turn
    into a sandbox that is ALREADY RUNNING for this conversation.

    TEAG-95: on the kai-agent engine provider, a file already in the
    workspace reaches a sandbox that is already running ONLY as a turn `file`
    part, capped at `MAX_TURN_UPLOAD_BYTES` (`app/chat/sandbox_uploads.py`) —
    a fresh sandbox instead pulls the whole workspace tarball (a much larger
    budget), so the same file uploaded to start a NEW conversation ships
    fine.

    TEAG-213: the caller passes `chat_id` when it has one (a brand-new,
    never-opened chat has none yet). Real liveness is checked via the
    existing cross-process routing lease (`app.chat.routing.owner_of`) — the
    same primitive `app/api/chat.py` already uses for cross-process kill
    routing — rather than re-derived here: a chat can have message history
    with no sandbox currently live (idle, or the runner exited), in which
    case the next turn just spawns a fresh one and a large file is fine, so
    "has this chat started" is not the same question as "is a sandbox live
    for it right now". No lease (unclaimed, or the coordination backend is
    unreachable) means no warning — a backend hiccup must never manufacture a
    false one. The docker provider bind-mounts uploads live and is never
    warned about.

    Known gap (Devin Review): `prewarmSession` (`chat.js`) can have
    `KaiEngineProvider.prepare` build a real engine sandbox for a chat that
    has never had a turn — but that path is a direct HTTP call to the
    engine and never claims a routing lease (`ChatManager._claim_routing_
    lease` only runs from `_spawn_live`/`_resume_from_row`/`_takeover_
    foreign_session`, i.e. once a turn actually starts or a WS attaches).
    So a chat can have a genuinely live, prewarmed sandbox with
    `routing.owner_of` still returning `None` — a large upload there gets no
    warning even though the prewarmed process can't take it either. Closing
    this needs prewarm itself to claim a lease (or a new, purpose-built
    liveness record) — real follow-up work, not a small addition here.
    """
    if size_bytes <= MAX_TURN_UPLOAD_BYTES:
        return None
    if not chat_id:
        return None
    if not await asyncio.to_thread(_engine_provider_active, request, chat_id):
        return None
    from app.chat import routing

    owner = await asyncio.to_thread(routing.owner_of, chat_id)
    if owner is None:
        return None
    if has_text_sidecar_extension(filename):
        return (
            f"This file is larger than {_MID_CONVERSATION_CEILING_KB} KB, so this conversation's running sandbox "
            "will receive its extracted text instead, in parts over several automatic turns up to a limit, "
            "if the document has any. Images and charts are not included."
        )
    return (
        f"This file is larger than {_MID_CONVERSATION_CEILING_KB} KB and can't reach "
        "this conversation's running sandbox — start a new conversation to use it."
    )


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


@router.post("/uploads", response_model=ChatUploadResponse)
async def chat_upload(
    request: Request,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    kind: UploadKind = Form(...),
    chat_id: str = Form(...),
    register_as_table: bool = Form(False),
    table_name: str | None = Form(None),
    user: dict = Depends(require_chat_access),
) -> ChatUploadResponse:
    """Upload a file into your chat workspace.

    The file lands under ``uploads/`` in your per-user workspace so it is
    available in your next chat sandbox session (synced on spawn) — but ONLY
    in ``chat_id``'s sandbox (TEAG-212). ``chat_id`` records which
    conversation owns this upload, and delivery to any OTHER chat is filtered
    out unless the user explicitly attaches it there
    (``POST /api/chat/uploads/{id}/attach``). A file of the same name already
    uploaded into this chat is replaced; a same-named file in another chat is
    left alone.

    Args (multipart/form-data):
        file: The file to upload.
        kind: One of ``data``, ``image``, ``document``.
        chat_id: The chat this upload is attached to. Required — an upload
            with no owning chat is not deliverable anywhere.
        register_as_table: When ``true`` (data files only), register the file
            as a workspace-local queryable table so ``agnes query`` can reach
            it in-session.  Does NOT mutate the server admin table_registry.
        table_name: Optional name for the registered table.  Defaults to the
            filename stem (sanitized).

    Returns:
        workspace_path: Path of the file inside the chat's sandbox
            (``uploads/<filename>``).
        filename: Sanitized filename, also the name inside the sandbox.
        size_bytes: Number of bytes written.
        kind: Echoed kind.
        table_name: Name of the registered table (null when not registered).
        hint: Next-step hint pointing to ``agnes query`` or the chat sandbox.
        artefact_slug: Slug of the Library copy saved for a document or image
            (null when none was saved).
        delivery_warning: Set when the file is too large to reach an
            already-running engine-backed sandbox mid-conversation (TEAG-95),
            when it could not be scoped to this chat, or when a document or
            image was accepted for the chat but is a type the Library cannot
            store, so no Library copy was saved; null otherwise.
    """
    # --- reject co-session principals --------------------------------------
    # require_chat_access can return a SessionPrincipal (co-drive runner token)
    # rather than a user dict; those have no personal workspace and no
    # ``["email"]`` key, so uploads (which write into a per-user workspace) are
    # not meaningful for them. Fail closed with 403 instead of 500ing on the
    # dict subscript below.
    from app.auth.session_principal import SessionPrincipal

    if isinstance(user, SessionPrincipal) or not isinstance(user, dict) or not user.get("email"):
        raise HTTPException(
            status_code=403,
            detail="Chat uploads require a personal user workspace.",
        )

    # --- chat_id must be the caller's own chat ------------------------------
    # Unlike the attach endpoint (which has always gone through
    # `_require_own_chat_or_404`), this one took `chat_id` on faith: a caller
    # naming another user's chat_id got their upload recorded against it
    # unchecked, and delivery's own owner-email filter only happened to catch
    # it downstream rather than this endpoint ever refusing it (#2869).
    # Same 404-not-403 shape as the attach check, for the same
    # reason: this must not tell an unauthorized caller whether chat_id
    # exists.
    _require_own_chat_or_404(request, user, chat_id)

    # --- validate filename --------------------------------------------------
    safe_name = _validate_filename(file.filename)

    # --- validate content type ---------------------------------------------
    # Content type OR extension — see ``is_accepted``. A browser reads the
    # type it declares out of the machine's OS registry, so checking only the
    # type made this an OS-registry check wearing an allowlist's clothes: the
    # same `.rtf` uploaded for one user and 415'd for the next (#2592).
    ct = (file.content_type or "").split(";")[0].strip().lower()
    if not is_accepted(kind.value, ct, safe_name):
        # Plain language, not a stack trace: names what's wrong (a known
        # unsupported shape gets a specific name, e.g. "HEIC photos") and what
        # IS accepted, in extensions — never the internal `kind=` value or
        # "rename the file", which used to describe the bypass this same
        # change closes below rather than a real fix (TEAG-213).
        raise HTTPException(status_code=415, detail=_rejection_detail(kind, safe_name))

    # --- validate register_as_table semantics ------------------------------
    if register_as_table and kind != UploadKind.data:
        raise HTTPException(
            status_code=400,
            detail=(
                f"register_as_table is only supported for kind='data' (CSV/parquet/XLSX). Received kind='{kind.value}'."
            ),
        )

    if register_as_table and extension_of(safe_name) == "xls":
        raise HTTPException(status_code=422, detail=LEGACY_XLS_REFUSAL)
    if register_as_table and Path(safe_name).suffix.lower() not in _DATA_EXTENSIONS:
        raise HTTPException(status_code=422, detail="Table registration requires a .csv, .xlsx or .parquet file.")

    # --- stream file to temp ------------------------------------------------
    tmp_path, size_bytes = await _stream_to_temp(file)

    # --- reject empty files, and confirm image/PDF content by its own bytes -
    # (TEAG-213). Both checks need the file's actual bytes, which don't exist
    # until after streaming — the checks above only ever looked at the
    # filename and the browser-declared content type, so renaming a file was
    # enough to pass them. Sniffing is deliberately narrow to images and PDF
    # (see ``SNIFFABLE_EXTENSIONS``); other document formats are unaffected.
    if size_bytes == 0:
        tmp_path.unlink(missing_ok=True)
        raise HTTPException(
            status_code=415,
            detail=f"{get_instance_brand_short()} can't read an empty file. Check the export and try again.",
        )
    if extension_of(safe_name) in SNIFFABLE_EXTENSIONS:
        head = await _read_head(tmp_path, _SNIFF_HEAD_BYTES)
        if not content_signature_ok(safe_name, head):
            tmp_path.unlink(missing_ok=True)
            sniff_label = describe_sniffed_mismatch(head)
            raise HTTPException(
                status_code=415,
                detail=_rejection_detail(
                    kind, safe_name, sniff_label=sniff_label, content_mismatch=sniff_label is None
                ),
            )

    dest: Path | None = None
    recorded = False
    try:
        email: str = user["email"]
        uploads_dir = _user_uploads_dir(email)
        upload_id = new_upload_id()
        dest = upload_storage_path(email, upload_id, safe_name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_path), str(dest))
        tmp_path = dest

        visibility_warning: str | None = None
        row = None
        try:
            from src.repositories import chat_uploads_repo

            row = chat_uploads_repo().record_upload(
                owner_email=email,
                chat_id=chat_id,
                filename=safe_name,
                upload_id=upload_id,
                storage=UPLOAD_STORAGE_BY_ID,
            )
            recorded = True
        except Exception:
            logger.warning(
                "chat_upload: could not record chat visibility for user=%s file=%s chat=%s",
                email,
                safe_name,
                chat_id,
                exc_info=True,
            )
            visibility_warning = (
                "This file could not be scoped to this conversation and will not reach any "
                "chat sandbox. Try uploading it again."
            )

        superseded = row.get("superseded") if isinstance(row, dict) else None
        if recorded and superseded:
            with contextlib.suppress(OSError):
                remove_upload_storage(email, superseded)
            try:
                from src.repositories import chat_upload_conversions_repo

                chat_upload_conversions_repo().delete(str(superseded["id"]))
            except RequiresPostgresBackend:
                pass
            except Exception:
                logger.warning(
                    "chat upload: could not delete the conversion record of a superseded upload", exc_info=True
                )

        # --- optional table registration ------------------------------------
        resolved_table_name: str | None = None
        registration_error: str | None = None
        columns_read_as_text = False
        if register_as_table:
            if table_name:
                candidate_table_name = _derive_table_name(table_name)
            else:
                candidate_table_name = _derive_table_name(Path(safe_name).stem)
            try:
                columns_read_as_text = _register_workspace_table(uploads_dir, dest, candidate_table_name)
                resolved_table_name = candidate_table_name
            except UnreadableUpload as exc:
                registration_error = str(exc)
                logger.warning(
                    "chat_upload: table registration failed for user=%s file=%s: %s",
                    email,
                    safe_name,
                    exc.__cause__ or exc,
                )
            except HTTPException as exc:
                # The file uploaded fine; only table registration failed (e.g.
                # the DuckDB 'excel' extension is unavailable on this server).
                # Keep the file in the workspace and surface the failure in the
                # response instead of returning an error for a file that did
                # land on disk — mirroring the library upload flow, which keeps
                # the collection and reports the per-file rejection reason
                # rather than discarding a successful upload.
                registration_error = exc.detail if isinstance(exc.detail, str) else str(exc.detail)
                logger.warning(
                    "chat_upload: table registration failed for user=%s file=%s: %s",
                    email,
                    safe_name,
                    registration_error,
                )

        # --- also persist docs/images as a single-file artifact -------------
        # A document/image dropped in chat shouldn't vanish with the session:
        # persist + index it as a private single-file artifact (it then shows
        # in Artifacts and is searchable). Data files stay workspace-only —
        # their job is to become a queryable table, not searchable prose.
        # Best-effort: a failure here never fails the workspace upload the user
        # actually asked for.
        artefact_slug: str | None = None
        library_warning: str | None = None
        if kind in (UploadKind.image, UploadKind.document) and user.get("id"):
            try:
                created = create_single_file_artefact(
                    owner_id=user["id"],
                    filename=safe_name,
                    data=dest.read_bytes(),
                )
                if created:
                    artefact_slug = (created.get("collection") or {}).get("slug")
                    from src.ingest.runner import ingest_file

                    background_tasks.add_task(ingest_file, created["file_id"])
                else:
                    library_warning = library_refusal(safe_name)
            except Exception:
                logger.warning(
                    "chat_upload: could not save artifact for user=%s file=%s",
                    email,
                    safe_name,
                    exc_info=True,
                )

        rel_path = f"{UPLOADS_DIRNAME}/{safe_name}"

        # --- hint -----------------------------------------------------------
        if resolved_table_name:
            hint = (
                f"File registered as table '{resolved_table_name}'. "
                f'Query it with: agnes query "SELECT * FROM {resolved_table_name} LIMIT 10"'
            )
        elif registration_error:
            hint = (
                f"File '{safe_name}' was uploaded to your workspace, but "
                f"registering it as a table failed: {registration_error} "
                "The file is still available in your next chat sandbox session — "
                "query it there directly, or re-upload as CSV/Parquet to register it."
            )
        else:
            hint = f"Added '{safe_name}'. {get_instance_brand_short()} can read it in this conversation."
        if columns_read_as_text:
            hint += f" {TEXT_COLUMNS_NOTE}"
        if artefact_slug:
            hint += " Saved to your Library."

        logger.info(
            "chat_upload: user=%s kind=%s file=%s size=%d table=%s",
            email,
            kind.value,
            safe_name,
            size_bytes,
            resolved_table_name,
        )

        delivery_notes = [
            visibility_warning or await _mid_conversation_delivery_warning(request, size_bytes, chat_id, safe_name),
            library_warning,
        ]
        delivery_warning = " ".join(note for note in delivery_notes if note) or None

        return ChatUploadResponse(
            filename=safe_name,
            upload_id=row["id"] if row is not None else None,
            workspace_path=rel_path,
            size_bytes=size_bytes,
            kind=kind.value,
            table_name=resolved_table_name,
            registration_error=registration_error,
            artefact_slug=artefact_slug,
            hint=hint,
            delivery_warning=delivery_warning,
        )

    except HTTPException:
        raise
    except Exception:
        # Clean up temp if move failed.
        try:
            if tmp_path and tmp_path.exists() and tmp_path != dest:
                tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        logger.exception("chat_upload: unexpected error for user=%s file=%s", user.get("email"), safe_name)
        raise
    finally:
        if dest is not None and not recorded:
            shutil.rmtree(dest.parent, ignore_errors=True)


# ---------------------------------------------------------------------------
# Cross-chat attach (TEAG-212)
# ---------------------------------------------------------------------------


class ChatUploadListItem(BaseModel):
    id: str
    filename: str
    owner_chat_id: str | None
    visible_chat_ids: list[str]
    created_at: str | None = None
    conversion: str | None = None


class AttachUploadRequest(BaseModel):
    chat_id: str


class AttachUploadResponse(BaseModel):
    id: str
    filename: str
    visible_chat_ids: list[str]
    delivery_warning: str | None = None


def _require_own_chat_or_404(request: Request, user: dict, chat_id: str) -> None:
    """RBAC boundary for the attach endpoint's ``chat_id`` body field.

    A user may only widen an upload's visibility into a chat THEY own — never
    another user's chat, admin short-circuit aside. 404 rather than 403: this
    must not tell an unauthorized caller whether ``chat_id`` even exists,
    mirroring every other chat-ownership check in ``app/api/chat.py``.

    Also refuses an archived chat (#2869, round 2): scoping a file to a chat
    the sidebar no longer shows and no sandbox will spawn for is a file
    stuck until the owner restores that chat first — not a leak, since it is
    still only their own chat, but pointless to accept silently when saying
    so costs nothing extra.
    """
    repo = request.app.state.chat_repo
    session = repo.get_session(chat_id)
    if session is None or session.user_email != user["email"] or session.archived:
        raise HTTPException(status_code=404, detail="chat not found")


def _owned_stored_upload(repo, email: str, upload_id: str):
    row = repo.get(upload_id)
    upload_path = _stored_file(email, row) if row is not None else None
    if row is None or row["owner_email"] != email or upload_path is None:
        raise HTTPException(status_code=404, detail="upload not found")
    return row, upload_path


def uploads_for_new_chat(user, upload_ids: list[str]) -> list[str]:
    from app.auth.session_principal import SessionPrincipal

    wanted = list(dict.fromkeys(upload_ids))
    if not wanted:
        return []
    if isinstance(user, SessionPrincipal) or not isinstance(user, dict) or not user.get("email"):
        raise HTTPException(status_code=403, detail="Chat uploads require a personal user workspace.")

    from src.repositories import chat_uploads_repo

    repo = chat_uploads_repo()
    names: set[str] = set()
    for upload_id in wanted:
        row, _ = _owned_stored_upload(repo, user["email"], upload_id)
        if row["filename"] in names:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Two of the attached files are named '{row['filename']}'. "
                    "Upload one of them again under another name to use both."
                ),
            )
        names.add(row["filename"])
    return wanted


def attach_uploads_to_new_chat(user_email: str, upload_ids: list[str], chat_id: str) -> list[str]:
    from src.repositories import chat_uploads_repo

    repo = chat_uploads_repo()
    attached = [
        upload_id
        for upload_id in upload_ids
        if repo.attach(owner_email=user_email, upload_id=upload_id, chat_id=chat_id) is not None
    ]
    if attached:
        logger.info("chat_upload_attach: user=%s chat=%s created with %d upload(s)", user_email, chat_id, len(attached))
    return attached


def _stored_file(email: str, row) -> Path | None:
    path = contained_upload_path(email, row)
    return path if path is not None and path.is_file() else None


@router.get("/uploads", response_model=list[ChatUploadListItem])
async def list_chat_uploads(
    user: dict = Depends(require_chat_access),
) -> list[ChatUploadListItem]:
    """Every upload the caller owns, across every one of their own chats.

    The candidate list for the "attach an existing upload" picker. Scoped to
    ``user["email"]`` alone — never another user's files, whatever chat_id is
    later passed to attach.
    """
    from app.auth.session_principal import SessionPrincipal

    if isinstance(user, SessionPrincipal) or not isinstance(user, dict) or not user.get("email"):
        raise HTTPException(status_code=403, detail="Chat uploads require a personal user workspace.")

    from src.repositories import chat_uploads_repo

    # Let RequiresPostgresBackend propagate to app/main.py's handler (typed
    # 501) on a DuckDB-backed instance, rather than degrading to an empty
    # list here — the picker should say the feature is unavailable, not
    # silently claim the caller has never uploaded anything.
    rows = chat_uploads_repo().list_for_user(user["email"])
    conversions = conversion_statuses(user["email"], [str(row["id"]) for row in rows])
    return [
        ChatUploadListItem(
            id=row["id"],
            filename=row["filename"],
            owner_chat_id=row.get("owner_chat_id"),
            visible_chat_ids=list(row.get("visible_chat_ids") or []),
            created_at=str(row["created_at"]) if row.get("created_at") else None,
            conversion=conversions.get(str(row["id"])),
        )
        for row in rows
        # The metadata row can outlive the physical file (workspace cleanup,
        # a manual delete) — offering it as a picker candidate would let the
        # reader select a chip attach can never actually deliver (#2869,
        # round 5).
        if _stored_file(user["email"], row) is not None
    ]


@router.post("/uploads/{upload_id}/attach", response_model=AttachUploadResponse)
async def attach_chat_upload(
    request: Request,
    upload_id: str,
    body: AttachUploadRequest,
    user: dict = Depends(require_chat_access),
) -> AttachUploadResponse:
    """Make an existing upload of the caller's ALSO visible in ``body.chat_id``.

    No file is copied — this only widens the ``visible_chat_ids`` set on the
    existing row. RBAC is two independent checks, both must pass:
      - the upload must be owned by the caller (enforced by the repository);
      - ``chat_id`` must be one of the caller's OWN chats (enforced here).
    Either mismatch is a 404, not a 403 — see ``_require_own_chat_or_404``.
    A chat that already has a different file of the same name answers 409.
    """
    from app.auth.session_principal import SessionPrincipal

    if isinstance(user, SessionPrincipal) or not isinstance(user, dict) or not user.get("email"):
        raise HTTPException(status_code=403, detail="Chat uploads require a personal user workspace.")

    _require_own_chat_or_404(request, user, body.chat_id)

    from src.repositories import chat_uploads_repo

    repo = chat_uploads_repo()
    # The metadata row can outlive the physical file (workspace cleanup, a
    # manual delete) — widening visibility for it would hand the picker a
    # ready chip no sandbox can ever read (#2869, round 5). Checked before
    # the write below, not after, so a missing file never costs a mutation.
    row, upload_path = _owned_stored_upload(repo, user["email"], upload_id)

    for other in repo.visible_uploads(user["email"], body.chat_id):
        if other["filename"] == row["filename"] and other["id"] != row["id"]:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"This conversation already has a different file named '{row['filename']}'. "
                    "Upload the file again under another name to use both."
                ),
            )

    updated = repo.attach(owner_email=user["email"], upload_id=upload_id, chat_id=body.chat_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="upload not found")

    logger.info(
        "chat_upload_attach: user=%s upload=%s now visible in chat=%s",
        user["email"],
        upload_id,
        body.chat_id,
    )
    # An attached file never rides a turn or a fresh-sandbox tarball build —
    # both only ever run for a NEW upload — so a file too big for the
    # per-turn cap has no delivery channel at all into an already-running
    # engine sandbox, the same gap a fresh oversized upload already warns
    # about (#2869, round 6).
    delivery_warning = await _mid_conversation_delivery_warning(
        request, upload_path.stat().st_size, body.chat_id, upload_path.name
    )
    return AttachUploadResponse(
        id=updated["id"],
        filename=updated["filename"],
        visible_chat_ids=list(updated["visible_chat_ids"]),
        delivery_warning=delivery_warning,
    )
