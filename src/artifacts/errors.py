"""The typed failures :mod:`src.artifacts.service` raises.

One exception type carrying (code, HTTP status, message, hint), plus a thin
subclass per code. The status lives HERE, next to the code, rather than in
each router's ``except`` block: the same failure is raised by the main-origin
API, the reader host, the CLI and the MCP tools, and a "finalized" that is a
``409`` in one surface and a ``400`` in another is an API bug nobody notices
until a client branches on it.

The ``code`` is part of the public contract (clients branch on
``body["error"]``), so it is stable and lowercase-snake; the ``message`` is
prose for a human and free to change. ``hint`` is the "what to do next" line
the command-UX standard asks for on a dead end.
"""

from __future__ import annotations

from typing import Any


class ArtifactError(Exception):
    """An artifact operation refused, with the code a router emits.

    Raised directly for a one-off (``ArtifactError("weird", 400, "...")``)
    and through the subclasses below for the cataloged codes.
    """

    def __init__(
        self, code: str, status: int, message: str, hint: str | None = None, extra: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message
        self.hint = hint
        # Structured detail a client acts on (e.g. the groups an
        # ``audience_exceeded`` names) — merged into the body, never over
        # ``error``/``message``/``hint``.
        self.extra = dict(extra or {})

    def as_dict(self) -> dict[str, Any]:
        """The response body — ``error`` is the key every Agnes surface uses."""
        body: dict[str, Any] = {**self.extra, "error": self.code, "message": self.message}
        if self.hint:
            body["hint"] = self.hint
        return body

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"{type(self).__name__}(code={self.code!r}, status={self.status}, message={self.message!r})"


class CertifiedLockRefused(ArtifactError):
    pass


class _Coded(ArtifactError):
    """Base for the fixed (code, status) pairs: ``Finalized("...")``."""

    CODE = "artifact_error"
    STATUS = 400

    def __init__(self, message: str, hint: str | None = None) -> None:
        super().__init__(self.CODE, self.STATUS, message, hint)


class NotFound(_Coded):
    """No such artifact, version or comment thread.

    Also the answer when the caller may not see it at all — existence
    non-leak, the same rule as ``app/api/sharing.py``.
    """

    CODE = "not_found"
    STATUS = 404


class StoreUnavailable(_Coded):
    CODE = "storage_unavailable"
    STATUS = 503


class Finalized(_Coded):
    CODE = "finalized"
    STATUS = 409


class StatusDisabled(_Coded):
    CODE = "artifact_status_disabled"
    STATUS = 409


class RetentionFull(_Coded):
    """The version cap (``max_live_versions``) is reached.

    Never an eviction: the write is refused and the owner chooses what goes
    (spec §4). Silently deleting somebody's version to make room for a new
    one is the one behaviour retention must not have.
    """

    CODE = "retention_full"
    STATUS = 409


class QuotaExceeded(_Coded):
    """A counter bucket (versions/day, comments/hour, …) is spent."""

    CODE = "quota_exceeded"
    STATUS = 429


class TooLarge(_Coded):
    """Built HTML over ``max_html_bytes``, or a diff side over ``diff_max_bytes``."""

    CODE = "too_large"
    STATUS = 413


class AnchorNotFound(_Coded):
    """The comment's quote does not occur in the version it anchors to (spec §8.4)."""

    CODE = "anchor_not_found"
    STATUS = 422


class InvalidState(_Coded):
    """The row is not in a state this operation can act on (trashed, wrong version state)."""

    CODE = "invalid_state"
    STATUS = 409


class ExternalAccessDenied(_Coded):
    """``artifacts.external_access: deny`` — no public links."""

    CODE = "external_access_denied"
    STATUS = 403


class PasswordRequired(_Coded):
    """A password-locked artifact, and the caller sent no unlock proof."""

    CODE = "password_required"
    STATUS = 401


class PasswordWrong(_Coded):
    """The supplied password does not match."""

    CODE = "password_wrong"
    STATUS = 403


class PasswordRequiresPublicLink(_Coded):
    """A password was set on an artifact that is not behind a public link.

    Signed-in access is already decided by sharing; a password only ever
    guards the one surface nobody signs in to — the public link.
    """

    CODE = "password_requires_public_link"
    STATUS = 409


class DesignSystemInvalid(_Coded):
    """``design_system_ref`` is malformed, or names a system/version that is gone."""

    CODE = "design_system_invalid"
    STATUS = 422


class DesignSystemConflict(_Coded):
    CODE = "design_system_conflict"
    STATUS = 409


class DesignSystemUnavailable(_Coded):
    CODE = "design_system_unavailable"
    STATUS = 409


class UnknownAsset(_Coded):
    CODE = "unknown_asset"
    STATUS = 422


class ContentSystemInvalid(_Coded):
    CODE = "content_system_invalid"
    STATUS = 422


class ContentSystemUnavailable(_Coded):
    CODE = "content_system_unavailable"
    STATUS = 409


class WritingStyleInvalid(_Coded):
    CODE = "writing_style_invalid"
    STATUS = 422


class WritingStyleUnavailable(_Coded):
    CODE = "writing_style_unavailable"
    STATUS = 409


class InvalidContent(_Coded):
    """The submitted content or settings patch is not something we can act on.

    Additive to the spec's list, for the two 400s the service raises inline:
    neither-html-nor-markdown input, and an unknown settings field.
    """

    CODE = "invalid_content"
    STATUS = 400


class BuildFailed(_Coded):
    """The content pipeline could not build a document out of the input.

    Additive: ``src.artifacts.builder.BuildError`` documents itself as a
    ``422``, and a build that fails on well-formed JSON is a content problem
    rather than a malformed request — hence its own code at that status.
    """

    CODE = "build_failed"
    STATUS = 422


class StorageFailed(_Coded):
    """The object store refused the upload; nothing was published.

    ``503``, not ``500``: the metadata transaction rolled back or was undone,
    so the exact same request is safe to retry.
    """

    CODE = "storage_failed"
    STATUS = 503


class QueriesUnavailable(_Coded):
    """The base version's ``queries.json`` exists on record but could not be
    read from the object store, so the bundle a submit without ``queries``
    would carry forward is unknown; nothing was published.

    ``503``, not "no bundle": treating a failed read as an absence would
    publish a version WITHOUT the queries — a loss the store recovering
    later cannot undo. The same request is safe to retry, or the caller
    sends a bundle with the version.
    """

    CODE = "queries_unavailable"
    STATUS = 503


class BaseNotHead(_Coded):
    """``require_head`` refused a publish whose ``base_version`` is no longer
    the latest version — someone published in between. ``head_version`` in
    the body names the version to re-read and re-apply the edit on.

    Opt-in only: a non-head base is legitimate elsewhere (republishing an
    older version, a deliberate branch), so ``submit_version`` keeps
    accepting it unless the caller asked for the check.
    """

    CODE = "base_not_head"
    STATUS = 409

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class StaleRevision(_Coded):
    CODE = "stale_revision"
    STATUS = 409

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class PublishInProgress(_Coded):
    CODE = "publish_in_progress"
    STATUS = 409


class DocumentPublishing(_Coded):
    CODE = "document_publishing"
    STATUS = 409


class WorkingCopyNotFound(_Coded):
    CODE = "working_copy_not_found"
    STATUS = 404


class WorkingCopyLimit(_Coded):
    CODE = "working_copy_limit"
    STATUS = 409


class EditorDisabled(_Coded):
    CODE = "artifact_web_editor_disabled"
    STATUS = 404


class AssistantNotConfigured(_Coded):
    CODE = "llm_not_configured"
    STATUS = 409


class AssistInProgress(_Coded):
    CODE = "assist_in_progress"
    STATUS = 409


class AssistHistoryInvalid(_Coded):
    CODE = "assist_history_invalid"
    STATUS = 400


class AssistDailyLimit(_Coded):
    CODE = "daily_limit"
    STATUS = 429

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class ProposalRejected(_Coded):
    CODE = "proposal_rejected"
    STATUS = 422

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class AssistFailed(_Coded):
    CODE = "llm_failed"
    STATUS = 502

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class NotMarkdownSource(_Coded):
    CODE = "source_not_markdown"
    STATUS = 409

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class ModeMismatch(_Coded):
    CODE = "mode_mismatch"
    STATUS = 422


class KindMismatch(_Coded):
    CODE = "kind_mismatch"
    STATUS = 409


class UnsupportedKind(_Coded):
    CODE = "unsupported_kind"
    STATUS = 409


class NoSource(_Coded):
    CODE = "no_source"
    STATUS = 404


class NoWorkbook(_Coded):
    CODE = "no_workbook"
    STATUS = 404


class SheetStaleRevision(InvalidState):
    CODE = "stale_revision"
    STATUS = 409

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class EngineVersionMismatch(_Coded):
    CODE = "engine_version_mismatch"
    STATUS = 409

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class NoDraft(_Coded):
    CODE = "no_draft"
    STATUS = 404


class SheetsDisabled(NotFound):
    CODE = "artifact_sheets_disabled"
    STATUS = 404


class InsufficientLevel(_Coded):
    """The caller can see the artifact but not do this to it.

    Additive: the route gate (``require_artifact_level``) covers the
    coarse level, but "withdraw your OWN comment" and "only an Editor
    publishes" are decisions only the service can make.
    """

    CODE = "insufficient_level"
    STATUS = 403


class MentionNotAllowed(_Coded):
    """A mentioned person cannot read the thread, or is not a person who can
    be mentioned. ``extra`` carries ``user_id`` and ``name``."""

    CODE = "mention_not_allowed"
    STATUS = 422

    def __init__(self, message: str, hint: str | None = None, extra: dict[str, Any] | None = None) -> None:
        ArtifactError.__init__(self, self.CODE, self.STATUS, message, hint, extra)


class RequestClosed(_Coded):
    CODE = "request_closed"
    STATUS = 409


class RequestDeclinedRecently(_Coded):
    CODE = "request_declined_recently"
    STATUS = 409


class MessageTooLong(_Coded):
    CODE = "message_too_long"
    STATUS = 422


class TransferPending(_Coded):
    CODE = "transfer_pending"
    STATUS = 409


class TransferClosed(_Coded):
    CODE = "transfer_closed"
    STATUS = 409


class UseWorkflowHandover(_Coded):
    CODE = "use_workflow_handover"
    STATUS = 409


class ArtifactTrashed(_Coded):
    CODE = "artifact_trashed"
    STATUS = 409


class InvalidTransferTarget(_Coded):
    CODE = "invalid_transfer_target"
    STATUS = 422


#: ``code -> HTTP status`` for every cataloged failure, so a router can map a
#: code it received over a boundary (CLI, MCP) back to a status without
#: re-deriving the table. Built from the subclasses so the two cannot drift.
CODE_STATUS: dict[str, int] = {
    cls.CODE: cls.STATUS
    for cls in (
        UnknownAsset,
        StatusDisabled,
        NotFound,
        Finalized,
        RetentionFull,
        QuotaExceeded,
        TooLarge,
        AnchorNotFound,
        InvalidState,
        ExternalAccessDenied,
        PasswordRequired,
        PasswordWrong,
        PasswordRequiresPublicLink,
        DesignSystemInvalid,
        DesignSystemConflict,
        DesignSystemUnavailable,
        ContentSystemInvalid,
        ContentSystemUnavailable,
        WritingStyleInvalid,
        WritingStyleUnavailable,
        InvalidContent,
        BuildFailed,
        StorageFailed,
        StoreUnavailable,
        QueriesUnavailable,
        BaseNotHead,
        InsufficientLevel,
        MentionNotAllowed,
        RequestClosed,
        RequestDeclinedRecently,
        MessageTooLong,
        TransferPending,
        TransferClosed,
        UseWorkflowHandover,
        ArtifactTrashed,
        InvalidTransferTarget,
        StaleRevision,
        PublishInProgress,
        WorkingCopyNotFound,
        DocumentPublishing,
        EditorDisabled,
        NotMarkdownSource,
        ModeMismatch,
        KindMismatch,
        UnsupportedKind,
        NoSource,
        NoWorkbook,
        SheetStaleRevision,
        EngineVersionMismatch,
        NoDraft,
        SheetsDisabled,
        WorkingCopyLimit,
        AssistantNotConfigured,
        AssistInProgress,
        AssistHistoryInvalid,
        AssistDailyLimit,
        ProposalRejected,
        AssistFailed,
    )
}
