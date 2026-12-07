"""``ArtifactsService`` — the one place artifact state changes.

Spec: ``docs/superpowers/specs/2026-09-15-publications-design.md`` §4-§8,
§10-§11, §16. Four surfaces call this class and nothing else: the
main-origin REST API, the reader host, the CLI and the MCP tools. Keeping the
rules here (rather than in whichever router happened to need them first) is
what makes "only an Editor publishes a version", "``final`` freezes content"
and "retention never evicts" true on all four at once.

**Two-phase storage (spec §6).** Publishing crosses two systems that have no
shared transaction — Postgres and an object store — so the order is fixed:

1. build in memory, enforce ``max_html_bytes``, hash;
2. *transaction A*: charge the quota counter, allocate the version number,
   INSERT the row as ``reserved`` with the object keys it WILL use;
3. upload the blobs;
4. *transaction B*: flip the row to ``live``, move the head.

Failure after A deletes the uploaded objects and the reserved row on a
best-effort basis; whatever survives is a ``reserved`` row plus maybe an
orphan blob, which the worker's expiry and reconcile jobs clean up. The
direction matters: this can orphan a blob (recoverable, invisible to readers)
but can never publish a row that points at a blob which is not there.

**Deletion is the mirror.** Row delete and the blob-deletion outbox rows go
in ONE transaction, so a crash between them can only leave a blob behind,
never a live row whose content is already gone.

**Authorization.** The route gates (``require_artifact_level``) decide
whether the caller may reach an operation at all. This class decides the
things only it can see: that only an Editor (``manage`` and above) publishes
a version, whether commenting is open (``may_comment``), which threads a
caller may see (``may_see_all_comments``), and the per-row "your own
thread" cases.

**Contributions are comments** (2026-09-23). Someone who is not an Editor
contributes one way: a comment — a *passage* comment anchored to a quote, or
a *document* comment (Markdown, up to 200 KB) that an assistant sends with a
long reply or a complete suggested text. An Editor folds comments into the
next version and marks them ``addressed`` in it. There are no proposed
versions and no guest invitations.

``actor`` dicts may carry a pre-computed ``level`` so a router that already
resolved it does not pay for a second lookup.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from dataclasses import replace as dataclass_replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any, Literal, cast
from uuid import uuid4

from sqlalchemy.engine import Connection

from src import request_memo
from src.artifacts import (
    access_ends,
    asset_refs,
    comment_images,
    covers,
    ids,
    lifecycle,
    original_dates,
    previews,
    thumbs,
    usage_telemetry,
)
from src.artifacts import auth_header as auth_header_module
from src.artifacts.access_requests import ARTIFACT_BINNED, ARTIFACT_DELETED
from src.artifacts.brain import BrainResult
from src.artifacts.asset_refs import MediaLookup
from src.artifacts.builder import (
    BuildError,
    BuiltDocument,
    build_from_html,
    build_from_sheet,
    design_header_of,
    page_settings_of,
    slides_mode,
)
from src.artifacts.diff import FORMATS as DIFF_FORMATS
from src.artifacts.diff import DiffError, VersionText, compute_diff
from src.artifacts.errors import (
    AnchorNotFound,
    ArtifactError,
    BaseNotHead,
    BuildFailed,
    CertifiedLockRefused,
    ContentSystemInvalid,
    ContentSystemUnavailable,
    DesignSystemConflict,
    DesignSystemInvalid,
    DesignSystemUnavailable,
    ExternalAccessDenied,
    Finalized,
    InsufficientLevel,
    InvalidContent,
    InvalidState,
    KindMismatch,
    NoSource,
    NotFound,
    NoWorkbook,
    PasswordRequiresPublicLink,
    QueriesUnavailable,
    QuotaExceeded,
    RetentionFull,
    StorageFailed,
    TooLarge,
    UnknownAsset,
    UnsupportedKind,
    WritingStyleInvalid,
    WritingStyleUnavailable,
)
from src.artifacts.embeds import built_embed_flags
from src.artifacts.export_markdown import head_source
from src.artifacts.follows import follow_acting_user, follow_participants
from src.artifacts.guests import guest_labels, guest_may_comment, guest_of, require_live_in
from src.artifacts.ids import prefixed
from src.artifacts.import_context import ImportAborted, ImportContext, ImportedVersion, ImportMismatch
from src.artifacts.links import enqueue_index, enqueue_page_index
from src.artifacts.mentions import mentionable_people, validate_mentions
from src.artifacts.page_design import render_page
from src.artifacts.pages import DAILY_VERSION_HINT, home_page_id
from src.artifacts.properties import PropertiesDisabled, refuse_when_off, validate_properties
from src.artifacts.mcp_fetch_admission import CertifiedInputsDisabled, FetchNeedsViewerMode, InputNeedsViewerMode
from src.artifacts.queries import Manifest, validate_manifest
from src.artifacts.reader_menu import normalize_reader_menu_hidden
from src.artifacts.revision_links import prepare as prepare_links
from src.artifacts.revision_links import record as record_links
from src.artifacts.secrets import hash_secret, new_signing_key, password_active
from src.artifacts.section_edit import prepare_outline, record_outline, resolve_kind
from src.artifacts.selectors import (
    MAX_REPLIES_PER_THREAD,
    MAX_THREAD_BYTES,
    Selector,
    parse_selector,
    quote_anchorable,
    resolve_anchors,
    validate_body,
)
from src.artifacts.slides import author_slide_count
from src.artifacts.summaries import normalize_keywords, normalize_summary
from src.audit_helpers import log_safe
from src.models.artifacts import (
    ARTIFACT_AUDIENCES,
    ARTIFACT_CONTENT_KINDS,
    ARTIFACT_VISIBILITIES,
    COMMENT_REACTIONS,
    COMMENT_STATUSES,
    HEAD_MODES,
)
from src.password_policy import MIN_PASSWORD_LEN, password_too_short
from src.product_events import emit as product_events
from src.repositories.artifacts_pg import ReservationLost

log = logging.getLogger(__name__)

#: Presigned-download lifetime (spec §6: 120 s). Deliberately NOT a config
#: key: the URL is handed straight to the caller's browser as a redirect, so
#: its whole job is to survive one click.
PRESIGN_TTL_SECONDS = 120

#: Chunk size for streaming a document out of the object store.
STREAM_CHUNK_BYTES = 1 << 18

#: Bounds on the free-text fields. ``note`` matches the column comment in
#: spec §5; the title bound keeps a pathological ``<title>`` out of every
#: listing that renders it.
MAX_TITLE_CHARS = 500
MAX_NOTE_CHARS = 500

#: A read is counted at most once per reader per artifact within this window
#: (spec §3). Matches ``ArtifactReadsPgRepository.record``'s own default —
#: repeated here as the service's contract with its caller, not duplicated
#: DDL.
READ_WINDOW_SECONDS = 900

#: The closed vocabulary of change-webhook events (spec §3). A webhook's
#: ``events`` is a non-empty subset of this tuple; ``read`` is for owner
#: webhooks only (a reader's watch takes ``version`` and ``comment``).
#: ``expiry`` is an owner-webhook kind too: the scheduled expiry reminder
#: (``app.worker.kinds_artifact_expiry``) sends ``kinds:
#: ["expiry.expiring"|"expiry.expired"]``; it never goes through
#: :meth:`ArtifactsService.notify_changed`.
WEBHOOK_EVENTS = ("read", "version", "comment", "expiry", "final", "engagement", "certification")

#: What a webhook created without an explicit ``events`` list subscribes to:
#: The CLI (``agnes artifact webhook add``) and the MCP tool
#: (``artifact_webhook_add``) default to the same list.
DEFAULT_WEBHOOK_EVENTS = ("read", "version", "comment")

#: A document comment: one long Markdown contribution to one version. The
#: body bound is in BYTES (UTF-8) — it is what the row costs — and is far
#: above a passage comment's because a whole suggested text is the point.
#: The title is a one-line label for a list, not a second body.
MAX_DOCUMENT_COMMENT_BYTES = 200 * 1024
MAX_COMMENT_TITLE_CHARS = 200
COMMENT_KINDS = ("passage", "document")
COMMENT_ORIGINS = ("comment", "form")
#: The note stamped on a comment its own author withdrew (recorded as
#: ``dismissed`` — the Editors' list keeps the history, nothing is deleted).
WITHDRAWN_NOTE = "withdrawn by the author"
MENTION_JOB_KIND = "artifact-mention-deliver"
MENTION_JOB_ATTEMPTS = 5
MENTION_STALE_SECONDS = 300
_MAX_REFRESH_INTERVAL_S = 2**31 - 1
MAX_CERTIFIED_LOCKS = 200
_DATA_SETTING_FIELDS = frozenset(
    {"data_mode", "data_identity_user_id", "refresh_min_interval_s", "remote_allowed", "public_snapshot_allowed"}
)


def enqueue_mention_jobs(mention_ids: list[str]) -> None:
    from src.repositories import jobs_repo

    for mention_id in mention_ids:
        for attempt in range(3):
            try:
                jobs_repo().enqueue(
                    MENTION_JOB_KIND,
                    {"mention_id": mention_id},
                    max_attempts=MENTION_JOB_ATTEMPTS,
                    idempotency_key=f"artifact-mention:{mention_id}",
                )
                break
            except Exception:
                if attempt == 2:
                    log.warning("artifacts: could not enqueue mention %s", mention_id, exc_info=True)


#: Webhook row fields that never leave the service. ``signing_key`` is the
#: HMAC key every delivery is signed with — shown to the owner exactly once,
#: at creation, as ``secret`` — so returning it later would let anyone who can
#: list the webhooks forge deliveries. ``secret_hash`` is the column's
#: pre-0128 name, stripped too so an older row shape can never leak it.
_WEBHOOK_PRIVATE_FIELDS = frozenset({"signing_key", "secret_hash", "auth_header_value_enc"})


def public_webhook(row: dict) -> dict:
    """The one serializer for a webhook row leaving the service (REST, MCP,
    CLI all read it through REST): every field except the signing key and
    the sealed auth header value, which is reported as ``auth_header_name``
    plus ``auth_header_set``. Returns a copy; the caller's dict is untouched."""
    from src.artifacts.auth_header import public_fields

    out = {k: v for k, v in row.items() if k not in _WEBHOOK_PRIVATE_FIELDS}
    out.update(public_fields(row))
    return out


#: What a settings patch may touch. Sharing, password, visibility, rotation,
#: trash and the head each have their own method, because each has a rule a
#: generic patch cannot express.
_SETTINGS_FIELDS = frozenset(
    {
        "title",
        "status",
        "reader_menu",
        "reader_menu_hidden",
        "instance_audience",
        "everyone_ends_at",
        "comments_open",
        "comments_visible",
        "form_responses",
        "readership_enabled",
        "expires_at",
        "presentation",
        "open_as",
        # Expiry-reminder settings (migration 0168, spec §1 Settings).
        "expiry_reminder_days",
        "expiry_remind_editors",
        "expiry_reminder_agent_id",
        # "Ask Agnes" chat settings (migration 0170, spec §5.2): the
        # per-artifact opt-in and the optional pinned agent.
        "chat_enabled",
        "chat_agent_id",
        # Suggested questions for the companion chat (migration 0176,
        # issue #2983): a short list an Editor writes for readers.
        "chat_suggested_questions",
        "live_cursors",
        "brain",
        "brain_description",
    }
)

#: Suggested questions (issue #2983): how many an artifact may carry and how
#: long each may be, after trimming. Small on purpose — they are rendered
#: as one-click chips above a composer, not as a FAQ.
CHAT_QUESTIONS_MAX = 5
CHAT_QUESTION_MAX_CHARS = 200
#: Every separator ``str.splitlines`` recognises — a chip is ONE line, and a
#: separator at either end is still a break the composer would render.
_LINE_SEPARATORS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"


def normalize_chat_questions(value: Any) -> list[str] | None:
    """The stored form of a ``chat_suggested_questions`` write, or ``None``
    when the write clears the list.

    ``None`` and an empty list both clear. Otherwise the value must be a
    list of strings; each is trimmed, a blank line is dropped (a textarea
    with one question per line produces them), a duplicate (compared
    case-insensitively, first spelling kept) is dropped, and what remains
    must be at most :data:`CHAT_QUESTIONS_MAX` items of at most
    :data:`CHAT_QUESTION_MAX_CHARS` characters with no line break — a chip
    is one line. Anything else is ``422 invalid_chat_questions``. The text
    is author-controlled and shown to readers: it is stored as text and
    rendered as text (``textContent``), never as HTML; a chip a reader
    clicks only prefills the composer — the reader sends it as their own
    message, with no special treatment by the agent.
    """
    if value is None:
        return None
    if not isinstance(value, list | tuple):
        raise ArtifactError("invalid_chat_questions", 422, "chat_suggested_questions must be a list of strings")
    seen: set[str] = set()
    questions: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ArtifactError("invalid_chat_questions", 422, "chat_suggested_questions must be a list of strings")
        text = item.strip()
        if not text:
            continue
        # One line means one line to ``str.splitlines`` — not only LF/CR but
        # NEL, VT, FF, U+2028/U+2029 and the C0 separators too — so a chip
        # can never carry a break the composer would render as two lines.
        # Checked on the ORIGINAL item: ``strip`` eats a leading or trailing
        # separator, so ``"Why?\n"`` looked like one line after trimming.
        if any(ch in _LINE_SEPARATORS for ch in item):
            raise ArtifactError(
                "invalid_chat_questions", 422, "a suggested question is one line", hint="one question per item"
            )
        if len(text) > CHAT_QUESTION_MAX_CHARS:
            raise ArtifactError(
                "invalid_chat_questions",
                422,
                f"a suggested question may have at most {CHAT_QUESTION_MAX_CHARS} characters",
            )
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        questions.append(text)
    if len(questions) > CHAT_QUESTIONS_MAX:
        raise ArtifactError(
            "invalid_chat_questions", 422, f"at most {CHAT_QUESTIONS_MAX} suggested questions per artifact"
        )
    return questions or None


#: Days an explicit ``expiry_reminder_days`` may hold; ``0`` is "off",
#: ``None`` is "use the instance default" and is not in this range check.
_MIN_REMINDER_DAYS, _MAX_REMINDER_DAYS = 0, 365

#: ``presentation`` values a settings patch may set (fix round 2). ``off`` —
#: no "Present" item in the reader menu (``#present`` still works); a mode
#: change is never fatal to an entry already in flight. ``available`` is the
#: default -- today's behaviour. ``start`` -- the reader head opens straight
#: into presentation mode.
_PRESENTATION_MODES = ("off", "available", "start")

OPEN_AS_MODES = ("viewer", "full_page")

#: ``status`` values a settings patch may set. ``trashed`` is reachable only
#: through :meth:`ArtifactsService.trash`, which also stamps
#: ``trashed_at`` — a patch that set one without the other would produce a
#: artifact that is in the bin with no record of when it got there.
_SETTABLE_STATUSES = ("draft", "final")

_LIFECYCLE_SETTINGS = ("expires_at", "expiry_reminder_days", "expiry_remind_editors", "expiry_reminder_agent_id")


def _lifecycle_fields(fields: Mapping[str, Any]) -> list[str]:
    names = [name for name in _LIFECYCLE_SETTINGS if name in fields]
    if "status" in fields and fields["status"] != "trashed":
        names.append("status")
    return names


#: ``"<ds_id>@<n>"`` — an id (or slug) and an immutable version number.
_DS_REF_RE = re.compile(r"^(?P<ref>[A-Za-z0-9_-]{1,64})@(?P<number>\d{1,9})$")

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _split_ref(ref: str) -> tuple[str, int]:
    ident, _, number = ref.rpartition("@")
    return ident, int(number)


class _AlreadyTrashed(Exception):
    pass


class TrashRefused(Exception):
    def __init__(self, *, readable: bool) -> None:
        super().__init__("the caller may no longer move this artifact to the trash")
        self.readable = readable


@dataclass(frozen=True)
class TrashResult:
    moved: bool
    artifact: dict | None
    failure: Exception | None = None


@dataclass(frozen=True)
class RefChange:
    kind: Literal["omitted", "clear", "replace"]
    value: Any = None

    @classmethod
    def of(cls, raw: Any) -> RefChange:
        if isinstance(raw, RefChange):
            return raw
        if raw is None:
            return cls("omitted")
        return cls("replace", raw)

    @classmethod
    def from_tool_args(cls, value: Any, clear: bool, field: str = "design_system") -> RefChange:
        if value is not None and clear:
            raise ValueError(f"send either {field} or clear_{field}, not both")
        if clear:
            return cls("clear")
        return cls.of(value)

    @classmethod
    def from_request(cls, fields_set: set[str] | frozenset[str], field: str, value: Any) -> RefChange:
        if field not in fields_set:
            return cls("omitted")
        if value is None:
            return cls("clear")
        return cls("replace", value)


@dataclass(frozen=True)
class _ContentSlot:
    field: str
    label: str
    kind: str
    other_field: str
    list_hint: str
    invalid: type[ArtifactError]
    unavailable: type[ArtifactError]


_KIND_LABELS = {"structure": "document type", "style": "writing style"}

_CONTENT_SLOT = _ContentSlot(
    "content_system",
    "content system",
    "structure",
    "writing_style",
    "list the content systems you can use with `agnes content-system list --kind structure`",
    ContentSystemInvalid,
    ContentSystemUnavailable,
)
_STYLE_SLOT = _ContentSlot(
    "writing_style",
    "writing style",
    "style",
    "content_system",
    "list the writing styles you can use with `agnes content-system list --kind style`",
    WritingStyleInvalid,
    WritingStyleUnavailable,
)


def _utc_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _utc_hour() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


def reader_urls_for(artifact: dict, config: dict) -> dict:
    """The five reader-host URLs for one artifact, from the ``artifacts:``
    config alone — callable without building the service (and its object
    store), e.g. by the chat's "Discussing" line.

    Empty when ``artifacts.host`` is unset: a URL built on a blank host would
    be a broken link that looks like a working one, and the startup guard
    already refuses that configuration when the feature is enabled.
    """
    host = (config.get("host") or "").strip()
    if not host or not artifact.get("share_id"):
        return {}
    from app.instance_config import artifacts_origin

    base = f"{artifacts_origin(host)}/p/{artifact['share_id']}"
    return {
        "url": base,
        "raw_url": f"{base}/raw",
        "meta_url": f"{base}/meta",
        "versions_url": f"{base}/versions",
        "review_url": f"{base}/review",
        "share_url": share_url_for(artifact, config),
    }


def share_url_for(artifact: dict, config: dict) -> str | None:
    words = artifact.get("link_words")
    if not words or not config.get("enabled") or not (config.get("host") or "").strip():
        return None
    from app.auth.public_url import shareable_origin

    origin = shareable_origin()
    return f"{origin}/a/{words}" if origin else None


def comment_url_for(
    artifact: dict, config: dict, thread_id: str, reply_id: str | None = None, page_id: str | None = None
) -> str | None:
    """The most direct link to one comment thread that actually resolves:
    the HEAD's review page, focused on the thread (``review.js`` honours the
    ``#rv-thread-<id>`` fragment once the threads have loaded; every thread
    is listed there, an older version's badged with its number). Empty for
    the same reason :func:`reader_urls_for` is.

    Deliberately NOT ``?v=<the thread's version>``: the review page's
    composer posts to the head whatever version its frame shows, so a link
    that opened an older version would have readers comment on a version
    they were not looking at. And the head's page is the one that outlives
    a deletion — a version the thread names may be deleted later (only open
    passage comments pin one); a stale ``?v=N`` link is redirected there.

    A write's result carries it so the chat agent can say WHERE the comment
    landed — "thread pct_…, status open" sent a reader looking on the wrong
    document (#2983).
    """
    base = reader_urls_for(artifact, config).get("url")
    if not base or not thread_id:
        return None
    if page_id and page_id != "home" and page_id != "ap_" + hashlib.md5(f"home:{artifact['id']}".encode()).hexdigest():
        return f"{base}/pages/{page_id}/review#rv-{'reply' if reply_id else 'thread'}-{reply_id or thread_id}"
    if reply_id:
        return f"{base}/review#rv-reply-{reply_id}"
    return f"{base}/review#rv-thread-{thread_id}"


def _md5(data: bytes) -> str:
    """Content md5 for the object store's own integrity metadata (not a
    security digest — ``html_sha256`` is the one that attests content)."""
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def _one_of(name: str, value: Any, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise InvalidContent(f"{name} must be one of {', '.join(allowed)}")
    return str(value)


@dataclass
class _BrainStep:
    outcome: str | None = None
    changed: bool = False
    state: str | None = None
    description: str | None = None
    reroute: bool = False

    @property
    def active(self) -> bool:
        return self.outcome is not None


def _brain_intent(fields: Mapping[str, Any]) -> dict[str, Any] | None:
    if "brain" not in fields and "brain_description" not in fields:
        return None
    from src.artifacts import brain as brain_rules

    if not brain_rules.available():
        raise ArtifactError(
            "brain_unavailable", 409, "adding an artifact to the Brain is not available on this instance"
        )
    want = fields.get("brain")
    if want is not None and not isinstance(want, bool):
        raise InvalidContent("brain must be true or false")
    description = fields.get("brain_description")
    if description is not None:
        if not isinstance(description, str):
            raise InvalidContent("brain_description must be text")
        description = description.strip()
        if len(description) > brain_rules.DESCRIPTION_LIMIT:
            raise ArtifactError(
                "brain_description_too_long",
                422,
                f"the description is over {brain_rules.DESCRIPTION_LIMIT} characters",
                hint="one or two sentences is what search shows",
            )
    return {"brain": want, "description": description}


def parse_expiry(value: str) -> datetime:
    """Parse a settings-patch ``expires_at`` value (spec §2, status bar).

    A bare ``YYYY-MM-DD`` means "valid through that whole day (UTC)": the
    status bar must read "Valid until <date>" all day and flip to "Expired"
    only at the NEXT day's 00:00 UTC, so the stored instant is the start of
    the day AFTER the one given. A full ISO datetime is taken as given,
    normalized to UTC (a naive one is treated as already UTC).
    """
    text = value.strip()
    # A well-shaped but impossible date (``2026-02-30``) raises ValueError,
    # and the last representable day (``9999-12-31``) overflows on the +1 day
    # boundary or the UTC shift — both are the caller's bad input, not a 500.
    try:
        if _ISO_DATE_RE.match(text):
            day = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=UTC)
            return day + timedelta(days=1)
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (ValueError, OverflowError):
        raise ArtifactError(
            "invalid_expiry", 422, f"expires_at must be a YYYY-MM-DD date or an ISO datetime, got {value!r}"
        ) from None


class ArtifactsService:
    def __init__(
        self,
        *,
        repo: Any,
        comments_repo: Any,
        store: Any,
        limits: dict,
        config: dict,
        design_systems_repo: Any = None,
        live_data: Any = None,
    ) -> None:
        self.repo = repo
        self.comments = comments_repo
        self.store = store
        self.limits = limits
        self.config = config
        # Optional and lazy: only the two design-system provenance checks need
        # it, and injecting it keeps the service constructible in a test that
        # has no repository factory wired up.
        self._design_systems = design_systems_repo
        self._live_data = live_data

    @property
    def live_data(self) -> Any:
        if self._live_data is None:
            from src.artifacts.live_data import live_data_service

            self._live_data = live_data_service()
        return self._live_data

    @property
    def design_systems(self) -> Any:
        if self._design_systems is None:
            from src.repositories import design_systems_repo

            self._design_systems = design_systems_repo()
        return self._design_systems

    @property
    def reads(self) -> Any:
        """Lazy, uncached like :attr:`design_systems` — resolved through the
        factory on first use rather than the constructor, so a service built
        in a test with no repository factory wired up still constructs."""
        if getattr(self, "_reads", None) is None:
            from src.repositories import artifact_reads_repo

            self._reads = artifact_reads_repo()
        return self._reads

    @property
    def webhooks(self) -> Any:
        if getattr(self, "_webhooks", None) is None:
            from src.repositories import artifact_webhooks_repo

            self._webhooks = artifact_webhooks_repo()
        return self._webhooks

    @property
    def watches(self) -> Any:
        if getattr(self, "_watches", None) is None:
            from src.repositories import artifact_watches_repo

            self._watches = artifact_watches_repo()
        return self._watches

    @property
    def decisions(self) -> Any:
        if getattr(self, "_decisions", None) is None:
            from src.artifacts.decisions import Decisions
            from src.repositories import artifact_decisions_repo

            self._decisions = Decisions(self, artifact_decisions_repo())
        return self._decisions

    # ------------------------------------------------------------------
    # content
    # ------------------------------------------------------------------
    @classmethod
    def _build(
        cls,
        content: Any,
        title: str | None,
        design_systems: Any = None,
        design_store: Any = None,
        fallback_design_ref: str | None = None,
        *,
        media: MediaLookup | None,
    ) -> tuple[BuiltDocument, bytes | None, str | None]:
        """``(document, source bytes, source object name)`` from the input.

        Exactly one of ``html`` / ``markdown``. HTML published WITHOUT a
        ``markdown_source`` gets no source object at all: the built document
        IS the author's bytes, verbatim, so a second copy would double the
        storage of every HTML artifact to hold the same 30 MiB twice —
        :meth:`read_source` serves ``index.html`` for that case instead.
        """
        kind = cls._content_kind(content)
        try:
            if kind == "sheet":
                sheet = content["sheet"]
                return build_from_sheet(sheet["html"], sheet["workbook"], title), None, None
            if kind == "html":
                document = build_from_html(content["html"], title)
                source = content.get("markdown_source")
                if isinstance(source, str) and source.strip():
                    return document, source.encode("utf-8"), "source.md"
                return document, None, None
            markdown = content["markdown"]
            document = render_page(
                markdown,
                title,
                design_systems=design_systems,
                store=design_store,
                web_editor=cls._web_editor_on(),
                fallback_design_ref=fallback_design_ref,
                media=media,
            )
            return document, markdown.encode("utf-8"), "source.md"
        except BuildError as exc:
            raise BuildFailed(str(exc)) from exc

    @classmethod
    def _publish_attributes(cls, content: Any, publish_token: str | None) -> dict[str, Any]:
        try:
            if not cls._web_editor_on():
                return {}
            attrs: dict[str, Any] = {
                "agnes.version.source": "web_editor" if str(publish_token or "").startswith("wc:") else "other"
            }
            if not (isinstance(content, dict) and isinstance(content.get("markdown"), str)):
                return attrs
            markdown = content["markdown"]
            settings = page_settings_of(markdown)
            try:
                design = design_header_of(markdown).kind == "replace"
            except DesignSystemInvalid:
                design = False
            attrs.update(
                {
                    "agnes.page.font.heading": settings.heading,
                    "agnes.page.font.body": settings.body,
                    "agnes.page.width": settings.width,
                    "agnes.page.design_system_used": design,
                    "agnes.page.slides": slides_mode(markdown),
                    "agnes.page.settings_used": (
                        settings.heading != "default"
                        or settings.body != "default"
                        or settings.width != "normal"
                        or design
                    ),
                }
            )
            return attrs
        except Exception:
            log.warning("usage telemetry: could not derive page attributes", exc_info=True)
            return {}

    @staticmethod
    def _web_editor_on() -> bool:
        from app.switches import switch_value

        return bool(switch_value("artifact_web_editor"))

    @staticmethod
    def _open_counts_on() -> bool:
        from app.switches import switch_value

        return bool(switch_value("open_counts"))

    @classmethod
    def _markdown_page(cls, content: Any) -> bool:
        return isinstance(content, dict) and isinstance(content.get("markdown"), str) and cls._web_editor_on()

    @classmethod
    def _merge_design_header(cls, content: Any, change: RefChange, design_systems: Any) -> RefChange:
        if not cls._markdown_page(content):
            return change
        header = design_header_of(content["markdown"])
        if header.kind == "absent":
            return change
        if header.kind == "clear":
            if change.kind == "replace":
                raise DesignSystemConflict(
                    "the document header clears the design system but the request names one",
                    hint="remove design_system from the request, or change agnes.design_system in the header",
                )
            return RefChange("clear")
        if change.kind == "omitted":
            return RefChange("replace", header.ref)
        if change.kind == "replace":
            requested = cls._check_design_system_ref(change.value, design_systems)
            if requested == header.ref:
                return RefChange("replace", header.ref)
        raise DesignSystemConflict(
            "the document header and the request name different design systems",
            hint="send the same design system in both places, or leave design_system out of the request",
        )

    @staticmethod
    def _content_kind(content: Any) -> str:
        """``"html"`` or ``"markdown"`` — the shape rule :meth:`_build` and
        the dry run share: exactly one of the two, a non-empty string."""
        if not isinstance(content, dict):
            raise InvalidContent("content must be an object with either 'html' or 'markdown'")
        if "sheet" in content:
            sheet = content["sheet"]
            if len(content) != 1 or not isinstance(sheet, dict) or set(sheet) != {"workbook", "html"}:
                raise InvalidContent("a Sheet version carries exactly its workbook and its rendered html")
            if not isinstance(sheet["workbook"], bytes) or not sheet["workbook"]:
                raise InvalidContent("the workbook of a Sheet version must be non-empty bytes")
            if not isinstance(sheet["html"], str) or not sheet["html"].strip():
                raise InvalidContent("the html of a Sheet version must be a non-empty string")
            return "sheet"
        has_html, has_markdown = "html" in content, "markdown" in content
        if has_html == has_markdown:
            raise InvalidContent("send exactly one of html or markdown")
        key = "html" if has_html else "markdown"
        value = content[key]
        if not isinstance(value, str) or not value.strip():
            raise InvalidContent(f"{key} must be a non-empty string")
        return key

    # ------------------------------------------------------------------
    # dry runs — the input checks a write applies, with no side effect
    # ------------------------------------------------------------------
    # ONE validator, TWO callers: the write path runs these first, and the
    # chat approval card (``app/chat/approval_preview.py``) runs the same
    # ones on the effective payload at preview time, so the card refuses
    # exactly what the write would and the two cannot drift. Only the
    # checks that need no artifact live here — authority, the version's
    # existence, the anchor's presence and the quotas are still the write's.

    @classmethod
    def validate_comment_input(
        cls, *, body: Any, selector: dict | None, version_number: int | None, title: Any
    ) -> dict:
        """The input checks of :meth:`create_comment`: a passage comment's
        body cap and selector, a document comment's byte cap, NUL rule and
        title. Raises the ``ArtifactError`` the write would; returns the
        NORMALISED effective input as the write stores it — ``{"body",
        "title", "selector"}`` (the title whitespace-collapsed, the selector
        as its stored dict) — which is what the approval card shows."""
        if selector is not None:
            if version_number is None:
                raise InvalidContent("a passage comment needs the version it quotes")
            cls._check_body(body, "comment")
            return {"body": body, "title": None, "selector": cls._parse_selector_or_refuse(selector).to_dict()}
        return {"body": cls._check_document_body(body), "title": cls._check_comment_title(title), "selector": None}

    @classmethod
    def validate_reply_input(cls, *, body: Any) -> None:
        """The input check of :meth:`reply` (the per-thread caps need the thread)."""
        cls._check_body(body, "reply")

    @classmethod
    def validate_version_input(
        cls,
        *,
        title: Any,
        note: Any,
        summary: Any,
        keywords: Any,
        content: Any,
        queries: Any = None,
        actions: Any = None,
        remote_allowed: bool = False,
        require_head: bool = False,
        base_version: int | None = None,
        latest_version: int | None = None,
        design_system_ref: Any = None,
        design_systems: Any = None,
        design_store: Any = None,
        content_system_ref: Any = None,
        content_system_viewer: str | None = None,
        writing_style_ref: Any = None,
        fallback_design_ref: str | None = None,
        properties: Any = None,
        media: MediaLookup | None,
        artifact_id: str | None = None,
    ) -> dict:
        """The input checks of :meth:`submit_version`: title, note, the
        content's shape, the summary / keyword normalisers, the FULL
        live-data bundle validation (``validate_manifest`` — structure, SQL
        rules, remote-table rule against the catalog; ``remote_allowed`` is
        the artifact's setting), and the ``require_head`` rule against the
        ``latest_version`` the caller knows (the write re-checks it inside
        its transaction, where it is authoritative). Raises the
        ``ArtifactError`` the write would; returns the NORMALISED effective
        input as the write stores it — ``{"summary", "keywords", "queries":
        Manifest | None, "built": (document, source bytes, source name)}`` —
        which is what the approval card shows and what the write then
        stores. (The design system, ``base_version``'s existence and the
        inherited bundle are checked against the artifact by the write.)"""
        cls._check_title(title)
        cls._check_note(note)
        checked_properties = validate_properties(properties)
        if checked_properties is not None:
            refuse_when_off()
        change = cls._merge_design_header(content, RefChange.of(design_system_ref), design_systems)
        if change.kind == "replace":
            cls._check_design_system_ref(change.value, design_systems)
        content_change = RefChange.of(content_system_ref)
        if content_change.kind == "replace":
            cls.resolve_content_system_ref(content_change, None, content_system_viewer)
        style_change = RefChange.of(writing_style_ref)
        if style_change.kind == "replace":
            cls.resolve_writing_style_ref(style_change, None, content_system_viewer)
        if require_head and base_version is not None and latest_version is not None:
            cls._refuse_stale_base(int(base_version), int(latest_version))
        return {
            "summary": normalize_summary(summary),
            "keywords": normalize_keywords(keywords),
            "properties": checked_properties,
            "queries": cls._validate_queries(queries, remote_allowed=remote_allowed, artifact_id=artifact_id),
            "actions": cls._normalize_actions(actions),
            # The document as the write stores it: the built page (its
            # title cleaned by the builder), the retained source, its name.
            "built": cls._build(content, title, design_systems, design_store, fallback_design_ref, media=media),
            "design_change": change,
        }

    @staticmethod
    def _refuse_stale_base(base_version: int, newest: int) -> None:
        """The ``require_head`` refusal, in ONE place for the dry run and the
        write's transactional check."""
        if newest > base_version:
            raise BaseNotHead(
                f"base_version v{base_version} is no longer the latest: v{newest} was published meanwhile",
                hint="re-read the current head, re-apply your change on it and publish against that version",
                extra={"head_version": newest, "base_version": base_version},
            )

    def _latest_version_number(self, artifact_id: str) -> int | None:
        """The newest live or in-flight version number — the pre-transaction
        view a dry run can check ``require_head`` against."""
        with self.repo.engine.begin() as conn:
            return self.repo.newest_version_number(conn, artifact_id, states=("live", "reserved"))

    @staticmethod
    def _parse_selector_or_refuse(selector: Any) -> Selector:
        try:
            return parse_selector(selector)
        except ValueError as exc:
            raise InvalidContent(str(exc)) from exc

    def check_built_sizes(self, document: BuiltDocument, source_bytes: bytes | None) -> bytes:
        html_bytes = document.html.encode("utf-8")
        if len(html_bytes) > self.limits["max_html_bytes"]:
            raise TooLarge(
                f"built HTML is {len(html_bytes)} bytes, over the {self.limits['max_html_bytes']} byte limit",
                hint="split the document, or ask an admin to raise artifacts.limits.max_html_bytes in /admin/server-config",
            )
        if source_bytes is not None and len(source_bytes) > self.limits["max_html_bytes"]:
            raise TooLarge(
                f"source is {len(source_bytes)} bytes, over the {self.limits['max_html_bytes']} byte limit",
                hint="shorten the markdown source, or ask an admin to raise artifacts.limits.max_html_bytes in /admin/server-config",
            )
        return html_bytes

    def _upload_version_blobs(
        self,
        *,
        html_key: str,
        html_bytes: bytes,
        source_key: str | None,
        source_bytes: bytes | None,
        workbook_key: str | None = None,
        workbook: bytes | None = None,
    ) -> None:
        self.store.put_bytes(html_key, html_bytes, _md5(html_bytes))
        if source_key and source_bytes is not None:
            self.store.put_bytes(source_key, source_bytes, _md5(source_bytes))
        if workbook_key and workbook is not None:
            self.store.put_bytes(workbook_key, workbook, _md5(workbook))

    def _require_content_kind(self, artifact_id: str, document: BuiltDocument, page_id: str | None) -> None:
        with self.repo.engine.connect() as conn:
            artifact = self.repo.get_in(conn, artifact_id, include_import=True)
        if artifact is None:
            return
        sheet = artifact.get("content_kind") == "sheet"
        if sheet and page_id is not None:
            raise KindMismatch("a Sheet has no pages", hint="publish the Sheet itself from the Sheet editor")
        if sheet and document.source_type != "sheet":
            raise KindMismatch(
                "this artifact is a Sheet; HTML or Markdown cannot be published to it",
                hint="edit and publish the Sheet from the Sheet editor",
            )
        if not sheet and document.source_type == "sheet":
            raise KindMismatch(
                "this artifact is a document; a Sheet version cannot be published to it",
                hint="create a new Sheet instead",
            )

    def _write_version(
        self,
        *,
        artifact_id: str,
        actor: Any,
        built: tuple[BuiltDocument, bytes | None, str | None],
        note: str | None,
        base_version: int | None,
        design_system_ref: str | None,
        state: str,
        design_system_ref_state: str | None = None,
        content_system: tuple[str | None, str | None] = (None, None),
        writing_style: tuple[str | None, str | None] = (None, None),
        queries: Manifest | None = None,
        actions: list[dict] | None = None,
        summary: str | None = None,
        keywords: list[str] | None = None,
        inherit_keywords: bool = False,
        rename_to: str | None = None,
        require_head: bool = False,
        publish_token: str | None = None,
        snapshot_cover: covers.NormalizedCover | None = None,
        in_version_txn: Callable[[Connection, str, int], None] | None = None,
        page_id: str | None = None,
        create_page: bool = False,
        parent_page_id: str | None = None,
        import_ctx: ImportContext | None = None,
        imported: Any = None,
        editor_gate: bool = False,
        summary_source: str | None = None,
        section_hint: Any = None,
        properties: dict[str, Any] | None = None,
        look: tuple[str, str] | None = None,
        section_source_kind: str | None = None,
    ) -> dict:
        """The two-phase publish, used by both :meth:`create` and
        :meth:`submit_version`. See the module docstring for the ordering.

        ``require_head``: after the allocator has serialized this publish
        against every concurrent one, refuse (rolling transaction A back)
        if any live or in-flight version newer than ``base_version`` exists.

        ``rename_to`` (a live version's explicitly requested title) renames
        the artifact in transaction B, with the head move it belongs to —
        and only if this version is the head that move produced.

        ``summary``/``keywords`` (already normalized) ride transaction A on
        the reserved row — a version's summary is written with it, never
        inherited from an earlier one.

        ``queries`` (already validated) rides the SAME two phases as the
        content: its object goes up with ``index.html`` and its key/hash land
        on the row in transaction B. That is what makes a version's data
        contract immutable with its content — a reader can never reach a
        version whose queries are half-recorded."""
        self._require_content_kind(artifact_id, built[0], page_id)
        if page_id is not None:
            from src.artifacts.pages import ArtifactPagesService

            return ArtifactPagesService(self).write_version(
                artifact_id=artifact_id,
                page_id=page_id,
                actor=actor,
                built=built,
                note=note,
                base_version=base_version,
                publish_token=publish_token,
                create_page=create_page,
                parent_page_id=parent_page_id,
                editor_gate=editor_gate,
                import_ctx=import_ctx,
                imported=imported,
                summary=summary,
                keywords=keywords,
                inherit_keywords=inherit_keywords,
                summary_source=summary_source,
                section_hint=section_hint,
                properties=properties,
                in_version_txn=in_version_txn,
            )
        if import_ctx is not None:
            return self._replay_version(
                ctx=import_ctx,
                imported=imported,
                artifact_id=artifact_id,
                built=built,
                note=note,
                base_version=base_version,
                design_system_ref=design_system_ref,
                design_system_ref_state=design_system_ref_state,
                content_system=content_system,
                writing_style=writing_style,
                queries=queries,
                summary=summary,
                keywords=keywords,
                state=state,
                properties=properties,
            )
        document, source_bytes, source_name = built
        html_bytes = self.check_built_sizes(document, source_bytes)
        workbook = document.workbook if document.source_type == "sheet" else None
        revision_links = prepare_links(source_bytes)
        revision_assets = asset_refs.prepare(artifact_id, "" if workbook is not None else document.html)
        revision_outline = prepare_outline(
            source_bytes,
            document.source_type,
            section_hint,
            kind_hint=section_source_kind,
            base_version=base_version,
            page_id=home_page_id(artifact_id),
            version_row=lambda number: self.repo.get_version(artifact_id, number),
            store=self.store,
            kind_of=lambda row: resolve_kind(self, artifact_id, True, row),
        )
        self._check_retention(artifact_id, state)

        from src.artifacts.mcp_fetch_admission import certified_input_entries

        if queries is not None:
            queries = queries.bound_to(artifact_id)
        input_entries = certified_input_entries(queries)
        actor_key = self._actor_key(actor)
        with self.repo.engine.begin() as conn:  # transaction A
            from src.artifacts.composed_publish import enforce_look

            enforce_look(conn, artifact_id, look)
            used = self.repo.bump_counter(conn, "versions", f"{artifact_id}:{actor_key}", _utc_day())
            if used > self.limits["max_versions_per_day"]:
                # Raising rolls the bump back, so the counter rests AT the cap
                # and every further attempt today re-tests the same way.
                raise QuotaExceeded(
                    f"daily version limit ({self.limits['max_versions_per_day']}) reached for this artifact",
                    hint=DAILY_VERSION_HINT,
                )
            number = self.repo.allocate_version_number(conn, artifact_id)
            if require_head and base_version is not None:
                # Serialized by the allocator's row lock: a concurrent
                # publish has either committed (its row is visible, live or
                # still reserved) or waits behind this transaction.
                newest = self.repo.newest_version_number(conn, artifact_id, states=("live", "reserved"))
                if newest is not None:
                    self._refuse_stale_base(int(base_version), newest)
            html_key = f"artifacts/{artifact_id}/v{number}/index.html"
            source_key = f"artifacts/{artifact_id}/v{number}/{source_name}" if source_name else None
            queries_key = f"artifacts/{artifact_id}/v{number}/queries.json" if queries else None
            workbook_key = f"artifacts/{artifact_id}/v{number}/workbook.xlsx" if workbook is not None else None
            self.repo.reserve_version(
                conn,
                artifact_id,
                number,
                author_user_id=self._user_id(actor, required=False),
                author_agent_id=self._agent_id(actor),
                title=document.title,
                note=note,
                base_version=base_version,
                source_type=document.source_type,
                html_key=html_key,
                source_key=source_key,
                workbook_key=workbook_key,
                design_system_ref=design_system_ref,
                design_system_ref_state=design_system_ref_state,
                content_system_ref=content_system[0],
                content_system_digest=content_system[1],
                writing_style_ref=writing_style[0],
                writing_style_digest=writing_style[1],
                summary=summary,
                keywords=keywords,
                inherit_keywords=inherit_keywords,
                publish_token=publish_token,
                properties=properties,
                summary_source=summary_source,
            )

        try:  # upload
            self._upload_version_blobs(
                html_key=html_key,
                html_bytes=html_bytes,
                source_key=source_key,
                source_bytes=source_bytes,
                workbook_key=workbook_key,
                workbook=workbook,
            )
            if queries_key and queries is not None:
                queries_bytes = queries.to_json()
                self.store.put_bytes(queries_key, queries_bytes, _md5(queries_bytes))
        except Exception as exc:
            self._abort_reserved(artifact_id, number, html_key, source_key, queries_key, workbook_key=workbook_key)
            raise StorageFailed(
                "could not store the document; nothing was published",
                hint="the object store rejected the upload — retry, and check artifacts.object_store",
            ) from exc

        cover_key, cover_sha256 = self._store_version_cover(artifact_id, number, document.html, snapshot_cover)
        from src.artifacts.data_approvals import prepare_manifest

        head_tables = prepare_manifest(self.repo, artifact_id, number, queries)

        with (
            self._aborting_on_unavailable_design_system(
                artifact_id, number, html_key, source_key, queries_key, cover_key, workbook_key
            ),
            self.repo.engine.begin() as conn,
        ):
            locked = self.repo.get_in(conn, artifact_id, for_update=True)
            if locked is not None:
                from src.artifacts.composed_publish import enforce_look

                enforce_look(conn, artifact_id, look)
            if queries is not None and locked is not None:
                from src.artifacts.mcp_fetch_admission import require_certified_inputs, require_fetch_mode

                require_fetch_mode(locked.get("data_mode"), queries)
                require_certified_inputs(locked.get("data_mode"), input_entries)
            if properties is not None:
                refuse_when_off()
                if locked is not None:
                    self._reauthorize(actor, locked, "manage")
            lock_choices = queries.lock_choices() if queries is not None else {}
            if lock_choices:
                if locked is None:
                    raise NotFound("no such artifact")
                self._reauthorize(actor, locked, "manage")
            if design_system_ref is not None and not self.repo.lock_design_system_version(
                conn, *_split_ref(design_system_ref)
            ):
                raise DesignSystemUnavailable(
                    f"the design system {design_system_ref} was deleted while this version was being published",
                    hint="send a design_system to replace it, or clear it explicitly",
                )
            try:
                self.repo.finalize_version(
                    conn,
                    artifact_id,
                    number,
                    state=state,
                    html_bytes=len(html_bytes),
                    source_bytes=len(source_bytes or b""),
                    workbook_bytes=len(workbook or b""),
                    html_sha256=hashlib.sha256(html_bytes).hexdigest(),
                    inherit_keywords=inherit_keywords,
                    **({"cover_key": cover_key, "cover_sha256": cover_sha256} if cover_key else {}),
                )
                self.repo.stamp_edited(conn, artifact_id)
                record_links(conn, artifact_id, home_page_id(artifact_id), number, revision_links)
                record_outline(conn, artifact_id, home_page_id(artifact_id), number, base_version, revision_outline)
                asset_refs.record(conn, artifact_id, home_page_id(artifact_id), number, revision_assets)
            except ReservationLost as exc:
                # The upload outlived the grace window and the expiry job
                # claimed the reservation; its blobs are already on the
                # deletion outbox, so there is nothing to undo here.
                raise StorageFailed(
                    "the upload took longer than the reservation allows; nothing was published",
                    hint="retry the publish; raise artifacts.upload_grace_seconds if large uploads keep hitting this",
                ) from exc
            if queries is not None:
                self.repo.set_version_queries(
                    conn,
                    artifact_id,
                    number,
                    queries_key=queries_key,
                    queries_hash=queries.hash,
                    metrics=[*queries.metric_usage(), *queries.certified_usage()],
                )
            if actions:
                from src.artifacts.actions import actions_hash

                self.repo.set_version_actions(
                    conn, artifact_id, number, actions=actions, actions_hash=actions_hash(actions)
                )
            if in_version_txn is not None:
                in_version_txn(conn, artifact_id, number)
            if state == "live":
                previous_head = (self.repo.get_in(conn, artifact_id, for_update=True) or {}).get("head_version")
                head = self.repo.recompute_head(conn, artifact_id, head_tables=head_tables)
                if lock_choices and head == number:
                    self._apply_certified_locks(conn, artifact_id, actor, queries, lock_choices, published=True)
                # Only when this version became the head: an older upload
                # finalising after a newer one (or a pin elsewhere) must not
                # relabel the document readers are actually served.
                if rename_to is not None and head == number:
                    self.repo.update_settings_in(conn, artifact_id, title=rename_to)
                self._record_version_event(conn, artifact_id, actor, number, previous_head, head)
                follow_acting_user(
                    conn, artifact_id=artifact_id, actor=actor, source="created" if number == 1 else "published"
                )
        if not summary:
            self._enqueue_summary(artifact_id, number)
        if state == "live":
            self._events_committed()
            if head == number:
                thumbs.refresh(artifact_id)
            enqueue_index(artifact_id)
            previews.enqueue_after_publish(artifact_id)
            self._request_code_review(artifact_id)
            if queries is not None:
                self._enqueue_first_certified_checks(queries)
            self._shared_data_became_stale(artifact_id, actor)
        return self.repo.get_version(artifact_id, number)  # type: ignore[return-value]

    def _replay_version(
        self,
        *,
        ctx: ImportContext,
        imported: ImportedVersion,
        artifact_id: str,
        built: tuple[BuiltDocument, bytes | None, str | None],
        note: str | None,
        base_version: int | None,
        design_system_ref: str | None,
        design_system_ref_state: str | None,
        content_system: tuple[str | None, str | None],
        writing_style: tuple[str | None, str | None],
        queries: Manifest | None,
        summary: str | None,
        keywords: list[str] | None,
        state: str,
        properties: dict[str, Any] | None = None,
    ) -> dict:
        document, source_bytes, source_name = built
        html_bytes = self.check_built_sizes(document, source_bytes)
        if hashlib.sha256(html_bytes).hexdigest() != imported.html_sha256:
            raise ImportMismatch(f"v{imported.original_number} no longer matches the checksum in the archive")
        revision_links = prepare_links(source_bytes)
        revision_assets = asset_refs.prepare(artifact_id, document.html)
        ctx.take_version()
        with self.repo.engine.begin() as conn:
            ctx.fence(conn)
            number = (
                self.repo.claim_version_number(conn, artifact_id, int(imported.original_number))
                if imported.keep_number
                else self.repo.allocate_version_number(conn, artifact_id)
            )
            prefix = f"artifacts/{artifact_id}/v{number}/{uuid4().hex}"
            html_key = f"{prefix}/index.html"
            source_key = f"{prefix}/{source_name}" if source_name else None
            queries_key = f"{prefix}/queries.json" if queries else None
            evidence_key = f"{prefix}/imported-queries.json" if imported.queries_evidence is not None else None
            cover_key = f"{prefix}/cover.{imported.cover.ext}" if imported.cover is not None else None
            self.repo.reserve_version(
                conn,
                artifact_id,
                number,
                author_user_id=ctx.owner_user_id,
                author_agent_id=None,
                title=document.title,
                note=note,
                base_version=base_version,
                source_type=document.source_type,
                html_key=html_key,
                source_key=source_key,
                design_system_ref=design_system_ref,
                design_system_ref_state=design_system_ref_state,
                content_system_ref=content_system[0],
                content_system_digest=content_system[1],
                writing_style_ref=writing_style[0],
                writing_style_digest=writing_style[1],
                summary=summary,
                keywords=keywords,
                properties=properties,
            )
            self.repo.set_version_import_meta(
                conn,
                artifact_id,
                number,
                author_name=imported.author_name,
                created_at=imported.created_at,
                original_id=imported.original_id,
                queries_key=evidence_key,
                summary_source=imported.summary_source,
            )
        try:
            self._upload_version_blobs(
                html_key=html_key, html_bytes=html_bytes, source_key=source_key, source_bytes=source_bytes
            )
            if queries_key and queries is not None:
                queries_bytes = queries.to_json()
                self.store.put_bytes(queries_key, queries_bytes, _md5(queries_bytes))
            if evidence_key and imported.queries_evidence is not None:
                self.store.put_bytes(evidence_key, imported.queries_evidence, _md5(imported.queries_evidence))
            if cover_key and imported.cover is not None:
                self.store.put_bytes(cover_key, imported.cover.data, _md5(imported.cover.data))
        except Exception as exc:
            self._release_replayed(
                ctx, artifact_id, number, [html_key, source_key, queries_key, evidence_key, cover_key]
            )
            raise StorageFailed(
                "could not store the imported document; nothing was published",
                hint="the object store rejected the upload — retry the import, and check artifacts.object_store",
            ) from exc
        if imported.cover is not None:
            cover_sha256 = imported.cover.sha256
        else:
            cover_key, cover_sha256 = self._store_version_cover(artifact_id, number, document.html, prefix=prefix)
        try:
            with self.repo.engine.begin() as conn:
                ctx.fence(conn)
                self.repo.get_in(conn, artifact_id, for_update=True, include_import=True)
                self.repo.finalize_version(
                    conn,
                    artifact_id,
                    number,
                    state=state,
                    html_bytes=len(html_bytes),
                    source_bytes=len(source_bytes or b""),
                    html_sha256=imported.html_sha256,
                    **({"cover_key": cover_key, "cover_sha256": cover_sha256} if cover_key else {}),
                )
                record_links(conn, artifact_id, home_page_id(artifact_id), number, revision_links)
                asset_refs.record(conn, artifact_id, home_page_id(artifact_id), number, revision_assets)
                if queries is not None:
                    self.repo.set_version_queries(
                        conn,
                        artifact_id,
                        number,
                        queries_key=queries_key,
                        queries_hash=queries.hash,
                        metrics=[*queries.metric_usage(), *queries.certified_usage()],
                    )
                ctx.record(conn, ["versions", str(imported.original_number)], number)
        except ReservationLost as exc:
            raise StorageFailed(
                "the imported version's reservation was lost; nothing was published",
                hint="retry the import",
            ) from exc
        stored = self.repo.get_version(artifact_id, number)
        if stored is None or stored.get("html_sha256") != imported.html_sha256:
            raise ImportMismatch(f"v{imported.original_number} was stored with a different checksum than the archive")
        return stored

    def _release_replayed(self, ctx: ImportContext, artifact_id: str, number: int, keys: list[str | None]) -> None:
        try:
            with self.repo.engine.begin() as conn:
                ctx.fence(conn)
                self.repo.delete_reserved_version(conn, artifact_id, number)
                self.repo.enqueue_blob_deletions(conn, artifact_id, [k for k in keys if k])
        except ImportAborted:
            return
        except Exception:
            log.exception("artifacts: could not release the reserved v%s of %s", number, artifact_id)

    @staticmethod
    def _record_head_event(
        conn: Connection, artifact_id: str, actor: Any, previous_head: int | None, head: int | None
    ) -> None:
        if previous_head == head:
            return
        from src.artifacts.events import record_event

        record_event(
            conn,
            artifact_id=artifact_id,
            kind="version",
            audience="followers",
            actor=actor,
            detail={"from_version": previous_head, "to_version": head},
        )

    @staticmethod
    def _record_version_event(
        conn: Connection, artifact_id: str, actor: Any, number: int, previous_head: int | None, head: int | None
    ) -> None:
        from src.artifacts.events import record_event

        moved = previous_head != head
        detail: dict[str, Any] = {"version": number, "head_moved": moved}
        if moved:
            detail.update(from_version=previous_head, to_version=head)
        record_event(conn, artifact_id=artifact_id, kind="version", audience="followers", actor=actor, detail=detail)

    @staticmethod
    def _follow_participants_hook(
        artifact_id: str, actor: Any, author_id: str, mention_ids: list[str], author_source: str
    ) -> Callable[[Connection], None]:
        def hook(conn: Connection) -> None:
            follow_participants(
                conn,
                artifact_id=artifact_id,
                actor=actor,
                author_id=author_id,
                mention_ids=mention_ids,
                author_source=author_source,
            )

        return hook

    @staticmethod
    def _events_committed() -> None:
        from src.artifacts.events import enqueue_sequencer

        enqueue_sequencer()

    @staticmethod
    def _comment_events(
        artifact_id: str, actor: Any, action: str, mention_ids: list[str] | None = None, **detail: Any
    ) -> list[dict] | None:
        from src.artifacts.events import build_event

        events = [
            build_event(
                artifact_id=artifact_id,
                kind="comment",
                audience="followers",
                actor=actor,
                detail={"comment_action": action, **detail, **ArtifactsService._guest_detail(actor)},
            )
        ]
        if mention_ids:
            events.append(
                build_event(artifact_id=artifact_id, kind="mention", audience="recipient", actor=actor, detail={})
            )
        built = [event for event in events if event is not None]
        return built or None

    def _shared_data_became_stale(self, artifact_id: str, actor: Any) -> None:
        try:
            artifact = self.repo.get(artifact_id)
            if artifact is None:
                return
            from src.artifacts.live_data import live_data_service

            live_data_service().enqueue_initial_run(
                artifact, self._user_id(actor, required=False), by_principal=self._restricted(actor)
            )
        except Exception:
            log.warning("artifacts: could not enqueue the initial shared run for %s", artifact_id, exc_info=True)

    @staticmethod
    def _enqueue_first_certified_checks(queries: Manifest) -> None:
        usage = queries.certified_usage()
        if not usage:
            return
        try:
            from src.repositories import certified_queries_repo
            from src.semantic.certified_query_checks import enqueue_check

            repo = certified_queries_repo()
            query_ids = list(dict.fromkeys(u["certified_query_id"] for u in usage))
            for certification in repo.newest_active_certifications(query_ids).values():
                if repo.get_check(certification["id"]) is None:
                    enqueue_check(certification["id"])
        except Exception:
            log.warning("artifacts: could not enqueue the first certified query check", exc_info=True)

    def _store_version_cover(
        self,
        artifact_id: str,
        number: int,
        html: str,
        snapshot: covers.NormalizedCover | None = None,
        *,
        prefix: str | None = None,
    ) -> tuple[str | None, str | None]:
        cover = None
        try:
            cover = covers.extract_cover(html)
        except Exception:
            log.exception("artifacts: cover extraction failed for %s/v%s", artifact_id, number)
        cover = cover or snapshot
        if cover is None:
            return None, None
        key = f"{prefix or f'artifacts/{artifact_id}/v{number}'}/cover.{cover.ext}"
        try:
            self.store.put_bytes(key, cover.data, _md5(cover.data))
        except Exception:
            log.exception("artifacts: cover upload failed for %s/v%s; publishing without one", artifact_id, number)
            self._discard_blob(key)
            return None, None
        return key, cover.sha256

    @contextmanager
    def _aborting_on_unavailable_design_system(
        self,
        artifact_id: str,
        number: int,
        html_key: str,
        source_key: str | None,
        queries_key: str | None,
        cover_key: str | None = None,
        workbook_key: str | None = None,
    ) -> Iterator[None]:
        try:
            yield
        except (
            DesignSystemUnavailable,
            InsufficientLevel,
            NotFound,
            InvalidState,
            Finalized,
            PropertiesDisabled,
            UnknownAsset,
            FetchNeedsViewerMode,
            InputNeedsViewerMode,
            CertifiedInputsDisabled,
            CertifiedLockRefused,
        ):
            self._abort_reserved(artifact_id, number, html_key, source_key, queries_key, cover_key, workbook_key)
            raise
        except Exception:
            if cover_key:
                self._discard_blob(cover_key)
            raise

    def head_summary(self, artifact: dict) -> dict:
        """``head_summary`` / ``head_keywords`` / ``head_summary_source`` —
        the HEAD version's summary, the one the list and detail page show
        (the list query computes the same three columns in SQL)."""
        head = artifact.get("head_version")
        version = self.repo.get_version(artifact["id"], int(head)) if head else None
        version = version or {}
        return {
            "head_summary": version.get("summary"),
            "head_keywords": list(version.get("keywords") or []),
            "head_summary_source": version.get("summary_source"),
        }

    def _enqueue_summary(self, artifact_id: str, number: int) -> None:
        """Ask the worker for an LLM summary of a version published without
        one — only when ``artifacts.summaries.llm_enabled`` is on.

        Best-effort, like :meth:`notify_changed`: it runs after the version
        is committed, and a queue hiccup must never fail a publish that has
        already succeeded. The idempotency key makes a retried call a no-op.
        """
        if not self.config.get("summaries_llm_enabled"):
            return
        try:
            from src.repositories import jobs_repo

            jobs_repo().enqueue(
                "artifacts-summarize",
                {"artifact_id": artifact_id, "number": number},
                idempotency_key=f"artifacts-summarize:{artifact_id}:{number}",
            )
        except Exception:
            log.exception("artifacts: could not enqueue a summary for %s/v%s", artifact_id, number)

    def _request_code_review(self, artifact_id: str, *, strict: bool = False) -> None:
        """A ``viewer`` artifact's head gets the security review its viewer
        data waits for (``src/artifacts/code_review.py``). Best-effort after
        the commit, like the summary enqueue: the data routes request a
        never-reviewed version lazily anyway, and hold its data until then."""
        from src.artifacts.code_review import ensure_head_reviewed

        artifact = self.repo.get(artifact_id)
        if artifact is not None:
            ensure_head_reviewed(artifact, repo=self.repo, strict=strict)

    def _abort_reserved(
        self,
        artifact_id: str,
        number: int,
        html_key: str,
        source_key: str | None,
        queries_key: str | None = None,
        cover_key: str | None = None,
        workbook_key: str | None = None,
    ) -> None:
        """Best-effort undo of transaction A. Every failure here is LOGGED
        and swallowed: the caller is already raising, and the worker's
        reserved-expiry and reconcile jobs are the durable backstop."""
        for key in (html_key, source_key, queries_key, cover_key, workbook_key):
            if not key:
                continue
            try:
                self.store.delete_object(key)
            except Exception:
                log.exception("artifacts: cleanup of %s failed; reconcile will collect it", key)
        try:
            with self.repo.engine.begin() as conn:
                self.repo.delete_version(conn, artifact_id, number)
        except Exception:
            log.exception("artifacts: could not delete reserved row %s/v%s; the expiry job will", artifact_id, number)

    def _check_retention(self, artifact_id: str, state: str) -> None:
        """Refuse at the cap — never evict (spec §4).

        Counted on its own connection, outside transaction A: the check reads
        committed state, which is exactly what it wants, and two publishes
        racing at the cap can overshoot by one. That is a storage-hygiene
        bound, not a security one, and the alternative (a lock across the
        whole upload) would serialise every publish on the instance.
        """
        if state != "live":
            return
        cap = self.limits["max_live_versions"]
        if self.repo.count_versions(artifact_id, states=(state,)) >= cap:
            raise RetentionFull(
                f"this artifact has reached its version limit ({cap})",
                hint=(
                    "delete enough old versions to fall below the limit (never the head, a pinned or a commented "
                    "one), trash the artifact, or ask an admin to raise artifacts.limits.max_live_versions in "
                    "/admin/server-config"
                ),
            )

    # ------------------------------------------------------------------
    # create / versions
    # ------------------------------------------------------------------
    def create(
        self,
        *,
        actor: Any,
        title: str | None,
        content: dict,
        visibility: str,
        instance_audience: str,
        reader_menu: bool,
        password: str | None,
        design_system_ref: Any,
        queries: list[dict] | dict | None = None,
        actions: list[dict] | None = None,
        summary: str | None = None,
        keywords: list[str] | str | None = None,
        content_system_ref: Any = None,
        writing_style_ref: Any = None,
        comments_open: bool = True,
        comments_visible: bool = True,
        reader_menu_hidden: list[str] | str | None = None,
        cover: Any = None,
        publish_token: str | None = None,
        snapshot_cover: covers.NormalizedCover | None = None,
        in_version_txn: Callable[[Connection, str, int], None] | None = None,
        properties: Any = None,
        data_settings: dict[str, Any] | None = None,
        content_kind: str = "document",
        artifact_id: str | None = None,
        section_source_kind: str | None = None,
        system_origin: str | None = None,
        data_reader: Any = None,
    ) -> dict:
        """Create an artifact and its first, ``live`` version."""
        origin = self._creation_origin(actor, system_origin)
        _one_of("content_kind", content_kind, ARTIFACT_CONTENT_KINDS)
        self._check_visibility(visibility)
        normalized_cover = covers.normalize_image(cover) if cover else None
        _one_of("instance_audience", instance_audience, ARTIFACT_AUDIENCES)
        requested = RefChange.of(design_system_ref)
        design_repo = self._design_repo(content, requested)
        design_change = self._merge_design_header(content, requested, design_repo)
        design_system_ref, design_system_state = self.resolve_design_system_ref(
            design_change, None, self._design_systems_for(design_change)
        )
        content_system = self.resolve_content_system_ref(
            RefChange.of(content_system_ref), None, self.content_system_viewer(actor)
        )
        writing_style = self.resolve_writing_style_ref(
            RefChange.of(writing_style_ref), None, self.content_system_viewer(actor)
        )
        self._check_title(title)
        if password is not None:
            self._require_public_for_password(visibility)
            self._check_password(password)
        summary, keywords = normalize_summary(summary), normalize_keywords(keywords)
        checked_properties = validate_properties(properties)
        if checked_properties is not None:
            refuse_when_off()
        hidden = normalize_reader_menu_hidden(reader_menu_hidden)
        built = self._build(content, title, design_repo, self.store, media=None)
        if (content_kind == "sheet") != (built[0].source_type == "sheet"):
            raise KindMismatch(
                f"the content does not match the requested {content_kind} kind",
                hint="create a Sheet with Sheet content, and a document with HTML or Markdown",
            )
        # Validated BEFORE the artifact row exists: a bundle whose queries
        # do not validate must not leave a titled, empty artifact behind.
        data_patch = self._create_data_patch(data_settings)
        supplied_id = artifact_id is not None
        artifact_id = artifact_id or ids.new_id()
        manifest = self._validate_queries(queries, remote_allowed=bool(data_patch.get("remote_allowed")))
        if manifest is not None:
            manifest = manifest.bound_to(artifact_id)
        sealed_actions = self._sealed_actions(self._normalize_actions(actions), manifest, actor)

        if data_patch:
            self._check_data_settings_gates(
                actor=actor,
                artifact={
                    "id": artifact_id,
                    "owner_user_id": self._user_id(actor),
                    "visibility": visibility,
                    "instance_audience": instance_audience,
                    "data_mode": "none",
                    "data_identity_user_id": None,
                    "head_version": None,
                    "created_by_agent_id": self._agent_id(actor),
                    "created_by_context": actor.get("context") if isinstance(actor, dict) else None,
                },
                patch=data_patch,
                manifest=lambda: manifest,
                grants=lambda: ([], []),
            )
        row_check = self._publish_row_check(
            data_patch.get("data_mode"),
            data_patch.get("data_identity_user_id"),
            manifest,
            None,
            before_run=lambda: self.check_built_sizes(built[0], built[1]),
            actor=actor,
            data_reader=data_reader,
        )
        cover_key = self._upload_cover(artifact_id, normalized_cover) if normalized_cover is not None else None
        try:
            artifact = self._create_uploaded(
                artifact_id=artifact_id,
                actor=actor,
                built=built,
                visibility=visibility,
                instance_audience=instance_audience,
                comments_open=comments_open,
                comments_visible=comments_visible,
                reader_menu=reader_menu,
                hidden=hidden,
                design_system_ref=design_system_ref,
                design_system_state=design_system_state,
                content_system=content_system,
                writing_style=writing_style,
                password=password,
                manifest=manifest,
                actions=sealed_actions,
                summary=summary,
                keywords=keywords,
                preassign_id=supplied_id or cover_key is not None,
                publish_token=publish_token,
                snapshot_cover=snapshot_cover,
                in_version_txn=in_version_txn,
                properties=checked_properties,
                data_patch=data_patch,
                content_kind=content_kind,
                section_source_kind=section_source_kind,
                origin=origin,
            )
        except Exception:
            if cover_key is not None:
                self._discard_blob(cover_key)
            raise
        if normalized_cover is not None and cover_key is not None:
            self._commit_cover(artifact_id, cover_key, normalized_cover, actor)
        created = self._require(artifact["id"])
        usage_telemetry.emit(
            usage_telemetry.EVENT_VERSION,
            created,
            actor=actor,
            attributes={
                "agnes.version.action": "publish",
                "agnes.artifact.version": created.get("head_version"),
                **self._publish_attributes(content, publish_token),
            },
        )
        product_events.record(
            "artifact.created",
            actor=actor,
            object_id=created["id"],
            source_ref=("artifact", created["id"]),
            attrs={"data_mode": created.get("data_mode") or "none"},
        )
        return {
            **self._decorated(created),
            **built_embed_flags(built[0].html),
            **({"warnings": row_check} if row_check else {}),
        }

    def _publish_row_check(
        self,
        data_mode: str | None,
        identity_user_id: str | None,
        candidate: Manifest | None,
        head: Callable[[], Manifest | None] | None,
        before_run: Callable[[], object] | None = None,
        check: bool = True,
        artifact: dict | None = None,
        actor: Any = None,
        data_reader: Any = None,
    ) -> list[dict[str, Any]]:
        if not check or candidate is None or not candidate.queries or data_mode not in ("shared", "viewer"):
            return []
        from src.artifacts import publish_row_check

        try:
            current = head() if head is not None else None
        except ArtifactError:
            current = None
        if data_mode == "shared" and not self._may_see_row_check(artifact, actor, data_reader):
            return [
                publish_row_check.warning(query.name, publish_row_check.NOT_STARTED)
                for query in publish_row_check.changed(candidate, current)
            ]
        return publish_row_check.check(
            lambda: self.live_data,
            self.limits,
            data_mode=data_mode,
            identity_user_id=identity_user_id,
            candidate=candidate,
            head=current,
            before_run=before_run,
            artifact=artifact,
        )

    def _may_see_row_check(self, artifact: dict | None, actor: Any, data_reader: Any) -> bool:
        from src.artifacts import audience

        if data_reader is None or self._delegated_publisher(actor):
            return False
        if artifact is not None:
            try:
                audience.require_audience(artifact, reader=data_reader)
            except ArtifactError:
                return False
            return not (audience.data_approvals_enabled() and audience.needs_approval(artifact, data_reader))
        if isinstance(data_reader, dict) and data_reader.get(audience.READER_SESSION_KEY) is not None:
            return False
        actor_id = self._user_id(actor, required=False)
        return actor_id is not None and audience.readers_of(data_reader) == frozenset({str(actor_id)})

    def _delegated_publisher(self, publisher: Any) -> bool:
        if publisher is None:
            return False
        if self._restricted(publisher) or self._agent_id(publisher):
            return True
        return isinstance(publisher, dict) and publisher.get("pat_kind") == "agent_pat"

    def _before_row_check(self, artifact_id: str, actor: Any, built: Any) -> None:
        self.check_built_sizes(built[0], built[1])
        self._precheck_version_room(artifact_id, actor)

    def _precheck_version_room(self, artifact_id: str, actor: Any) -> None:
        self._check_retention(artifact_id, "live")
        cap = self.limits["max_versions_per_day"]
        if self.repo.read_counter("versions", f"{artifact_id}:{self._actor_key(actor)}", _utc_day()) >= cap:
            raise QuotaExceeded(f"daily version limit ({cap}) reached for this artifact", hint=DAILY_VERSION_HINT)

    def _creation_origin(self, actor: Any, system_origin: str | None) -> str:
        if system_origin is None:
            return "person"
        from app.auth.system_users import BRAIN_ORIGIN, brain_user_id

        brain = brain_user_id()
        user_id = self._user_id(actor, required=False)
        if system_origin != BRAIN_ORIGIN or brain is None or user_id != brain or self._agent_id(actor):
            raise ArtifactError("origin_not_allowed", 403, "This origin is reserved for the system.")
        return system_origin

    def _create_uploaded(
        self,
        *,
        artifact_id: str,
        actor: Any,
        built: Any,
        visibility: Any,
        instance_audience: Any,
        comments_open: Any,
        comments_visible: Any,
        reader_menu: Any,
        hidden: Any,
        design_system_ref: Any,
        design_system_state: Any,
        content_system: Any,
        writing_style: Any,
        password: Any,
        manifest: Any,
        actions: Any,
        summary: Any,
        keywords: Any,
        preassign_id: bool = False,
        publish_token: str | None = None,
        snapshot_cover: covers.NormalizedCover | None = None,
        in_version_txn: Callable[[Connection, str, int], None] | None = None,
        properties: dict[str, Any] | None = None,
        data_patch: dict[str, Any] | None = None,
        content_kind: str = "document",
        section_source_kind: str | None = None,
        origin: str = "person",
    ) -> dict:
        preassigned = {"artifact_id": artifact_id} if preassign_id else {}
        artifact = self.repo.create(
            **preassigned,
            owner_user_id=self._user_id(actor),
            title=built[0].title,
            visibility=visibility,
            instance_audience=instance_audience,
            comments_open=bool(comments_open),
            comments_visible=bool(comments_visible),
            reader_menu=bool(reader_menu),
            reader_menu_hidden=hidden,
            created_by_agent_id=self._agent_id(actor),
            origin="agent" if self._agent_id(actor) else origin,
            created_by_context=actor.get("context") if isinstance(actor, dict) else None,
            design_system_ref=design_system_ref,
            content_system_ref=content_system[0],
            writing_style_ref=writing_style[0],
            content_kind=content_kind,
        )
        if password is not None:
            self._store_password_hash(artifact["id"], self._password_hash(password))
        # A document its author built as a deck (explicit slide marks) opens
        # as a presentation by default. Only at creation: a later version never
        # overrides a presentation setting somebody may have chosen since.
        if author_slide_count(built[0].html) is not None:
            self.repo.update_settings(artifact["id"], presentation="start")
        if data_patch:
            self._write_data_settings(
                actor=actor, artifact_id=artifact["id"], patch=data_patch, manifest_of=lambda _row: manifest
            )
        # A failure below leaves an artifact row with no live version. That
        # is deliberate: the reserved row (if it survived) is the expiry job's
        # to clean, and cascade-deleting the parent here would orphan its blob
        # instead. The owner sees an empty artifact and can trash it.
        self._write_version(
            artifact_id=artifact["id"],
            actor=actor,
            built=built,
            note=None,
            base_version=None,
            design_system_ref=design_system_ref,
            design_system_ref_state=design_system_state,
            content_system=content_system,
            writing_style=writing_style,
            state="live",
            queries=manifest,
            actions=actions,
            summary=summary,
            keywords=keywords,
            publish_token=publish_token,
            snapshot_cover=snapshot_cover,
            in_version_txn=in_version_txn,
            properties=properties,
            section_source_kind=section_source_kind,
        )
        return artifact

    def submit_version(
        self,
        *,
        actor: Any,
        artifact_id: str,
        content: dict,
        note: str | None,
        base_version: int | None,
        title: str | None,
        design_system_ref: Any,
        queries: list[dict] | dict | None = None,
        actions: list[dict] | None = None,
        summary: str | None = None,
        keywords: list[str] | str | None = None,
        require_head: bool = True,
        content_system_ref: Any = None,
        writing_style_ref: Any = None,
        publish_token: str | None = None,
        snapshot_cover: covers.NormalizedCover | None = None,
        in_version_txn: Callable[[Connection, str, int], None] | None = None,
        section_hint: Any = None,
        revision_title: str | None = None,
        properties: Any = None,
        inherit_design: bool = False,
        look: tuple[str, str] | None = None,
        section_source_kind: str | None = None,
        check_row_cap: bool = True,
        data_reader: Any = None,
        summary_source: str | None = None,
    ) -> dict:
        """Publish a new ``live`` version — Editors only (the owner, the
        ``manage`` level, an admin). Everyone else contributes a comment.

        ``require_head`` (on by default) refuses the publish with
        ``base_not_head`` (409, naming the current head) when ``base_version``
        is no longer the latest live or reserved version — checked inside the
        write transaction, after the version-number allocation that
        serializes concurrent publishes, so a publish that lands between the
        caller's read and this call cannot be overwritten. ``False`` is the
        explicit override for publishing on purpose from an older base."""

        change = RefChange.of(design_system_ref)
        artifact = self._require(artifact_id)
        self._refuse_if_finalized(artifact)
        self._refuse_if_trashed(artifact)
        if in_version_txn is None:
            from src.workflows.lifecycle import refuse_generic_publish

            refuse_generic_publish(artifact_id)
        from src.artifacts.content_access import ArtifactContentAccess

        ArtifactContentAccess(self).require_edit(actor, artifact)
        content_grant_only = False
        try:
            self._reauthorize(actor, artifact, "manage")
        except (InsufficientLevel, NotFound):
            content_grant_only = True
            if (
                queries is not None
                or actions is not None
                or title is not None
                or properties is not None
                or change.kind != "omitted"
                or not require_head
                or RefChange.of(content_system_ref).kind != "omitted"
                or RefChange.of(writing_style_ref).kind != "omitted"
            ):
                raise InsufficientLevel(
                    "Agent content grants permit current-version document edits; changing queries, actions, title, system references or overriding the current version requires Editor access"
                ) from None
            original_version_txn = in_version_txn

            def recheck_content_grant(conn: Connection, published_id: str, number: int) -> None:
                current = self.repo.get_in(conn, published_id, for_update=True)
                if current is None:
                    raise NotFound("Artifact not found")
                self._refuse_if_trashed(current)
                self._refuse_if_finalized(current)
                ArtifactContentAccess(self).require_edit(actor, current)
                if original_version_txn is not None:
                    original_version_txn(conn, published_id, number)

            in_version_txn = recheck_content_grant
        base = self._check_base_version(artifact_id, base_version)
        if content_grant_only:
            header_change = self._merge_design_header(content, change, self._design_repo(content, change))
            header_ref = header_change.value if header_change.kind == "replace" else None
            if header_change.kind != "omitted" and header_ref != base.get("design_system_ref"):
                raise InsufficientLevel("Changing the design system requires Editor access")
        checked = self.validate_version_input(
            title=title if title is not None else revision_title,
            note=note,
            summary=summary,
            keywords=keywords,
            content=content,
            queries=queries,
            actions=actions,
            remote_allowed=bool(artifact.get("remote_allowed")),
            require_head=require_head,
            base_version=base_version,
            latest_version=self._latest_version_number(artifact_id) if require_head else None,
            design_system_ref=change,
            design_systems=self._design_repo(
                content, change, fallback=(section_hint is not None or inherit_design) and base
            ),
            design_store=self.store,
            fallback_design_ref=base.get("design_system_ref") if (section_hint is not None or inherit_design) else None,
            content_system_ref=RefChange.of(content_system_ref),
            content_system_viewer=self.content_system_viewer(actor),
            writing_style_ref=RefChange.of(writing_style_ref),
            properties=properties,
            media=asset_refs.media_lookup(artifact_id),
            artifact_id=artifact_id,
        )
        effective = checked["design_change"]
        design_ref, design_state = self.resolve_design_system_ref(
            effective, base, self._design_systems_for(effective, base)
        )
        if content_grant_only and design_ref != base.get("design_system_ref"):
            raise InsufficientLevel("Changing the design system requires Editor access")
        content_system = self.resolve_content_system_ref(
            RefChange.of(content_system_ref), base, self.content_system_viewer(actor)
        )
        writing_style = self.resolve_writing_style_ref(
            RefChange.of(writing_style_ref), base, self.content_system_viewer(actor)
        )
        keywords = checked["keywords"]
        built = checked["built"]
        manifest = checked["queries"]
        if manifest is not None:
            manifest = manifest.bound_to(artifact_id)
        if manifest is None:
            manifest = self._inherited_queries(base)
            if manifest is not None and manifest.fetches:
                from src.artifacts.mcp_fetch_admission import require_publishable

                require_publishable(manifest)
        from src.artifacts.mcp_fetch_admission import (
            certified_input_entries,
            require_certified_inputs,
            require_fetch_mode,
        )

        require_fetch_mode(artifact.get("data_mode"), manifest)
        require_certified_inputs(artifact.get("data_mode"), certified_input_entries(manifest))
        if artifact.get("data_mode") == "shared" and artifact.get("data_identity_user_id"):
            self._require_identity_reads(artifact["data_identity_user_id"], manifest)
        if checked["actions"] is None:
            sealed_actions = self._inherited_actions(base, manifest)
        else:
            sealed_actions = self._sealed_actions(checked["actions"], manifest, actor)
        unchanged = checked["queries"] is None and base["number"] == artifact.get("head_version")
        row_check = self._publish_row_check(
            artifact.get("data_mode"),
            artifact.get("data_identity_user_id"),
            None if unchanged else manifest,
            lambda: self._head_manifest(artifact),
            before_run=lambda: self._before_row_check(artifact_id, actor, built),
            check=check_row_cap,
            artifact=artifact,
            actor=actor,
            data_reader=data_reader,
        )
        # An explicit title renames the artifact too — the same Editor could
        # do it through settings, and an `update --title` that published the
        # version but left the old name was a silent no-op. A title derived
        # from the document's own <h1> never renames it.
        written = self._write_version(
            artifact_id=artifact_id,
            actor=actor,
            built=built,
            note=note,
            base_version=base["number"],
            design_system_ref=design_ref,
            design_system_ref_state=design_state,
            content_system=content_system,
            writing_style=writing_style,
            state="live",
            queries=manifest,
            actions=sealed_actions,
            summary=checked["summary"],
            summary_source=summary_source,
            keywords=keywords,
            inherit_keywords=keywords is None,
            rename_to=title.strip() if title is not None else None,
            require_head=require_head,
            publish_token=publish_token,
            snapshot_cover=snapshot_cover,
            in_version_txn=in_version_txn,
            section_hint=section_hint,
            properties=checked["properties"],
            look=look,
            section_source_kind=section_source_kind,
        )
        self.notify_changed(artifact_id, "version")
        usage_telemetry.emit(
            usage_telemetry.EVENT_VERSION,
            artifact_id,
            actor=actor,
            attributes={
                "agnes.version.action": "publish",
                "agnes.artifact.version": written.get("number"),
                **self._publish_attributes(content, publish_token),
            },
        )
        published_number = written.get("number")
        product_events.record(
            "artifact.edited",
            actor=actor,
            object_id=artifact_id,
            source_ref=("artifact_version", f"{artifact_id}:{published_number}"),
            attrs={"version_number": published_number, "data_mode": artifact.get("data_mode") or "none"},
        )
        return {
            **written,
            **built_embed_flags(built[0].html),
            **({"warnings": row_check} if row_check else {}),
        }

    def require_summary_editor(self, *, actor: Any, artifact_id: str, number: int) -> dict:
        """The version, if ``actor`` may edit its summary — else raise.

        An Editor (owner, ``manage`` level, admin) or the version's own
        author: the same two people who could have written it at publish
        time. Shared by the edit and by the on-demand AI suggestion, so the
        two can never disagree about who may ask.
        """
        from app.artifacts.access import at_least

        artifact = self._require(artifact_id)
        version = self._require_version(artifact_id, number, servable=True)
        is_author = self._is_version_author(actor, version)
        if not (is_author or at_least(self._level(actor, artifact), "manage")):
            raise InsufficientLevel(
                "only the version's author or an Editor can edit its summary",
                hint="ask the owner to make you an Editor",
            )
        return version

    def set_version_summary(self, *, actor: Any, artifact_id: str, number: int, **fields: Any) -> dict:
        """Edit one version's ``summary`` and/or ``keywords`` after publishing.

        Allowed for the people :meth:`require_summary_editor` names. Only the
        keys passed change; an explicit ``None``/empty summary clears it. A
        summary is metadata, not content, so a ``final`` artifact still takes
        one.

        ``suggestion_token`` (from ``POST .../summary/suggest``) marks the
        saved text as the model's (``summary_source='llm'``) — but only when
        the text is EXACTLY the suggestion it was issued for; an edited
        suggestion is the author's (:func:`src.artifacts.summaries.
        suggestion_matches`).
        """
        from src.artifacts.summaries import suggestion_matches

        unknown = set(fields) - {"summary", "keywords", "suggestion_token"}
        if unknown:
            raise InvalidContent(f"not a summary field: {sorted(unknown)}")
        token = fields.pop("suggestion_token", None)
        self.require_summary_editor(actor=actor, artifact_id=artifact_id, number=number)
        patch: dict[str, Any] = {}
        if "summary" in fields:
            patch["summary"] = normalize_summary(fields["summary"])
            if suggestion_matches(token, artifact_id, number, patch["summary"]):
                patch["summary_source"] = "llm"
        if "keywords" in fields:
            patch["keywords"] = normalize_keywords(fields["keywords"]) or []
        updated = self.repo.set_version_summary(artifact_id, number, **patch)
        if updated is None:
            raise NotFound(f"no such version: v{number}")
        enqueue_index(artifact_id)
        return updated

    def delete_live_version(self, *, actor: Any, artifact_id: str, number: int) -> None:
        """Delete a live version — never the head, a pin, the last one, or one
        an open comment thread is anchored to (spec §4, §10)."""
        from app.artifacts.access import at_least

        artifact = self._require(artifact_id)
        self._refuse_if_finalized(artifact)
        self._refuse_if_trashed(artifact)
        if not at_least(self._level(actor, artifact), "manage"):
            raise InsufficientLevel("only an Editor can delete a version")
        with self.repo.reach_lock(artifact_id):
            artifact = self._require(artifact_id)
            self._reauthorize(actor, artifact, "manage")
            version = self._require_version(artifact_id, number)
            if version["state"] != "live":
                raise InvalidState(f"v{number} is {version['state']}, not live")
            from src.workflows.lifecycle import refuse_delete_of_pinned_version

            refuse_delete_of_pinned_version(artifact_id, number)
            if artifact["head_version"] == number:
                hint = (
                    "set the head back to latest first"
                    if artifact["head_mode"] == "pinned"
                    else "pin or publish another version first, then delete this one"
                )
                raise InvalidState(f"v{number} is the head", hint=hint)
            if len(self.repo.list_versions(artifact_id, states=("live",))) <= 1:
                raise InvalidState("this is the only live version", hint="trash the artifact instead")
            if self.comments.count_threads_referencing(
                artifact_id, number, open_only=True, page_id=home_page_id(artifact_id)
            ):
                raise InvalidState(
                    f"v{number} has open passage comments",
                    hint="mark the comments on that version addressed or dismissed first",
                )
            self._delete_version_rows(artifact_id, number, recompute_head=True, guard_comments=True)
        from src.artifacts.code_review import resolve_version_holds

        resolve_version_holds(artifact_id, number, "Version deleted")
        self.notify_changed(artifact_id, "version")
        usage_telemetry.emit(
            usage_telemetry.EVENT_VERSION,
            artifact_id,
            actor=actor,
            attributes={"agnes.version.action": "delete", "agnes.artifact.version": number},
        )

    def set_head(self, *, actor: Any, artifact_id: str, mode: str, number: int | None = None) -> dict:
        """Pin the head to one version, or follow the latest live one."""
        artifact = self._require(artifact_id)
        self._refuse_if_finalized(artifact)
        self._refuse_if_trashed(artifact)
        _one_of("mode", mode, HEAD_MODES)
        if mode == "pinned":
            if number is None:
                raise InvalidContent("a pinned head needs a version number")
            version = self._require_version(artifact_id, number)
            if version["state"] != "live":
                raise InvalidState(f"v{number} is {version['state']}, only a live version can be the head")
        with self.repo.reach_lock(artifact_id):
            current = self._require(artifact_id)
            self._reauthorize(actor, current, "manage")
            if current.get("data_mode") == "shared":
                self._require_shared_head_candidate(current, number if mode == "pinned" else None)
            head_tables = self._head_tables(artifact_id, only=number if mode == "pinned" else None)
            with self.repo.engine.begin() as conn:
                locked = self.repo.get_in(conn, artifact_id, for_update=True) or {}
                self.repo.update_settings_in(
                    conn, artifact_id, head_mode=mode, head_version=number if mode == "pinned" else None
                )
                new_head = self.repo.recompute_head(
                    conn, artifact_id, previous_head=locked.get("head_version"), head_tables=head_tables
                )
                from src.artifacts.composed_publish import enforce_head_look

                enforce_head_look(conn, artifact_id, new_head)
                self._record_head_event(conn, artifact_id, actor, current.get("head_version"), new_head)
        self._events_committed()
        if new_head != current.get("head_version"):
            thumbs.refresh(artifact_id)
        self.notify_changed(artifact_id, "version")
        enqueue_index(artifact_id)
        previews.enqueue_after_publish(artifact_id, new_head)
        self._request_code_review(artifact_id)
        self._shared_data_became_stale(artifact_id, actor)
        headed = self._require(artifact_id)
        usage_telemetry.emit(
            usage_telemetry.EVENT_VERSION,
            headed,
            actor=actor,
            attributes={"agnes.version.action": f"head.{mode}", "agnes.artifact.version": headed.get("head_version")},
        )
        return self._decorated(headed)

    # ------------------------------------------------------------------
    # settings, sharing, lifecycle
    # ------------------------------------------------------------------
    def update_settings(
        self,
        *,
        actor: Any,
        artifact_id: str,
        end_changes: list[dict[str, Any]] | None = None,
        widening_cleared: bool = False,
        brain_results: list[BrainResult] | None = None,
        **fields: Any,
    ) -> dict:
        """Patch the non-content settings: title, status, comment toggles, reader menu.

        Allowed on a ``final`` artifact — finalising freezes CONTENT, and
        the owner has to be able to reopen it (``status="draft"``) at all.
        """
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        unknown = set(fields) - _SETTINGS_FIELDS
        if unknown:
            raise InvalidContent(f"not a settings field: {', '.join(sorted(unknown))}")
        if not fields:
            return self._decorated(artifact)
        lifecycle.refuse_if_disabled(_lifecycle_fields(fields))
        brain_intent = _brain_intent(fields)
        patch: dict[str, Any] = {}
        everyone_end: dict[access_ends.Key, Any] = {}
        for name, value in fields.items():
            if name in ("brain", "brain_description"):
                continue
            if name == "everyone_ends_at":
                everyone_end[(access_ends.EVERYONE, "")] = (
                    None if value is None else access_ends.parse_access_end(value)
                )
            elif name == "status":
                patch["status"] = _one_of("status", value, _SETTABLE_STATUSES)
            elif name == "title":
                self._check_title(value)
                patch["title"] = str(value).strip()
            elif name == "reader_menu":
                patch["reader_menu"] = bool(value)
            elif name == "reader_menu_hidden":
                patch["reader_menu_hidden"] = normalize_reader_menu_hidden(value)
            elif name == "instance_audience":
                patch["instance_audience"] = _one_of("instance_audience", value, ARTIFACT_AUDIENCES)
            elif name in ("comments_open", "comments_visible", "form_responses"):
                patch[name] = bool(value)
            elif name == "readership_enabled":
                patch["readership_enabled"] = bool(value)
            elif name == "live_cursors":
                self._require_live_cursors_switch()
                patch["live_cursors"] = bool(value)
            elif name == "presentation":
                if value not in _PRESENTATION_MODES:
                    raise ArtifactError(
                        "invalid_presentation",
                        422,
                        f"presentation must be one of {', '.join(_PRESENTATION_MODES)}, got {value!r}",
                    )
                patch["presentation"] = str(value)
            elif name == "open_as":
                self._require_viewer_switch()
                if value not in OPEN_AS_MODES:
                    raise ArtifactError(
                        "invalid_open_as",
                        422,
                        f"open_as must be one of {', '.join(OPEN_AS_MODES)}, got {value!r}",
                    )
                patch["open_as"] = str(value)
            elif name == "expires_at":
                # ``null`` clears; the validation that it may only be set on
                # a ``final`` artifact happens row-locked in
                # :meth:`_write_settings`, where the resulting status (this
                # patch's own ``status``, if any, else the stored one) is
                # known for certain.
                patch["expires_at"] = parse_expiry(value) if value is not None else None
            elif name == "expiry_reminder_days":
                # Locked whenever the instance enforces one lead time —
                # `null` (reset to default), `0` (off) and an explicit count
                # all count as "changing the day count" (spec §1 Settings);
                # only the editor checkbox and the agent stay editable.
                if self.config.get("expiry_reminders_enforce"):
                    raise ArtifactError(
                        "expiry_reminder_enforced",
                        409,
                        "this instance enforces one reminder lead time for every artifact",
                        hint="ask an admin to change artifacts.expiry_reminders.default_days, "
                        "or turn off artifacts.expiry_reminders.enforce",
                    )
                # ``null`` resets to the instance default; an omitted key
                # (never reaches this loop) leaves it untouched — same
                # explicit-null convention as ``expires_at`` above.
                if value is None:
                    patch["expiry_reminder_days"] = None
                    continue
                days = int(value)
                if not (_MIN_REMINDER_DAYS <= days <= _MAX_REMINDER_DAYS):
                    raise ArtifactError(
                        "invalid_reminder_days",
                        422,
                        f"expiry_reminder_days must be between {_MIN_REMINDER_DAYS} and "
                        f"{_MAX_REMINDER_DAYS}, or null for the instance default",
                    )
                patch["expiry_reminder_days"] = days
            elif name == "expiry_remind_editors":
                patch["expiry_remind_editors"] = bool(value)
            elif name == "expiry_reminder_agent_id":
                from app.artifacts.access import at_least

                # The agent runs as the OWNER, so choosing it is the owner's
                # call (or an admin's): an Editor must not be able to start
                # runs under someone else's identity. Re-sending the stored
                # value is not a change and stays open to Editors; any other
                # Editor write — including one naming an agent that does not
                # resolve, so the answer never probes the owner's agents — is
                # a 403. "Owner" means the human owner (or an admin): a
                # restricted principal (agent / co-session / data-app viewer)
                # never qualifies, even at ``owner`` level on an artifact it
                # published — the agent would later run as the PERSON.
                owner_level = at_least(self._level(actor, artifact), "owner") and not self._restricted(actor)
                unresolved = False
                try:
                    agent_id = (
                        None if value is None else self._resolve_reminder_agent(artifact.get("owner_user_id"), value)
                    )
                except ArtifactError:
                    if owner_level:
                        raise
                    agent_id, unresolved = None, True
                if not owner_level and (unresolved or agent_id != artifact.get("expiry_reminder_agent_id")):
                    raise ArtifactError(
                        "agent_owner_only",
                        403,
                        "only the artifact's owner can choose the agent that receives its expiry reminders",
                        hint="ask the owner to set it; the agent runs under the owner's identity",
                    )
                patch["expiry_reminder_agent_id"] = agent_id
            elif name == "chat_suggested_questions":
                # Same gate as the other Ask Agnes settings for SETTING a list:
                # nothing new while the instance switch is off. Clearing is
                # always allowed — an Editor must be able to take back what
                # readers would be offered the moment the switch is on again.
                # Editor level, like the opt-in.
                questions = normalize_chat_questions(value)
                if questions:
                    self._require_chat_switch()
                patch["chat_suggested_questions"] = questions
            elif name in ("chat_enabled", "chat_agent_id"):
                # "Ask Agnes" (spec §5.2). The instance switch gates the
                # whole feature and is read on every call: while it is off
                # neither setting moves — not even to "off"/"clear" — so the
                # stored row stays exactly as it was while the feature is
                # dark. Editor level is what the settings route requires,
                # and that is the level both settings take.
                self._require_chat_switch()
                if name == "chat_enabled":
                    patch["chat_enabled"] = bool(value)
                    continue
                # The pinned agent lends its INSTRUCTIONS to a companion that
                # runs as the reader, so the rule is ownership by the person
                # making this call — not the artifact owner's agents, not one
                # merely granted to the setter. A restricted principal
                # (agent / co-session / data-app viewer) is not a person who
                # owns agents and may neither set nor clear the pin.
                if self._restricted(actor):
                    raise ArtifactError(
                        "chat_agent_not_owned",
                        403,
                        "only a signed-in person can choose the artifact's chat agent",
                        hint="ask an Editor to set it; the agent must be one they own",
                    )
                patch["chat_agent_id"] = None if value is None else self._resolve_chat_agent(actor, value)
        brain_args = {"brain": brain_intent, "brain_out": brain_results}
        if "instance_audience" not in patch and not everyone_end:
            written = self._write_settings(artifact_id, patch, bump=False, actor=actor, **brain_args)
        else:
            # A change of reach: same per-artifact lock as sharing and the data
            # settings, re-reading the row the rule is checked against.
            with self.repo.reach_lock(artifact_id):
                artifact = self._require(artifact_id)
                self._reauthorize(actor, artifact, "owner" if everyone_end else "manage")
                audience = patch.get("instance_audience", artifact.get("instance_audience"))
                widened = False
                if "instance_audience" in patch:
                    if audience != artifact.get("instance_audience"):
                        self._require_owner_for_everyone_end(actor, artifact)
                    self._require_reach_covered(artifact, actor=actor, instance_audience=audience)
                    widened = audience != artifact.get("instance_audience")
                outcomes: list[access_ends.EndsOutcome] = []

                def write_ends(conn: Connection) -> None:
                    outcome = self._apply_everyone_end(conn, artifact, audience, everyone_end, actor)
                    outcomes.append(outcome)
                    if outcome.widened:
                        self._require_widening_cleared(widening_cleared)
                    if outcome.changes and not widened:
                        self.repo.bump_share_generation(conn, artifact_id)

                written = self._write_settings(
                    artifact_id, patch, bump=widened, actor=actor, in_txn=write_ends, **brain_args
                )
                if end_changes is not None and outcomes:
                    end_changes.extend(outcomes[0].audit())
        if patch.get("chat_agent_id"):
            written = self._drop_stale_chat_pin(artifact_id, patch["chat_agent_id"], written)
        if "title" in patch:
            enqueue_index(artifact_id)
        return self._decorated(written)

    @staticmethod
    def _require_widening_cleared(cleared: bool) -> None:
        if not cleared:
            raise ArtifactError(
                "person_approval_required",
                403,
                "extending or removing an access end date widens access and needs the person's approval",
            )

    def _require_owner_for_everyone_end(self, actor: Any, artifact: dict) -> None:
        from app.artifacts.access import access_end_rows

        if not any(r["target_kind"] == access_ends.EVERYONE for r in access_end_rows(str(artifact["id"]))):
            return
        try:
            self._reauthorize(actor, artifact, "owner")
        except ArtifactError as exc:
            raise access_ends.owner_only() from exc

    def _apply_everyone_end(
        self,
        conn: Connection,
        artifact: dict,
        audience: str | None,
        instructions: dict[access_ends.Key, Any],
        actor: Any,
    ) -> access_ends.EndsOutcome:
        artifact_id = str(artifact["id"])
        outcome = access_ends.apply_ends(
            conn,
            artifact_id,
            instructions,
            access_ends.Presence(everyone=audience == "everyone" or access_ends.everyone_grant_present(artifact_id)),
            actor_id=self._user_id(actor, required=False),
        )
        if outcome.widened:
            self._require_reach_covered(artifact, actor=actor, instance_audience=audience, inactive=outcome.inactive)
        return outcome

    def _reauthorize(self, actor: Any, artifact: dict, required: str) -> None:
        """Re-derive the caller's level from ``artifact`` — the row re-read
        under the reach lock — and refuse when it no longer reaches ``required``.

        The route resolved the level before the lock
        (``require_artifact_level``), so without this an ownership transfer
        or a revoked Editor grant that committed while this write waited for
        the lock let a caller who had just lost that authority change who the
        artifact's data reaches (``formal/artifact_sharing``,
        ``NoUnauthorisedWrite``). The sharing PUT re-authorises the same way.
        The per-artifact ``level`` an ``actor`` dict carries is deliberately
        ignored here, and so is a pre-computed ``is_admin`` flag: Admin
        authority is re-derived from the caller's CURRENT Admin group
        membership, read under the lock like the owner and the grants. A
        caller the route resolved as ``admin`` whose membership was revoked
        while this write waited is refused (PR #2969 review, round 3).
        ``is_user_admin`` reads the membership from the database on every
        call (the resolver is cache-less, see ``app/auth/access.py``), so the
        answer reflects a revocation that committed while this write waited;
        ``tests/db_pg/test_artifacts_reach_races_pg.py::test_revoked_admin_*``
        pin that for every caller of this method.
        """
        from app.artifacts.access import at_least

        fresh = {k: v for k, v in actor.items() if k not in ("level", "is_admin")} if isinstance(actor, dict) else actor
        level = self._level(fresh, artifact)
        if at_least(level, required):
            return
        user_id = self._user_id(actor, required=False)
        if user_id and not self._restricted(actor):
            from app.auth.elevation import admin_reach

            if admin_reach({**actor, "id": user_id} if isinstance(actor, dict) else user_id):
                return
        if level is None:
            raise NotFound("no such artifact")
        raise InsufficientLevel(f"this change needs the {required} level")

    def _require_reach_covered(
        self,
        artifact: dict,
        *,
        actor: Any = None,
        visibility: str | None = None,
        instance_audience: str | None = None,
        inactive: set[access_ends.Key] | None = None,
    ) -> None:
        """Refuse a visibility/audience change that would leave a ``shared``
        artifact reaching more people than its backing account may serve —
        the same ``409 audience_exceeded`` as the sharing API (spec §2.1).

        Judged on the RESULTING audience, so a link change that narrows
        (public -> instance, everyone -> shared) is still refused while the
        stored sharing is uncovered (product decision, PR #2969): the refusal
        then says so, names who is not covered and lists the three ways out
        (:func:`src.artifacts.audience.audience_hint`). People are named to
        the owner and Admins only; an Editor gets a count.
        """
        from src.artifacts.audience import (
            artifact_part,
            audience_covers,
            audience_exceeded,
            audience_gap,
            data_approvals_enabled,
            live_reach,
            reaches_everyone,
        )

        artifact_id = str(artifact["id"])
        groups = self.share_group_ids(artifact_id)
        users = self.share_user_ids(artifact_id)
        reach = live_reach(
            artifact, groups, users, visibility=visibility, instance_audience=instance_audience, inactive=inactive
        )
        if data_approvals_enabled():
            reach = artifact_part(reach)
        if audience_covers(artifact, **reach):
            return
        before = live_reach(artifact, groups, users)
        widens = reaches_everyone(
            artifact, visibility=reach["visibility"], instance_audience=reach["instance_audience"]
        ) and not reaches_everyone(
            artifact, visibility=before["visibility"], instance_audience=before["instance_audience"]
        )
        gap = audience_gap(artifact, **reach, name_people=self._names_people(actor, artifact))
        if widens:
            raise audience_exceeded(
                "this change would open the artifact to people its backing account may not serve",
                gap,
                first_option="keep the narrower setting",
            )
        raise audience_exceeded(
            "this artifact is already shared with people its backing account may not serve, "
            "so its link setting cannot change until that is fixed",
            gap,
        )

    def _names_people(self, actor: Any, artifact: dict) -> bool:
        """Whether a refusal may NAME individual grantees to this caller —
        the owner or an Admin, the audience of the detail page's People
        list (``app/artifacts/reach_summary.py``)."""
        if actor is None:
            return False
        try:
            return self._level(actor, artifact) in ("owner", "admin")
        except Exception:  # noqa: BLE001 - naming is advice; a count is the safe answer
            return False

    def _write_settings(
        self,
        artifact_id: str,
        patch: dict[str, Any],
        *,
        bump: bool,
        actor: Any = None,
        in_txn: Callable[[Connection], None] | None = None,
        guard: Callable[[dict, Connection], None] | None = None,
        on_commit: Callable[[], None] | None = None,
        brain: dict[str, Any] | None = None,
        brain_out: list[BrainResult] | None = None,
    ) -> dict:
        """Apply a settings patch; with ``bump`` also move ``share_generation``
        in the SAME transaction, so every data token minted under the old
        reach dies with the write rather than when it expires.

        When the patch touches ``status`` or ``expires_at`` (spec §2), the
        row is locked ``FOR UPDATE`` first and the pair is validated against
        the RESULTING status (this patch's own ``status``, if any, else the
        stored one): ``expires_at`` may be non-null only on a ``final``
        artifact (``422 expiry_requires_final``), and any move away from
        ``final`` clears it, whatever the caller asked for — reopening to
        draft included.

        The same locked block also decides whether ``expiry_revision``
        moves (migration 0168, spec §1 Settings): ``expires_at`` actually
        changing, the artifact crossing INTO or OUT OF ``final``, or
        ``expiry_reminder_days`` actually changing. Compared against the
        row read under the lock, not the patch alone, so re-sending the
        same value never bumps it — a reminder pass keys its outbox on
        ``(artifact_id, expiry_revision, phase)``, and a revision that moves
        on a no-op write would let a stale reminder re-fire forever.

        ``actor`` is the authenticated caller, passed to the lifecycle usage
        event so it carries identity exactly as every other hook does (only
        for a signed-in person, only with ``include_identity`` on).
        """
        if "status" in patch or "expires_at" in patch or "expiry_reminder_days" in patch or brain is not None:
            from app.switches import switch_value
            from src.artifacts import ownership_offers

            closed_offers: list[str] = []
            step = _BrainStep()
            with self.repo.engine.begin() as conn:
                current = self.repo.get_in(conn, artifact_id, for_update=True) or {}
                if guard is not None:
                    guard(current, conn)
                lifecycle.refuse_if_disabled(_lifecycle_fields(patch))
                resulting_status = patch.get("status", current.get("status"))
                became_final = (
                    patch.get("status") == "final"
                    and current.get("status") == "draft"
                    and switch_value("artifact_settings_redesign")
                )
                if became_final and current.get("head_version") is None:
                    raise InvalidState("Publish a version before marking this artifact Final")
                if patch.get("expires_at") is not None and resulting_status != "final":
                    raise ArtifactError(
                        "expiry_requires_final",
                        422,
                        "expires_at can only be set on a final artifact",
                        hint='set status to "final" in the same request, or clear expires_at',
                    )
                if resulting_status != "final":
                    patch["expires_at"] = None
                step = self._brain_step(brain, current, resulting_status, actor)
                revision_bump = (
                    ("status" in patch and (current.get("status") == "final") != (resulting_status == "final"))
                    or ("expires_at" in patch and patch["expires_at"] != current.get("expires_at"))
                    or (
                        "expiry_reminder_days" in patch
                        and patch["expiry_reminder_days"] != current.get("expiry_reminder_days")
                    )
                )
                self.repo.update_settings_in(conn, artifact_id, **patch)
                if step.changed:
                    self.repo.set_brain_in(
                        conn,
                        artifact_id,
                        state=step.state,
                        by=self._user_id(actor, required=False),
                        domain_id=None,
                    )
                if resulting_status == "trashed" and current.get("status") != "trashed":
                    closed_offers = ownership_offers.cancel_pending_in(conn, artifact_id, "trashed")
                if in_txn is not None:
                    in_txn(conn)
                if revision_bump:
                    self.repo.bump_expiry_revision(conn, artifact_id)
                if bump:
                    self.repo.bump_share_generation(conn, artifact_id)
                if (
                    "status" in patch
                    and current.get("status") != resulting_status
                    and {current.get("status"), resulting_status} == {"draft", "final"}
                ):
                    from src.artifacts.events import record_event

                    record_event(
                        conn,
                        artifact_id=artifact_id,
                        kind="status",
                        audience="followers",
                        actor=actor,
                        detail={"from_status": current.get("status"), "to_status": resulting_status},
                    )
                action = _lifecycle_action(current, patch)
                if action is not None:
                    usage_telemetry.emit(
                        usage_telemetry.EVENT_LIFECYCLE,
                        {**current, **patch, "id": artifact_id},
                        actor=actor,
                        attributes={"agnes.lifecycle.action": action},
                        conn=conn,
                    )
            if on_commit is not None:
                on_commit()
            if became_final:
                try:
                    self.notify_changed(artifact_id, "final", version_number=current.get("head_version"))
                except Exception:
                    log.exception("artifacts: could not enqueue final webhooks for artifact=%s", artifact_id)
            self._events_committed()
            if step.active:
                finished = self._brain_finish(artifact_id, step, current, actor)
                if brain_out is not None and finished is not None:
                    brain_out.append(finished)
            if revision_bump:
                _resolve_expiry_notices(artifact_id, _expiry_outcome(resulting_status, patch))
            if resulting_status == "trashed":
                _resolve_code_review_notices(artifact_id, "Moved to the bin")
                _resolve_access_request_notices(artifact_id, ARTIFACT_BINNED)
            if closed_offers:
                ownership_offers.settle_closed(closed_offers, "trashed", artifact_id=artifact_id)
            return self._require(artifact_id)
        lifecycle_fields = _lifecycle_fields(patch)
        if not bump and in_txn is None and not lifecycle_fields:
            return self.repo.update_settings(artifact_id, **patch)
        with self.repo.engine.begin() as conn:
            if lifecycle_fields:
                self.repo.get_in(conn, artifact_id, for_update=True)
                lifecycle.refuse_if_disabled(lifecycle_fields)
            self.repo.update_settings_in(conn, artifact_id, **patch)
            if in_txn is not None:
                in_txn(conn)
            if bump:
                self.repo.bump_share_generation(conn, artifact_id)
        return self._require(artifact_id)

    def _owner_or_admin(self, actor: Any, artifact: dict) -> bool:
        if self._restricted(actor):
            return False
        from app.artifacts.access import at_least

        fresh = {k: v for k, v in actor.items() if k not in ("level", "is_admin")} if isinstance(actor, dict) else actor
        return at_least(self._level(fresh, artifact), "owner")

    def _owns_brain_domain(self, actor: Any, artifact: dict) -> bool:
        domain_id = artifact.get("brain_domain_id")
        user_id = self._user_id(actor, required=False)
        if not domain_id or not user_id or self._restricted(actor):
            return False
        from src.corporate_memory.curation import explicit_curated_domain_ids

        return str(domain_id) in explicit_curated_domain_ids({"id": user_id})

    def _brain_step(
        self,
        intent: dict[str, Any] | None,
        current: dict,
        resulting_status: str | None,
        actor: Any,
        *,
        trusted: bool = False,
    ) -> _BrainStep:
        state = current.get("brain_state")
        step = _BrainStep()
        leaving = current.get("status") == "final" and resulting_status != "final"
        if intent is not None and resulting_status != "final":
            raise ArtifactError(
                "brain_requires_final",
                422,
                "only a Final artifact can be sourced for the Brain",
                hint='set status to "final" in the same request',
            )
        if leaving and state == "added":
            step.outcome, step.changed, step.state = "removed", True, None
        if intent is None:
            return step
        want, description = intent["brain"], intent["description"]
        if want is None:
            if state != "added":
                raise ArtifactError(
                    "brain_description_requires_brain",
                    422,
                    "a Brain description needs brain=true or an artifact already in the Brain",
                )
            want = True
        if not (trusted or self._owner_or_admin(actor, current)):
            step.outcome = "owner_only"
            return step
        if want:
            step.description = description
            if state == "added":
                step.outcome = "added" if description is not None else "unchanged"
                step.reroute = description is not None
            else:
                step.outcome, step.changed, step.state = "added", True, "added"
        elif state == "added":
            step.outcome, step.changed, step.state = "removed", True, "declined"
        elif state == "declined":
            step.outcome = "unchanged"
        else:
            step.outcome, step.changed, step.state = "declined", True, "declined"
        return step

    def _brain_result(self, artifact_id: str, outcome: str, sharing: Any = None) -> BrainResult:
        from src.artifacts import brain as brain_rules
        from src.brain_pages.brain_artifacts import listed_on_brain_page
        from src.corporate_memory.sharing import DomainSharing

        row = self._require(artifact_id)
        state = row.get("brain_state")
        added = state == "added"
        domain_id = row.get("brain_domain_id") if added else None
        result = BrainResult(
            state=state,
            result=cast(Any, outcome),
            domain_id=domain_id,
            domain_label=brain_rules.domain_label(domain_id),
            listed_on_brain_page=added and listed_on_brain_page(row, sharing or DomainSharing.load()),
            description=self.repo.brain_description(artifact_id) if added else None,
            message="",
        )
        result.message = brain_rules.message(result, artifact_id)
        return result

    def _brain_finish(
        self,
        artifact_id: str,
        step: _BrainStep,
        current: dict,
        actor: Any,
        *,
        by: str | None = None,
        profiles: Any = None,
        sharing: Any = None,
    ) -> BrainResult:
        from src.artifacts import brain as brain_rules

        user_id = by or self._user_id(actor, required=False)
        outcome = str(step.outcome)
        if outcome == "added" and (step.changed or step.reroute):
            if step.description is not None and current.get("head_version") is not None:
                self.set_version_summary(
                    actor=actor,
                    artifact_id=artifact_id,
                    number=int(current["head_version"]),
                    summary=step.description,
                )
            domain_id = brain_rules.route(
                str(self._require(artifact_id).get("title") or ""),
                self.repo.brain_description(artifact_id),
                profiles,
            )
            with self.repo.engine.begin() as conn:
                row = self.repo.get_in(conn, artifact_id, for_update=True) or {}
                if row.get("brain_state") == "added":
                    self.repo.set_brain_in(conn, artifact_id, state="added", by=user_id, domain_id=domain_id)
            log_safe(
                user_id=self._user_id(actor, required=False),
                action="artifact.brain.add",
                resource=artifact_id,
                params={"domain_id": domain_id, "described": bool(step.description), "by": user_id},
            )
        elif outcome == "removed":
            log_safe(
                user_id=self._user_id(actor, required=False),
                action="artifact.brain.remove",
                resource=artifact_id,
                params={},
            )
        return self._brain_result(artifact_id, outcome, sharing)

    def set_brain(
        self,
        *,
        actor: Any,
        artifact_id: str,
        added: bool,
        description: str | None = None,
        backfill: bool = False,
        profiles: Any = None,
        sharing: Any = None,
    ) -> BrainResult:
        artifact = self._require(artifact_id)
        if not backfill:
            self._refuse_if_trashed(artifact)
        intent = _brain_intent({"brain": added, "brain_description": description}) or {}
        by = "backfill" if backfill else None
        with self.repo.engine.begin() as conn:
            current = self.repo.get_in(conn, artifact_id, for_update=True) or {}
            if backfill and (current.get("status") != "final" or current.get("brain_state") is not None):
                return self._brain_result(artifact_id, "skipped", sharing)
            step = self._brain_set_step(intent, current, actor, backfill)
            if step.changed:
                self.repo.set_brain_in(
                    conn,
                    artifact_id,
                    state=step.state,
                    by=by or self._user_id(actor, required=False),
                    domain_id=None,
                )
        return self._brain_finish(artifact_id, step, current, actor, by=by, profiles=profiles, sharing=sharing)

    def _brain_set_step(self, intent: dict[str, Any], current: dict, actor: Any, backfill: bool) -> _BrainStep:
        if current.get("status") != "final":
            raise ArtifactError("brain_requires_final", 422, "only a Final artifact can be sourced for the Brain")
        if intent["brain"] is False and current.get("brain_state") == "added":
            allowed = self._owner_or_admin(actor, current) or self._owns_brain_domain(actor, current)
            if not allowed:
                raise InsufficientLevel("only the owner, an admin or a Domain Owner can remove it from the Brain")
            return _BrainStep(outcome="removed", changed=True, state="declined")
        return self._brain_step(intent, current, "final", actor, trusted=backfill)

    # ------------------------------------------------------------------
    # live data (wave 2, spec §2.1)
    # ------------------------------------------------------------------

    @staticmethod
    def reattribute_merged_author(conn: Connection, merged_id: str, survivor_id: str) -> int:
        from src.repositories import artifacts_repo

        return int(artifacts_repo().reattribute_author(conn, merged_id, survivor_id))

    def data_settings(self, artifact_id: str) -> dict:
        """What the artifact currently does with live data."""
        artifact = self._require(artifact_id)
        return {
            "data_mode": artifact.get("data_mode") or "none",
            "data_identity_user_id": artifact.get("data_identity_user_id"),
            "refresh_min_interval_s": int(artifact.get("refresh_min_interval_s") or 3600),
            "remote_allowed": bool(artifact.get("remote_allowed")),
            "public_snapshot_allowed": bool(artifact.get("public_snapshot_allowed")),
            "share_generation": int(artifact.get("share_generation") or 0),
            "certified_locks": self._certified_locks(artifact_id),
        }

    @staticmethod
    def _certified_locks(artifact_id: str) -> list[dict[str, Any]]:
        from src.repositories import RequiresPostgresBackend, artifact_certified_locks_repo, users_repo

        try:
            rows = artifact_certified_locks_repo().overview(artifact_id)
        except RequiresPostgresBackend:
            return []
        if not rows:
            return []
        emails = users_repo().get_by_ids(sorted({str(r["locked_by"]) for r in rows if r["locked_by"]}))
        return [
            {
                **{k: r[k] for k in ("query_name", "certified_query_slug", "certification_id")},
                "certified_at": r["certified_at"].isoformat(),
                "locked_at": r["locked_at"].isoformat(),
                "locked_by_email": emails.get(r["locked_by"]),
                **{k: bool(r[k]) for k in ("behind", "revoked", "in_use")},
            }
            for r in rows
        ]

    def set_data_settings(
        self,
        *,
        actor: Any,
        artifact_id: str,
        data_mode: str | None = None,
        data_identity_user_id: str | None = None,
        refresh_min_interval_s: int | None = None,
        remote_allowed: bool | None = None,
        public_snapshot_allowed: bool | None = None,
        certified_locks: dict[str, bool] | None = None,
    ) -> dict:
        """Change what this artifact may query, and as whom.

        ``shared`` is the setting with teeth: it names a service account
        whose authority every reader's refresh then borrows, so it is
        accepted only when that account's ``artifact_audience`` covers every
        group the artifact is currently shared with. Otherwise a manager
        could widen the audience of an account's data simply by sharing a
        document — ``409 audience_exceeded``, the same refusal the sharing
        API gives from the other direction (Task 4).

        The repository write bumps ``share_generation``, so every data token
        already in a reader's browser stops working the moment the settings
        move rather than 15 minutes later.

        ``certified_locks`` (``{query name: bool}``) keeps a certified entry
        of the head on the version of its query that is certified now, or
        lets it follow again. It changes no authority, so alone it moves
        neither generation.
        """
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        patch = self._data_settings_patch(
            data_mode=data_mode,
            data_identity_user_id=data_identity_user_id,
            refresh_min_interval_s=refresh_min_interval_s,
            remote_allowed=remote_allowed,
            public_snapshot_allowed=public_snapshot_allowed,
        )
        locks = self._check_lock_choices(certified_locks)
        if not patch and not locks:
            return self.data_settings(artifact_id)

        artifact = self._write_data_settings(
            actor=actor, artifact_id=artifact_id, patch=patch, manifest_of=self._head_manifest, locks=locks
        )
        if locks:
            request_memo.clear()
        self._shared_data_became_stale(artifact_id, actor)
        if patch.get("data_mode") == "viewer":
            from src.artifacts.owner_only_data import is_chat_pin, owner_only_chat_live_data

            if not is_chat_pin(artifact):
                self._request_code_review(artifact_id)
            else:
                fresh = self._require(artifact_id)
                version = self.repo.get_version(artifact_id, fresh.get("head_version") or 0)
                if not owner_only_chat_live_data(fresh, version):
                    self._request_code_review(artifact_id)
        return self.data_settings(artifact_id)

    def _create_data_patch(self, data_settings: dict[str, Any] | None) -> dict[str, Any]:
        if not data_settings:
            return {}
        unknown = sorted(set(data_settings) - _DATA_SETTING_FIELDS)
        if unknown:
            raise InvalidContent(f"unknown data setting: {', '.join(unknown)}")
        return self._data_settings_patch(**data_settings)

    def _data_settings_patch(
        self,
        *,
        data_mode: str | None = None,
        data_identity_user_id: str | None = None,
        refresh_min_interval_s: int | None = None,
        remote_allowed: bool | None = None,
        public_snapshot_allowed: bool | None = None,
    ) -> dict[str, Any]:
        patch: dict[str, Any] = {}
        if data_mode is not None:
            patch["data_mode"] = _one_of("data_mode", data_mode, ("none", "shared", "viewer"))
        # An omitted identity keeps the stored one: a partial update such as
        # {"data_mode": "shared", "remote_allowed": true} must not unset the
        # backing account. Only a mode without an account clears it.
        if data_identity_user_id is not None:
            patch["data_identity_user_id"] = data_identity_user_id
        elif patch.get("data_mode") in ("none", "viewer"):
            patch["data_identity_user_id"] = None
        if refresh_min_interval_s is not None:
            patch["refresh_min_interval_s"] = self._check_interval(refresh_min_interval_s)
        if remote_allowed is not None:
            patch["remote_allowed"] = bool(remote_allowed)
        if public_snapshot_allowed is not None:
            patch["public_snapshot_allowed"] = bool(public_snapshot_allowed)
        return patch

    def _check_data_settings_gates(
        self,
        *,
        actor: Any,
        artifact: dict,
        patch: dict[str, Any],
        manifest: Callable[[], Manifest | None],
        grants: Callable[[], tuple[list[str], list[str]]],
    ) -> None:
        artifact_id = artifact["id"]
        effective_mode = patch.get("data_mode", artifact.get("data_mode") or "none")
        identity = patch.get("data_identity_user_id", artifact.get("data_identity_user_id"))
        if effective_mode == "viewer" and (artifact.get("data_mode") or "none") != "viewer":
            from src.artifacts.owner_only_data import is_chat_pin, owner_only_chat_live_data
            from src.artifacts.viewer_authors import require_approved_author

            if not is_chat_pin(artifact) or not owner_only_chat_live_data(
                artifact, self.repo.get_version(artifact_id, artifact.get("head_version") or 0), data_mode="viewer"
            ):
                require_approved_author(self._user_id(actor, required=False))
            from src.artifacts.mcp_fetch_admission import certified_input_entries, require_certified_inputs

            require_certified_inputs("viewer", certified_input_entries(manifest()))
        if effective_mode == "shared":
            if patch.get("data_mode") == "shared":
                from src.artifacts.mcp_fetch_admission import require_viewer_mode

                require_viewer_mode("shared", manifest())
            if not identity:
                raise InvalidContent(
                    "shared data needs a backing account",
                    hint="pick a service account with an artifact audience, or use the viewer mode",
                )
            groups, users = grants()
            self._require_audience_covers(artifact, groups, users, identity, actor)
            if "data_mode" in patch or "data_identity_user_id" in patch:
                self._require_identity_reads(identity, manifest())

    def _write_data_settings(
        self,
        *,
        actor: Any,
        artifact_id: str,
        patch: dict[str, Any],
        manifest_of: Callable[[dict], Manifest | None],
        locks: dict[str, bool] | None = None,
    ) -> dict:
        # Validate and write under the artifact's reach lock, against a
        # artifact re-read under it: a concurrent share that widens the
        # grants then either lands first (and this check sees it) or waits
        # for this write (and its own check sees the new mode) -- never both
        # passing against the other's old state (tenth review).
        with self.repo.reach_lock(artifact_id):
            artifact = self._require(artifact_id)
            self._reauthorize(actor, artifact, "manage")
            self._refuse_if_trashed(artifact)
            lock_guard = self._certified_lock_guard(artifact_id, actor, locks) if locks else None
            if not patch:
                if lock_guard is not None:
                    with self.repo.engine.begin() as conn:
                        lock_guard(conn)
                return artifact
            self._refuse_live_data_with_guests(artifact_id, patch)
            self._check_data_settings_gates(
                actor=actor,
                artifact=artifact,
                patch=patch,
                manifest=lambda: self._with_unlocks(manifest_of(artifact), locks),
                grants=lambda: (self.share_group_ids(artifact_id), self.share_user_ids(artifact_id)),
            )
            guard = (
                self._fetch_free_head_guard(artifact_id, artifact.get("head_version"), locks)
                if patch.get("data_mode") == "shared"
                else None
            )
            if lock_guard is not None:
                guard = self._both_guards(guard, lock_guard)
            removed: list[str] = []
            if patch.get("data_mode") == "viewer":
                guard = self._with_preview_revoke(artifact_id, guard, previews.DELETED_VIEWER_DATA, removed)
            elif self._changes_data_authority(artifact, patch):
                guard = self._with_preview_revoke(artifact_id, guard, previews.DELETED_DATA_SETTINGS, removed)
            self.repo.set_data_settings(artifact_id, guard=guard, **patch)
        previews.after_change(artifact_id, removed)
        return artifact

    @staticmethod
    def _check_lock_choices(certified_locks: Any) -> dict[str, bool]:
        from src.artifacts.queries import NAME_RE

        if certified_locks is None:
            return {}
        if not isinstance(certified_locks, dict) or any(
            not isinstance(name, str) or not NAME_RE.match(name) or not isinstance(value, bool)
            for name, value in certified_locks.items()
        ):
            raise InvalidContent("certified_locks maps a query name to true (lock) or false (unlock)")
        if len(certified_locks) > MAX_CERTIFIED_LOCKS:
            raise InvalidContent(f"certified_locks names at most {MAX_CERTIFIED_LOCKS} queries")
        return dict(certified_locks)

    @staticmethod
    def _with_unlocks(manifest: Manifest | None, locks: dict[str, bool] | None) -> Manifest | None:
        if manifest is None or not locks:
            return manifest
        return manifest.with_lock_choices({name: False for name, value in locks.items() if not value})

    @staticmethod
    def _both_guards(
        first: Callable[[Connection], None] | None, second: Callable[[Connection], None]
    ) -> Callable[[Connection], None]:
        def guard(conn: Connection) -> None:
            if first is not None:
                first(conn)
            second(conn)

        return guard

    def _certified_lock_guard(
        self, artifact_id: str, actor: Any, locks: dict[str, bool]
    ) -> Callable[[Connection], None]:
        def guard(conn: Connection) -> None:
            row = self.repo.get_in(conn, artifact_id, for_update=True)
            if row is None:
                raise NotFound("no such artifact")
            self._reauthorize(actor, row, "manage")
            self._refuse_if_trashed(row)
            manifest = None
            if any(locks.values()) and row.get("head_version") is not None:
                version = self.repo.get_version_in(conn, artifact_id, int(row["head_version"]))
                manifest = self._inherited_queries(version) if version is not None else None
            self._apply_certified_locks(conn, artifact_id, actor, manifest, locks)

        return guard

    def _apply_certified_locks(
        self,
        conn: Connection,
        artifact_id: str,
        actor: Any,
        manifest: Manifest | None,
        choices: dict[str, bool],
        *,
        published: bool = False,
    ) -> None:
        from app.instance_config import get_metric_governance_enabled
        from src.artifacts import certified_entries
        from src.repositories import artifact_certified_locks_repo, certified_queries_repo

        repo = artifact_certified_locks_repo()
        unlocked = sorted(name for name, value in choices.items() if not value)
        if unlocked:
            repo.delete_certified_locks(conn, artifact_id, unlocked)
        wanted = []
        for name in sorted(name for name, value in choices.items() if value):
            query = manifest.get(name) if manifest is not None else None
            if query is None or query.certified is None:
                raise CertifiedLockRefused(
                    "not_a_certified_entry",
                    422,
                    f"{name!r} is not a certified query entry of the current version",
                    hint="lock an entry that names a certified query",
                )
            wanted.append(query)
        kept = {lock["query_name"]: lock["certified_query_id"] for lock in repo.all_in(conn, artifact_id)}
        new = [q for q in wanted if kept.get(q.name) != certified_entries.query_id(q)]
        if not new:
            return
        if not get_metric_governance_enabled():
            raise CertifiedLockRefused(
                "feature_disabled", 422, "verified numbers from certified queries are turned off on this instance"
            )
        if len({*kept, *(q.name for q in new)}) > MAX_CERTIFIED_LOCKS:
            raise CertifiedLockRefused(
                "too_many_certified_locks",
                409,
                f"an artifact keeps at most {MAX_CERTIFIED_LOCKS} version locks",
                hint="unlock entries that are no longer used; the artifact's data settings list them",
            )
        found = certified_queries_repo().lock_current_in(conn, [certified_entries.query_id(q) for q in new])
        for query in new:
            definition, cert = found.get(certified_entries.query_id(query), (None, None))
            state = certified_entries.assess(dataclass_replace(query, lock=False), definition, cert)
            if published and (state.lapse is not None or not state.same_as(certified_entries.pinned(query))):
                raise CertifiedLockRefused(
                    "certification_moved",
                    409,
                    f"the certified query behind {query.name!r} changed while this version was published",
                    hint="publish again to lock the version that is certified now",
                )
            if state.lapse in (certified_entries.CERTIFICATION_REVOKED, certified_entries.DEFINITION_CHANGED):
                raise CertifiedLockRefused(
                    "certified_query_not_certified",
                    409,
                    f"the certified query behind {query.name!r} has no current certification",
                    hint="ask its owner or an admin to certify it, then lock the entry",
                )
            if state.lapse is not None or state.certification is None or state.definition is None:
                raise CertifiedLockRefused(str(state.lapse), 409, str(state.message))
            repo.put_certified_lock(
                conn,
                artifact_id=artifact_id,
                query_name=query.name,
                certification_id=state.certification["id"],
                definition=state.definition,
                locked_by=self._user_id(actor, required=False),
            )

    @staticmethod
    def _changes_data_authority(artifact: dict, patch: dict[str, Any]) -> bool:
        current = {**previews.authority_of(artifact), "remote_allowed": bool(artifact.get("remote_allowed"))}
        proposed = {
            **current,
            **{k: v for k, v in patch.items() if k in current},
        }
        proposed["data_mode"] = proposed["data_mode"] or "none"
        proposed["public_snapshot_allowed"] = bool(proposed["public_snapshot_allowed"])
        proposed["remote_allowed"] = bool(proposed["remote_allowed"])
        return proposed != current

    def _with_preview_revoke(
        self,
        artifact_id: str,
        inner: Callable[[Connection], None] | None,
        outcome: str,
        removed: list[str],
    ) -> Callable[[Connection], None]:
        def guard(conn: Connection) -> None:
            self.repo.get_in(conn, artifact_id, for_update=True)
            if inner is not None:
                inner(conn)
            removed.extend(previews.revoke_in(conn, self.repo, artifact_id, outcome))

        return guard

    def _refuse_live_data_with_guests(self, artifact_id: str, patch: dict[str, Any]) -> None:
        if (patch.get("data_mode") or "none") == "none":
            return
        if self.repo.live_guest_count(artifact_id) > 0:
            raise ArtifactError(
                "artifact_has_guests",
                409,
                "this artifact has guests, and guests can only read artifacts without live data",
                hint="remove its guests first, then turn on live data",
            )

    def _check_interval(self, value: Any) -> int:
        floor = int(self.limits.get("min_refresh_interval_s", 60) or 60)
        try:
            seconds = int(value)
        except (TypeError, ValueError):
            raise InvalidContent("refresh_min_interval_s must be a whole number of seconds") from None
        if seconds < floor:
            raise InvalidContent(
                f"refresh_min_interval_s must be at least {floor} seconds",
                hint="a faster cadence would let every open tab re-query on its own schedule",
            )
        if seconds > _MAX_REFRESH_INTERVAL_S:
            raise InvalidContent(f"refresh_min_interval_s must be at most {_MAX_REFRESH_INTERVAL_S} seconds")
        return seconds

    def _head_manifest(self, artifact: dict) -> Manifest | None:
        head = artifact.get("head_version")
        if head is None:
            return None
        version = self.repo.get_version(artifact["id"], int(head))
        return self._inherited_queries(version) if version else None

    def head_dependencies(self, artifact: dict) -> dict[str, list[str]]:
        return self.live_data.dependencies_of(self._head_manifest(artifact))

    def tables_unreadable_by(self, artifact: dict, identity_user_id: str) -> list[str]:
        manifest = self._head_manifest(artifact)
        if manifest is None or not manifest.queries:
            return []
        return self.live_data.tables_unreadable_by(identity_user_id, manifest)

    def _fetch_free_head_guard(
        self, artifact_id: str, checked_head: int | None, locks: dict[str, bool] | None = None
    ) -> Callable[[Connection], None]:
        from src.artifacts.mcp_fetch_admission import require_fetch_mode, require_viewer_mode

        def guard(conn: Connection) -> None:
            locked = self.repo.get_in(conn, artifact_id, for_update=True)
            head = (locked or {}).get("head_version")
            version = self.repo.get_version_in(conn, artifact_id, int(head)) if head is not None else None
            if version is not None:
                manifest = self._with_unlocks(self._inherited_queries(version), locks)
                if head == checked_head:
                    require_fetch_mode("shared", manifest)
                else:
                    require_viewer_mode("shared", manifest, conn)

        return guard

    def _require_shared_head_candidate(self, artifact: dict, number: int | None) -> None:
        from src.artifacts.mcp_fetch_admission import require_viewer_mode

        if number is None:
            number = max((int(v["number"]) for v in self.repo.list_versions(artifact["id"])), default=None)
        if number is None:
            return
        manifest = self._inherited_queries(self._require_version(artifact["id"], number))
        require_viewer_mode("shared", manifest)
        if artifact.get("data_identity_user_id"):
            self._require_identity_reads(artifact["data_identity_user_id"], manifest)

    def _require_identity_reads(self, identity_user_id: str, manifest: Manifest | None) -> None:
        if manifest is None or not manifest.queries:
            return
        missing = self.live_data.tables_unreadable_by(identity_user_id, manifest)
        if missing:
            identity = self.live_data.users.get_by_id(identity_user_id) or {}
            name = identity.get("name") or identity.get("email") or identity_user_id
            raise ArtifactError(
                "identity_cannot_read",
                409,
                f"the backing account {name} cannot read: {', '.join(missing)}",
                hint="ask an admin to give the account access to these tables (a data package granted to "
                "one of its groups) and to register any table that is not in the table catalog, "
                "or pick another account",
                extra={"tables": missing},
            )

    def _require_audience_covers(
        self,
        artifact: dict,
        groups: list[str],
        users: list[str],
        identity_user_id: str,
        actor: Any = None,
    ) -> None:
        from src.artifacts.audience import artifact_part, audience_covers, data_approvals_enabled, live_reach
        from src.repositories import users_repo

        audience = users_repo().artifact_audience(identity_user_id)
        if audience is None:
            raise ArtifactError(
                "audience_exceeded",
                409,
                "this account may not back an artifact",
                hint="an admin sets a service account's artifact audience in /admin/service-accounts",
            )
        reach = live_reach(artifact, groups, users)
        if data_approvals_enabled():
            reach = artifact_part(reach)
        if not audience_covers(artifact, **reach, identity_user_id=identity_user_id, data_mode="shared"):
            from src.artifacts.audience import audience_exceeded, audience_gap

            gap = audience_gap(
                artifact,
                **reach,
                identity_user_id=identity_user_id,
                name_people=self._names_people(actor, artifact),
            )
            raise audience_exceeded("this artifact is shared with people the backing account may not serve", gap)

    def share_group_ids(self, artifact_id: str) -> list[str]:
        """Every group this artifact is currently shared with.

        Both layers, because both grant a reader: the plain-read
        ``resource_grants`` row the Share dialog writes and the above-read
        ``artifact_grants`` refinement. Checking only one would let the
        other hand the account's data to a group outside its audience.
        """
        from src.repositories import resource_grants_repo

        groups = {
            row["group_id"]
            for row in resource_grants_repo().list_all(resource_type="artifact", resource_id=artifact_id)
            if row.get("group_id")
        }
        groups.update(row["group_id"] for row in self.repo.grants_for(artifact_id) if row.get("group_id"))
        return sorted(groups)

    def share_user_ids(self, artifact_id: str) -> list[str]:
        """Every user this artifact is currently shared with directly.

        Sits next to :meth:`share_group_ids` — the direct-grant counterpart
        the audience rule (:mod:`src.artifacts.audience`) checks alongside
        it.
        """
        return sorted(self.repo.share_user_ids(artifact_id))

    def _inherited_queries(self, base: dict) -> Manifest | None:
        """The bundle a version published WITHOUT ``queries`` carries: its
        base version's (``base`` is the row ``_check_base_version`` already
        read — never looked up again here), unchanged — re-serialized
        canonically, so a canonical original stores and hashes identically
        — or ``None`` when that had none.

        Omitting ``queries`` means "unchanged", not "none" — a text fix must
        not erase the live data, and an Editor (or an agent folding in a
        comment) cannot even see the bundle while ``data_mode`` is ``none``,
        since the manifest hides it then. Removing the queries is explicit:
        send ``[]``. Not re-validated here: the stored bytes were validated
        when they were published, and the reader re-checks them against the
        CURRENT catalog on every use (``live_data.manifest``) — a bundle that
        turned invalid meanwhile is reported there, and does not block an
        unrelated edit.

        ``None`` ONLY for a base version whose ``queries_key`` is absent. A
        key the object store cannot return (or raises on) is
        ``queries_unavailable`` (503, retryable); a document that does not
        parse, or parses to NOTHING (``null``, ``[]``, ``{}``, an empty
        ``queries`` list — a version recorded as carrying queries has a
        non-empty bundle by construction) is ``invalid_queries`` (422).
        Both refuse the publish, because a version written without the
        bundle would have lost it for good — send a bundle with the version
        to replace it, or ``[]`` to drop the queries on purpose.
        """
        from src.artifacts.queries import parse_manifest

        if not base.get("queries_key"):
            return None
        number = base["number"]
        try:
            text = self._queries_text(base)
        except Exception as exc:  # the store itself failed — not an absence
            raise QueriesUnavailable(
                f"v{number}'s queries.json could not be read from the object store",
                hint="retry, or send this version's queries bundle",
            ) from exc
        if text is None:
            raise QueriesUnavailable(
                f"v{number}'s queries.json is missing from the object store",
                hint="retry, or send this version's queries bundle",
            )
        hint = "send this version's queries bundle to replace it, or [] to drop the queries"
        try:
            manifest = parse_manifest(json.loads(text))
        except ValueError as exc:
            raise ArtifactError(
                "invalid_queries", 422, f"v{number}'s queries.json could not be read", hint=hint
            ) from exc
        if not manifest:
            raise ArtifactError(
                "invalid_queries", 422, f"v{number}'s queries.json is recorded but declares no queries", hint=hint
            )
        return manifest.bound_to(base.get("artifact_id"))

    @staticmethod
    def _inherited_actions(base: dict, manifest: Manifest | None) -> list[dict] | None:
        stored = base.get("actions")
        if not stored:
            return None
        from src.artifacts import actions as report_actions

        inherited = report_actions.normalize_actions(stored)
        report_actions.check_against_manifest(inherited, manifest.names if manifest else [])
        return inherited

    @staticmethod
    def _validate_queries(queries: Any, *, remote_allowed: bool, artifact_id: str | None = None) -> Manifest | None:
        """Validate a bundle's ``queries.json``, or ``None`` when it has none.

        ``None`` and ``[]`` are different: no manifest at all means "as the
        base version" on a submit (``_inherited_queries``) and "none" on a
        create, while an explicit empty list is an empty manifest — "this
        version deliberately has no queries", which is how an author removes
        them.
        """
        if queries is None:
            return None
        from src.artifacts.certified_entries import pin_entry as pin_certified
        from src.artifacts.mcp_fetch_admission import PUBLISH_GATE
        from src.artifacts.verified_metrics import pin_entry
        from src.repositories import table_registry_repo

        return validate_manifest(
            queries,
            remote_allowed=remote_allowed,
            catalog=table_registry_repo(),
            metric_pinner=pin_entry,
            certified_pinner=partial(pin_certified, artifact_id=artifact_id),
            fetch_gate=PUBLISH_GATE,
        )

    @staticmethod
    def _normalize_actions(actions: Any) -> list[dict] | None:
        if actions is None:
            return None
        from src.artifacts import actions as report_actions

        normalized = report_actions.normalize_actions(actions)
        if normalized:
            report_actions.require_enabled()
        return normalized

    def _sealed_actions(self, actions: list[dict] | None, manifest: Manifest | None, actor: Any) -> list[dict] | None:
        if not actions:
            return None
        from src.artifacts import actions as report_actions

        report_actions.check_against_manifest(actions, manifest.names if manifest else [])
        return report_actions.seal(actions, self._user_id(actor, required=False))

    def set_visibility(
        self,
        *,
        actor: Any,
        artifact_id: str,
        visibility: str,
        password: str | None = None,
        ends_at: Any = access_ends.UNSET,
        end_changes: list[dict[str, Any]] | None = None,
        widening_cleared: bool = False,
    ) -> dict:
        """Switch between an instance-only and a public link."""
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        self._check_visibility(visibility)
        instructions: dict[access_ends.Key, Any] = {}
        if ends_at is not access_ends.UNSET:
            instructions[(access_ends.PUBLIC_LINK, "")] = (
                None if ends_at is None else access_ends.parse_access_end(ends_at)
            )
        patch: dict[str, Any] = {"visibility": visibility}
        if password is not None:
            self._require_public_for_password(visibility)
            patch["password_hash"] = self._password_hash(password)
        with self.repo.reach_lock(artifact_id):
            artifact = self._require(artifact_id)
            self._reauthorize(actor, artifact, "owner")
            changed = visibility != artifact.get("visibility")
            if changed:
                self._require_reach_covered(artifact, actor=actor, visibility=visibility)
            outcomes: list[access_ends.EndsOutcome] = []

            def write_ends(conn: Connection) -> None:
                outcome = access_ends.apply_ends(
                    conn,
                    artifact_id,
                    instructions,
                    access_ends.Presence(public=visibility == "public"),
                    actor_id=self._user_id(actor, required=False),
                )
                outcomes.append(outcome)
                if outcome.widened:
                    self._require_widening_cleared(widening_cleared)
                    self._require_reach_covered(artifact, actor=actor, visibility=visibility, inactive=outcome.inactive)
                if outcome.changes and not changed:
                    self.repo.bump_share_generation(conn, artifact_id)
                if visibility == "public" and (patch.get("password_hash") or artifact.get("password_hash")):
                    removed.extend(previews.revoke_in(conn, self.repo, artifact_id, previews.DELETED_PASSWORD_SET))

            removed: list[str] = []
            written = self._write_settings(artifact_id, patch, bump=changed, actor=actor, in_txn=write_ends)
            previews.after_change(artifact_id, removed)
            if end_changes is not None and outcomes:
                end_changes.extend(outcomes[0].audit())
        return self._decorated(written)

    def set_password(self, *, actor: Any, artifact_id: str, password: str | None) -> dict:
        """Set or clear the reader password. Either way the epoch moves, so
        every unlock cookie already handed out dies immediately."""
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        if password is not None:
            # Clearing is always allowed (it is how an owner removes a
            # password left inert by a switch to instance); setting is not.
            self._require_public_for_password(str(artifact.get("visibility")))
        return self._decorated(self._store_password_hash(artifact_id, self._password_hash(password)))

    def _store_password_hash(self, artifact_id: str, password_hash: str | None) -> dict:
        if password_hash is None:
            return self.repo.update_settings(artifact_id, password_hash=None)
        removed: list[str] = []
        with self.repo.engine.begin() as conn:
            self.repo.update_settings_in(conn, artifact_id, password_hash=password_hash)
            stored = self.repo.get_in(conn, artifact_id) or {}
            if stored.get("visibility") == "public":
                removed = previews.revoke_in(conn, self.repo, artifact_id, previews.DELETED_PASSWORD_SET)
        previews.after_change(artifact_id, removed)
        return self._require(artifact_id)

    @staticmethod
    def _require_public_for_password(visibility: str) -> None:
        """Passwords protect public links only (product decision, 2026-09).

        On an ``instance`` artifact signed-in access is already decided by
        sharing, and owners/managers/Admins bypass the password anyway — so
        the owner setting it would see nothing change while readers hit a
        second lock. A password stored while public is kept but inert after
        a switch to ``instance`` (:func:`src.artifacts.secrets.password_active`).
        """
        if visibility != "public":
            raise PasswordRequiresPublicLink(
                "A password protects a public link. Signed-in access is already controlled by sharing.",
                hint="switch the artifact to a public link first, or use Share to control who can open it",
            )

    def rotate_link(self, *, actor: Any, artifact_id: str) -> dict:
        """Burn the public URL: new ``share_id`` and a new password epoch
        (spec §8.3).

        Allowed on a ``final`` or trashed artifact on purpose — rotation
        is the "this link leaked" button and must never be blocked by state.
        """
        self._require(artifact_id)
        self.repo.rotate_share_id(artifact_id)
        return self._decorated(self._require(artifact_id))

    def admin_end_public_link(
        self, *, actor: Any, artifact_id: str, notice: dict[str, Any] | None = None
    ) -> tuple[dict, bool]:
        from app.auth.access import is_user_admin
        from src.repositories import notifications_inbox_repo

        self._require(artifact_id)
        notified: list[bool] = []
        with self.repo.reach_lock(artifact_id):
            artifact = self._require(artifact_id)
            self._refuse_if_trashed(artifact)
            user_id = self._user_id(actor, required=False)
            if not user_id or self._restricted(actor) or not is_user_admin(user_id):
                raise InsufficientLevel("this change needs an admin")
            if artifact.get("visibility") != "public":
                raise InvalidState("this artifact has no public link")
            owner_id = str(artifact.get("owner_user_id") or "")

            def end_link(conn: Connection) -> None:
                access_ends.apply_ends(conn, artifact_id, {}, access_ends.Presence(public=False), actor_id=user_id)
                self.repo.rotate_share_id_in(conn, artifact_id)
                if notice is not None and owner_id:
                    notified.append(notifications_inbox_repo().add_on(conn, user_id=owner_id, **notice))

            written = self._write_settings(
                artifact_id,
                {"visibility": "instance", "instance_audience": "shared"},
                bump=True,
                actor=actor,
                in_txn=end_link,
            )
        return self._decorated(written), bool(notified and notified[0])

    def trash(
        self, *, actor: Any, artifact_id: str, authorize: Callable[[dict, Connection], None] | None = None
    ) -> dict:
        """Soft-delete: reader URLs stop answering, rows and blobs stay."""
        result = self.trash_result(actor=actor, artifact_id=artifact_id, authorize=authorize)
        if result.failure is not None:
            raise result.failure
        return result.artifact or {}

    def trash_result(
        self, *, actor: Any, artifact_id: str, authorize: Callable[[dict, Connection], None] | None = None
    ) -> TrashResult:
        from src.workflows.lifecycle import pause_on_trash, pause_on_trash_in

        committed: list[bool] = []

        def guard(current: dict, conn: Connection) -> None:
            if not current:
                raise NotFound("no such artifact")
            if authorize is not None:
                authorize(current, conn)
            if current.get("status") == "trashed":
                raise _AlreadyTrashed

        try:
            trashed = self._write_settings(
                artifact_id,
                {"status": "trashed", "trashed_at": datetime.now(UTC)},
                bump=True,
                actor=actor,
                in_txn=lambda conn: pause_on_trash_in(conn, artifact_id),
                guard=guard,
                on_commit=lambda: committed.append(True),
            )
            enqueue_page_index(artifact_id)
            decorated = self._decorated(trashed)
        except _AlreadyTrashed:
            pause_on_trash(artifact_id)
            return TrashResult(moved=False, artifact=self._decorated(self._require(artifact_id)))
        except Exception as exc:
            if not committed:
                raise
            return TrashResult(moved=True, artifact=None, failure=exc)
        return TrashResult(moved=True, artifact=decorated)

    def restore(self, *, actor: Any, artifact_id: str) -> dict:
        """Bring it back out of the bin — as a ``draft``.

        The model keeps ONE status column (spec §5), so trashing a ``final``
        artifact overwrites that status and restoring cannot infer it
        back; a restored artifact is re-finalised with
        :meth:`update_settings`. It comes back with no expiry either (spec
        §2): ``final``-only ``expires_at`` cannot survive a status that is
        no longer ``final``, and finalizing again sets it fresh.
        """
        with self.repo.engine.begin() as conn:
            if self._locked(conn, artifact_id)["status"] != "trashed":
                raise InvalidState("this artifact is not in the bin")
            self.repo.update_settings_in(conn, artifact_id, status="draft", trashed_at=None, expires_at=None)
        restored = self._require(artifact_id)
        usage_telemetry.emit(
            usage_telemetry.EVENT_LIFECYCLE,
            restored,
            actor=actor,
            attributes={"agnes.lifecycle.action": "status.draft"},
        )
        from src.artifacts.access_requests import rearm_notices_after_restore

        rearm_notices_after_restore(artifact_id)
        enqueue_page_index(artifact_id)
        return self._decorated(restored)

    def purge(self, *, actor: Any, artifact_id: str) -> None:
        """Destroy it: rows now, blobs through the deletion outbox.

        Both halves in ONE transaction — that is the whole invariant (spec
        §6). A crash after the commit leaves queued keys the worker drains;
        a crash before it leaves everything intact.
        """
        artifact = self._require(artifact_id)
        if artifact["status"] != "trashed":
            raise InvalidState("only a trashed artifact can be purged", hint="trash it first, then purge")
        from src.workflows.lifecycle import refuse_purge_of_activated_workflow

        refuse_purge_of_activated_workflow(artifact_id)
        from src.artifacts.access_requests import pending_request_ids

        request_ids = pending_request_ids(artifact_id)
        from src.artifacts import ownership_offers

        offer_ids = ownership_offers.pending_ids(artifact_id)
        derived = self._derived_cover_keys(artifact_id)
        listed_assets = [*self._listed_asset_keys(artifact_id), *self._listed_part_keys(artifact_id)]
        with self.repo.engine.begin() as conn:
            if self._locked(conn, artifact_id)["status"] != "trashed":
                raise InvalidState("only a trashed artifact can be purged", hint="trash it first, then purge")
            preview_keys = previews.keys_in(conn, artifact_id)
            keys = self.repo.delete_in(conn, artifact_id)
            self.repo.enqueue_blob_deletions(
                conn, artifact_id, list(dict.fromkeys([*keys, *preview_keys, *derived, *listed_assets]))
            )
        thumbs.delete(artifact_id)
        from src.repositories import resource_grants_repo

        resource_grants_repo().delete_by_resource("artifact", artifact_id)
        _resolve_expiry_notices(artifact_id, "Deleted")
        _resolve_code_review_notices(artifact_id, "Deleted")
        _resolve_access_request_notices(artifact_id, ARTIFACT_DELETED, request_ids)
        ownership_offers.settle_closed(offer_ids, "purged", artifact_id=artifact_id)
        from src.record_route import forget_source_record

        forget_source_record("artifact", artifact_id)

    def _listed_asset_keys(self, artifact_id: str) -> list[str]:
        from src.repositories.artifact_assets_pg import asset_prefix

        try:
            return list(self.store.list_keys(asset_prefix(artifact_id)))
        except Exception:
            log.exception("artifacts: could not list asset blobs of %s; their rows still queue them", artifact_id)
            return []

    def _listed_part_keys(self, artifact_id: str) -> list[str]:
        from src.artifacts.composed_publish import parts_prefix

        try:
            return list(self.store.list_keys(parts_prefix(artifact_id)))
        except Exception:
            log.exception("artifacts: could not list composed parts of %s; the parts sweep collects them", artifact_id)
            return []

    def _derived_cover_keys(self, artifact_id: str) -> list[str]:
        try:
            return [
                *self.store.list_keys(covers.cover_prefix(artifact_id)),
                *self.store.list_keys(covers.card_prefix(artifact_id)),
            ]
        except Exception:
            log.exception("artifacts: could not list cover blobs of %s; reconcile will collect them", artifact_id)
            return []

    def cover_row(self, artifact: dict, *, audience: str | None = previews.SYSTEM) -> dict:
        row = dict(artifact)
        if "head_cover_key" not in row or "head_summary" not in row:
            head = row.get("head_version")
            version = self.repo.get_version(row["id"], int(head)) if head else None
            version = version or {}
            row.setdefault("head_cover_key", version.get("cover_key"))
            row.setdefault("head_cover_sha256", version.get("cover_sha256"))
            row.setdefault("head_summary", version.get("summary"))
        if "owner_name" not in row:
            row["owner_name"] = self._owner_name(row.get("owner_user_id"))
        if "password_hash" not in row and row.get("id"):
            stored = self.repo.get(str(row["id"])) or {}
            row["password_hash"] = stored.get("password_hash")
            row.setdefault("visibility", stored.get("visibility"))
        return previews.apply_rendered(previews.load_into(row), audience=audience)

    @staticmethod
    def _owner_name(user_id: str | None) -> str | None:
        if not user_id:
            return None
        from src.repositories import users_repo

        user = users_repo().get_by_id(str(user_id)) or {}
        return user.get("name") or user.get("email")

    def cover_view(self, artifact: dict, *, audience: str | None = previews.MEMBER) -> dict:
        return covers.cover_fields(self.cover_row(artifact, audience=audience))

    def set_cover(self, *, artifact_id: str, actor: Any, image_data_url: Any) -> dict:
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        self._reauthorize(actor, artifact, "manage")
        return self._attach_cover(artifact_id, covers.normalize_image(image_data_url), actor)

    def _attach_cover(self, artifact_id: str, normalized: covers.NormalizedCover, actor: Any) -> dict:
        key = self._upload_cover(artifact_id, normalized)
        return self._commit_cover(artifact_id, key, normalized, actor)

    def _upload_cover(self, artifact_id: str, normalized: covers.NormalizedCover) -> str:
        key = f"artifacts/{artifact_id}/cover/{uuid4().hex}.{normalized.ext}"
        try:
            self.store.put_bytes(key, normalized.data, _md5(normalized.data))
        except Exception as exc:
            raise StorageFailed(
                "could not store the cover image",
                hint="the object store rejected the upload — retry, and check artifacts.object_store",
            ) from exc
        return key

    def _commit_cover(self, artifact_id: str, key: str, normalized: covers.NormalizedCover, actor: Any) -> dict:
        try:
            updated, _previous = self.repo.replace_cover(artifact_id, cover_key=key, cover_sha256=normalized.sha256)
        except Exception:
            self._discard_blob(key)
            raise
        thumbs.refresh(artifact_id)
        log_safe(
            user_id=self._user_id(actor, required=False),
            action="artifact.cover.set",
            resource=artifact_id,
            params={"bytes": len(normalized.data), "sha256": normalized.sha256},
        )
        return self.cover_view(updated)

    def clear_cover(self, *, artifact_id: str, actor: Any) -> dict:
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        self._reauthorize(actor, artifact, "manage")
        updated, previous = self.repo.replace_cover(artifact_id, cover_key=None, cover_sha256=None)
        thumbs.refresh(artifact_id)
        if previous:
            log_safe(
                user_id=self._user_id(actor, required=False),
                action="artifact.cover.clear",
                resource=artifact_id,
                params={},
            )
        return self.cover_view(updated)

    def _discard_blob(self, key: str) -> None:
        try:
            self.store.delete_object(key)
        except Exception:
            log.exception("artifacts: cleanup of %s failed; reconcile will collect it", key)

    def cover_bytes(self, artifact: dict, *, audience: str | None = previews.MEMBER) -> tuple[bytes, str]:
        row = self.cover_row(artifact, audience=audience)
        for key in (row.get("cover_key"), row.get("head_cover_key"), row.get("rendered_cover_key")):
            if not key:
                continue
            data = self.store.get_bytes(key)
            if data is not None:
                return data, covers.content_type_for_key(key)
        return self._card_bytes(row), "image/png"

    def _card_bytes(self, row: dict) -> bytes:
        digest = covers.card_hash_for_row(row)
        key = covers.card_key(str(row["id"]), digest)
        cached = self.store.get_bytes(key)
        if cached is not None:
            return cached
        from app.instance_config import get_instance_name

        data = covers.render_card(row.get("title"), row.get("head_summary"), row.get("owner_name"), get_instance_name())
        try:
            self.store.put_bytes(key, data, _md5(data))
        except Exception:
            log.exception("artifacts: could not cache the cover card %s", key)
        return data

    # ------------------------------------------------------------------
    # comments — the one way someone else contributes
    # ------------------------------------------------------------------
    def create_comment(
        self,
        *,
        actor: Any,
        artifact_id: str,
        body: str,
        selector: dict | None = None,
        version_number: int | None = None,
        title: str | None = None,
        mentions: list[str] | None = None,
        origin: str = "comment",
        page_id: str | None = None,
        with_thread: Callable[[Connection, str], None] | None = None,
    ) -> dict:
        """Open a comment thread — a passage comment or a document comment.

        With ``selector`` it is a **passage** comment, anchored to a quote in
        one version (``version_number`` required). The quote is verified
        SERVER-side against that version's text: the selector arrives from a
        page that embedded author-controlled script, so "the author's script
        said this quote is in its document" is not evidence (spec §8.4).

        Without it, a **document** comment: Markdown up to 200 KB about one
        version (the head by default), with an optional one-line ``title`` —
        what a reviewer's assistant sends, e.g. a complete suggested text.

        Who may: :func:`app.artifacts.access.may_comment` — Commenters and
        Editors always, everyone who can open it while ``comments_open`` is
        on; never an anonymous caller, never on a ``final`` or trashed
        artifact. Both kinds spend the same hourly comment counter.
        """
        if origin not in COMMENT_ORIGINS:
            raise ArtifactError(
                "invalid_origin", 422, f"origin must be one of {', '.join(COMMENT_ORIGINS)}, got {origin!r}"
            )
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        self._require_comment_authority(actor, artifact)
        guest = guest_of(actor)
        user_id = self._user_id(actor, required=False)
        if not user_id and guest is None:
            raise InsufficientLevel("commenting needs a signed-in reader")
        page = self._comment_page(artifact, page_id)
        if guest is not None:
            self._refuse_guest_mentions(mentions)
            mention_ids: list[str] = []
        else:
            mention_ids = validate_mentions(
                mentions, artifact=artifact, sender_id=str(user_id), thread_author_id=user_id
            )
        checked = self.validate_comment_input(body=body, selector=selector, version_number=version_number, title=title)
        if selector is not None:
            assert version_number is not None  # the dry run refused it otherwise
            version = self._comment_revision(artifact, page, int(version_number))
            anchor = self._parse_selector_or_refuse(selector)
            if not quote_anchorable(anchor, self._comment_revision_text(artifact_id, page, version)):
                raise AnchorNotFound(
                    "that quote does not occur in this version's text",
                    hint="re-select the passage on the version you are reading",
                )
            stored_selector: dict | None = anchor.to_dict()
            clean_title = None
        else:
            body, clean_title = checked["body"], checked["title"]
            version = self._comment_revision(artifact, page, version_number)
            stored_selector = None
        self._charge_comment(artifact_id, actor)
        thread = self.comments.create_thread(
            artifact_id=artifact_id,
            page_id=page.canonical_id,
            version_number=version["number"],
            before_insert=self._comment_target_guard(actor, artifact_id, page, int(version["number"])),
            selector=stored_selector,
            body=body,
            title=clean_title,
            author_user_id=user_id,
            mention_user_ids=mention_ids,
            origin=origin,
            events=self._comment_events(artifact_id, actor, "created", mention_ids),
            in_transaction=None
            if guest is not None
            else self._follow_participants_hook(artifact_id, actor, str(user_id), mention_ids, "comment"),
            link_assets=comment_images.link_hook(artifact_id, user_id, body, comment_images.THREAD),
            with_thread=with_thread,
            **self._guest_author(actor),
        )
        self._events_committed()
        self._enqueue_mentions(thread.get("mentions") or [])
        self.notify_changed(artifact_id, "comment", comment_author=user_id)
        self._brain_page_comment(artifact, thread, actor)
        usage_telemetry.emit(
            usage_telemetry.EVENT_COMMENT,
            artifact_id,
            actor=actor,
            attributes={"agnes.comment.action": "create", "agnes.artifact.version": version["number"]},
        )
        product_events.record(
            "artifact.commented",
            **self._product_actor(actor),
            object_id=artifact_id,
            source_ref=("artifact_comment", str(thread["id"])),
            attrs={"comment_action": "create"},
        )
        return self._with_author_names([thread])[0]

    def _brain_page_comment(self, artifact: dict, thread: dict, actor: Any) -> None:
        try:
            from app.switches import switch_value

            if not switch_value("brain_pages"):
                return
            from src.brain_pages.comments import on_comment

            on_comment(artifact, thread, actor)
        except Exception:
            log.exception("artifacts: the Brain could not take comment %s as a memory signal", thread.get("id"))

    def list_comments(
        self,
        *,
        actor: Any,
        artifact_id: str,
        version_number: int | None = None,
        status: str | None = None,
        kind: str | None = None,
        origin: str | None = None,
        page_id: str | None = None,
        all_pages: bool = False,
    ) -> dict:
        """``{"data", "scope", "counts", "may_comment", "may_moderate"}``.

        ``scope`` is ``all`` for someone who may see every thread (Editors,
        and everyone while ``comments_visible`` is on) and ``own`` otherwise
        — then only the caller's own threads come back, and an anonymous
        caller gets none.
        """
        from app.artifacts.access import at_least, may_comment

        artifact = self._require(artifact_id)
        if status is not None:
            _one_of("status", status, COMMENT_STATUSES)
        if kind is not None:
            _one_of("kind", kind, COMMENT_KINDS)
        if origin is not None:
            _one_of("origin", origin, COMMENT_ORIGINS)
        level, scope_page, excluded, author, scope = self._comment_visibility(actor, artifact, page_id, all_pages)
        user_id = self._user_id(actor, required=False)
        guest = guest_of(actor)
        if guest is not None:
            open_for_you = guest_may_comment(guest, artifact)
        else:
            open_for_you = bool(user_id) and may_comment(level, artifact) and artifact.get("status") != "trashed"
        if author is None:
            rows, counts = [], dict.fromkeys(COMMENT_STATUSES, 0)
        else:
            rows = self.comments.list_threads(
                artifact_id,
                version_number=version_number,
                status=status,
                kind=kind,
                origin=origin,
                page_id=scope_page,
                exclude_page_ids=excluded,
                **author,
            )
            counts = self.comments.counts(artifact_id, page_id=scope_page, exclude_page_ids=excluded, **author)
        return {
            "data": self._with_author_names(rows, viewer=self._comment_author_id(actor)),
            "scope": scope,
            "counts": counts,
            "may_comment": open_for_you,
            # An Editor moves any thread (addressed / dismissed / reopen).
            "may_moderate": bool(user_id) and at_least(level, "manage"),
        }

    def comment_counts(
        self, *, actor: Any, artifact_id: str, page_id: str | None = None, all_pages: bool = False
    ) -> dict:
        """The ``counts`` :meth:`list_comments` returns for the same caller and
        page scope, without loading threads, replies or author names."""
        artifact = self._require(artifact_id)
        _level, scope_page, excluded, author, _scope = self._comment_visibility(actor, artifact, page_id, all_pages)
        if author is None:
            return dict.fromkeys(COMMENT_STATUSES, 0)
        return self.comments.counts(artifact_id, page_id=scope_page, exclude_page_ids=excluded, **author)

    def _comment_visibility(
        self, actor: Any, artifact: dict, page_id: str | None, all_pages: bool
    ) -> tuple[str | None, str | None, tuple[str, ...], dict[str, str] | None, str]:
        from app.artifacts.access import at_least, may_see_all_comments

        artifact_id = artifact["id"]
        scope_page: str | None = None
        if not (all_pages and self._pages_enabled()):
            scope_page = self._comment_page(artifact, page_id).canonical_id
        level = self._level(actor, artifact)
        hidden = self._hidden_pages(artifact_id) if self._pages_enabled() else set()
        excluded: tuple[str, ...] = ()
        if scope_page is None:
            excluded = tuple(hidden)
        elif scope_page in hidden and not at_least(level, "manage"):
            raise NotFound("Page not found")
        guest = guest_of(actor)
        own_id = self._comment_author_id(actor)
        own_guest = guest.guest_id if guest is not None else None
        if may_see_all_comments(level, artifact):
            return level, scope_page, excluded, {}, "all"
        if own_id:
            return level, scope_page, excluded, {"author_user_id": own_id}, "own"
        if own_guest:
            return level, scope_page, excluded, {"author_guest_id": own_guest}, "own"
        return level, scope_page, excluded, None, "own"

    def comment_image_uploader(self, *, actor: Any, artifact: dict) -> str:
        self._refuse_if_trashed(artifact)
        self._require_comment_authority(actor, artifact)
        user_id = self._user_id(actor, required=False)
        if not user_id:
            raise InsufficientLevel("commenting needs a signed-in reader")
        return user_id

    def charge_comment_image(self, *, actor: Any, artifact_id: str) -> None:
        limit = self.limits["max_comments_per_hour"]
        with self.repo.engine.begin() as conn:
            used = self.repo.bump_counter(
                conn, "comment_images", f"{artifact_id}:{self._actor_key(actor)}", _utc_hour()
            )
            if used > limit:
                raise QuotaExceeded(f"hourly comment image limit ({limit}) reached for this artifact")

    def get_comment(self, *, actor: Any, artifact_id: str, thread_id: str) -> dict:
        """One thread, when the caller may see it — else ``404`` (someone
        else's hidden thread is not confirmed to exist)."""
        artifact = self._require(artifact_id)
        thread = self._require_thread(artifact_id, thread_id)
        self._require_thread_visible(actor, artifact, thread)
        return self._with_author_names([thread], viewer=self._comment_author_id(actor))[0]

    def react(self, *, actor: Any, artifact_id: str, thread_id: str, comment_id: str, reaction: str | None) -> dict:
        """Set the caller's one reaction on a thread's opening comment or one
        of its replies, or take it back with ``None``. Whoever may reply may
        react, never to their own comment; taking back one's own Reaction
        needs only a visible thread. Answers the whole thread."""
        if reaction is not None:
            _one_of("reaction", reaction, COMMENT_REACTIONS)
        if isinstance(actor, dict) and actor.get("pat_kind") == "agent_pat":
            raise InsufficientLevel(
                "a Reaction is a person's own signal: an agent acting for that person cannot cast it in their name"
            )
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        user_id = None if guest_of(actor) is not None else self._comment_author_id(actor)
        if not user_id:
            raise InsufficientLevel("a reaction needs a signed-in person")
        thread = self._require_thread(artifact_id, thread_id)
        self._require_thread_visible(actor, artifact, thread)
        if comment_id == thread_id:
            target: dict | None = thread
        else:
            target = next((r for r in thread.get("replies") or [] if r.get("id") == comment_id), None)
        if target is None:
            raise NotFound("no such comment")
        given = target.get("reactions") or {}
        mine = next((key for key, people in given.items() if user_id in (people or [])), None)
        if reaction is not None or mine is None:
            self._require_comment_authority(actor, artifact)
        if reaction is not None and target.get("author_user_id") == user_id:
            raise InsufficientLevel("you cannot react to your own comment")
        try:
            self.comments.set_reaction(thread_id=thread_id, target_id=comment_id, user_id=user_id, reaction=reaction)
        except KeyError as exc:
            raise NotFound("no such comment") from exc
        updated = self._require_thread(artifact_id, thread_id)
        return self._with_author_names([updated], viewer=user_id)[0]

    def reply(
        self, *, actor: Any, artifact_id: str, thread_id: str, body: str, mentions: list[str] | None = None
    ) -> dict:
        """Append to a thread, under the per-thread reply and byte caps."""
        artifact = self._require(artifact_id)
        self._refuse_if_trashed(artifact)
        self._require_comment_authority(actor, artifact)
        guest = guest_of(actor)
        user_id = self._user_id(actor, required=False)
        if not user_id and guest is None:
            raise InsufficientLevel("commenting needs a signed-in reader")
        thread = self._require_thread(artifact_id, thread_id)
        self._require_thread_visible(actor, artifact, thread)
        self.validate_reply_input(body=body)
        if guest is not None:
            self._refuse_guest_mentions(mentions)
            mention_ids: list[str] = []
        else:
            mention_ids = validate_mentions(
                mentions, artifact=artifact, sender_id=str(user_id), thread_author_id=thread.get("author_user_id")
            )
        if len(thread.get("replies") or []) >= MAX_REPLIES_PER_THREAD:
            raise QuotaExceeded(f"this thread already has {MAX_REPLIES_PER_THREAD} replies")
        if self.comments.thread_bytes(thread_id) + len(body.encode("utf-8")) > MAX_THREAD_BYTES:
            raise TooLarge(f"this thread would exceed {MAX_THREAD_BYTES} bytes")
        self._charge_comment(artifact_id, actor)
        added = self.comments.add_reply(
            thread_id,
            body=body,
            author_user_id=user_id,
            mention_user_ids=mention_ids,
            events=self._comment_events(artifact_id, actor, "replied", mention_ids),
            in_transaction=None
            if guest is not None
            else self._follow_participants_hook(artifact_id, actor, str(user_id), mention_ids, "reply"),
            link_assets=comment_images.link_hook(artifact_id, user_id, body, comment_images.REPLY),
            **self._guest_author(actor, guard=True),
        )
        self._events_committed()
        self._enqueue_mentions(added.get("mentions") or [])
        self._enqueue_reply_emails(thread, added, user_id)
        self.notify_changed(artifact_id, "comment", comment_author=thread.get("author_user_id"))
        usage_telemetry.emit(
            usage_telemetry.EVENT_COMMENT, artifact_id, actor=actor, attributes={"agnes.comment.action": "reply"}
        )
        product_events.record(
            "artifact.commented",
            **self._product_actor(actor),
            object_id=artifact_id,
            source_ref=("artifact_comment", str(added["id"])),
            attrs={"comment_action": "reply"},
        )
        labelled = self._with_author_names([{"replies": [added]}])[0]["replies"][0]
        labelled["page_id"] = thread.get("page_id")
        return labelled

    def _enqueue_reply_emails(self, thread: dict, reply: dict, author_id: str | None) -> None:
        from app.worker.kinds_artifact_replies import emails_enabled, enqueue_reply_jobs, reply_recipients

        try:
            if not emails_enabled():
                return
            mentioned = [m["user_id"] for m in reply.get("mentions") or [] if m.get("user_id")]
            enqueue_reply_jobs(str(reply["id"]), reply_recipients(thread, author_id, mentioned))
        except Exception:
            log.warning("artifacts: could not enqueue reply emails for %s", reply.get("id"), exc_info=True)

    def _enqueue_mentions(self, mentions: list[dict]) -> None:
        ids = [m["id"] for m in mentions]
        try:
            ids += [
                i
                for i in self.comments.stale_pending_mention_ids(older_than_seconds=MENTION_STALE_SECONDS)
                if i not in ids
            ]
        except Exception:
            log.warning("artifacts: could not look up stale mentions", exc_info=True)
        enqueue_mention_jobs(ids)

    def mentionable_people(
        self, *, actor: Any, artifact_id: str, query: str, thread_id: str | None = None, limit: int = 8
    ) -> list[dict]:
        if guest_of(actor) is not None:
            raise InsufficientLevel("a guest cannot mention people on this artifact")
        artifact = self._require(artifact_id)
        self._require_comment_authority(actor, artifact)
        user_id = self._user_id(actor, required=False)
        if not user_id:
            raise InsufficientLevel("commenting needs a signed-in reader")
        needle = (query or "").strip()
        if not needle or len(needle) > 64:
            raise InvalidContent("q must be 1-64 characters")
        author_id: str | None = user_id
        if thread_id:
            thread = self._require_thread(artifact_id, thread_id)
            self._require_thread_visible(actor, artifact, thread)
            author_id = thread.get("author_user_id")
        return mentionable_people(
            artifact, query=needle, sender_id=user_id, thread_author_id=author_id, limit=max(1, min(limit, 10))
        )

    def set_comment_status(
        self,
        *,
        actor: Any,
        artifact_id: str,
        thread_id: str,
        status: str,
        addressed_in_version: int | None = None,
        note: str | None = None,
    ) -> dict:
        """Move a comment thread through its lifecycle.

        - ``addressed`` (Editors): needs ``addressed_in_version``, a LIVE
          version — the one that incorporated the comment.
        - ``dismissed`` (Editors, optional ``note``) — or the author
          withdrawing their own OPEN comment (stamped ``withdrawn by the
          author`` unless they say more).
        - ``open`` (Editors): reopen a decision made by mistake.

        Allowed on a ``final`` or trashed artifact: deciding on a comment
        tidies the record, it adds no content.
        """
        from app.artifacts.access import at_least

        artifact = self._require(artifact_id)
        _one_of("status", status, COMMENT_STATUSES)
        self._check_note(note)
        thread = self._require_thread(artifact_id, thread_id)
        self._require_thread_visible(actor, artifact, thread)
        user_id = self._user_id(actor, required=False)
        self._require_guest_commenter(actor, artifact)
        editor = guest_of(actor) is None and at_least(self._level(actor, artifact), "manage")
        author = self._owns(actor, thread)
        expected: str | None = None
        if not editor:
            if not author or status != "dismissed":
                raise InsufficientLevel(
                    "only an Editor may mark a comment addressed, dismiss it or reopen it",
                    hint="you may withdraw your own open comment (status dismissed)",
                )
            if thread["status"] != "open":
                raise InvalidState("only an open comment can be withdrawn")
            note = note or WITHDRAWN_NOTE
            expected = "open"
        number: int | None = None
        if status == "addressed":
            if addressed_in_version is None:
                raise InvalidContent(
                    "addressed_in_version is required", hint="send the version number that incorporated it"
                )
            version = self._comment_revision(
                artifact, self._thread_page(artifact_id, thread), int(addressed_in_version), tidy=True
            )
            number = int(version["number"])
        updated = self.comments.set_status(
            thread_id,
            before_update=self._then_guest_live(
                self._status_guard(artifact_id, thread, status, number), actor, need_comment=True
            ),
            status=status,
            addressed_in_version=number,
            status_note=note if status != "open" else None,
            by=user_id,
            expected_status=expected,
            events=self._comment_events(artifact_id, actor, "status", status=status),
        )
        if updated is None:
            raise InvalidState("this comment changed meanwhile", hint="reload it and try again")
        self._events_committed()
        self.notify_changed(artifact_id, "comment", comment_author=thread.get("author_user_id"))
        usage_telemetry.emit(
            usage_telemetry.EVENT_COMMENT,
            artifact_id,
            actor=actor,
            attributes={"agnes.comment.action": f"status.{status}"},
        )
        return self._with_author_names([updated], viewer=self._comment_author_id(actor))[0]

    def delete_thread(self, *, actor: Any, artifact_id: str, thread_id: str) -> None:
        """Delete a thread and its replies (cascade) — an Editor, or the
        thread's author. Allowed when ``final``."""
        from app.artifacts.access import at_least

        artifact = self._require(artifact_id)
        thread = self._require_thread(artifact_id, thread_id)
        self._require_thread_visible(actor, artifact, thread)
        self._require_guest_commenter(actor, artifact)
        editor = guest_of(actor) is None and at_least(self._level(actor, artifact), "manage")
        if not (editor or self._owns(actor, thread)):
            raise InsufficientLevel("only the comment's author or an Editor may delete it")
        self.comments.delete_thread(
            thread_id,
            events=self._comment_events(artifact_id, actor, "deleted"),
            before_delete=self._then_guest_live(
                comment_images.release_hook(artifact_id, thread_id), actor, need_comment=True, guest_first=True
            ),
        )
        self._events_committed()
        self.notify_changed(artifact_id, "comment", comment_author=thread.get("author_user_id"))

    @staticmethod
    def _with_author_names(threads: list[dict], *, viewer: str | None = None) -> list[dict]:
        """Stamp ``author_name`` on every thread and reply — the author's
        current display name, "former guest" for a row written by a guest
        before guest invitations were retired. One lookup per distinct user,
        and a lookup failure labels the row "a reader" rather than failing
        the list. Also turns each comment's reactions into counts, the names
        of who reacted and ``viewer``'s own reaction."""
        cache: dict[str, str] = {}
        guest_names = guest_labels(
            row.get("author_guest_id") for thread in threads for row in [thread, *(thread.get("replies") or [])]
        )

        def author(row: dict) -> str:
            guest_id = row.get("author_guest_id")
            if not row.get("author_user_id") and guest_id:
                return guest_names.get(str(guest_id), "a guest")
            return name(row.get("author_user_id"))

        def name(user_id: str | None) -> str:
            if not user_id:
                return "former guest"
            if user_id not in cache:
                try:
                    from src.repositories import users_repo

                    row = users_repo().get_by_id(user_id) or {}
                except Exception:  # noqa: BLE001 — a label must never fail a list
                    row = {}
                cache[user_id] = str(row.get("name") or row.get("email") or "a reader")[:200]
            return cache[user_id]

        def labelled(row: dict) -> None:
            if "mentions" in row:
                row["mentions"] = [{"user_id": m["user_id"], "name": name(m["user_id"])} for m in row["mentions"]]
            raw = row.get("reactions")
            if isinstance(raw, dict) and "counts" in raw:
                return
            by_reaction = raw if isinstance(raw, dict) else {}
            row["reactions"] = {
                "counts": {r: len(by_reaction.get(r) or []) for r in COMMENT_REACTIONS},
                "names": {r: [name(u) for u in by_reaction.get(r) or []] for r in COMMENT_REACTIONS},
                "mine": next((r for r in COMMENT_REACTIONS if viewer and viewer in (by_reaction.get(r) or [])), None),
            }

        for thread in threads:
            if "id" in thread:
                thread["author_name"] = author(thread)
                labelled(thread)
                stored = thread.get("page_id")
                if stored and "page_canonical_id" not in thread:
                    own_home = home_page_id(str(thread["artifact_id"]))
                    thread["page_canonical_id"] = stored
                    thread["page_id"] = "home" if stored == own_home else stored
            for reply in thread.get("replies") or []:
                reply["author_name"] = author(reply)
                labelled(reply)
        return threads

    def _hidden_pages(self, artifact_id: str) -> set[str]:
        from src.repositories import artifact_pages_repo

        return artifact_pages_repo().hidden_page_ids(artifact_id)

    def comment_page_filter(self, artifact: dict, level: str | None, threads: list[dict]) -> list[dict]:
        from app.artifacts.access import at_least

        own_home = home_page_id(str(artifact["id"]))
        if all(t.get("page_id") in (None, own_home) for t in threads):
            return threads
        if not self._pages_enabled():
            return [t for t in threads if t.get("page_id") in (None, own_home)]
        hidden = set() if at_least(level, "manage") else self._hidden_pages(str(artifact["id"]))
        return [t for t in threads if t.get("page_id") not in hidden]

    def anchor_resolutions(
        self, artifact_id: str, page_id: str | None, revision: int | None, threads: list[dict]
    ) -> dict[str, dict] | None:
        artifact = self._require(artifact_id)
        page = self._comment_page(artifact, page_id)
        if revision is None:
            if page.is_home:
                return None
            revision = self.comment_default_revision(artifact_id, page_id, tidy=True)
            if revision is None:
                return None
        version = self._comment_revision(artifact, page, int(revision), tidy=True)
        if version.get("state", "live") != "live":
            raise NotFound(f"no such page version: v{revision}")
        passages = [t for t in threads if t.get("selector")]
        if not passages:
            return {}
        states = resolve_anchors(
            {str(t["id"]): Selector.from_dict(t["selector"]) for t in passages},
            self._comment_revision_text(artifact_id, page, version),
        )
        return {key: {"revision": int(revision), "state": state} for key, state in states.items()}

    def require_thread_binding(
        self, *, actor: Any, artifact_id: str, thread_id: str, page_id: str, revision: int | None
    ) -> None:
        artifact = self._require(artifact_id)
        thread = self._require_thread(artifact_id, thread_id)
        self._require_thread_visible(actor, artifact, thread)
        page = self._comment_page(artifact, page_id)
        if self._thread_page(artifact_id, thread).canonical_id != page.canonical_id:
            raise NotFound("no such comment thread")
        if revision is not None:
            self._comment_revision(artifact, page, int(revision), tidy=True)

    def comment_default_revision(self, artifact_id: str, page_id: str | None, *, tidy: bool = False) -> int | None:
        artifact = self._require(artifact_id)
        page = self._comment_page(artifact, page_id)
        if page.is_home:
            return artifact.get("head_version")
        from src.repositories import artifact_pages_repo

        row = artifact_pages_repo().get(artifact_id, page.storage_page_id)
        if row is None or (row["trashed_at"] is not None and not tidy):
            raise NotFound("Page not found")
        return row["head_version"]

    def _require_thread_visible(self, actor: Any, artifact: dict, thread: dict) -> None:
        from app.artifacts.access import at_least, may_see_all_comments

        stored = thread.get("page_id")
        if (
            stored
            and stored != home_page_id(str(artifact["id"]))
            and stored in self._hidden_pages(str(artifact["id"]))
            and not at_least(self._level(actor, artifact), "manage")
        ):
            raise NotFound("no such comment thread")

        if may_see_all_comments(self._level(actor, artifact), artifact):
            return
        if not self._owns(actor, thread):
            raise NotFound("no such comment thread")

    @staticmethod
    def _check_document_body(body: Any) -> str:
        if not isinstance(body, str) or not body.strip():
            raise InvalidContent("a document comment needs a non-empty Markdown body")
        if len(body.encode("utf-8")) > MAX_DOCUMENT_COMMENT_BYTES:
            raise TooLarge(
                f"the comment is over {MAX_DOCUMENT_COMMENT_BYTES // 1024} KB",
                hint="consolidate it, or split it into two comments",
            )
        if "\x00" in body:
            raise InvalidContent("the comment must not contain NUL characters")
        return body

    @staticmethod
    def _check_comment_title(title: Any) -> str | None:
        if title is None:
            return None
        if not isinstance(title, str):
            raise InvalidContent("the title must be text")
        clean = " ".join(title.split())
        if not clean:
            return None
        if len(clean) > MAX_COMMENT_TITLE_CHARS:
            raise InvalidContent(f"the title is over {MAX_COMMENT_TITLE_CHARS} characters")
        return clean

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    def read_html(self, artifact_id: str, number: int | None = None, *, version: dict | None = None) -> Iterator[bytes]:
        """Stream one version's built HTML. ``number=None`` means the head.

        The version row is resolved EAGERLY (so a bad id is a clean
        :class:`~src.artifacts.errors.NotFound` before any response
        starts) and the bytes lazily. A blob that has gone missing surfaces
        as ``KeyError`` from the iterator — mid-stream by then, which is why
        the reconcile job reports ``artifact.blob_missing`` rather than
        leaving it to be discovered by a reader.
        """
        if version is None:
            version = self._require_version(artifact_id, number, servable=True)
        elif version["artifact_id"] != artifact_id or version["number"] != number or version["state"] == "reserved":
            raise NotFound(f"v{number} is not published")
        return self.store.iter_bytes(version["html_key"], STREAM_CHUNK_BYTES)

    def read_html_text(self, artifact_id: str, number: int | None = None) -> str:
        """The built HTML as text — used for diffs, exports and anchor checks."""
        try:
            chunks = list(self.read_html(artifact_id, number))
        except KeyError as exc:
            raise NotFound("the stored document is missing from the object store") from exc
        return b"".join(chunks).decode("utf-8", "replace")

    def read_built_html(self, artifact_id: str, number: int | None = None) -> str:
        version = self._require_version(artifact_id, number, servable=True)
        if version["source_type"] != "html":
            raise ArtifactError(
                "not_an_html_version",
                409,
                f"v{version['number']} was not published as HTML",
                hint="read the source representation and republish it as Markdown",
            )
        try:
            return b"".join(self.read_html(artifact_id, version["number"])).decode("utf-8")
        except KeyError as exc:
            raise NotFound("the stored document is missing from the object store") from exc
        except UnicodeDecodeError as exc:
            raise StorageFailed("the stored document is not valid UTF-8") from exc

    def read_source(self, artifact_id: str, number: int | None = None) -> tuple[str, str] | None:
        """``(content_type, text)`` of the retained source, or ``None``.

        HTML published without a ``markdown_source`` has no separate source
        object — the built document IS the source, so that is what comes
        back, as ``text/html``.
        """
        version = self._require_version(artifact_id, number, servable=True)
        if version["source_type"] == "sheet":
            raise NoSource(
                f"v{version['number']} is a Sheet version, which has no source",
                hint="read the default representation, or download the workbook",
            )
        if version.get("source_key"):
            data = self.store.get_bytes(version["source_key"])
            if data is not None:
                return "text/markdown; charset=utf-8", data.decode("utf-8", "replace")
        if version["source_type"] == "html":
            return "text/html; charset=utf-8", self.read_html_text(artifact_id, version["number"])
        return None

    def latest_live_version_number(self, artifact_id: str) -> int | None:
        with self.repo.engine.connect() as conn:
            return self.repo.newest_version_number(conn, artifact_id, states=("live",))

    def read_workbook(self, artifact_id: str, version_number: int | None = None) -> bytes:
        number = version_number if version_number is not None else self.latest_live_version_number(artifact_id)
        if number is None:
            raise NotFound("this artifact has no live version")
        version = self._require_version(artifact_id, number, servable=True)
        if version["source_type"] != "sheet" or not version.get("workbook_key"):
            raise NoWorkbook(f"v{version['number']} is not a Sheet version")
        data = self.store.get_bytes(version["workbook_key"])
        if data is None:
            raise NotFound("the stored workbook is missing from the object store")
        return data

    def stream_workbook(self, artifact_id: str, version_number: int) -> Iterator[bytes]:
        version = self._require_version(artifact_id, version_number, servable=True)
        if version["source_type"] != "sheet" or not version.get("workbook_key"):
            raise NoWorkbook(f"v{version['number']} is not a Sheet version")
        return self.store.iter_bytes(version["workbook_key"], STREAM_CHUNK_BYTES)

    def presign_download(self, artifact_id: str, number: int | None = None, *, kind: str = "raw") -> str:
        """A short-lived attachment URL. Never used for inline HTML (spec §6)."""
        if kind not in ("raw", "source", "workbook"):
            raise InvalidContent("kind must be raw, source or workbook")
        version = self._require_version(artifact_id, number, servable=True)
        if kind == "workbook":
            if version["source_type"] != "sheet" or not version.get("workbook_key"):
                raise NoWorkbook(f"v{version['number']} is not a Sheet version")
            return self.store.presign_get(version["workbook_key"], PRESIGN_TTL_SECONDS)
        key = version["html_key"] if kind == "raw" else version.get("source_key")
        if not key:
            raise NotFound("this version has no retained source")
        return self.store.presign_get(key, PRESIGN_TTL_SECONDS)

    def diff(self, artifact_id: str, a: int, b: int, fmt: str = "unified") -> tuple[str, str]:
        """``(content_type, body)`` diffing v``a`` (older) against v``b``."""
        if fmt not in DIFF_FORMATS:
            raise InvalidContent(f"diff format must be one of {', '.join(sorted(DIFF_FORMATS))}")
        try:
            return compute_diff(
                self._version_text(artifact_id, a),
                self._version_text(artifact_id, b),
                fmt,
                self.limits["diff_max_bytes"],
            )
        except DiffError as exc:
            raise TooLarge(
                str(exc), hint="diff the Markdown sources, or raise artifacts.limits.diff_max_bytes"
            ) from exc

    def charge_export(self, artifact_id: str, client_key: str, *, once_per: str | None = None) -> None:
        """Charge one export against the per-artifact-per-client hourly
        counter, ``QuotaExceeded`` once it is spent. One budget for every
        surface that hands out an artifact's text (``export_markdown``, the
        agent read path).

        ``once_per`` makes the charge idempotent per key within the current
        UTC hour: the agent read path pages one version in many calls, and
        charges ``"v<N>:<representation>"`` so a whole version costs one
        unit whatever ``offset`` each page asks for. The dedup mark and the
        charge share one transaction, so a refused charge leaves no mark —
        the retry is refused again, never served free.
        """
        hour = _utc_hour()
        with self.repo.engine.begin() as conn:
            if once_per is not None:
                seen = self.repo.bump_counter(conn, "export_reads", f"{artifact_id}:{client_key}:{once_per}", hour)
                if seen > 1:
                    return
            used = self.repo.bump_counter(conn, "exports", f"{artifact_id}:{client_key}", hour)
            if used > self.limits["max_exports_per_hour"]:
                raise QuotaExceeded(
                    f"hourly export limit ({self.limits['max_exports_per_hour']}) reached for this artifact"
                )

    def export_markdown(
        self, artifact_id: str, number: int | None = None, *, client_key: str | None = None
    ) -> tuple[str, str, str, str]:
        """``(filename, content_type, body, kind)`` — the author's own
        Markdown verbatim when we kept it, else a conversion (spec §9).

        ``client_key`` charges the per-artifact-per-client hourly export
        counter; the service cannot know who "the client" is, so the route
        that does passes it in.
        """
        version = self._require_version(artifact_id, number, servable=True)
        if client_key:
            self.charge_export(artifact_id, client_key)
        return head_source(
            title=version["title"],
            html=self.read_html_text(artifact_id, version["number"]),
            markdown_source=self._source_markdown(version),
        )

    def export_archive(
        self,
        artifact_id: str,
        *,
        client_key: str,
        base_url: str,
        agnes_version: str,
        readable: Any,
        scope: Literal["history", "current"] = "history",
    ) -> Any:
        """The whole-artifact ZIP (``src.artifacts.transfer_export``) as a verified
        temp file the caller removes after sending. One unit of the caller's
        hourly ZIP budget (all artifacts together), charged before any blob is read."""
        from src.artifacts import transfer_export

        if self._require(artifact_id).get("content_kind") == "sheet":
            raise UnsupportedKind(
                "a Sheet cannot be exported as an artifact archive", hint="download the workbook instead"
            )
        self.charge_transfer(client_key)
        return transfer_export.build_export(
            repo=self.repo,
            store=self.store,
            artifact_id=artifact_id,
            base_url=base_url,
            agnes_version=agnes_version,
            readable=readable,
            scope=scope,
        )

    def charge_transfer(self, client_key: str) -> None:
        """One unit of the person's hourly whole-artifact ZIP budget, ``QuotaExceeded`` once spent."""
        with self.repo.engine.begin() as conn:
            used = self.repo.bump_counter(conn, "transfer", client_key, _utc_hour())
            if used > self.limits["max_exports_per_hour"]:
                raise QuotaExceeded(f"hourly ZIP export limit ({self.limits['max_exports_per_hour']}) reached")

    def reader_urls(self, artifact: dict) -> dict:
        """The five reader-host URLs for one artifact — see
        :func:`reader_urls_for`."""
        return reader_urls_for(artifact, self.config)

    def comment_url(
        self, artifact: dict, thread_id: str, reply_id: str | None = None, page_id: str | None = None
    ) -> str | None:
        """The review-page link focused on one thread, or one reply of it —
        see :func:`comment_url_for`."""
        return comment_url_for(artifact, self.config, thread_id, reply_id, page_id)

    # ------------------------------------------------------------------
    # readership (wave 2 Task 5, spec §3)
    # ------------------------------------------------------------------

    def record_read(
        self,
        *,
        artifact_id: str,
        version_number: int,
        user_id: str | None = None,
        anonymous: bool = False,
        source: str = "page",
        guest_id: str | None = None,
    ) -> bool:
        artifact = self.repo.get(artifact_id)
        if artifact is None:
            return False
        named = bool(artifact.get("readership_enabled"))
        if not named and not self._open_counts_on():
            return False
        try:
            reader: dict[str, Any] = {"user_id": user_id, "anonymous": anonymous}
            if guest_id:
                reader = {"user_id": None, "anonymous": False, "guest_id": guest_id}
            recorded = self.reads.record(
                artifact_id=artifact_id,
                version_number=version_number,
                **reader,
                source=source,
                window_s=READ_WINDOW_SECONDS,
                named=named,
            )
        except Exception:
            log.exception("record_read failed for artifact=%s", artifact_id)
            return False
        if recorded and named:
            self.notify_changed(artifact_id, "read")
        return recorded

    def reads_summary(self, artifact_id: str) -> dict:
        """``{summary, recent, readers}`` for the manage-only Access analytics panel.

        ``readers`` is one named row per reader (see :meth:`_named_readers`);
        ``recent`` stays the raw per-window list scripts already consume.
        """
        self._require(artifact_id)
        limit = int(self.limits.get("max_reads_listed", 200) or 200)
        return {
            "summary": self.reads.summary(artifact_id, every_read=self._open_counts_on()),
            "recent": self.reads.list(artifact_id, limit=limit),
            "readers": self._named_readers(artifact_id, self.reads.readers(artifact_id, limit=limit)),
        }

    def list_visits(
        self, artifact_id: str, *, include_uninteracted: bool = False, limit: int = 50, offset: int = 0
    ) -> dict:
        """One page of measured visits for the manage-only Access analytics panel."""
        from src.artifacts.engagement import public_visit
        from src.repositories import artifact_visits_repo

        self._require(artifact_id)
        cap = int(self.limits.get("max_reads_listed", 200) or 200)
        limit = max(1, min(limit, cap))
        offset = max(0, offset)
        page = artifact_visits_repo().list(
            artifact_id, include_uninteracted=include_uninteracted, limit=limit, offset=offset
        )
        from src.repositories import users_repo

        users = users_repo()
        people: dict[str, dict | None] = {}
        for row in page["rows"]:
            uid = str(row.get("user_id") or "")
            if uid and uid not in people:
                people[uid] = users.get_by_id(uid)
        return {
            "visits": [public_visit(row, people) for row in page["rows"]],
            "total": page["total"],
            "limit": limit,
            "offset": offset,
        }

    def _named_readers(self, artifact_id: str, rows: list[dict]) -> list[dict]:
        """Put a person on each reader row: a user's name and email, or
        "Anonymous" for a public-link visitor. A
        user who no longer exists keeps their id as the name rather than
        turning into a blank row."""
        from src.repositories import users_repo

        users = users_repo()
        user_cache: dict[str, dict | None] = {}
        guest_rows = self._guest_rows(row.get("guest_id") for row in rows)
        named = []
        for row in rows:
            entry = dict(row)
            if row.get("anonymous"):
                entry.update(kind="anonymous", name="Anonymous", email=None)
            elif row.get("guest_id"):
                guest = guest_rows.get(str(row["guest_id"])) or {}
                entry.update(
                    kind="guest",
                    name=f"{guest.get('display_name') or 'A guest'} (guest)",
                    email=guest.get("email_canonical"),
                )
            else:
                uid = str(row.get("user_id") or "")
                if uid not in user_cache:
                    user_cache[uid] = users.get_by_id(uid) if uid else None
                user = user_cache[uid] or {}
                entry.update(kind="user", name=user.get("name") or user.get("email") or uid, email=user.get("email"))
            named.append(entry)
        return named

    @staticmethod
    def _guest_rows(guest_ids: Any) -> dict[str, dict]:
        wanted = {str(g) for g in guest_ids if g}
        if not wanted:
            return {}
        from src.repositories import artifact_guests_repo

        try:
            repo = artifact_guests_repo()
            return {guest_id: repo.get(guest_id) or {} for guest_id in wanted}
        except Exception:
            log.warning("artifacts: could not look up guest readers", exc_info=True)
            return {}

    # ------------------------------------------------------------------
    # change webhooks (wave 2 Task 5, spec §3)
    # ------------------------------------------------------------------

    def create_webhook(
        self,
        *,
        actor: Any,
        artifact_id: str,
        url: str,
        events: list[str] | None = None,
        auth_header: dict | None = None,
    ) -> dict:
        """Register one change webhook. Returns ``secret`` — shown here and
        never again. ``events`` omitted (``None``) subscribes to
        :data:`DEFAULT_WEBHOOK_EVENTS`: never ``expiry``, ``engagement`` or
        ``certification``, which are opt-in.

        ``secret`` IS the signing key: every delivery carries
        ``x-agnes-signature: sha256=<hex HMAC-SHA256(secret, raw body)>``, so a
        receiver verifies with the standard recipe and nothing else. It is
        stored (``signing_key``) because signing needs it — like
        ``agent_webhooks.secret`` — and :func:`public_webhook` strips it from
        every row that leaves the service.
        """
        self._require(artifact_id)
        if not isinstance(url, str) or not url.strip():
            raise InvalidContent("url must be a non-empty string")
        header = auth_header_module.parse_request(auth_header) if auth_header is not None else None
        if events is None:
            events = list(DEFAULT_WEBHOOK_EVENTS)
        from app.switches import switch_value

        allowed_events = (
            WEBHOOK_EVENTS
            if switch_value("artifact_settings_redesign")
            else tuple(event for event in WEBHOOK_EVENTS if event != "final")
        )
        if isinstance(events, list) and all(e in WEBHOOK_EVENTS for e in events):
            lifecycle.refuse_status_events(events)
        if not events or not isinstance(events, list) or any(e not in allowed_events for e in events):
            raise InvalidContent(f"events must be a non-empty subset of {', '.join(allowed_events)}")
        try:
            validate_and_resolve = self._webhook_url_validator()
            validate_and_resolve(url)
        except ValueError as exc:
            raise InvalidContent(f"webhook url refused: {exc}") from None
        cap = int(self.limits.get("max_webhooks_per_artifact", 5) or 5)
        if len(self.webhooks.list(artifact_id)) >= cap:
            raise QuotaExceeded(f"this artifact already has {cap} webhooks", hint="delete one you no longer need")
        secret = new_signing_key()
        webhook_id = prefixed("awh")
        sealed = None
        if header is not None:
            sealed = auth_header_module.seal(
                auth_header_module.PURPOSE_WEBHOOK,
                row_id=webhook_id,
                owner_id=artifact_id,
                url=url.strip(),
                name=header[0],
                value=header[1],
            )
        row = self.webhooks.create(
            artifact_id,
            url=url.strip(),
            signing_key=secret,
            events=list(dict.fromkeys(events)),
            created_by=self._user_id(actor),
            webhook_id=webhook_id,
            auth_header_name=header[0] if header is not None else None,
            auth_header_value_enc=sealed,
            # The check above is the cheap early answer; the repo re-checks
            # under a per-artifact lock so two concurrent creates cannot
            # both take the last slot.
            cap=cap,
        )
        if row is None:
            raise QuotaExceeded(f"this artifact already has {cap} webhooks", hint="delete one you no longer need")
        out = public_webhook(row)
        out["secret"] = secret
        return out

    @staticmethod
    def _webhook_url_validator():
        from app.chat.webhook_delivery import validate_and_resolve

        return validate_and_resolve

    def list_webhooks(self, artifact_id: str) -> list[dict]:
        self._require(artifact_id)
        return [public_webhook(row) for row in self.webhooks.list(artifact_id)]

    def delete_webhook(self, *, artifact_id: str, webhook_id: str) -> None:
        self._require(artifact_id)
        if not self.webhooks.delete(artifact_id, webhook_id):
            raise NotFound("no such webhook")

    @staticmethod
    def _webhook_sender():
        from app.chat.webhook_delivery import post_signed_once

        return post_signed_once

    def send_test_webhook(self, *, artifact_id: str, webhook_id: str) -> dict:
        """Deliver ONE ``kinds: ["test"]`` notification now and report how
        the receiver answered: ``{status_code, ok, error, duration_ms}``.

        Synchronous on purpose — the owner is looking at a button and wants
        the receiver's status code, not a queued job. It rides the same
        SSRF re-validation, address pinning and signing key as a real
        delivery (``app.chat.webhook_delivery.post_signed_once``), so a
        passing test means real deliveries reach the receiver too. It never
        touches the failure counter: checking a receiver is not a delivery,
        and a failing test must not push the webhook toward auto-disable.
        Sent to an inactive webhook as well — that is exactly when an owner
        wants to find out whether the receiver is back.
        """
        self._require(artifact_id)
        webhook = next((w for w in self.webhooks.list(artifact_id) if w.get("id") == webhook_id), None)
        if webhook is None:
            raise NotFound("no such webhook")
        artifact = self.repo.get(artifact_id)
        body = {
            "event": "artifact.changed",
            "artifact_id": artifact_id,
            "url": self.reader_urls(artifact).get("url") if artifact else None,
            "kinds": ["test"],
            "ts": datetime.now(UTC).isoformat(),
            "event_id": prefixed("evt"),
        }
        send = self._webhook_sender()
        started = time.monotonic()
        status_code: int | None = None
        error: str | None = None
        try:
            headers = auth_header_module.headers_for_send(auth_header_module.PURPOSE_WEBHOOK, webhook)
        except auth_header_module.AuthHeaderUnreadable:
            return {"status_code": None, "ok": False, "error": auth_header_module.UNREADABLE_MESSAGE, "duration_ms": 0}
        try:
            status_code = int(send(webhook["url"], webhook["signing_key"], body, headers))
        except Exception as exc:  # noqa: BLE001 — the receiver failing IS the answer, never a 500
            error = auth_header_module.describe_send_error(
                exc, refused="webhook url refused", secrets=tuple((headers or {}).values())
            )
        duration_ms = int((time.monotonic() - started) * 1000)
        ok = status_code is not None and 200 <= status_code < 300
        if status_code is not None and not ok:
            error = f"the receiver answered HTTP {status_code}"
        return {"status_code": status_code, "ok": ok, "error": error, "duration_ms": duration_ms}

    def send_test_url(self, *, actor: Any, artifact_id: str, url: str, auth_header: dict | None = None) -> dict:
        """Deliver ONE ``kinds: ["test"]`` notification to a URL that is not a
        webhook yet — the "Send test" next to the URL field, before saving.

        Same SSRF validation, address pinning and signed body as a real
        delivery, but signed with a THROWAWAY secret nobody ever sees: the
        point is whether the receiver is reachable and answers 2xx, not
        whether it verifies a key it does not have yet. Charged against an
        hourly per-caller counter (``max_webhook_tests_per_hour``) because,
        unlike the per-row test, the URL here is arbitrary — without a cap
        this would be an outbound-request primitive.
        """
        artifact = self._require(artifact_id)
        if not isinstance(url, str) or not url.strip():
            raise InvalidContent("url must be a non-empty string")
        url = url.strip()
        header = auth_header_module.parse_request(auth_header) if auth_header is not None else None
        try:
            self._webhook_url_validator()(url)
        except ValueError as exc:
            raise InvalidContent(f"webhook url refused: {exc}") from None
        cap = int(self.limits.get("max_webhook_tests_per_hour", 20) or 20)
        with self.repo.engine.begin() as conn:
            used = self.repo.bump_counter(conn, "webhook_tests", self._actor_key(actor), _utc_hour())
        if used > cap:
            raise QuotaExceeded(f"hourly webhook test limit ({cap}) reached", hint="try again within the hour")
        body = {
            "event": "artifact.changed",
            "artifact_id": artifact_id,
            "url": self.reader_urls(artifact).get("url"),
            "kinds": ["test"],
            "ts": datetime.now(UTC).isoformat(),
            "event_id": prefixed("evt"),
        }
        key = new_signing_key()  # throwaway: nobody will ever verify with it
        started = time.monotonic()
        status_code: int | None = None
        error: str | None = None
        headers = {header[0]: header[1]} if header is not None else None
        try:
            status_code = int(self._webhook_sender()(url, key, body, headers))
        except Exception as exc:  # noqa: BLE001 — the receiver failing IS the answer, never a 500
            error = auth_header_module.describe_send_error(
                exc, refused="webhook url refused", secrets=tuple((headers or {}).values())
            )
        ok = status_code is not None and 200 <= status_code < 300
        if status_code is not None and not ok:
            error = f"the receiver answered HTTP {status_code}"
        return {
            "status_code": status_code,
            "ok": ok,
            "error": error,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    @staticmethod
    def owner_deactivated(artifact: dict | None) -> bool:
        owner_id = str((artifact or {}).get("owner_user_id") or "")
        if not owner_id:
            return False
        from src.repositories import users_repo

        owner = users_repo().get_by_id(owner_id)
        return owner is not None and owner.get("active") is False

    def notify_changed(
        self, artifact_id: str, kind: str, *, comment_author: str | None = None, version_number: int | None = None
    ) -> None:
        """Fan out one ``artifact.changed`` notification to every active
        webhook subscribed to ``kind`` (spec §3).

        ``comment_author`` (the thread's author, for a ``comment`` change)
        lets a reader's watch receive a change on a thread it may see while
        comments are not visible to everyone.

        Best-effort at every step, same discipline as
        ``app.chat.webhook_delivery.enqueue_job_event_webhooks``: this is
        called from the tail of a write that has already succeeded (a
        version submit, a comment, a recorded read), and a
        notification-fan-out hiccup must never undo or fail that write.
        """
        # ``expiry`` is sent by the reminder job alone
        # (``app.worker.kinds_artifact_expiry``) with its own body, and never
        # reaches watchers.
        if kind not in WEBHOOK_EVENTS or kind in ("expiry", "engagement", "certification"):
            return
        if kind == "final":
            from app.switches import switch_value

            if not switch_value("artifact_settings_redesign") or not lifecycle.status_enabled():
                return
        else:
            self._fan_out_watches(artifact_id, kind, comment_author=comment_author)
        try:
            webhooks = [
                w for w in self.webhooks.list(artifact_id) if w.get("active") and kind in (w.get("events") or [])
            ]
        except Exception:
            log.exception("notify_changed: listing webhooks failed for artifact=%s", artifact_id)
            return
        if not webhooks:
            return
        artifact = self.repo.get(artifact_id)
        try:
            if self.owner_deactivated(artifact):
                return
        except Exception:
            log.exception("notify_changed: owner lookup failed for artifact=%s", artifact_id)
        url = self.reader_urls(artifact).get("url") if artifact else None
        ts = datetime.now(UTC).isoformat()
        from src.repositories import jobs_repo

        jobs = jobs_repo()
        for webhook in webhooks:
            body = {
                "event": "artifact.changed",
                "artifact_id": artifact_id,
                "url": url,
                "kinds": [kind],
                "ts": ts,
                "event_id": prefixed("evt"),
            }
            if kind == "final":
                body.update(status="final", version_number=version_number)
            try:
                jobs.enqueue("artifact-webhook-deliver", {"webhook_id": webhook["id"], "body": body})
            except Exception:
                log.exception("notify_changed: failed to enqueue delivery for webhook=%s", webhook.get("id"))

    # ------------------------------------------------------------------
    # readers' watches (a watch routes one artifact into one of the
    # reader's own channels — see src/artifacts/watches.py)
    # ------------------------------------------------------------------

    def create_watch(
        self, *, actor: Any, artifact_id: str, channel: str | None, events: list[str] | None = None
    ) -> dict:
        """Watch this artifact through one of the caller's channels.

        Anyone who may READ the artifact may watch it — the same gate the
        detail page uses. The channel must be the caller's own (by id or
        name); ``None`` means their default channel (``409
        no_default_channel`` when they have none — the artifacts list then
        asks which to use). One watch per (artifact, channel); ``events``
        defaults to new versions.
        """
        import sqlalchemy as sa

        from src.artifacts.watches import check_events, may_manage

        artifact = self._require(artifact_id)
        level = self._level(actor, artifact)
        if level is None:
            raise NotFound("no such artifact")
        self._refuse_if_trashed(artifact)
        user_id = self._user_id(actor)
        assert user_id is not None  # required=True raises instead
        if channel is None:
            chosen = self.watches.default_channel(user_id)
            if chosen is None:
                raise ArtifactError(
                    "no_default_channel",
                    409,
                    "you have no default watch channel yet",
                    hint="pick or create a channel for this first watch",
                )
        else:
            chosen = self.watches.find_channel(user_id, channel) if isinstance(channel, str) and channel else None
        if chosen is None:
            raise NotFound("no such watch channel", hint="create one first with 'agnes artifact channel add'")
        wanted = check_events(events, manages=may_manage(level))
        try:
            row = self.watches.create_watch(artifact_id, user_id, channel_id=chosen["id"], events=wanted)
        except sa.exc.IntegrityError:
            raise ArtifactError(
                "watch_exists",
                409,
                f"you already watch this artifact through '{chosen['name']}'",
                hint="remove that watch first to change its events",
            ) from None
        return {**row, "channel_name": chosen["name"], "target_kind": chosen["target_kind"]}

    def list_watches(self, *, actor: Any, artifact_id: str) -> list[dict]:
        """The caller's OWN watches on this artifact — an owner or manager
        never sees who watches their artifact or how."""
        self._require(artifact_id)
        user_id = self._user_id(actor)
        assert user_id is not None
        return self.watches.list_watches_for_user(user_id, artifact_id=artifact_id)

    def list_all_watches(self, artifact_id: str) -> list[dict]:
        """Every user's watches on this artifact — an admin's support view
        only; the route enforces that."""
        self._require(artifact_id)
        return self.watches.list_watches_for_artifact(artifact_id)

    def update_watch(self, *, actor: Any, artifact_id: str, watch_id: str, events: list[str]) -> dict:
        from src.artifacts.watches import WATCH_EVENTS, allowed_events, may_manage

        artifact = self._require(artifact_id)
        level = self._level(actor, artifact)
        if level is None:
            raise NotFound("no such artifact")
        self._refuse_if_trashed(artifact)
        user_id = self._user_id(actor)
        assert user_id is not None
        row = self.watches.get_watch(watch_id)
        if row is None or row.get("artifact_id") != artifact_id or row.get("user_id") != user_id:
            raise NotFound("no such watch")
        held = set(row.get("events") or [])
        if isinstance(events, list) and all(e in WATCH_EVENTS for e in events):
            lifecycle.refuse_status_events(set(events) - held)
        allowed = set(allowed_events(may_manage(level))) | held
        if not isinstance(events, list) or not events or any(e not in WATCH_EVENTS or e not in allowed for e in events):
            raise InvalidContent(
                f"events must be a non-empty subset of {', '.join(sorted(allowed))}",
                hint="reads and expiry reminders go only to the artifact's owner and Editors",
            )
        updated = self.watches.update_watch_events(watch_id, user_id=user_id, events=list(dict.fromkeys(events)))
        if updated is None:
            raise NotFound("no such watch")
        channel = self.watches.get_channel(updated["channel_id"]) or {}
        return {**updated, "channel_name": channel.get("name"), "target_kind": channel.get("target_kind")}

    def delete_watch(self, *, actor: Any, artifact_id: str, watch_id: str) -> None:
        self._require(artifact_id)
        user_id = self._user_id(actor)
        assert user_id is not None
        row = self.watches.get_watch(watch_id)
        if row is None or row.get("artifact_id") != artifact_id or row.get("user_id") != user_id:
            raise NotFound("no such watch")
        self.watches.delete_watch(watch_id, user_id=user_id)

    def _fan_out_watches(self, artifact_id: str, kind: str, *, comment_author: str | None = None) -> None:
        """Queue this change into every reader channel watching it — as
        best-effort as the owner-webhook fan-out beside it."""
        try:
            artifact = self.repo.get(artifact_id)
            if artifact is None:
                return
            from src.artifacts.watches import fan_out

            fan_out(artifact, kind, repo=self.watches, comment_author=comment_author)
        except Exception:
            log.exception("notify_changed: watch fan-out failed for artifact=%s", artifact_id)

    def usage(self) -> dict:
        """Stored bytes and counts per owner and for the instance (spec §16).

        There are no byte quotas — this is the visibility that replaced them,
        which is why the bucket name travels with the numbers: an admin
        reading a total needs to know which bucket to go look at.
        """
        report = self.repo.usage()
        report["bucket"] = getattr(self.store, "bucket", None)
        return report

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    def _require(self, artifact_id: str) -> dict:
        artifact = self.repo.get(artifact_id)
        if artifact is None:
            raise NotFound("no such artifact")
        return artifact

    def _locked(self, conn: Connection, artifact_id: str) -> dict:
        artifact = self.repo.get_in(conn, artifact_id, for_update=True)
        if artifact is None:
            raise NotFound("no such artifact")
        return artifact

    def _require_version(self, artifact_id: str, number: int | None, *, servable: bool = False) -> dict:
        artifact = self._require(artifact_id)
        if number is None:
            number = artifact.get("head_version")
            if number is None:
                raise NotFound("this artifact has no live version")
        version = self.repo.get_version(artifact_id, int(number))
        if version is None:
            raise NotFound(f"no such version: v{number}")
        if servable and version["state"] == "reserved":
            # An upload still in flight (or one that never landed): the row
            # exists to hold its number, the blob may not exist at all.
            raise NotFound(f"v{number} is not published")
        return version

    def _require_thread(self, artifact_id: str, thread_id: str) -> dict:
        thread = self.comments.get_thread(thread_id)
        if thread is None or thread["artifact_id"] != artifact_id:
            raise NotFound("no such comment thread")
        if not self._thread_page(artifact_id, thread).is_home and not self._pages_enabled():
            raise NotFound("no such comment thread")
        return thread

    @staticmethod
    def _pages_enabled() -> bool:
        from app.artifacts.knowledge import enabled

        return enabled()

    def _comment_page(self, artifact: dict, page_id: str | None) -> Any:
        from src.artifacts import page_targets

        if page_id is None:
            return page_targets.home_ref(artifact)
        return page_targets.target_ref(artifact, page_id)

    def _thread_page(self, artifact_id: str, thread: dict) -> Any:
        from src.artifacts import page_targets

        return page_targets.stored_ref(artifact_id, thread.get("page_id"))

    def _comment_revision(self, artifact: dict, page: Any, number: int | None, *, tidy: bool = False) -> dict:
        if page.is_home:
            return self._require_version(artifact["id"], number, servable=True)
        from src.repositories import artifact_pages_repo

        repo = artifact_pages_repo()
        row = repo.get(artifact["id"], page.storage_page_id)
        if row is None or (row["trashed_at"] is not None and not tidy):
            raise NotFound("Page not found")
        if number is None:
            number = row["head_version"]
            if number is None:
                raise NotFound("this page has no live version")
        version = repo.version(page.storage_page_id, int(number))
        if version is None:
            raise NotFound(f"no such page version: v{number}")
        return version

    def _comment_revision_text(self, artifact_id: str, page: Any, version: dict) -> str:
        if page.is_home:
            return self.read_html_text(artifact_id, version["number"])
        data = self.store.get_bytes(version["html_key"])
        if data is None:
            raise NotFound("the stored document is missing from the object store")
        return data.decode("utf-8", "replace")

    def _status_guard(
        self, artifact_id: str, thread: dict, status: str, addressed_in: int | None
    ) -> Callable[[Connection], None]:
        from src.artifacts import page_targets

        page = self._thread_page(artifact_id, thread)

        def guard(conn: Connection) -> None:
            if self.repo.get_in(conn, artifact_id, for_update=True) is None:
                raise NotFound("no such artifact")
            if status == "addressed" and addressed_in is not None:
                if not page_targets.revision_available(conn, artifact_id, page, addressed_in, allow_trashed_page=True):
                    raise NotFound(f"v{addressed_in} is no longer available")
            elif status == "open" and thread.get("selector"):
                if not page_targets.revision_available(
                    conn, artifact_id, page, int(thread["version_number"]), allow_trashed_page=True
                ):
                    raise InvalidState(
                        "the revision this comment quotes no longer exists",
                        hint="dismiss or delete the comment instead of reopening it",
                    )

        return guard

    def _comment_target_guard(
        self, actor: Any, artifact_id: str, page: Any, number: int
    ) -> Callable[[Connection], None]:
        from src.artifacts import page_targets

        def guard(conn: Connection) -> None:
            locked = self.repo.get_in(conn, artifact_id, for_update=True)
            if locked is None:
                raise NotFound("no such artifact")
            self._refuse_if_trashed(locked)
            self._require_comment_authority(actor, locked)
            if not page_targets.revision_available(conn, artifact_id, page, number, require_published=True):
                raise NotFound(f"v{number} is no longer available" if page.is_home else "Page not found")
            guest = guest_of(actor)
            if guest is not None:
                require_live_in(conn, guest, need_comment=True)

        return guard

    def _head_tables(self, artifact_id: str, *, only: int | None = None, without: int | None = None) -> dict[int, Any]:
        from src.artifacts.data_approvals import prepare_heads

        live = [v for v in self.repo.list_versions(artifact_id) if int(v["number"]) != without]
        if only is not None:
            chosen = [v for v in live if int(v["number"]) == only]
        else:
            newest = max((int(v["number"]) for v in live), default=None)
            chosen = [v for v in live if int(v["number"]) == newest]
        return prepare_heads(self.repo, artifact_id, chosen)

    def _delete_version_rows(
        self, artifact_id: str, number: int, *, recompute_head: bool, guard_comments: bool = False
    ) -> None:
        """Delete one version and queue its blobs, in one transaction."""
        head_tables = self._head_tables(artifact_id, without=number) if recompute_head else {}
        with self.repo.engine.begin() as conn:
            self.repo.get_in(conn, artifact_id, for_update=True)
            if guard_comments:
                if self.comments.count_threads_referencing(
                    artifact_id, number, open_only=True, page_id=home_page_id(artifact_id), conn=conn
                ):
                    raise InvalidState(
                        f"v{number} has open passage comments",
                        hint="mark the comments on that version addressed or dismissed first",
                    )
            row = self.repo.delete_version(conn, artifact_id, number)
            keys = [
                k
                for k in (
                    row.get("html_key"),
                    row.get("source_key"),
                    row.get("queries_key"),
                    row.get("cover_key"),
                    row.get("imported_queries_key"),
                    row.get("workbook_key"),
                )
                if k
            ]
            self.repo.enqueue_blob_deletions(conn, artifact_id, keys)
            removed = previews.revoke_in(conn, self.repo, artifact_id, previews.DELETED_VERSION, version_number=number)
            if recompute_head:
                before = (self.repo.get_in(conn, artifact_id, for_update=True) or {}).get("head_version")
                after = self.repo.recompute_head(
                    conn,
                    artifact_id,
                    previous_hash=row.get("queries_hash") if before == number else None,
                    head_tables=head_tables,
                )
                if after != before:
                    from src.artifacts.composed_publish import enforce_head_look

                    enforce_head_look(conn, artifact_id, after)
        previews.after_change(artifact_id, removed)

    def _version_text(self, artifact_id: str, number: int) -> VersionText:
        version = self._require_version(artifact_id, number, servable=True)
        return VersionText(
            number=version["number"],
            html=self.read_html_text(artifact_id, version["number"]),
            markdown=self._source_markdown(version),
            queries=self._queries_text(version),
        )

    def _stored_queries(self, version: dict) -> Any:
        """A version's parsed ``queries.json``, or ``None`` when it has none.

        An unreadable document is ``invalid_queries`` (422), exactly what the
        live-data reader answers for the same bytes.
        """
        text = self._queries_text(version)
        if text is None:
            return None
        try:
            return json.loads(text)
        except ValueError as exc:
            raise ArtifactError(
                "invalid_queries",
                422,
                f"v{version['number']}'s queries.json could not be read",
                hint="submit a new version with a valid queries.json",
            ) from exc

    def _queries_text(self, version: dict) -> str | None:
        """The raw ``queries.json`` text a version carries, or ``None``."""
        if not version.get("queries_key"):
            return None
        data = self.store.get_bytes(version["queries_key"])
        return data.decode("utf-8", "replace") if data is not None else None

    def _source_markdown(self, version: dict) -> str | None:
        """The retained Markdown for a version, or ``None``.

        A source object only ever holds Markdown (``source.md``) — either the
        author's own document, or the ``markdown_source`` they published
        alongside HTML.
        """
        if not version.get("source_key"):
            return None
        data = self.store.get_bytes(version["source_key"])
        return data.decode("utf-8", "replace") if data is not None else None

    def _charge_comment(self, artifact_id: str, actor: Any) -> None:
        """Charge the hourly comment counter.

        Its own transaction, because a comment has no reserve phase to ride
        along in: the insert that follows is a single statement in the
        comments repository. A failed insert therefore leaves the slot spent,
        which is the safe direction for a rate limit.
        """
        with self.repo.engine.begin() as conn:
            used = self.repo.bump_counter(conn, "comments", f"{artifact_id}:{self._actor_key(actor)}", _utc_hour())
            if used > self.limits["max_comments_per_hour"]:
                raise QuotaExceeded(
                    f"hourly comment limit ({self.limits['max_comments_per_hour']}) reached for this artifact"
                )

    def _require_comment_authority(self, actor: Any, artifact: dict) -> None:
        from app.artifacts.access import may_comment

        guest = guest_of(actor)
        if guest is not None:
            if not guest_may_comment(guest, artifact):
                raise InsufficientLevel(
                    "a guest Reader can read this artifact but not comment on it",
                    hint="ask the person who invited you to make you a Commenter",
                )
            return
        if not may_comment(self._level(actor, artifact), artifact):
            raise InsufficientLevel(
                "commenting is not open to you on this artifact",
                hint="ask the owner to make you a Commenter",
            )

    def _level(self, actor: Any, artifact: dict) -> str | None:
        """The caller's effective level on this artifact.

        An ``actor`` dict may carry a pre-computed ``level``: every write
        route has already resolved it in ``require_artifact_level``, and
        re-deriving it here would mean a second round of group and grant
        lookups per request.
        """
        from app.artifacts.access import effective_level

        if isinstance(actor, dict):
            if actor.get("level"):
                return str(actor["level"])
            if actor.get("principal") is not None:
                # A restricted principal: its own level, never the person's.
                return effective_level(actor["principal"], artifact)
            user_id = actor.get("id") or actor.get("user_id")
            if not user_id:
                return None  # an anonymous actor has no instance level at all
            return effective_level({**actor, "id": user_id}, artifact)
        return effective_level(actor, artifact)

    def _user_id(self, actor: Any, *, required: bool = True) -> str | None:
        from app.artifacts.access import human_id

        if isinstance(actor, dict):
            user_id = actor.get("id") or actor.get("user_id")
            if user_id:
                return str(user_id)
            if required:
                raise InvalidContent("this operation needs a signed-in user")
            return None
        return human_id(actor)

    def _agent_id(self, actor: Any) -> str | None:
        if isinstance(actor, dict):
            agent_id = actor.get("agent_id")
            return str(agent_id) if agent_id else None
        return str(getattr(actor, "agent_id", "") or "") or None

    @staticmethod
    def _restricted(actor: Any) -> bool:
        """An agent / data-app viewer principal, as opposed to a
        person — see ``app.api.artifacts._actor``."""
        from app.auth.session_principal import PRINCIPAL_TYPES

        if isinstance(actor, dict):
            return actor.get("principal") is not None
        return isinstance(actor, PRINCIPAL_TYPES)

    def _comment_author_id(self, actor: Any) -> str | None:
        """Whose comment threads count as the caller's OWN — for the
        "authors see / withdraw / delete their own comment" exceptions.

        ``None`` for a restricted principal (review round 2, R1): a comment
        row records only the person (``author_user_id``), so matching on it
        would hand an agent the person's hidden threads.
        Such a caller sees and moves comments by its level alone."""
        if self._restricted(actor):
            return None
        return self._user_id(actor, required=False)

    def _is_version_author(self, actor: Any, version: dict) -> bool:
        """Whether ``actor`` wrote ``version`` — the summary-edit exception.

        A person matches on ``author_user_id``. A restricted principal never
        does (R1); an agent instead matches on ``author_agent_id``, the
        version it published itself, for the same person."""
        if self._restricted(actor):
            agent_id = self._agent_id(actor)
            return (
                bool(agent_id)
                and str(version.get("author_agent_id") or "") == agent_id
                and version.get("author_user_id") == self._user_id(actor, required=False)
            )
        user_id = self._user_id(actor, required=False)
        return bool(user_id) and version.get("author_user_id") == user_id

    def _actor_key(self, actor: Any) -> str:
        """The counter key half that identifies WHO is spending the quota."""
        guest = guest_of(actor)
        if guest is not None:
            return guest.quota_key
        return self._user_id(actor, required=False) or self._agent_id(actor) or "anonymous"

    def _owns(self, actor: Any, row: dict) -> bool:
        guest = guest_of(actor)
        if guest is not None:
            return not row.get("author_user_id") and str(row.get("author_guest_id") or "") == guest.guest_id
        own_id = self._comment_author_id(actor)
        return bool(own_id) and row.get("author_user_id") == own_id

    def _guest_author(self, actor: Any, *, guard: bool = False) -> dict[str, Any]:
        guest = guest_of(actor)
        if guest is None:
            return {}
        extra: dict[str, Any] = {"author_guest_id": guest.guest_id}
        if guard:
            extra["before_insert"] = self._guest_write_guard(actor, need_comment=True)
        return extra

    @staticmethod
    def _require_guest_commenter(actor: Any, artifact: dict) -> None:
        guest = guest_of(actor)
        if guest is not None and not guest_may_comment(guest, artifact):
            raise InsufficientLevel("a guest Reader can read this artifact but not change its comments")

    @staticmethod
    def _refuse_guest_mentions(mentions: Any) -> None:
        if mentions:
            raise InsufficientLevel("a guest cannot mention people on this artifact")

    @staticmethod
    def _guest_write_guard(actor: Any, *, need_comment: bool) -> Callable[[Connection], None] | None:
        guest = guest_of(actor)
        if guest is None:
            return None

        def guard(conn: Connection) -> None:
            require_live_in(conn, guest, need_comment=need_comment)

        return guard

    def _then_guest_live(
        self,
        first: Callable[[Connection], None] | None,
        actor: Any,
        *,
        need_comment: bool,
        guest_first: bool = False,
    ) -> Callable[[Connection], None] | None:
        guest_guard = self._guest_write_guard(actor, need_comment=need_comment)
        if guest_guard is None:
            return first
        steps = [step for step in ((guest_guard, first) if guest_first else (first, guest_guard)) if step is not None]

        def guard(conn: Connection) -> None:
            for step in steps:
                step(conn)

        return guard

    @staticmethod
    def _guest_detail(actor: Any) -> dict[str, str]:
        guest = guest_of(actor)
        return {"author_guest_id": guest.guest_id} if guest is not None else {}

    @staticmethod
    def _product_actor(actor: Any) -> dict[str, Any]:
        if guest_of(actor) is not None:
            return {"actor": None, "actor_kind": "guest"}
        return {"actor": actor}

    def _decorated(self, artifact: dict) -> dict:
        return {**self._public(artifact), **self.reader_urls(artifact)}

    def _public(self, artifact: dict) -> dict:
        """The artifact row without its password hash, plus the two
        expiry-reminder fields computed from it (spec §1 Settings):
        ``effective_expiry_reminder_days`` and ``expiry_reminder_enforced``,
        and the two "Ask Agnes" fields computed from it (spec §5.2):
        ``chat_available`` and ``chat_agent_name``.

        Every method that returns an artifact goes through here: the row
        travels straight into a JSON response on four surfaces, and a hash
        that leaves the process once is a hash an offline cracker has.
        """
        from app.instance_config import artifact_chat_enabled

        row = dict(artifact)
        original_dates.with_effective(row)
        row["password_active"] = password_active(row)
        row["has_password"] = bool(row.pop("password_hash", None))
        row["effective_expiry_reminder_days"] = self.effective_reminder_days(row)
        row["expiry_reminder_enforced"] = bool(self.config.get("expiry_reminders_enforce"))
        # "Ask Agnes" is usable on this artifact right now: the instance
        # switch (read per call, never cached) AND the artifact's own opt-in.
        # One flag, so a reader-side surface (the reader menu, the detail
        # page's Ask button) never has to know about the switch.
        from app.switches import switch_value

        if switch_value("artifact_live_cursors"):
            row["live_cursors"] = bool(row.get("live_cursors", True))
        else:
            row.pop("live_cursors", None)
        row["chat_enabled"] = bool(row.get("chat_enabled"))
        row["chat_available"] = row["chat_enabled"] and artifact_chat_enabled()
        # The Editor's suggested questions, for EVERY reader (they are what
        # the reader is offered): always a list, empty when none are set.
        # Not gated on the artifact's `chat_enabled` opt-in — "Discuss in
        # Agnes" offers them without it (`profile_subject_summary`) — but
        # gated on the INSTANCE switch like every chat surface: while it is
        # off nothing renders chat, so nothing offers questions either (the
        # stored list is kept, and back the moment the switch is on).
        questions = row.get("chat_suggested_questions")
        row["chat_suggested_questions"] = (
            [q for q in questions if isinstance(q, str)]
            if isinstance(questions, list) and artifact_chat_enabled()
            else []
        )
        # The pin is a manager-only field: the list route drops it from a
        # Reader's row BEFORE decorating, and a dropped pin must stay
        # dropped — never re-added as ``None``, which would read as "unset".
        if "chat_agent_id" in row:
            row["chat_agent_id"] = row["chat_agent_id"] or None
            row["chat_agent_name"] = self._chat_agent_name(row["chat_agent_id"])
        return lifecycle.project(row)

    @staticmethod
    def _chat_agent_name(agent_id: str | None) -> str | None:
        """The pinned agent's display name, for the managers' settings
        panel: an Editor who did not pin it cannot look up an agent they do
        not own, so the name travels with the artifact. ``None`` when
        nothing is pinned, the agent is gone (soft-deleted, or the pin is
        stale) or the agents table is unreadable — the read must never fail
        on a display detail, and the id stays so the pin can still be
        cleared."""
        if not agent_id:
            return None
        try:
            from src.repositories import agents_repo

            agent = agents_repo().get_by_id(agent_id)
        except Exception:  # noqa: BLE001 — display only
            return None
        if agent is None or agent.get("deleted_at") is not None:
            return None
        return str(agent.get("name") or "") or None

    def effective_reminder_days(self, artifact: dict) -> int:
        """The reminder lead time that actually applies (spec §1 Settings):
        the instance default when enforced, else the artifact's own value,
        falling back to the default when it is ``NULL``. ``0`` means off."""
        default_days = int(self.config.get("expiry_reminders_default_days") or 14)
        if self.config.get("expiry_reminders_enforce"):
            return default_days
        days = artifact.get("expiry_reminder_days")
        return default_days if days is None else int(days)

    @staticmethod
    def _resolve_reminder_agent(owner_user_id: str | None, ref: Any) -> str:
        """The stored ``agent_id`` for an ``expiry_reminder_agent_id`` write —
        an agent the artifact's OWNER (not necessarily the Editor making this
        call) may run, resolved the same owned-or-granted way an artifact
        watch's agent channel is (``src.artifacts.watches.runnable_agent``,
        spec §1: "an agent the owner may run"). ``422 invalid_reminder_agent``
        otherwise."""
        from src.artifacts.watches import runnable_agent

        if not owner_user_id or not isinstance(ref, str) or not ref.strip():
            raise ArtifactError("invalid_reminder_agent", 422, "expiry_reminder_agent_id needs an agent slug or id")
        agent = runnable_agent(owner_user_id, ref.strip())
        if agent is None:
            raise ArtifactError(
                "invalid_reminder_agent",
                422,
                f"no agent '{ref}' that the artifact's owner may run",
                hint="list the owner's agents with `agnes agent list`; a shared agent is named by its id",
            )
        return str(agent["id"])

    @staticmethod
    def _require_viewer_switch() -> None:
        from app.instance_config import get_artifact_viewer_enabled

        if not get_artifact_viewer_enabled():
            raise ArtifactError(
                "artifact_viewer_disabled",
                409,
                "the artifact viewer is off for this instance, so Opens in has no effect",
                hint="an admin turns it on with features.artifact_viewer in /admin/server-config",
            )

    @staticmethod
    def _require_live_cursors_switch() -> None:
        from app.switches import switch_value

        if not switch_value("artifact_live_cursors"):
            raise ArtifactError(
                "live_cursors_disabled",
                409,
                "live cursors are off for this instance",
                hint="an admin turns them on with features.artifact_live_cursors in /admin/server-config",
            )

    @staticmethod
    def _require_chat_switch() -> None:
        """``409 artifact_chat_disabled`` unless ``artifacts.chat.enabled`` is
        on — read here, per call, never cached on the service (spec §5.2:
        "read on every call")."""
        from app.instance_config import artifact_chat_enabled

        if not artifact_chat_enabled():
            raise ArtifactError(
                "artifact_chat_disabled",
                409,
                "Ask Agnes is off for this instance",
                hint="an admin turns it on with artifacts.chat.enabled in /admin/server-config",
            )

    def _resolve_chat_agent(self, actor: Any, ref: Any) -> str:
        """The stored ``agent_id`` for a ``chat_agent_id`` write — an agent
        the SETTING user owns, by slug or id (spec §5.2: "an agent the
        setting user owns"). Deliberately not
        :meth:`_resolve_reminder_agent`: that one keys on the artifact's
        owner and accepts granted agents, because the reminder later runs
        AS the owner. ``422 invalid_chat_agent`` when nothing live resolves,
        ``403 chat_agent_not_owned`` when it resolves to someone else's."""
        from src.repositories import agents_repo

        user_id = self._user_id(actor)
        if not isinstance(ref, str) or not ref.strip():
            raise ArtifactError("invalid_chat_agent", 422, "chat_agent_id needs an agent slug or id")
        ref = ref.strip()
        repo = agents_repo()
        agent = repo.get_by_slug(user_id, ref)
        if agent is None:
            agent = repo.get_by_id(ref)
            if agent is not None and agent.get("deleted_at") is not None:
                agent = None
        # The template builder's hidden preview identity (``status='scratch'``)
        # has its instructions rewritten on every preview, so a pin to it
        # would silently change meaning: it is not a pinnable agent.
        if agent is not None and agent.get("status") == "scratch":
            agent = None
        if agent is None:
            raise ArtifactError(
                "invalid_chat_agent",
                422,
                f"no agent '{ref}' among yours",
                hint="list your agents with `agnes agent list`; name one by its slug or id",
            )
        if str(agent.get("owner_user_id") or "") != str(user_id):
            raise ArtifactError(
                "chat_agent_not_owned",
                403,
                f"agent '{ref}' is not yours",
                hint="the artifact's chat agent must be one the person setting it owns",
            )
        return str(agent["id"])

    def _drop_stale_chat_pin(self, artifact_id: str, agent_id: str, written: dict) -> dict:
        """Re-check a just-written pin and unpin a deleted agent.

        The pin is resolved, then written in a separate statement, and the
        agent-delete cascade (``clear_chat_agent``) runs in its own
        transaction after the soft delete commits. Re-reading the agent AFTER
        our write closes the window: either the delete committed before this
        read (we see it and unpin), or it commits after, and its cascade then
        runs after our write and unpins. No row is left naming a deleted agent.
        """
        from src.repositories import agents_repo

        agent = agents_repo().get_by_id(agent_id)
        if agent is not None and agent.get("deleted_at") is None:
            return written
        self.repo.clear_chat_agent(agent_id)
        return self._require(artifact_id)

    @staticmethod
    def _check_password(password: Any) -> None:
        if not isinstance(password, str) or not password.strip():
            # Refused rather than treated as "clear it": an empty string
            # arriving from a form is a mistake, and silently un-protecting a
            # document is not the forgiving interpretation of it.
            raise InvalidContent("the password must not be empty", hint="send null to remove the password")
        if password_too_short(password):
            raise InvalidContent(
                f"the password must be at least {MIN_PASSWORD_LEN} characters",
                hint="choose a longer password, or remove the password",
            )

    def _password_hash(self, password: str | None) -> str | None:
        if password is None:
            return None
        self._check_password(password)
        return hash_secret(password)

    def _check_visibility(self, visibility: str) -> None:
        _one_of("visibility", visibility, ARTIFACT_VISIBILITIES)
        if visibility == "public" and self.config.get("external_access") == "deny":
            raise ExternalAccessDenied("public links are disabled on this instance")

    @staticmethod
    def _check_title(title: Any) -> None:
        if title is None:
            return
        if not isinstance(title, str) or not title.strip():
            raise InvalidContent("the title must not be empty")
        if len(title) > MAX_TITLE_CHARS:
            raise InvalidContent(f"the title is over {MAX_TITLE_CHARS} characters")

    @staticmethod
    def _check_note(note: Any) -> None:
        if note is None:
            return
        if not isinstance(note, str):
            raise InvalidContent("the note must be text")
        if len(note) > MAX_NOTE_CHARS:
            raise InvalidContent(f"the note is over {MAX_NOTE_CHARS} characters")

    @staticmethod
    def _check_body(body: Any, what: str) -> None:
        if not isinstance(body, str):
            raise InvalidContent(f"the {what} body must be text")
        try:
            validate_body(body, what)
        except ValueError as exc:
            raise InvalidContent(str(exc)) from exc

    def _check_base_version(self, artifact_id: str, base_version: int | None) -> dict:
        """``base_version`` is required on a submit and must name a real version.

        It records what the new version was edited against, which is what
        a later reader of the history needs to follow the edits. Returns the
        version ROW, so the caller inherits its bundle from the same read
        that validated it (``_inherited_queries``).
        """
        if base_version is None:
            raise InvalidContent("base_version is required", hint="send the version number you started from")
        return self._require_version(artifact_id, int(base_version), servable=True)

    def _design_repo(self, content: Any, change: RefChange, fallback: Any = None) -> Any:
        if self._markdown_page(content) and design_header_of(content["markdown"]).kind != "absent":
            return self.design_systems
        if fallback and fallback.get("design_system_ref"):
            return self.design_systems
        return self._design_systems_for(change)

    def _design_systems_for(self, change: RefChange, base: dict | None = None) -> Any:
        if change.kind == "replace" or (change.kind == "omitted" and base and base.get("design_system_ref")):
            return self.design_systems
        return None

    @staticmethod
    def content_system_viewer(actor: Any) -> str | None:
        from src.content_systems.resolve import viewer_user_id

        if isinstance(actor, dict):
            principal = actor.get("principal")
            if principal is not None:
                return viewer_user_id(principal)
            user_id = actor.get("id") or actor.get("user_id")
            return str(user_id) if user_id else None
        return viewer_user_id(actor) if actor is not None else None

    @classmethod
    def resolve_content_system_ref(
        cls, change: RefChange, base: dict | None, viewer: str | None
    ) -> tuple[str | None, str | None]:
        return cls._resolve_content_slot(_CONTENT_SLOT, change, base, viewer)

    @classmethod
    def resolve_writing_style_ref(
        cls, change: RefChange, base: dict | None, viewer: str | None
    ) -> tuple[str | None, str | None]:
        return cls._resolve_content_slot(_STYLE_SLOT, change, base, viewer)

    @staticmethod
    def _resolve_content_slot(
        slot: _ContentSlot, change: RefChange, base: dict | None, viewer: str | None
    ) -> tuple[str | None, str | None]:
        from src.content_systems import resolve

        if change.kind == "replace":
            try:
                found = resolve.resolve(change.value, viewer or "")
            except resolve.ContentSystemError as exc:
                raise slot.invalid(str(exc), hint=slot.list_hint) from exc
            if found.content_kind != slot.kind:
                raise slot.invalid(
                    f"{found.ref} is a {_KIND_LABELS[found.content_kind]}, not a {_KIND_LABELS[slot.kind]}",
                    hint=f"send it as {slot.other_field}",
                )
            return found.ref, found.digest
        ref_column, digest_column = f"{slot.field}_ref", f"{slot.field}_digest"
        if change.kind == "clear" or not base or not base.get(ref_column):
            return None, None
        inherited = str(base[ref_column])
        try:
            found = resolve.verify_pinned(inherited, base.get(digest_column), viewer or "")
        except resolve.ContentSystemError as exc:
            raise slot.unavailable(
                f"the {slot.label} {inherited} this version inherits is no longer available: {exc}",
                hint=f"send a {slot.field} to replace it, or clear it explicitly",
            ) from exc
        return found.ref, found.digest

    @classmethod
    def resolve_design_system_ref(
        cls, change: RefChange, base: dict | None, design_systems: Any
    ) -> tuple[str | None, str | None]:
        if change.kind == "replace":
            return cls._check_design_system_ref(change.value, design_systems), "resolved"
        if change.kind == "clear" or not base or not base.get("design_system_ref"):
            return None, None
        inherited = base["design_system_ref"]
        hint = "send a design_system to replace it, or clear it explicitly"
        if base.get("design_system_ref_state") == "unresolved":
            raise DesignSystemUnavailable(
                f"the base version's design system {inherited} could not be resolved to one system", hint=hint
            )
        try:
            canonical = cls._check_design_system_ref(inherited, design_systems)
        except DesignSystemInvalid as exc:
            raise DesignSystemUnavailable(
                f"the base version's design system {inherited} is no longer available", hint=hint
            ) from exc
        return canonical, "resolved"

    @staticmethod
    def _check_design_system_ref(ref: Any, design_systems: Any) -> str | None:
        if ref is None:
            return None
        if not isinstance(ref, str) or not (match := _DS_REF_RE.match(ref.strip())):
            raise DesignSystemInvalid(f"{ref!r} is not a '<design-system>@<version>' reference")
        if design_systems is None:
            return ref.strip()
        design_system = design_systems.get(match.group("ref"))
        if design_system is None:
            raise DesignSystemInvalid(f"no such design system: {match.group('ref')}")
        number = int(match.group("number"))
        if design_systems.get_version(design_system["id"], number) is None:
            raise DesignSystemInvalid(f"{ref} has no version {match.group('number')}")
        return f"{design_system['id']}@{number}"

    @staticmethod
    def _refuse_if_finalized(artifact: dict) -> None:
        if lifecycle.content_frozen(artifact):
            raise Finalized(
                "this artifact is final: versions and content are frozen",
                hint="set status back to draft to reopen it",
            )

    @staticmethod
    def _refuse_if_trashed(artifact: dict) -> None:
        if artifact["status"] == "trashed":
            raise InvalidState("this artifact is in the bin", hint="restore it first")


def service() -> ArtifactsService:
    """Build the service from the instance's configuration and repositories.

    Not cached: ``artifacts_limits()`` and ``artifacts_config()`` are
    editable in ``/admin/server-config``, and a service pinned at import time
    would keep serving yesterday's limits. The object store underneath IS
    cached, so this stays cheap enough to call per request.
    """
    from app.instance_config import artifacts_config, artifacts_limits
    from src.artifacts.store import artifacts_object_store
    from src.repositories import artifact_comments_repo, artifacts_repo, design_systems_repo

    return ArtifactsService(
        repo=artifacts_repo(),
        comments_repo=artifact_comments_repo(),
        store=artifacts_object_store(),
        limits=artifacts_limits(),
        config=artifacts_config(),
        design_systems_repo=design_systems_repo(),
    )


__all__ = ["ArtifactError", "ArtifactsService", "service"]


def _expiry_outcome(status: str | None, patch: dict) -> str:
    if status == "trashed":
        return "Moved to the bin"
    if status != "final":
        return "No longer final"
    if "expires_at" in patch and patch["expires_at"] is None:
        return "Expiry removed"
    if "expires_at" in patch:
        return "Expiry date changed"
    return "Reminder changed"


def _resolve_expiry_notices(artifact_id: str, outcome: str) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications("artifact_expiry", "artifact", artifact_id, outcome)


def _resolve_access_request_notices(artifact_id: str, outcome: str, request_ids: list[str] | None = None) -> None:
    from src.artifacts.access_requests import resolve_notices_for_gone_artifact

    resolve_notices_for_gone_artifact(artifact_id, outcome, request_ids)


def _resolve_code_review_notices(artifact_id: str, outcome: str) -> None:
    from app.notifications import resolve_target_notifications

    resolve_target_notifications("artifact_code_review", "artifact", artifact_id, outcome)


def _lifecycle_action(current: dict, patch: dict) -> str | None:
    """``agnes.lifecycle.action`` for a settings write, or ``None`` when it
    changed neither the status nor the expiry. A status change names the new
    status (``status.final``, ``status.trashed``, ...) and wins over the
    expiry it may carry; otherwise ``expiry.set`` / ``expiry.cleared``."""
    if "status" in patch and patch["status"] != current.get("status"):
        return f"status.{patch['status']}"
    if "expires_at" in patch and patch["expires_at"] != current.get("expires_at"):
        return "expiry.set" if patch["expires_at"] is not None else "expiry.cleared"
    return None
