"""``PublicationsService`` — the one place publication state changes.

Spec: ``docs/superpowers/specs/2026-09-15-publications-design.md`` §4-§8,
§10-§11, §16. Four surfaces call this class and nothing else: the
main-origin REST API, the reader host, the CLI and the MCP tools. Keeping the
rules here (rather than in whichever router happened to need them first) is
what makes "a proposal cannot be promoted twice", "``final`` freezes content"
and "retention never evicts" true on all four at once.

**Two-phase storage (spec §6).** Publishing crosses two systems that have no
shared transaction — Postgres and an object store — so the order is fixed:

1. build in memory, enforce ``max_html_bytes``, hash;
2. *transaction A*: charge the quota counter, allocate the version number,
   INSERT the row as ``reserved`` with the object keys it WILL use;
3. upload the blobs;
4. *transaction B*: flip the row to ``live``/``proposed``, move the head.

Failure after A deletes the uploaded objects and the reserved row on a
best-effort basis; whatever survives is a ``reserved`` row plus maybe an
orphan blob, which the worker's expiry and reconcile jobs clean up. The
direction matters: this can orphan a blob (recoverable, invisible to readers)
but can never publish a row that points at a blob which is not there.

**Deletion is the mirror.** Row delete and the blob-deletion outbox rows go
in ONE transaction, so a crash between them can only leave a blob behind,
never a live row whose content is already gone.

**Authorization.** The route gates (``require_publication_level``) decide
whether the caller may reach an operation at all. This class decides the
things only it can see: whether a submitted version becomes ``live`` or
``proposed`` (``may_submit_version``), whether commenting is open
(``may_comment``), and the per-row "your own proposal / your own thread"
cases. ``actor`` dicts may carry a pre-computed ``level`` so a router that
already resolved it does not pay for a second lookup.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

from src.artifacts.builder import BuildError, BuiltDocument, build_from_html, build_from_markdown
from src.artifacts.diff import FORMATS as DIFF_FORMATS
from src.artifacts.diff import DiffError, VersionText, compute_diff
from src.artifacts.errors import (
    AnchorNotFound,
    BuildFailed,
    DesignSystemInvalid,
    ExternalAccessDenied,
    Finalized,
    InsufficientLevel,
    InvalidContent,
    PasswordRequiresPublicLink,
    InvalidState,
    NotFound,
    PublicationError,
    QuotaExceeded,
    RetentionFull,
    StaleHead,
    StorageFailed,
    TooLarge,
)
from src.artifacts.export_markdown import head_source
from src.artifacts.ids import prefixed
from src.artifacts.queries import Manifest, validate_manifest
from src.artifacts.secrets import hash_secret, new_guest_secret, new_signing_key, password_active, verify_secret
from src.artifacts.selectors import (
    MAX_REPLIES_PER_THREAD,
    MAX_THREAD_BYTES,
    Selector,
    anchor_present,
    text_of_html,
    validate_body,
)
from src.artifacts.summaries import normalize_keywords, normalize_summary
from src.models.publications import (
    ACCEPT_VERSIONS_MODES,
    COMMENTS_MODES,
    HEAD_MODES,
    PUBLICATION_AUDIENCES,
    PUBLICATION_VISIBILITIES,
)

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
MAX_INVITATION_NAME_CHARS = 120

#: Guest-invitation lifetime when ``publications.invitation_ttl_days`` says
#: nothing at all. A configured ``0`` means zero, not "use the default".
DEFAULT_INVITATION_TTL_DAYS = 90

#: A read is counted at most once per reader per artifact within this window
#: (spec §3). Matches ``ArtifactReadsPgRepository.record``'s own default —
#: repeated here as the service's contract with its caller, not duplicated
#: DDL.
READ_WINDOW_SECONDS = 900

#: The closed vocabulary of change-webhook events (spec §3). A webhook's
#: ``events`` is a non-empty subset of this tuple.
WEBHOOK_EVENTS = ("read", "version", "comment", "proposal", "feedback")

#: Feedback (wave 3): one long Markdown contribution to one version. The
#: body bound is in BYTES (UTF-8) — it is what the row costs — and is far
#: above a comment's because consolidated notes on a whole document are the
#: point. The title is a one-line label for a list, not a second body.
MAX_FEEDBACK_BYTES = 200 * 1024
MAX_FEEDBACK_TITLE_CHARS = 200
FEEDBACK_STATUSES = ("open", "addressed", "dismissed")
#: The note stamped on feedback its own author withdrew (recorded as
#: ``dismissed`` — the owner's list keeps the history, nothing is deleted).
WITHDRAWN_NOTE = "withdrawn by the author"

#: Webhook row fields that never leave the service. ``signing_key`` is the
#: HMAC key every delivery is signed with — shown to the owner exactly once,
#: at creation, as ``secret`` — so returning it later would let anyone who can
#: list the webhooks forge deliveries. ``secret_hash`` is the column's
#: pre-0128 name, stripped too so an older row shape can never leak it.
_WEBHOOK_PRIVATE_FIELDS = frozenset({"signing_key", "secret_hash"})


def public_webhook(row: dict) -> dict:
    """The one serializer for a webhook row leaving the service (REST, MCP,
    CLI all read it through REST): every field except the signing key.
    Returns a copy; the caller's dict is untouched."""
    return {k: v for k, v in row.items() if k not in _WEBHOOK_PRIVATE_FIELDS}


#: What a settings patch may touch. Sharing, password, visibility, rotation,
#: trash and the head each have their own method, because each has a rule a
#: generic patch cannot express.
_SETTINGS_FIELDS = frozenset(
    {
        "title",
        "status",
        "reader_menu",
        "instance_audience",
        "accept_versions_mode",
        "comments_mode",
        "readership_enabled",
    }
)

#: ``status`` values a settings patch may set. ``trashed`` is reachable only
#: through :meth:`PublicationsService.trash`, which also stamps
#: ``trashed_at`` — a patch that set one without the other would produce a
#: publication that is in the bin with no record of when it got there.
_SETTABLE_STATUSES = ("draft", "final")

#: ``"<ds_id>@<n>"`` — an id (or slug) and an immutable version number.
_DS_REF_RE = re.compile(r"^(?P<ref>[A-Za-z0-9_-]{1,64})@(?P<number>\d{1,9})$")


def _utc_day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def _utc_hour() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H")


def _md5(data: bytes) -> str:
    """Content md5 for the object store's own integrity metadata (not a
    security digest — ``html_sha256`` is the one that attests content)."""
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def _one_of(name: str, value: Any, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise InvalidContent(f"{name} must be one of {', '.join(allowed)}")
    return str(value)


def _aware(value: Any) -> datetime | None:
    """A timestamptz from the driver, normalised to aware UTC."""
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class PublicationsService:
    def __init__(
        self,
        *,
        repo: Any,
        comments_repo: Any,
        store: Any,
        limits: dict,
        config: dict,
        design_systems_repo: Any = None,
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
    def feedback(self) -> Any:
        if getattr(self, "_feedback", None) is None:
            from src.repositories import artifact_feedback_repo

            self._feedback = artifact_feedback_repo()
        return self._feedback

    # ------------------------------------------------------------------
    # content
    # ------------------------------------------------------------------
    def _build(self, content: Any, title: str | None) -> tuple[BuiltDocument, bytes | None, str | None]:
        """``(document, source bytes, source object name)`` from the input.

        Exactly one of ``html`` / ``markdown``. HTML published WITHOUT a
        ``markdown_source`` gets no source object at all: the built document
        IS the author's bytes, verbatim, so a second copy would double the
        storage of every HTML publication to hold the same 30 MiB twice —
        :meth:`read_source` serves ``index.html`` for that case instead.
        """
        if not isinstance(content, dict):
            raise InvalidContent("content must be an object with either 'html' or 'markdown'")
        has_html, has_markdown = "html" in content, "markdown" in content
        if has_html == has_markdown:
            raise InvalidContent("send exactly one of html or markdown")
        try:
            if has_html:
                html = content["html"]
                if not isinstance(html, str) or not html.strip():
                    raise InvalidContent("html must be a non-empty string")
                document = build_from_html(html, title)
                source = content.get("markdown_source")
                if isinstance(source, str) and source.strip():
                    return document, source.encode("utf-8"), "source.md"
                return document, None, None
            markdown = content["markdown"]
            if not isinstance(markdown, str) or not markdown.strip():
                raise InvalidContent("markdown must be a non-empty string")
            document = build_from_markdown(markdown, title)
            return document, markdown.encode("utf-8"), "source.md"
        except BuildError as exc:
            raise BuildFailed(str(exc)) from exc

    def _write_version(
        self,
        *,
        publication_id: str,
        actor: Any,
        built: tuple[BuiltDocument, bytes | None, str | None],
        note: str | None,
        base_version: int | None,
        design_system_ref: str | None,
        state: str,
        queries: Manifest | None = None,
        summary: str | None = None,
        keywords: list[str] | None = None,
    ) -> dict:
        """The two-phase publish, used by both :meth:`create` and
        :meth:`submit_version`. See the module docstring for the ordering.

        ``summary``/``keywords`` (already normalized) ride transaction A on
        the reserved row — a version's summary is written with it, never
        inherited from an earlier one.

        ``queries`` (already validated) rides the SAME two phases as the
        content: its object goes up with ``index.html`` and its key/hash land
        on the row in transaction B. That is what makes a version's data
        contract immutable with its content — a reader can never reach a
        version whose queries are half-recorded."""
        document, source_bytes, source_name = built
        html_bytes = document.html.encode("utf-8")
        if len(html_bytes) > self.limits["max_html_bytes"]:
            raise TooLarge(
                f"built HTML is {len(html_bytes)} bytes, over the {self.limits['max_html_bytes']} byte limit",
                hint="split the document, or raise publications.limits.max_html_bytes in /admin/server-config",
            )
        self._check_retention(publication_id, state)

        actor_key = self._actor_key(actor)
        with self.repo.engine.begin() as conn:  # transaction A
            used = self.repo.bump_counter(conn, "versions", f"{publication_id}:{actor_key}", _utc_day())
            if used > self.limits["max_versions_per_day"]:
                # Raising rolls the bump back, so the counter rests AT the cap
                # and every further attempt today re-tests the same way.
                raise QuotaExceeded(
                    f"daily version limit ({self.limits['max_versions_per_day']}) reached for this publication",
                    hint="try again tomorrow, or raise publications.limits.max_versions_per_day",
                )
            number = self.repo.allocate_version_number(conn, publication_id)
            html_key = f"publications/{publication_id}/v{number}/index.html"
            source_key = f"publications/{publication_id}/v{number}/{source_name}" if source_name else None
            queries_key = f"publications/{publication_id}/v{number}/queries.json" if queries else None
            self.repo.reserve_version(
                conn,
                publication_id,
                number,
                author_user_id=self._user_id(actor, required=False),
                author_guest_id=self._guest_id(actor),
                author_agent_id=self._agent_id(actor),
                title=document.title,
                note=note,
                base_version=base_version,
                source_type=document.source_type,
                html_key=html_key,
                source_key=source_key,
                design_system_ref=design_system_ref,
                summary=summary,
                keywords=keywords,
            )

        try:  # upload
            self.store.put_bytes(html_key, html_bytes, _md5(html_bytes))
            if source_key and source_bytes is not None:
                self.store.put_bytes(source_key, source_bytes, _md5(source_bytes))
            if queries_key and queries is not None:
                queries_bytes = queries.to_json()
                self.store.put_bytes(queries_key, queries_bytes, _md5(queries_bytes))
        except Exception as exc:
            self._abort_reserved(publication_id, number, html_key, source_key, queries_key)
            raise StorageFailed(
                "could not store the document; nothing was published",
                hint="the object store rejected the upload — retry, and check publications.object_store",
            ) from exc

        with self.repo.engine.begin() as conn:  # transaction B
            self.repo.finalize_version(
                conn,
                publication_id,
                number,
                state=state,
                html_bytes=len(html_bytes),
                source_bytes=len(source_bytes or b""),
                html_sha256=hashlib.sha256(html_bytes).hexdigest(),
            )
            if queries is not None:
                self.repo.set_version_queries(
                    conn,
                    publication_id,
                    number,
                    queries_key=queries_key,
                    queries_hash=queries.hash,
                )
            if state == "live":
                self.repo.recompute_head(conn, publication_id)
                # The publication's ref is the provenance of its HEAD, so a
                # live version without a design system clears it rather than
                # leaving the previous one claiming credit.
                self.repo.update_settings_in(conn, publication_id, design_system_ref=design_system_ref)
        if not summary:
            self._enqueue_summary(publication_id, number)
        return self.repo.get_version(publication_id, number)  # type: ignore[return-value]

    def head_summary(self, publication: dict) -> dict:
        """``head_summary`` / ``head_keywords`` / ``head_summary_source`` —
        the HEAD version's summary, the one the list and detail page show
        (the list query computes the same three columns in SQL)."""
        head = publication.get("head_version")
        version = self.repo.get_version(publication["id"], int(head)) if head else None
        version = version or {}
        return {
            "head_summary": version.get("summary"),
            "head_keywords": list(version.get("keywords") or []),
            "head_summary_source": version.get("summary_source"),
        }

    def _enqueue_summary(self, publication_id: str, number: int) -> None:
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
                {"publication_id": publication_id, "number": number},
                idempotency_key=f"artifacts-summarize:{publication_id}:{number}",
            )
        except Exception:
            log.exception("publications: could not enqueue a summary for %s/v%s", publication_id, number)

    def _abort_reserved(
        self, publication_id: str, number: int, html_key: str, source_key: str | None, queries_key: str | None = None
    ) -> None:
        """Best-effort undo of transaction A. Every failure here is LOGGED
        and swallowed: the caller is already raising, and the worker's
        reserved-expiry and reconcile jobs are the durable backstop."""
        for key in (html_key, source_key, queries_key):
            if not key:
                continue
            try:
                self.store.delete_object(key)
            except Exception:
                log.exception("publications: cleanup of %s failed; reconcile will collect it", key)
        try:
            with self.repo.engine.begin() as conn:
                self.repo.delete_version(conn, publication_id, number)
        except Exception:
            log.exception(
                "publications: could not delete reserved row %s/v%s; the expiry job will", publication_id, number
            )

    def _check_retention(self, publication_id: str, state: str) -> None:
        """Refuse at the cap — never evict (spec §4).

        Counted on its own connection, outside transaction A: the check reads
        committed state, which is exactly what it wants, and two publishes
        racing at the cap can overshoot by one. That is a storage-hygiene
        bound, not a security one, and the alternative (a lock across the
        whole upload) would serialise every publish on the instance.
        """
        if state not in ("live", "proposed"):
            return
        cap = self.limits["max_live_versions"] if state == "live" else self.limits["max_proposed_versions"]
        if len(self.repo.list_versions(publication_id, states=(state,))) >= cap:
            raise RetentionFull(
                f"this publication already has {cap} {state} versions",
                hint="delete an old version (never the head, a pinned or a commented one) or trash the publication",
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
        accept_versions_mode: str,
        comments_mode: str,
        reader_menu: bool,
        password: str | None,
        design_system_ref: str | None,
        queries: list[dict] | None = None,
        summary: str | None = None,
        keywords: list[str] | str | None = None,
    ) -> dict:
        """Create a publication and its first, ``live`` version."""
        self._check_visibility(visibility)
        _one_of("instance_audience", instance_audience, PUBLICATION_AUDIENCES)
        _one_of("accept_versions_mode", accept_versions_mode, ACCEPT_VERSIONS_MODES)
        _one_of("comments_mode", comments_mode, COMMENTS_MODES)
        self._require_design_system(design_system_ref)
        self._check_title(title)
        if password is not None:
            self._require_public_for_password(visibility)
        summary, keywords = normalize_summary(summary), normalize_keywords(keywords)
        built = self._build(content, title)
        # Validated BEFORE the publication row exists: a bundle whose queries
        # do not validate must not leave a titled, empty artifact behind.
        manifest = self._validate_queries(queries, remote_allowed=False)

        publication = self.repo.create(
            owner_user_id=self._user_id(actor),
            title=built[0].title,
            visibility=visibility,
            instance_audience=instance_audience,
            accept_versions_mode=accept_versions_mode,
            comments_mode=comments_mode,
            reader_menu=bool(reader_menu),
            created_by_agent_id=self._agent_id(actor),
            created_by_context=actor.get("context") if isinstance(actor, dict) else None,
            design_system_ref=design_system_ref,
        )
        if password is not None:
            self.repo.update_settings(publication["id"], password_hash=self._password_hash(password))
        # A failure below leaves a publication row with no live version. That
        # is deliberate: the reserved row (if it survived) is the expiry job's
        # to clean, and cascade-deleting the parent here would orphan its blob
        # instead. The owner sees an empty publication and can trash it.
        self._write_version(
            publication_id=publication["id"],
            actor=actor,
            built=built,
            note=None,
            base_version=None,
            design_system_ref=design_system_ref,
            state="live",
            queries=manifest,
            summary=summary,
            keywords=keywords,
        )
        return self._decorated(self._require(publication["id"]))

    def submit_version(
        self,
        *,
        actor: Any,
        publication_id: str,
        content: dict,
        note: str | None,
        base_version: int | None,
        title: str | None,
        design_system_ref: str | None,
        queries: list[dict] | None = None,
        summary: str | None = None,
        keywords: list[str] | str | None = None,
    ) -> dict:
        """Add a version — ``live`` for a manager, ``proposed`` for everyone
        else the publication's ``accept_versions_mode`` lets in, and
        ``proposed`` for a guest whose invitation has ``may_propose`` (spec
        §4) regardless of ``accept_versions_mode`` — the invitation itself is
        the grant, same as commenting (spec §8.3)."""
        from app.artifacts.access import may_submit_version

        publication = self._require(publication_id)
        self._refuse_if_finalized(publication)
        self._refuse_if_trashed(publication)
        guest_id = self._guest_id(actor)
        if guest_id:
            invitation = self._guest_invitation(publication_id, guest_id)
            if invitation is None or not invitation.get("may_propose", True):
                raise InsufficientLevel("this guest invitation may not propose versions")
            state = "proposed"
        else:
            state = may_submit_version(self._level(actor, publication), publication)
        if state is None:
            raise InsufficientLevel(
                "this publication does not accept versions from you",
                hint="ask the owner for the contribute level, or to open accept_versions_mode",
            )
        self._require_design_system(design_system_ref)
        self._check_title(title)
        self._check_note(note)
        summary, keywords = normalize_summary(summary), normalize_keywords(keywords)
        base = self._check_base_version(publication_id, base_version)
        built = self._build(content, title)
        manifest = self._validate_queries(queries, remote_allowed=bool(publication.get("remote_allowed")))
        written = self._write_version(
            publication_id=publication_id,
            actor=actor,
            built=built,
            note=note,
            base_version=base,
            design_system_ref=design_system_ref,
            state=state,
            queries=manifest,
            summary=summary,
            keywords=keywords,
        )
        self.notify_changed(publication_id, "version" if state == "live" else "proposal")
        return written

    def require_summary_editor(self, *, actor: Any, publication_id: str, number: int) -> dict:
        """The version, if ``actor`` may edit its summary — else raise.

        A manager (owner, ``manage`` level, admin) or the version's own
        author: the same two people who could have written it at publish
        time. Shared by the edit and by the on-demand AI suggestion, so the
        two can never disagree about who may ask.
        """
        from app.artifacts.access import at_least

        publication = self._require(publication_id)
        version = self._require_version(publication_id, number, servable=True)
        is_author = bool(version.get("author_user_id")) and version.get("author_user_id") == self._user_id(
            actor, required=False
        )
        if not (is_author or at_least(self._level(actor, publication), "manage")):
            raise InsufficientLevel(
                "only the version's author or a manager can edit its summary",
                hint="ask the owner for the manage level",
            )
        return version

    def set_version_summary(self, *, actor: Any, publication_id: str, number: int, **fields: Any) -> dict:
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
        self.require_summary_editor(actor=actor, publication_id=publication_id, number=number)
        patch: dict[str, Any] = {}
        if "summary" in fields:
            patch["summary"] = normalize_summary(fields["summary"])
            if suggestion_matches(token, publication_id, number, patch["summary"]):
                patch["summary_source"] = "llm"
        if "keywords" in fields:
            patch["keywords"] = normalize_keywords(fields["keywords"]) or []
        updated = self.repo.set_version_summary(publication_id, number, **patch)
        if updated is None:
            raise NotFound(f"no such version: v{number}")
        return updated

    def promote(self, *, actor: Any, publication_id: str, number: int, expected_head: int | None = None) -> dict:
        """Turn a proposal into the live version, moving the head with it."""
        publication = self._require(publication_id)
        self._refuse_if_finalized(publication)
        self._refuse_if_trashed(publication)
        version = self._require_version(publication_id, number)
        if version["state"] != "proposed":
            raise InvalidState(f"v{number} is {version['state']}, only a proposed version can be promoted")
        if expected_head is not None and publication["head_version"] != expected_head:
            raise StaleHead(
                f"the head moved to v{publication['head_version']} while you were reviewing v{number}",
                hint="re-read the current head and promote again",
            )
        # The proposal's queries were validated when it was submitted, but
        # ``remote_allowed`` and the catalog may have moved while it waited
        # for review. Re-validate against what is true NOW, the same way
        # publishing does, so a promotion can never install a head whose
        # every data request is then refused. The publication row is locked
        # for the check, so a concurrent settings write cannot slip between
        # the verdict and the head move.
        stored_queries = self._stored_queries(version)
        with self.repo.engine.begin() as conn:
            # Locked unconditionally, and the checks above repeated against
            # the locked row: two promotions reviewed against the same head
            # both pass the unlocked reads, and only this re-check makes the
            # one that waits for the lock see the head the other just moved.
            locked = self.repo.lock_in(conn, publication_id) or publication
            self._refuse_if_finalized(locked)
            self._refuse_if_trashed(locked)
            if expected_head is not None and locked["head_version"] != expected_head:
                raise StaleHead(
                    f"the head moved to v{locked['head_version']} while you were reviewing v{number}",
                    hint="re-read the current head and promote again",
                )
            if stored_queries is not None:
                self._validate_queries(stored_queries, remote_allowed=bool(locked.get("remote_allowed")))
            # Compare-and-set: a proposal another request promoted or
            # withdrew first is no longer ``proposed``.
            if not self.repo.set_version_state(conn, publication_id, number, "live", from_state="proposed"):
                raise InvalidState(f"v{number} is no longer a proposal, only a proposed version can be promoted")
            head = self.repo.recompute_head(conn, publication_id)
            self.repo.update_settings_in(conn, publication_id, design_system_ref=version["design_system_ref"])
        promoted = self.repo.get_version(publication_id, number) or {}
        self.notify_changed(publication_id, "version")
        return {**promoted, "head_version": head}

    def reject_or_withdraw(self, *, actor: Any, publication_id: str, number: int) -> None:
        """Drop a proposal — a manager rejects any, an author withdraws theirs.

        Deliberately allowed on a ``final`` publication: finalising stops new
        content arriving, and a proposal left stranded by it should still be
        clearable — the same reasoning as :meth:`resolve`.
        """
        from app.artifacts.access import at_least

        publication = self._require(publication_id)
        self._refuse_if_trashed(publication)
        version = self._require_version(publication_id, number)
        if version["state"] != "proposed":
            raise InvalidState(f"v{number} is {version['state']}, only a proposed version can be rejected")
        level = self._level(actor, publication)
        if not at_least(level, "manage") and version["author_user_id"] != self._user_id(actor, required=False):
            raise InsufficientLevel("you may only withdraw your own proposal")
        self._delete_version_rows(publication_id, number, recompute_head=False)
        self.notify_changed(publication_id, "proposal")

    def delete_live_version(self, *, actor: Any, publication_id: str, number: int) -> None:
        """Delete a live version — never the head, a pin, the last one, or one
        an open comment thread is anchored to (spec §4, §10)."""
        from app.artifacts.access import at_least

        publication = self._require(publication_id)
        self._refuse_if_finalized(publication)
        self._refuse_if_trashed(publication)
        if not at_least(self._level(actor, publication), "manage"):
            raise InsufficientLevel("only a manager or the owner can delete a live version")
        version = self._require_version(publication_id, number)
        if version["state"] != "live":
            raise InvalidState(f"v{number} is {version['state']}, not live")
        if publication["head_version"] == number:
            # This covers the pin too: ``recompute_head`` keeps a live pin
            # seated as ``head_version``, so a pinned version is never
            # anything other than the head.
            hint = (
                "set the head back to latest first"
                if publication["head_mode"] == "pinned"
                else "pin or publish another version first, then delete this one"
            )
            raise InvalidState(f"v{number} is the head", hint=hint)
        if len(self.repo.list_versions(publication_id, states=("live",))) <= 1:
            raise InvalidState("this is the only live version", hint="trash the publication instead")
        if self.comments.count_threads_referencing(publication_id, number, open_only=True):
            raise InvalidState(
                f"v{number} has open comment threads", hint="resolve or delete the threads on that version first"
            )
        self._delete_version_rows(publication_id, number, recompute_head=True)
        self.notify_changed(publication_id, "version")

    def set_head(self, *, actor: Any, publication_id: str, mode: str, number: int | None = None) -> dict:
        """Pin the head to one version, or follow the latest live one."""
        publication = self._require(publication_id)
        self._refuse_if_finalized(publication)
        self._refuse_if_trashed(publication)
        _one_of("mode", mode, HEAD_MODES)
        if mode == "pinned":
            if number is None:
                raise InvalidContent("a pinned head needs a version number")
            version = self._require_version(publication_id, number)
            if version["state"] != "live":
                raise InvalidState(f"v{number} is {version['state']}, only a live version can be the head")
        with self.repo.engine.begin() as conn:
            self.repo.update_settings_in(
                conn, publication_id, head_mode=mode, head_version=number if mode == "pinned" else None
            )
            self.repo.recompute_head(conn, publication_id)
        self.notify_changed(publication_id, "version")
        return self._decorated(self._require(publication_id))

    # ------------------------------------------------------------------
    # settings, sharing, lifecycle
    # ------------------------------------------------------------------
    def update_settings(self, *, actor: Any, publication_id: str, **fields: Any) -> dict:
        """Patch the non-content settings: title, status, modes, reader menu.

        Allowed on a ``final`` publication — finalising freezes CONTENT, and
        the owner has to be able to reopen it (``status="draft"``) at all.
        """
        publication = self._require(publication_id)
        self._refuse_if_trashed(publication)
        unknown = set(fields) - _SETTINGS_FIELDS
        if unknown:
            raise InvalidContent(f"not a settings field: {', '.join(sorted(unknown))}")
        if not fields:
            return self._decorated(publication)
        patch: dict[str, Any] = {}
        for name, value in fields.items():
            if name == "status":
                patch["status"] = _one_of("status", value, _SETTABLE_STATUSES)
            elif name == "title":
                self._check_title(value)
                patch["title"] = str(value).strip()
            elif name == "reader_menu":
                patch["reader_menu"] = bool(value)
            elif name == "instance_audience":
                patch["instance_audience"] = _one_of("instance_audience", value, PUBLICATION_AUDIENCES)
            elif name == "accept_versions_mode":
                patch["accept_versions_mode"] = _one_of("accept_versions_mode", value, ACCEPT_VERSIONS_MODES)
            elif name == "comments_mode":
                patch["comments_mode"] = _one_of("comments_mode", value, COMMENTS_MODES)
            elif name == "readership_enabled":
                patch["readership_enabled"] = bool(value)
        if "instance_audience" not in patch:
            return self._decorated(self._write_settings(publication_id, patch, bump=False))
        # A change of reach: same per-artifact lock as sharing and the data
        # settings, re-reading the row the rule is checked against.
        with self.repo.reach_lock(publication_id):
            publication = self._require(publication_id)
            self._require_reach_covered(publication, instance_audience=patch["instance_audience"])
            widened = patch["instance_audience"] != publication.get("instance_audience")
            written = self._write_settings(publication_id, patch, bump=widened)
        return self._decorated(written)

    def _require_reach_covered(
        self, publication: dict, *, visibility: str | None = None, instance_audience: str | None = None
    ) -> None:
        """Refuse a visibility/audience change that would open a ``shared``
        artifact to more people than its backing account may serve — the
        same ``409 audience_exceeded`` as the sharing API (spec §2.1)."""
        from src.artifacts.audience import audience_covers

        if not audience_covers(
            publication,
            self.share_group_ids(str(publication["id"])),
            visibility=visibility,
            instance_audience=instance_audience,
        ):
            raise PublicationError(
                "audience_exceeded",
                409,
                "this change would open the artifact to people its backing account may not serve",
                hint="keep the narrower setting, or ask an admin to add Everyone to the account's artifact audience",
            )

    def _write_settings(self, publication_id: str, patch: dict[str, Any], *, bump: bool) -> dict:
        """Apply a settings patch; with ``bump`` also move ``share_generation``
        in the SAME transaction, so every data token minted under the old
        reach dies with the write rather than when it expires."""
        if not bump:
            return self.repo.update_settings(publication_id, **patch)
        with self.repo.engine.begin() as conn:
            self.repo.update_settings_in(conn, publication_id, **patch)
            self.repo.bump_share_generation(conn, publication_id)
        return self._require(publication_id)

    # ------------------------------------------------------------------
    # live data (wave 2, spec §2.1)
    # ------------------------------------------------------------------

    def data_settings(self, publication_id: str) -> dict:
        """What the artifact currently does with live data."""
        publication = self._require(publication_id)
        return {
            "data_mode": publication.get("data_mode") or "none",
            "data_identity_user_id": publication.get("data_identity_user_id"),
            "refresh_min_interval_s": int(publication.get("refresh_min_interval_s") or 3600),
            "remote_allowed": bool(publication.get("remote_allowed")),
            "public_snapshot_allowed": bool(publication.get("public_snapshot_allowed")),
            "share_generation": int(publication.get("share_generation") or 0),
        }

    def set_data_settings(
        self,
        *,
        actor: Any,
        publication_id: str,
        data_mode: str | None = None,
        data_identity_user_id: str | None = None,
        refresh_min_interval_s: int | None = None,
        remote_allowed: bool | None = None,
        public_snapshot_allowed: bool | None = None,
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
        """
        publication = self._require(publication_id)
        self._refuse_if_trashed(publication)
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
        if not patch:
            return self.data_settings(publication_id)

        # Validate and write under the artifact's reach lock, against a
        # publication re-read under it: a concurrent share that widens the
        # grants then either lands first (and this check sees it) or waits
        # for this write (and its own check sees the new mode) -- never both
        # passing against the other's old state (tenth review).
        with self.repo.reach_lock(publication_id):
            publication = self._require(publication_id)
            self._refuse_if_trashed(publication)
            effective_mode = patch.get("data_mode", publication.get("data_mode") or "none")
            identity = patch.get("data_identity_user_id", publication.get("data_identity_user_id"))
            if effective_mode == "shared":
                if not identity:
                    raise InvalidContent(
                        "shared data needs a backing account",
                        hint="pick a service account with an artifact audience, or use the viewer mode",
                    )
                self._require_audience_covers(publication_id, identity)
            self.repo.set_data_settings(publication_id, **patch)
        return self.data_settings(publication_id)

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
        return seconds

    def _require_audience_covers(self, publication_id: str, identity_user_id: str) -> None:
        from src.artifacts.audience import audience_covers
        from src.repositories import users_repo

        audience = users_repo().artifact_audience(identity_user_id)
        if audience is None:
            raise PublicationError(
                "audience_exceeded",
                409,
                "this account may not back an artifact",
                hint="an admin sets a service account's artifact audience in /admin/service-accounts",
            )
        publication = self._require(publication_id)
        if not audience_covers(
            publication,
            self.share_group_ids(publication_id),
            identity_user_id=identity_user_id,
            data_mode="shared",
        ):
            raise PublicationError(
                "audience_exceeded",
                409,
                "this artifact is shared with groups the backing account may not serve",
                hint="narrow the sharing, or ask an admin to widen the account's artifact audience",
            )

    def share_group_ids(self, publication_id: str) -> list[str]:
        """Every group this artifact is currently shared with.

        Both layers, because both grant a reader: the plain-read
        ``resource_grants`` row the Share dialog writes and the above-read
        ``publication_grants`` refinement. Checking only one would let the
        other hand the account's data to a group outside its audience.
        """
        from src.repositories import resource_grants_repo

        groups = {
            row["group_id"]
            for row in resource_grants_repo().list_all(resource_type="publication")
            if row.get("resource_id") == publication_id and row.get("group_id")
        }
        groups.update(row["group_id"] for row in self.repo.grants_for(publication_id) if row.get("group_id"))
        return sorted(groups)

    def _validate_queries(self, queries: Any, *, remote_allowed: bool) -> Manifest | None:
        """Validate a bundle's ``queries.json``, or ``None`` when it has none.

        ``None`` and ``[]`` are different: no manifest at all leaves the
        version's ``queries_key`` NULL, while an explicit empty list stores an
        empty manifest — "this version deliberately has no queries", which is
        how an author removes them.
        """
        if queries is None:
            return None
        from src.repositories import table_registry_repo

        return validate_manifest(queries, remote_allowed=remote_allowed, catalog=table_registry_repo())

    def set_visibility(self, *, actor: Any, publication_id: str, visibility: str) -> dict:
        """Switch between an instance-only and a public link."""
        publication = self._require(publication_id)
        self._refuse_if_trashed(publication)
        self._check_visibility(visibility)
        with self.repo.reach_lock(publication_id):
            publication = self._require(publication_id)
            self._require_reach_covered(publication, visibility=visibility)
            changed = visibility != publication.get("visibility")
            written = self._write_settings(publication_id, {"visibility": visibility}, bump=changed)
        return self._decorated(written)

    def set_password(self, *, actor: Any, publication_id: str, password: str | None) -> dict:
        """Set or clear the reader password. Either way the epoch moves, so
        every unlock cookie already handed out dies immediately."""
        publication = self._require(publication_id)
        self._refuse_if_trashed(publication)
        if password is not None:
            # Clearing is always allowed (it is how an owner removes a
            # password left inert by a switch to instance); setting is not.
            self._require_public_for_password(str(publication.get("visibility")))
        return self._decorated(self.repo.update_settings(publication_id, password_hash=self._password_hash(password)))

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

    def rotate_link(self, *, actor: Any, publication_id: str) -> dict:
        """Burn the public URL: new ``share_id``, new password epoch, and
        every open guest invitation revoked (spec §8.3).

        Allowed on a ``final`` or trashed publication on purpose — rotation
        is the "this link leaked" button and must never be blocked by state.
        """
        publication = self._require(publication_id)
        self.repo.rotate_share_id(publication_id)
        # Re-writing password_hash to its current value is what bumps
        # password_epoch (the repository couples the two deliberately), which
        # is how the old link's unlock cookies stop verifying.
        self.repo.update_settings(publication_id, password_hash=publication.get("password_hash"))
        for invitation in self.repo.invitations_for(publication_id):
            if invitation.get("revoked_at") is None:
                self.repo.revoke_invitation(publication_id, invitation["id"])
        return self._decorated(self._require(publication_id))

    def trash(self, *, actor: Any, publication_id: str) -> dict:
        """Soft-delete: reader URLs stop answering, rows and blobs stay."""
        publication = self._require(publication_id)
        if publication["status"] == "trashed":
            return self._decorated(publication)
        return self._decorated(
            # Bump share_generation with the status: a data token minted
            # before trashing must stay dead after a restore.
            self._write_settings(publication_id, {"status": "trashed", "trashed_at": datetime.now(UTC)}, bump=True)
        )

    def restore(self, *, actor: Any, publication_id: str) -> dict:
        """Bring it back out of the bin — as a ``draft``.

        The model keeps ONE status column (spec §5), so trashing a ``final``
        publication overwrites that status and restoring cannot infer it
        back; a restored publication is re-finalised with
        :meth:`update_settings`.
        """
        publication = self._require(publication_id)
        if publication["status"] != "trashed":
            raise InvalidState("this publication is not in the bin")
        return self._decorated(self.repo.update_settings(publication_id, status="draft", trashed_at=None))

    def purge(self, *, actor: Any, publication_id: str) -> None:
        """Destroy it: rows now, blobs through the deletion outbox.

        Both halves in ONE transaction — that is the whole invariant (spec
        §6). A crash after the commit leaves queued keys the worker drains;
        a crash before it leaves everything intact.
        """
        publication = self._require(publication_id)
        if publication["status"] != "trashed":
            raise InvalidState("only a trashed publication can be purged", hint="trash it first, then purge")
        with self.repo.engine.begin() as conn:
            keys = self.repo.delete_in(conn, publication_id)
            self.repo.enqueue_blob_deletions(conn, publication_id, keys)

    # ------------------------------------------------------------------
    # comments
    # ------------------------------------------------------------------
    def open_thread(
        self,
        *,
        actor_or_guest: Any,
        publication_id: str,
        version_number: int,
        selector: dict,
        body: str,
    ) -> dict:
        """Anchor a new thread to a quote in one version.

        The quote is verified SERVER-side against that version's text: the
        selector arrives from a page that embedded author-controlled script,
        so "the author's script said this quote is in its document" is not
        evidence (spec §8.4).
        """
        publication = self._require(publication_id)
        self._refuse_if_finalized(publication)
        self._refuse_if_trashed(publication)
        self._require_comment_authority(actor_or_guest, publication)
        self._check_body(body, "comment")
        version = self._require_version(publication_id, version_number, servable=True)
        anchor = Selector.from_dict(selector)
        if not anchor.exact.strip():
            raise InvalidContent("selector.exact must not be empty")
        if not anchor_present(anchor, text_of_html(self.read_html_text(publication_id, version["number"]))):
            raise AnchorNotFound(
                "that quote does not occur in this version's text",
                hint="re-select the passage on the version you are reading",
            )
        self._charge_comment(publication_id, actor_or_guest)
        thread = self.comments.create_thread(
            publication_id=publication_id,
            version_number=version["number"],
            selector=anchor.to_dict(),
            body=body,
            author_user_id=self._user_id(actor_or_guest, required=False),
            author_guest_id=self._guest_id(actor_or_guest),
        )
        self.notify_changed(publication_id, "comment")
        return thread

    def reply(self, *, actor_or_guest: Any, publication_id: str, thread_id: str, body: str) -> dict:
        """Append to a thread, under the per-thread reply and byte caps."""
        publication = self._require(publication_id)
        self._refuse_if_finalized(publication)
        self._refuse_if_trashed(publication)
        self._require_comment_authority(actor_or_guest, publication)
        thread = self._require_thread(publication_id, thread_id)
        self._check_body(body, "reply")
        if len(thread.get("replies") or []) >= MAX_REPLIES_PER_THREAD:
            raise QuotaExceeded(f"this thread already has {MAX_REPLIES_PER_THREAD} replies")
        if self.comments.thread_bytes(thread_id) + len(body.encode("utf-8")) > MAX_THREAD_BYTES:
            raise TooLarge(f"this thread would exceed {MAX_THREAD_BYTES} bytes")
        self._charge_comment(publication_id, actor_or_guest)
        added = self.comments.add_reply(
            thread_id,
            body=body,
            author_user_id=self._user_id(actor_or_guest, required=False),
            author_guest_id=self._guest_id(actor_or_guest),
        )
        self.notify_changed(publication_id, "comment")
        return added

    def resolve(self, *, actor_or_guest: Any, publication_id: str, thread_id: str, resolved: bool = True) -> dict:
        """Resolve or reopen a thread. Allowed on a ``final`` publication —
        finalising stops the conversation growing, not tidying it up."""
        publication = self._require(publication_id)
        thread = self._require_thread(publication_id, thread_id)
        self._require_thread_authority(actor_or_guest, publication, thread)
        updated = self.comments.set_resolved(
            thread_id, resolved=bool(resolved), by=self._user_id(actor_or_guest, required=False)
        )
        self.notify_changed(publication_id, "comment")
        return updated

    def delete_thread(self, *, actor_or_guest: Any, publication_id: str, thread_id: str) -> None:
        """Delete a thread and its replies (cascade). Allowed when ``final``."""
        publication = self._require(publication_id)
        thread = self._require_thread(publication_id, thread_id)
        self._require_thread_authority(actor_or_guest, publication, thread)
        self.comments.delete_thread(thread_id)
        self.notify_changed(publication_id, "comment")

    # ------------------------------------------------------------------
    # feedback (wave 3): artifacts as the exchange point between agents
    # ------------------------------------------------------------------
    def submit_feedback(
        self,
        *,
        actor_or_guest: Any,
        publication_id: str,
        body: str,
        title: str | None = None,
        version_number: int | None = None,
    ) -> dict:
        """Record one Markdown feedback on one version (the head by default).

        Who may: exactly who may COMMENT (``may_comment`` — the artifact's
        ``comments_mode`` applies unchanged, managers always, a guest whose
        invitation is still open), on an artifact that is neither ``final``
        nor trashed. It spends the same hourly comment counter, so feedback
        is not a way around the comment rate limit.
        """
        publication = self._require(publication_id)
        self._refuse_if_finalized(publication)
        self._refuse_if_trashed(publication)
        self._require_comment_authority(actor_or_guest, publication)
        guest_id = self._guest_id(actor_or_guest)
        invitation = self._guest_invitation(publication_id, guest_id) if guest_id else None
        if guest_id and invitation is None:
            raise InsufficientLevel("this guest invitation is no longer open")
        text = self._check_feedback_body(body)
        clean_title = self._check_feedback_title(title)
        version = self._require_version(publication_id, version_number, servable=True)
        user_id = None if guest_id else self._user_id(actor_or_guest, required=False)
        if not user_id and not guest_id:
            raise InsufficientLevel("sending feedback needs a signed-in reader or a guest invitation")
        label = str((invitation or {}).get("name") or "guest") if guest_id else self._display_name(str(user_id))
        self._charge_comment(publication_id, actor_or_guest)
        row = self.feedback.create(
            publication_id=publication_id,
            version_number=version["number"],
            body_markdown=text,
            title=clean_title,
            author_label=label,
            author_user_id=user_id,
            author_guest_id=guest_id,
        )
        self.notify_changed(publication_id, "feedback")
        return row

    def list_feedback(self, *, actor_or_guest: Any, publication_id: str, status: str | None = None) -> dict:
        """``{"data": [...], "scope": "all"|"own", "counts"?}``.

        An owner/manager sees every feedback on the artifact (plus the
        per-status ``counts``); anyone else sees only their own — feedback is
        addressed to the owner, not published to the other readers.
        """
        publication = self._require(publication_id)
        if status is not None:
            _one_of("status", status, FEEDBACK_STATUSES)
        if self._may_manage_feedback(actor_or_guest, publication):
            rows = self.feedback.list(publication_id, status=status)
            return {"data": rows, "scope": "all", "counts": self.feedback.counts(publication_id)}
        user_id, guest_id = self._feedback_author_key(actor_or_guest)
        if not user_id and not guest_id:
            return {"data": [], "scope": "own"}
        rows = self.feedback.list(publication_id, status=status, author_user_id=user_id, author_guest_id=guest_id)
        return {"data": rows, "scope": "own"}

    def get_feedback(self, *, actor_or_guest: Any, publication_id: str, feedback_id: str) -> dict:
        publication = self._require(publication_id)
        row = self.feedback.get(publication_id, feedback_id)
        if row is None or not (
            self._may_manage_feedback(actor_or_guest, publication) or self._is_feedback_author(actor_or_guest, row)
        ):
            # Not found either way: someone else's feedback is not confirmed
            # to exist.
            raise NotFound("no such feedback")
        return row

    def set_feedback_status(
        self,
        *,
        actor_or_guest: Any,
        publication_id: str,
        feedback_id: str,
        status: str,
        addressed_in_version: int | None = None,
        note: str | None = None,
    ) -> dict:
        """Move feedback through its lifecycle.

        - ``addressed`` (owner/manager): needs ``addressed_in_version``, a
          LIVE version — the one that incorporated the feedback.
        - ``dismissed`` (owner/manager, optional ``note``) — or the author
          withdrawing their own OPEN feedback (stamped ``withdrawn by the
          author`` unless they say more).
        - ``open`` (owner/manager): reopen a decision made by mistake.

        Allowed on a ``final`` or trashed artifact: deciding on feedback
        tidies the record, it adds no content.
        """
        publication = self._require(publication_id)
        _one_of("status", status, FEEDBACK_STATUSES)
        self._check_note(note)
        row = self.feedback.get(publication_id, feedback_id)
        manager = self._may_manage_feedback(actor_or_guest, publication)
        author = row is not None and self._is_feedback_author(actor_or_guest, row)
        if row is None or not (manager or author):
            raise NotFound("no such feedback")
        expected: str | None = None
        if not manager:
            if status != "dismissed":
                raise InsufficientLevel(
                    "only the owner or a manager may mark feedback addressed or reopen it",
                    hint="you may withdraw your own open feedback (status dismissed)",
                )
            if row["status"] != "open":
                raise InvalidState("only open feedback can be withdrawn")
            note = note or WITHDRAWN_NOTE
            expected = "open"
        number: int | None = None
        if status == "addressed":
            if addressed_in_version is None:
                raise InvalidContent(
                    "addressed_in_version is required", hint="send the version number that incorporated it"
                )
            version = self._require_version(publication_id, int(addressed_in_version), servable=True)
            if version["state"] != "live":
                raise InvalidState(f"v{version['number']} is not live", hint="promote it first")
            number = int(version["number"])
        updated = self.feedback.set_status(
            publication_id,
            feedback_id,
            status=status,
            addressed_in_version=number,
            status_note=note if status != "open" else None,
            expected_status=expected,
        )
        if updated is None:
            raise InvalidState("this feedback changed meanwhile", hint="reload it and try again")
        self.notify_changed(publication_id, "feedback")
        return updated

    def _may_manage_feedback(self, actor_or_guest: Any, publication: dict) -> bool:
        from app.artifacts.access import at_least

        if self._guest_id(actor_or_guest):
            return False
        return at_least(self._level(actor_or_guest, publication), "manage")

    def _feedback_author_key(self, actor_or_guest: Any) -> tuple[str | None, str | None]:
        guest_id = self._guest_id(actor_or_guest)
        if guest_id:
            return None, guest_id
        return self._user_id(actor_or_guest, required=False), None

    def _is_feedback_author(self, actor_or_guest: Any, row: dict) -> bool:
        user_id, guest_id = self._feedback_author_key(actor_or_guest)
        if guest_id:
            return row.get("author_guest_id") == guest_id
        return bool(user_id) and row.get("author_user_id") == user_id

    @staticmethod
    def _display_name(user_id: str) -> str:
        """The author's name as it stands now, frozen onto the row. Never the
        raw id (a reader-host list is read by link holders), and never a
        failure: a lookup hiccup labels the row "a reader" rather than losing
        the feedback."""
        try:
            from src.repositories import users_repo

            row = users_repo().get_by_id(user_id) or {}
        except Exception:  # noqa: BLE001 — a label must never fail a submit
            log.warning("feedback: author name lookup failed for user=%s", user_id)
            row = {}
        return str(row.get("name") or row.get("email") or "a reader")[:200]

    @staticmethod
    def _check_feedback_body(body: Any) -> str:
        if not isinstance(body, str) or not body.strip():
            raise InvalidContent("the feedback body must be non-empty Markdown text")
        if len(body.encode("utf-8")) > MAX_FEEDBACK_BYTES:
            raise TooLarge(
                f"the feedback body is over {MAX_FEEDBACK_BYTES // 1024} KB",
                hint="consolidate it, or split it into two feedbacks",
            )
        if "\x00" in body:
            raise InvalidContent("the feedback body must not contain NUL characters")
        return body

    @staticmethod
    def _check_feedback_title(title: Any) -> str | None:
        if title is None:
            return None
        if not isinstance(title, str):
            raise InvalidContent("the title must be text")
        clean = " ".join(title.split())
        if not clean:
            return None
        if len(clean) > MAX_FEEDBACK_TITLE_CHARS:
            raise InvalidContent(f"the title is over {MAX_FEEDBACK_TITLE_CHARS} characters")
        return clean

    # ------------------------------------------------------------------
    # guests
    # ------------------------------------------------------------------
    def create_invitation(self, *, actor: Any, publication_id: str, name: str, may_propose: bool = True) -> dict:
        """Mint a guest invitation. The secret is returned ONCE and stored
        only as an argon2 hash — there is no second chance to read it."""
        publication = self._require(publication_id)
        self._refuse_if_trashed(publication)
        if self.config.get("external_access") == "deny":
            raise ExternalAccessDenied("guest invitations are disabled on this instance")
        if not isinstance(name, str) or not name.strip():
            raise InvalidContent("an invitation needs a name")
        if len(name) > MAX_INVITATION_NAME_CHARS:
            raise InvalidContent(f"the invitation name is over {MAX_INVITATION_NAME_CHARS} characters")
        cap = self.limits["max_invitations_per_publication"]
        if len([i for i in self.repo.invitations_for(publication_id) if self._invitation_open(i)]) >= cap:
            raise QuotaExceeded(
                f"this publication already has {cap} open invitations", hint="revoke one you no longer need"
            )
        secret = new_guest_secret()
        # `or DEFAULT` would quietly turn a configured 0 into 90 days — a
        # silent 90-day guest link where the operator asked for none.
        configured_ttl = self.config.get("invitation_ttl_days")
        ttl_days = DEFAULT_INVITATION_TTL_DAYS if configured_ttl is None else max(0, int(configured_ttl))
        row = self.repo.create_invitation(
            publication_id,
            name=name.strip(),
            secret_hash=hash_secret(secret),
            created_by=self._user_id(actor),
            expires_at=datetime.now(UTC) + timedelta(days=ttl_days),
            may_propose=bool(may_propose),
        )
        invitation = self._public_invitation(row)
        invitation["secret"] = secret
        review_url = self.reader_urls(publication).get("review_url")
        if review_url:
            invitation["guest_url"] = f"{review_url}#invite={row['id']}.{secret}"
        return invitation

    def update_invitation(self, *, actor: Any, publication_id: str, invitation_id: str, may_propose: bool) -> dict:
        self._require(publication_id)
        row = self.repo.update_invitation(publication_id, invitation_id, may_propose=bool(may_propose))
        if row is None:
            raise NotFound("no such invitation")
        return self._public_invitation(row)

    def revoke_invitation(self, *, actor: Any, publication_id: str, invitation_id: str) -> None:
        self._require(publication_id)
        if not self.repo.revoke_invitation(publication_id, invitation_id):
            raise NotFound("no such open invitation")

    def resolve_guest(self, publication_id: str, invitation_id: str, secret: str) -> dict | None:
        """Identify a guest, or ``None`` for ANY reason it does not hold.

        One negative answer for unknown / revoked / expired / wrong-secret:
        the caller is about to serve or refuse a document, and telling a link
        holder WHICH of those it was is free reconnaissance.
        """
        invitation = self.repo.get_invitation(publication_id, invitation_id)
        if invitation is None or not self._invitation_open(invitation):
            return None
        if not verify_secret(invitation.get("secret_hash") or "", secret):
            return None
        self.repo.touch_invitation(invitation_id)
        return self._public_invitation(invitation)

    def resolve_guest_session(self, publication_id: str, invitation_id: str) -> dict | None:
        """The guest behind a reader-host guest cookie, or ``None``.

        No secret here: the cookie is the signed proof that this browser
        presented it once (``POST /p/{share_id}/guest/session``). What is
        re-checked on every request is that the invitation is still open.
        """
        invitation = self._guest_invitation(publication_id, invitation_id)
        if invitation is None:
            return None
        return self._public_invitation(invitation)

    def _guest_invitation(self, publication_id: str, guest_id: str) -> dict | None:
        """The still-open invitation behind a ``service_actor`` guest id.

        ``guest_id`` is the invitation's own id (``ReaderContext.service_actor``
        sets it from the ``resolve_guest`` result), so no secret is involved —
        this only re-checks that the invitation is still open, the same way
        every other guest write re-derives authority rather than trusting a
        cached flag.
        """
        invitation = self.repo.get_invitation(publication_id, guest_id)
        if invitation is None or not self._invitation_open(invitation):
            return None
        return invitation

    # ------------------------------------------------------------------
    # reads
    # ------------------------------------------------------------------
    def read_html(self, publication_id: str, number: int | None = None) -> Iterator[bytes]:
        """Stream one version's built HTML. ``number=None`` means the head.

        The version row is resolved EAGERLY (so a bad id is a clean
        :class:`~src.artifacts.errors.NotFound` before any response
        starts) and the bytes lazily. A blob that has gone missing surfaces
        as ``KeyError`` from the iterator — mid-stream by then, which is why
        the reconcile job reports ``publication.blob_missing`` rather than
        leaving it to be discovered by a reader.
        """
        version = self._require_version(publication_id, number, servable=True)
        return self.store.iter_bytes(version["html_key"], STREAM_CHUNK_BYTES)

    def read_html_text(self, publication_id: str, number: int | None = None) -> str:
        """The built HTML as text — used for diffs, exports and anchor checks."""
        try:
            chunks = list(self.read_html(publication_id, number))
        except KeyError as exc:
            raise NotFound("the stored document is missing from the object store") from exc
        return b"".join(chunks).decode("utf-8", "replace")

    def read_source(self, publication_id: str, number: int | None = None) -> tuple[str, str] | None:
        """``(content_type, text)`` of the retained source, or ``None``.

        HTML published without a ``markdown_source`` has no separate source
        object — the built document IS the source, so that is what comes
        back, as ``text/html``.
        """
        version = self._require_version(publication_id, number, servable=True)
        if version.get("source_key"):
            data = self.store.get_bytes(version["source_key"])
            if data is not None:
                return "text/markdown; charset=utf-8", data.decode("utf-8", "replace")
        if version["source_type"] == "html":
            return "text/html; charset=utf-8", self.read_html_text(publication_id, version["number"])
        return None

    def presign_download(self, publication_id: str, number: int | None = None, *, kind: str = "raw") -> str:
        """A short-lived attachment URL. Never used for inline HTML (spec §6)."""
        if kind not in ("raw", "source"):
            raise InvalidContent("kind must be raw or source")
        version = self._require_version(publication_id, number, servable=True)
        key = version["html_key"] if kind == "raw" else version.get("source_key")
        if not key:
            raise NotFound("this version has no retained source")
        return self.store.presign_get(key, PRESIGN_TTL_SECONDS)

    def diff(self, publication_id: str, a: int, b: int, fmt: str = "unified") -> tuple[str, str]:
        """``(content_type, body)`` diffing v``a`` (older) against v``b``."""
        if fmt not in DIFF_FORMATS:
            raise InvalidContent(f"diff format must be one of {', '.join(sorted(DIFF_FORMATS))}")
        try:
            return compute_diff(
                self._version_text(publication_id, a),
                self._version_text(publication_id, b),
                fmt,
                self.limits["diff_max_bytes"],
            )
        except DiffError as exc:
            raise TooLarge(
                str(exc), hint="diff the Markdown sources, or raise publications.limits.diff_max_bytes"
            ) from exc

    def export_markdown(
        self, publication_id: str, number: int | None = None, *, client_key: str | None = None
    ) -> tuple[str, str, str, str]:
        """``(filename, content_type, body, kind)`` — the author's own
        Markdown verbatim when we kept it, else a conversion (spec §9).

        ``client_key`` charges the per-publication-per-client hourly export
        counter; the service cannot know who "the client" is, so the route
        that does passes it in.
        """
        version = self._require_version(publication_id, number, servable=True)
        if client_key:
            with self.repo.engine.begin() as conn:
                used = self.repo.bump_counter(conn, "exports", f"{publication_id}:{client_key}", _utc_hour())
                if used > self.limits["max_exports_per_hour"]:
                    raise QuotaExceeded(
                        f"hourly export limit ({self.limits['max_exports_per_hour']}) reached for this publication"
                    )
        return head_source(
            title=version["title"],
            html=self.read_html_text(publication_id, version["number"]),
            markdown_source=self._source_markdown(version),
        )

    def reader_urls(self, publication: dict) -> dict:
        """The five reader-host URLs for one publication.

        Empty when ``publications.host`` is unset: a URL built on a blank
        host would be a broken link that looks like a working one, and the
        startup guard already refuses that configuration when the feature is
        enabled.
        """
        host = (self.config.get("host") or "").strip()
        if not host or not publication.get("share_id"):
            return {}
        base = f"https://{host}/p/{publication['share_id']}"
        return {
            "url": base,
            "raw_url": f"{base}/raw",
            "meta_url": f"{base}/meta",
            "versions_url": f"{base}/versions",
            "review_url": f"{base}/review",
        }

    # ------------------------------------------------------------------
    # readership (wave 2 Task 5, spec §3)
    # ------------------------------------------------------------------

    def record_read(
        self,
        *,
        publication_id: str,
        version_number: int,
        user_id: str | None = None,
        guest_id: str | None = None,
        anonymous: bool = False,
        source: str = "page",
    ) -> bool:
        """Record one read, when the artifact opted in.

        A no-op (returns ``False``) when ``readership_enabled`` is off — the
        feature is off by default (spec §3), and a reader route that calls
        this unconditionally must stay silent rather than branch on the
        setting itself. Best-effort: a repository failure here must never
        fail the document response it's riding on.
        """
        publication = self.repo.get(publication_id)
        if publication is None or not publication.get("readership_enabled"):
            return False
        try:
            recorded = self.reads.record(
                publication_id=publication_id,
                version_number=version_number,
                user_id=user_id,
                guest_id=guest_id,
                anonymous=anonymous,
                source=source,
                window_s=READ_WINDOW_SECONDS,
            )
        except Exception:
            log.exception("record_read failed for publication=%s", publication_id)
            return False
        if recorded:
            self.notify_changed(publication_id, "read")
        return recorded

    def reads_summary(self, publication_id: str) -> dict:
        """``{summary, recent, readers}`` for the manage-only Access analytics panel.

        ``readers`` is one named row per reader (see :meth:`_named_readers`);
        ``recent`` stays the raw per-window list scripts already consume.
        """
        self._require(publication_id)
        limit = int(self.limits.get("max_reads_listed", 200) or 200)
        return {
            "summary": self.reads.summary(publication_id),
            "recent": self.reads.list(publication_id, limit=limit),
            "readers": self._named_readers(publication_id, self.reads.readers(publication_id, limit=limit)),
        }

    def _named_readers(self, publication_id: str, rows: list[dict]) -> list[dict]:
        """Put a person on each reader row: a user's name and email, a
        guest's invitation name, "Anonymous" for a public-link visitor. A
        user who no longer exists keeps their id as the name rather than
        turning into a blank row."""
        from src.repositories import users_repo

        guest_names = {str(i["id"]): i.get("name") for i in self.repo.invitations_for(publication_id)}
        users = users_repo()
        user_cache: dict[str, dict | None] = {}
        named = []
        for row in rows:
            entry = dict(row)
            if row.get("anonymous"):
                entry.update(kind="anonymous", name="Anonymous", email=None)
            elif row.get("user_id"):
                uid = str(row["user_id"])
                if uid not in user_cache:
                    user_cache[uid] = users.get_by_id(uid)
                user = user_cache[uid] or {}
                entry.update(kind="user", name=user.get("name") or user.get("email") or uid, email=user.get("email"))
            else:
                gid = str(row.get("guest_id") or "")
                entry.update(kind="guest", name=guest_names.get(gid) or "Guest", email=None)
            named.append(entry)
        return named

    # ------------------------------------------------------------------
    # change webhooks (wave 2 Task 5, spec §3)
    # ------------------------------------------------------------------

    def create_webhook(self, *, actor: Any, publication_id: str, url: str, events: list[str]) -> dict:
        """Register one change webhook. Returns ``secret`` — shown here and
        never again.

        ``secret`` IS the signing key: every delivery carries
        ``x-agnes-signature: sha256=<hex HMAC-SHA256(secret, raw body)>``, so a
        receiver verifies with the standard recipe and nothing else. It is
        stored (``signing_key``) because signing needs it — like
        ``agent_webhooks.secret`` — and :func:`public_webhook` strips it from
        every row that leaves the service.
        """
        self._require(publication_id)
        if not isinstance(url, str) or not url.strip():
            raise InvalidContent("url must be a non-empty string")
        if not events or not isinstance(events, list) or any(e not in WEBHOOK_EVENTS for e in events):
            raise InvalidContent(f"events must be a non-empty subset of {', '.join(WEBHOOK_EVENTS)}")
        try:
            validate_and_resolve = self._webhook_url_validator()
            validate_and_resolve(url)
        except ValueError as exc:
            raise InvalidContent(f"webhook url refused: {exc}") from None
        cap = int(self.limits.get("max_webhooks_per_publication", 5) or 5)
        if len(self.webhooks.list(publication_id)) >= cap:
            raise QuotaExceeded(f"this artifact already has {cap} webhooks", hint="delete one you no longer need")
        secret = new_signing_key()
        row = self.webhooks.create(
            publication_id,
            url=url.strip(),
            signing_key=secret,
            events=list(dict.fromkeys(events)),
            created_by=self._user_id(actor),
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

    def list_webhooks(self, publication_id: str) -> list[dict]:
        self._require(publication_id)
        return [public_webhook(row) for row in self.webhooks.list(publication_id)]

    def delete_webhook(self, *, publication_id: str, webhook_id: str) -> None:
        self._require(publication_id)
        if not self.webhooks.delete(publication_id, webhook_id):
            raise NotFound("no such webhook")

    @staticmethod
    def _webhook_sender():
        from app.chat.webhook_delivery import post_signed_once

        return post_signed_once

    def send_test_webhook(self, *, publication_id: str, webhook_id: str) -> dict:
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
        self._require(publication_id)
        webhook = next((w for w in self.webhooks.list(publication_id) if w.get("id") == webhook_id), None)
        if webhook is None:
            raise NotFound("no such webhook")
        publication = self.repo.get(publication_id)
        body = {
            "event": "artifact.changed",
            "artifact_id": publication_id,
            "url": self.reader_urls(publication).get("url") if publication else None,
            "kinds": ["test"],
            "ts": datetime.now(UTC).isoformat(),
            "event_id": prefixed("evt"),
        }
        send = self._webhook_sender()
        started = time.monotonic()
        status_code: int | None = None
        error: str | None = None
        try:
            status_code = int(send(webhook["url"], webhook["signing_key"], body))
        except ValueError as exc:
            error = f"webhook url refused: {exc}"
        except Exception as exc:  # noqa: BLE001 — the receiver failing IS the answer, never a 500
            error = str(exc) or type(exc).__name__
        duration_ms = int((time.monotonic() - started) * 1000)
        ok = status_code is not None and 200 <= status_code < 300
        if status_code is not None and not ok:
            error = f"the receiver answered HTTP {status_code}"
        return {"status_code": status_code, "ok": ok, "error": error, "duration_ms": duration_ms}

    def send_test_url(self, *, actor: Any, publication_id: str, url: str) -> dict:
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
        publication = self._require(publication_id)
        if not isinstance(url, str) or not url.strip():
            raise InvalidContent("url must be a non-empty string")
        url = url.strip()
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
            "artifact_id": publication_id,
            "url": self.reader_urls(publication).get("url"),
            "kinds": ["test"],
            "ts": datetime.now(UTC).isoformat(),
            "event_id": prefixed("evt"),
        }
        key = new_signing_key()  # throwaway: nobody will ever verify with it
        started = time.monotonic()
        status_code: int | None = None
        error: str | None = None
        try:
            status_code = int(self._webhook_sender()(url, key, body))
        except ValueError as exc:
            error = f"webhook url refused: {exc}"
        except Exception as exc:  # noqa: BLE001 — the receiver failing IS the answer, never a 500
            error = str(exc) or type(exc).__name__
        ok = status_code is not None and 200 <= status_code < 300
        if status_code is not None and not ok:
            error = f"the receiver answered HTTP {status_code}"
        return {
            "status_code": status_code,
            "ok": ok,
            "error": error,
            "duration_ms": int((time.monotonic() - started) * 1000),
        }

    def notify_changed(self, publication_id: str, kind: str) -> None:
        """Fan out one ``artifact.changed`` notification to every active
        webhook subscribed to ``kind`` (spec §3).

        Best-effort at every step, same discipline as
        ``app.chat.webhook_delivery.enqueue_job_event_webhooks``: this is
        called from the tail of a write that has already succeeded (a
        version submit, a promote, a comment, a recorded read), and a
        notification-fan-out hiccup must never undo or fail that write.
        """
        if kind not in WEBHOOK_EVENTS:
            return
        self._fan_out_watches(publication_id, kind)
        try:
            webhooks = [
                w for w in self.webhooks.list(publication_id) if w.get("active") and kind in (w.get("events") or [])
            ]
        except Exception:
            log.exception("notify_changed: listing webhooks failed for publication=%s", publication_id)
            return
        if not webhooks:
            return
        publication = self.repo.get(publication_id)
        url = self.reader_urls(publication).get("url") if publication else None
        ts = datetime.now(UTC).isoformat()
        from src.repositories import jobs_repo

        jobs = jobs_repo()
        for webhook in webhooks:
            body = {
                "event": "artifact.changed",
                "artifact_id": publication_id,
                "url": url,
                "kinds": [kind],
                "ts": ts,
                "event_id": prefixed("evt"),
            }
            try:
                jobs.enqueue("artifact-webhook-deliver", {"webhook_id": webhook["id"], "body": body})
            except Exception:
                log.exception("notify_changed: failed to enqueue delivery for webhook=%s", webhook.get("id"))

    # ------------------------------------------------------------------
    # readers' watches (a watch routes one artifact into one of the
    # reader's own channels — see src/artifacts/watches.py)
    # ------------------------------------------------------------------

    def create_watch(
        self, *, actor: Any, publication_id: str, channel: str | None, events: list[str] | None = None
    ) -> dict:
        """Watch this artifact through one of the caller's channels.

        Anyone who may READ the artifact may watch it — the same gate the
        detail page uses. The channel must be the caller's own (by id or
        name); ``None`` means their default channel (``409
        no_default_channel`` when they have none — the artifacts list then
        asks which to use). One watch per (artifact, channel); ``events``
        defaults to new versions. Feedback, proposals and reads are private
        to the owner and managers, so only they may ask for them.
        """
        import sqlalchemy as sa

        from src.artifacts.watches import check_events, may_manage

        publication = self._require(publication_id)
        level = self._level(actor, publication)
        if level is None:
            raise NotFound("no such artifact")
        self._refuse_if_trashed(publication)
        user_id = self._user_id(actor)
        assert user_id is not None  # required=True raises instead
        if channel is None:
            chosen = self.watches.default_channel(user_id)
            if chosen is None:
                raise PublicationError(
                    "no_default_channel",
                    409,
                    "you have no default watch channel yet",
                    hint="pick or create a channel for this first watch",
                )
        else:
            chosen = self.watches.find_channel(user_id, channel) if isinstance(channel, str) and channel else None
        if chosen is None:
            raise NotFound("no such watch channel", hint="create one first with 'agnes artifact channel add'")
        wanted = check_events(events, manager=may_manage(level))
        try:
            row = self.watches.create_watch(publication_id, user_id, channel_id=chosen["id"], events=wanted)
        except sa.exc.IntegrityError:
            raise PublicationError(
                "watch_exists",
                409,
                f"you already watch this artifact through '{chosen['name']}'",
                hint="remove that watch first to change its events",
            ) from None
        return {**row, "channel_name": chosen["name"], "target_kind": chosen["target_kind"]}

    def list_watches(self, *, actor: Any, publication_id: str) -> list[dict]:
        """The caller's OWN watches on this artifact — an owner or manager
        never sees who watches their artifact or how."""
        self._require(publication_id)
        user_id = self._user_id(actor)
        assert user_id is not None
        return self.watches.list_watches_for_user(user_id, publication_id=publication_id)

    def list_all_watches(self, publication_id: str) -> list[dict]:
        """Every user's watches on this artifact — an admin's support view
        only; the route enforces that."""
        self._require(publication_id)
        return self.watches.list_watches_for_publication(publication_id)

    def delete_watch(self, *, actor: Any, publication_id: str, watch_id: str) -> None:
        self._require(publication_id)
        user_id = self._user_id(actor)
        assert user_id is not None
        row = self.watches.get_watch(watch_id)
        if row is None or row.get("publication_id") != publication_id or row.get("user_id") != user_id:
            raise NotFound("no such watch")
        self.watches.delete_watch(watch_id, user_id=user_id)

    def _fan_out_watches(self, publication_id: str, kind: str) -> None:
        """Queue this change into every reader channel watching it — as
        best-effort as the owner-webhook fan-out beside it."""
        try:
            publication = self.repo.get(publication_id)
            if publication is None:
                return
            from src.artifacts.watches import fan_out

            fan_out(publication, kind, repo=self.watches)
        except Exception:
            log.exception("notify_changed: watch fan-out failed for publication=%s", publication_id)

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
    def _require(self, publication_id: str) -> dict:
        publication = self.repo.get(publication_id)
        if publication is None:
            raise NotFound("no such publication")
        return publication

    def _require_version(self, publication_id: str, number: int | None, *, servable: bool = False) -> dict:
        if number is None:
            publication = self._require(publication_id)
            number = publication.get("head_version")
            if number is None:
                raise NotFound("this publication has no live version")
        version = self.repo.get_version(publication_id, int(number))
        if version is None:
            raise NotFound(f"no such version: v{number}")
        if servable and version["state"] == "reserved":
            # An upload still in flight (or one that never landed): the row
            # exists to hold its number, the blob may not exist at all.
            raise NotFound(f"v{number} is not published")
        return version

    def _require_thread(self, publication_id: str, thread_id: str) -> dict:
        thread = self.comments.get_thread(thread_id)
        if thread is None or thread["publication_id"] != publication_id:
            raise NotFound("no such comment thread")
        return thread

    def _delete_version_rows(self, publication_id: str, number: int, *, recompute_head: bool) -> None:
        """Delete one version and queue its blobs, in one transaction."""
        with self.repo.engine.begin() as conn:
            row = self.repo.delete_version(conn, publication_id, number)
            keys = [k for k in (row.get("html_key"), row.get("source_key"), row.get("queries_key")) if k]
            self.repo.enqueue_blob_deletions(conn, publication_id, keys)
            if recompute_head:
                self.repo.recompute_head(conn, publication_id)

    def _version_text(self, publication_id: str, number: int) -> VersionText:
        version = self._require_version(publication_id, number, servable=True)
        return VersionText(
            number=version["number"],
            html=self.read_html_text(publication_id, version["number"]),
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
            raise PublicationError(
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

    def _charge_comment(self, publication_id: str, actor_or_guest: Any) -> None:
        """Charge the hourly comment counter.

        Its own transaction, because a comment has no reserve phase to ride
        along in: the insert that follows is a single statement in the
        comments repository. A failed insert therefore leaves the slot spent,
        which is the safe direction for a rate limit.
        """
        with self.repo.engine.begin() as conn:
            used = self.repo.bump_counter(
                conn, "comments", f"{publication_id}:{self._actor_key(actor_or_guest)}", _utc_hour()
            )
            if used > self.limits["max_comments_per_hour"]:
                raise QuotaExceeded(
                    f"hourly comment limit ({self.limits['max_comments_per_hour']}) reached for this publication"
                )

    def _require_comment_authority(self, actor_or_guest: Any, publication: dict) -> None:
        from app.artifacts.access import may_comment

        guest_id = self._guest_id(actor_or_guest)
        level = None if guest_id else self._level(actor_or_guest, publication)
        if not may_comment(level, publication, is_guest=bool(guest_id)):
            raise InsufficientLevel("commenting is not open to you on this publication")

    def _require_thread_authority(self, actor_or_guest: Any, publication: dict, thread: dict) -> None:
        from app.artifacts.access import at_least

        guest_id = self._guest_id(actor_or_guest)
        if guest_id:
            if thread.get("author_guest_id") != guest_id:
                raise InsufficientLevel("a guest may only resolve or delete their own thread")
            return
        if at_least(self._level(actor_or_guest, publication), "manage"):
            return
        author = thread.get("author_user_id")
        if author and author == self._user_id(actor_or_guest, required=False):
            return
        raise InsufficientLevel("only the thread's author or a manager may do this")

    def _level(self, actor: Any, publication: dict) -> str | None:
        """The caller's effective level on this publication.

        An ``actor`` dict may carry a pre-computed ``level``: every write
        route has already resolved it in ``require_publication_level``, and
        re-deriving it here would mean a second round of group and grant
        lookups per request.
        """
        from app.artifacts.access import effective_level

        if isinstance(actor, dict):
            if actor.get("level"):
                return str(actor["level"])
            user_id = actor.get("id") or actor.get("user_id")
            if not user_id:
                return None  # a guest-only actor has no instance level at all
            return effective_level({**actor, "id": user_id}, publication)
        return effective_level(actor, publication)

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

    def _guest_id(self, actor: Any) -> str | None:
        if isinstance(actor, dict):
            guest_id = actor.get("guest_id")
            return str(guest_id) if guest_id else None
        return None

    def _actor_key(self, actor: Any) -> str:
        """The counter key half that identifies WHO is spending the quota."""
        return self._user_id(actor, required=False) or self._guest_id(actor) or self._agent_id(actor) or "anonymous"

    def _decorated(self, publication: dict) -> dict:
        return {**self._public(publication), **self.reader_urls(publication)}

    @staticmethod
    def _public(publication: dict) -> dict:
        """The publication row without its password hash.

        Every method that returns a publication goes through here: the row
        travels straight into a JSON response on four surfaces, and a hash
        that leaves the process once is a hash an offline cracker has.
        """
        row = dict(publication)
        row["password_active"] = password_active(row)
        row["has_password"] = bool(row.pop("password_hash", None))
        return row

    @staticmethod
    def _public_invitation(row: dict) -> dict:
        invitation = dict(row)
        invitation.pop("secret_hash", None)
        return invitation

    @staticmethod
    def _invitation_open(invitation: dict) -> bool:
        if invitation.get("revoked_at") is not None:
            return False
        expires_at = _aware(invitation.get("expires_at"))
        return expires_at is None or expires_at > datetime.now(UTC)

    def _password_hash(self, password: str | None) -> str | None:
        if password is None:
            return None
        if not isinstance(password, str) or not password.strip():
            # Refused rather than treated as "clear it": an empty string
            # arriving from a form is a mistake, and silently un-protecting a
            # document is not the forgiving interpretation of it.
            raise InvalidContent("the password must not be empty", hint="send null to remove the password")
        return hash_secret(password)

    def _check_visibility(self, visibility: str) -> None:
        _one_of("visibility", visibility, PUBLICATION_VISIBILITIES)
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

    def _check_base_version(self, publication_id: str, base_version: int | None) -> int:
        """``base_version`` is required on a submit and must name a real version.

        It is what makes a proposal's "outdated" flag meaningful, and a
        proposal that claims to be based on nothing cannot be reviewed.
        """
        if base_version is None:
            raise InvalidContent("base_version is required", hint="send the version number you started from")
        self._require_version(publication_id, int(base_version), servable=True)
        return int(base_version)

    def _require_design_system(self, ref: str | None) -> None:
        """Validate design-system provenance at submit time, once.

        Checked here and never again (spec §9): the ref is provenance, so a
        design system that is later deleted leaves the string in place rather
        than rewriting history or breaking the version that used it.
        """
        if ref is None:
            return
        if not isinstance(ref, str) or not (match := _DS_REF_RE.match(ref.strip())):
            raise DesignSystemInvalid(f"{ref!r} is not a '<design-system>@<version>' reference")
        design_system = self.design_systems.get(match.group("ref"))
        if design_system is None:
            raise DesignSystemInvalid(f"no such design system: {match.group('ref')}")
        if self.design_systems.get_version(design_system["id"], int(match.group("number"))) is None:
            raise DesignSystemInvalid(f"{ref} has no version {match.group('number')}")

    @staticmethod
    def _refuse_if_finalized(publication: dict) -> None:
        if publication["status"] == "final":
            raise Finalized(
                "this publication is final: versions, comments and content are frozen",
                hint="set status back to draft to reopen it",
            )

    @staticmethod
    def _refuse_if_trashed(publication: dict) -> None:
        if publication["status"] == "trashed":
            raise InvalidState("this publication is in the bin", hint="restore it first")


def service() -> PublicationsService:
    """Build the service from the instance's configuration and repositories.

    Not cached: ``publications_limits()`` and ``publications_config()`` are
    editable in ``/admin/server-config``, and a service pinned at import time
    would keep serving yesterday's limits. The object store underneath IS
    cached, so this stays cheap enough to call per request.
    """
    from app.instance_config import publications_config, publications_limits
    from src.artifacts.store import publications_object_store
    from src.repositories import design_systems_repo, publication_comments_repo, publications_repo

    return PublicationsService(
        repo=publications_repo(),
        comments_repo=publication_comments_repo(),
        store=publications_object_store(),
        limits=publications_limits(),
        config=publications_config(),
        design_systems_repo=design_systems_repo(),
    )


__all__ = ["PublicationError", "PublicationsService", "service"]
