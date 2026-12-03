"""Response models for the Artifacts REST surface.

Project: Agnes — self-hosted AI harness.
Module: app/api/artifacts_models.py
Tested: tests/test_api_response_typing_ratchet.py (every route typed),
        tests/test_openapi_snapshot.py, and the artifact route tests, which
        exercise these models on every response.

Key responsibilities:
- Give every ``/api/artifacts*``, ``/api/admin/artifacts*``,
  ``/api/design-systems*`` and ``/api/me/artifact-watch*`` route a response
  schema so clients can generate types from ``tests/snapshots/openapi.json``.

Design constraints:
- The models describe the payloads the routes ALREADY return; they must not
  change them. Two things make that hold:
  * every route that uses one of these models also sets
    ``response_model_exclude_unset=True``, so a key the service did not put
    in the dict is not added as ``null`` (a model's optional fields are
    "may be absent", exactly like the dicts they describe);
  * :data:`Stamp` serializes a ``datetime`` with ``isoformat()`` — what
    FastAPI's ``jsonable_encoder`` produced for the raw dicts before — not
    Pydantic's ``Z`` form, so a timestamp string does not change shape.
- A model drops an undeclared key, so every column a repository row carries
  (the SELECTs are ``*`` or a fixed column list — see
  ``src/models/artifacts.py``) and every key a service adds is declared.
  Secrets are the exception, on purpose: an artifact's ``password_hash``,
  a webhook's or channel's ``signing_key`` are never declared, so a response
  can not carry one even if a raw row reaches the edge.
- Genuinely open-ended values (a code-review finding, a live-data row, a
  comment's quote selector, an agent's ``created_by_context``) are typed as
  ``dict[str, Any]`` / ``list[Any]`` INSIDE an explicit model; no model here
  is itself ``extra="allow"``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, WithJsonSchema


def _iso(value: datetime) -> str:
    return value.isoformat()


#: A timestamp as the routes have always emitted it: a ``datetime`` from the
#: database rendered with ``isoformat()`` (``+00:00``, never ``Z``), or a
#: string a service already rendered, passed through untouched.
Stamp = (
    Annotated[
        datetime,
        PlainSerializer(_iso, return_type=str, when_used="json"),
        WithJsonSchema({"type": "string", "format": "date-time"}),
    ]
    | str
)


class _Out(BaseModel):
    """Base for every response model here: read by alias (``from`` in the
    diff), never validated strictly beyond the declared types."""

    model_config = ConfigDict(populate_by_name=True)


class _Imported(_Out):
    imported_author_name: str | None = None
    imported_created_at: Stamp | None = None
    imported_original_id: str | None = None


# ---------------------------------------------------------------------------
# the artifact row
# ---------------------------------------------------------------------------
class ArtifactReaderUrls(_Out):
    """The five reader-host URLs (``ArtifactsService.reader_urls``) — absent
    when ``artifacts.host`` is unset."""

    url: str | None = None
    raw_url: str | None = None
    meta_url: str | None = None
    versions_url: str | None = None
    review_url: str | None = None
    share_url: str | None = Field(
        default=None,
        description="Readable link `<main host>/a/<four words>`; null before the first published version.",
    )


class BrainOut(_Out):
    state: Literal["added", "declined"] | None = None
    result: Literal["added", "declined", "removed", "owner_only", "unchanged"]
    domain_id: str | None = None
    domain_label: str | None = None
    listed_on_brain_page: bool = False
    description: str | None = None
    message: str


class BrainUpdate(BaseModel):
    added: bool
    description: str | None = Field(default=None, max_length=2000)


class ArtifactOut(ArtifactReaderUrls):
    """One artifact as the service hands it out (``_decorated``): the stored
    row without its password hash, plus ``password_active`` /
    ``has_password`` and the reader URLs."""

    id: str
    share_id: str | None = None
    owner_user_id: str | None = None
    created_by_agent_id: str | None = None
    created_by_context: dict[str, Any] | None = None
    title: str | None = None
    content_kind: Literal["document", "sheet"] = "document"
    visibility: str | None = None
    instance_audience: str | None = None
    password_epoch: int | None = None
    password_active: bool | None = None
    has_password: bool | None = None
    status: str | None = None
    trashed_at: Stamp | None = None
    expires_at: Stamp | None = None
    public_link_ends_at: Stamp | None = None
    public_link_ended: bool | None = None
    everyone_ends_at: Stamp | None = None
    everyone_ended: bool | None = None
    presentation: str | None = None
    open_as: str | None = None
    # Expiry-reminder settings (migration 0168, spec §1 Settings).
    # `expiry_reminder_days` NULL = the instance default, 0 = off, 1-365 an
    # explicit lead time; `effective_expiry_reminder_days`/
    # `expiry_reminder_enforced` are computed by `ArtifactsService._public`,
    # never stored columns.
    expiry_reminder_days: int | None = None
    expiry_remind_editors: bool | None = None
    expiry_reminder_agent_id: str | None = None
    expiry_revision: int | None = None
    effective_expiry_reminder_days: int | None = None
    expiry_reminder_enforced: bool | None = None
    # "Ask Agnes" (migration 0170, spec §5.2). `chat_enabled` is the
    # artifact's own opt-in; `chat_available` is computed by
    # `ArtifactsService._public` as the instance switch
    # (`artifacts.chat.enabled`) AND that opt-in — the one flag a reader-side
    # surface needs. `chat_agent_id` / `chat_agent_name` (the pinned agent,
    # its name resolved server-side, null when unpinned or the agent is
    # gone) are manager-only and omitted for a Reader.
    chat_enabled: bool | None = None
    chat_available: bool | None = None
    chat_agent_id: str | None = None
    chat_agent_name: str | None = None
    # The Editor's suggested questions (migration 0176, issue #2983): a list
    # (possibly empty) for every reader — the Ask page and a Discuss
    # conversation offer them as one-click chips.
    chat_suggested_questions: list[str] | None = None
    head_mode: str | None = None
    head_version: int | None = None
    next_version: int | None = None
    comments_open: bool | None = None
    comments_visible: bool | None = None
    form_responses: bool | None = None
    reader_menu: bool | None = None
    reader_menu_hidden: list[str] | None = None
    design_system_ref: str | None = None
    content_system_ref: str | None = None
    writing_style_ref: str | None = None
    data_mode: str | None = None
    data_identity_user_id: str | None = None
    refresh_min_interval_s: int | None = None
    remote_allowed: bool | None = None
    readership_enabled: bool | None = None
    live_cursors: bool | None = None
    brain_state: Literal["added", "declined"] | None = Field(
        default=None, description="Brain Artifact state: added, declined, or null when never decided."
    )
    brain_domain_id: str | None = None
    brain_changed_at: Stamp | None = None
    can_add_to_brain: bool | None = Field(
        default=None, description="Whether the caller may add this artifact to the Brain (owner or admin)."
    )
    can_remove_from_brain: bool | None = Field(
        default=None,
        description="Whether the caller may take this artifact out of the Brain (owner, admin or a Domain Owner of its domain).",
    )
    brain: BrainOut | None = Field(
        default=None, description="Only after a PATCH that carried brain or moved status: what happened to the Brain."
    )
    share_generation: int | None = None
    data_generation: int | None = None
    public_snapshot_allowed: bool | None = None
    created_at: Stamp | None = None
    updated_at: Stamp | None = None
    original_created_at: Stamp | None = Field(
        default=None, description="When an imported artifact was first created at its source; absent for one made here."
    )
    original_updated_at: Stamp | None = Field(
        default=None, description="When an imported artifact last changed at its source; absent for one made here."
    )
    last_edited_at: Stamp | None = Field(
        default=None, description="The last real publish after an import; absent until one happens."
    )
    origin: str | None = Field(default=None, description="Where it came from: person, agent, confluence, notion or brain.")
    effective_created_at: Stamp | None = Field(
        default=None, description="original_created_at when the import switch is on and it is set, else created_at."
    )
    effective_updated_at: Stamp | None = Field(
        default=None,
        description="last_edited_at, else original_updated_at, else updated_at; updated_at while the import switch is off.",
    )
    imported_from: dict[str, Any] | None = Field(
        default=None, description="Where an imported artifact came from; absent for one made here."
    )
    source_type: str | None = Field(default=None, description="Set by some publish paths; absent otherwise.")


class ArtifactHeadSummary(_Out):
    head_summary: str | None = None
    head_keywords: list[str] | None = None
    head_summary_source: str | None = None


class ArtifactCover(_Out):
    cover_source: Literal["author", "extracted", "rendered", "generated"] = Field(
        description="Where the cover comes from: uploaded by an Editor, extracted from the head version, a screenshot Agnes took, or generated."
    )
    cover_url: str = Field(
        description="Main-host path of the cover image; the h query parameter changes whenever the image does."
    )


class ArtifactThumb(_Out):
    """Small WebP delivery copies of the artifact's stored cover, fetched in bundles from ``GET /api/artifacts/thumbs``."""

    widths: list[int] = Field(description="Widths in pixels that have a delivery copy, largest first.")
    sha: dict[str, str] = Field(description="The sha256 of each width's WebP, keyed by the width as a string.")
    placeholder: str = Field(description="A tiny blurred WebP as a data URL, shown until the bundle arrives.")


class OwnershipTransferPerson(_Out):
    id: str
    name: str | None = None
    email: str | None = None


class OwnershipTransfer(_Out):
    """One ownership offer: an owner handing an artifact to another person, effective only when that person accepts."""

    id: str
    artifact_id: str
    artifact_title: str | None = Field(default=None, description="The artifact's title as the offer discloses it.")
    from_user: OwnershipTransferPerson = Field(description="The owner who made the offer.")
    to_user: OwnershipTransferPerson = Field(description="The person who would become the owner.")
    message: str = Field(description="The owner's optional note, at most 1000 characters; empty when none.")
    status: Literal["pending", "accepted", "declined", "cancelled", "superseded"]
    close_reason: str | None = Field(
        default=None,
        description="Why a cancelled or superseded offer closed: trashed, deactivated, workflow or owner_changed.",
    )
    created_at: Stamp
    decided_at: Stamp | None = None
    target_can_open: bool = Field(
        description="Whether the offered person can already open the artifact; when false the offer is "
        "answered from the inbox, not from the artifact page."
    )


class ArtifactLastRead(_Out):
    version: int
    at: Stamp | None = None


class ArtifactEditEntry(_Out):
    state: Literal["edit", "final"] = Field(
        description="edit: the caller can start editing; final: the artifact is Final, so it is reopened as a draft first."
    )
    route: Literal["editor", "sheet", "agnes"] = Field(
        default="editor",
        description=(
            "editor: open the web editor (POST /api/artifacts/working-copies); sheet: open the Sheet editor; "
            "agnes: open agnes_url instead."
        ),
    )
    reason: str | None = Field(
        default=None, description="Why the web editor cannot keep this page, when route is agnes."
    )
    agnes_url: str | None = Field(default=None, description="Where editing with Agnes starts, when route is agnes.")
    draft_saved_at: str | None = Field(
        default=None,
        description="When the caller last saved a working copy of this artifact that is not published yet; null when there is none.",
    )


class ArtifactHeadSystem(_Out):
    label: str
    href: str | None = Field(
        default=None, description="The system's page; null when it no longer resolves or the caller cannot see it."
    )


class ArtifactViewerSharing(_Out):
    level: Literal["private", "groups", "everyone", "public"]
    groups: list[str] = []
    people: int | None = Field(
        default=0, description="People it is shared with directly; null when the caller cannot manage it."
    )


class ArtifactViewerStatusBars(_Out):
    draft_mode: Literal["badge", "full"] = Field(
        description="How a draft is marked to readers: a small badge, or a full-width bar (artifacts.status_bars.draft)."
    )
    expiry_warning_days: int = Field(
        description="How many days before an artifact expires readers are warned (artifacts.status_bars.expiry_warning_days)."
    )
    status_enabled: bool = Field(
        description="Whether this instance uses Draft/Final status and valid-until dates (features.artifact_status)."
    )


class ArtifactViewerContext(_Out):
    """What the artifact viewer needs about the caller (``include=viewer``)."""

    level: str = Field(description="The caller's level: read, contribute, manage, owner or admin.")
    is_admin: bool
    owner_name: str | None = None
    is_brain: bool = Field(
        default=False,
        description="Agnes Brain publishes it (a Brain Space or Brain Page) and the brain_pages switch is on: a "
        "Brain Page carries Suggested changes for people who may decide them and a source note beside each "
        "sentence, and readers can suggest text.",
    )
    ask_url: str | None = Field(default=None, description="Ask Agnes on this artifact, when the caller may start one.")
    agnes_panel: bool = Field(
        default=False,
        description="The caller gets the Agnes panel on this artifact: managers to ask and edit, readers to ask.",
    )
    may_start_chat: bool = Field(description="The caller may open a chat, e.g. to incorporate a comment.")
    last_read: ArtifactLastRead | None = Field(
        default=None, description="The version the caller last opened and when, while readership is on."
    )
    can_edit_summary: bool = Field(
        default=False, description="The caller may edit the current version's summary (an Editor or its author)."
    )
    ai_available: bool = Field(
        default=False, description="A server-side model is configured, so summary and decision suggestions work."
    )
    my_tags: list[str] | None = Field(
        default=None, description="The caller's own tags on it; null when they cannot tag it (an agent, or trashed)."
    )
    edit: ArtifactEditEntry | None = Field(
        default=None,
        description="How the caller edits it with the web editor switch on; null when they cannot edit it from the web.",
    )
    numbers: bool = Field(
        default=False, description="The current version has numbers a reader can check on its Check numbers page."
    )
    sharing: ArtifactViewerSharing | None = Field(
        default=None, description="Who can open it, for the bar's sharing mark; null when it could not be read."
    )
    content_system: ArtifactHeadSystem | None = Field(
        default=None, description="The content system the current version was written with, when it names one."
    )
    design_system: ArtifactHeadSystem | None = Field(
        default=None, description="The design system the current version was styled with, when it names one."
    )
    status_bars: ArtifactViewerStatusBars | None = Field(
        default=None, description="The instance's status-bar settings, read on every request."
    )
    has_pages: bool = Field(
        default=False,
        description="It has a published subpage besides its home page that is not in the trash; false when trashed or when knowledge spaces are off.",
    )
    is_space: bool = Field(default=False, description="It is a Space; false when trashed.")
    knowledge_spaces_enabled: bool = Field(
        default=False, description="The artifact_knowledge_spaces switch is on; false when trashed."
    )
    space_reader_enabled: bool = Field(
        default=False,
        description="The Space reader is on (artifact_knowledge_spaces and artifact_space_reader); false when trashed.",
    )


class ArtifactReachText(_Out):
    text: str
    detail: str | None = None
    account_id: str | None = None
    account_name: str | None = None


class ArtifactReachCheck(_Out):
    tone: Literal["ok", "warn", "danger"]
    text: str


class ArtifactSettingsReach(_Out):
    """The "Who sees what" card, every sentence computed server-side."""

    who: ArtifactReachText
    data: ArtifactReachText
    checks: list[ArtifactReachCheck] = []
    password_badge: str | None = None
    password_inert_note: str | None = None


class ArtifactOption(_Out):
    value: str
    label: str


class ArtifactBackingAccount(_Out):
    id: str
    label: str
    audience_names: list[str] = []
    unreadable_tables: list[str] | None = None


class ArtifactReaderMenuItem(_Out):
    key: str
    group: str
    group_label: str
    label: str
    hint: str | None = None
    checked: bool


class ArtifactViewerAuthors(_Out):
    approved: bool
    group: str
    group_id: str | None = None


class ArtifactSettingsContext(_Out):
    """What the artifact viewer's settings sheet needs (``include=settings``); readers get the reach card only."""

    reach: ArtifactSettingsReach
    public_links: bool
    chat_switch: bool = Field(description="The instance lets artifacts offer Ask Agnes at all.")
    chat_agent_options: list[ArtifactOption] = []
    chat_questions_max: int
    chat_question_max_chars: int
    remind_agent_ref: str | None = Field(default=None, description="The reminder agent's slug, else its id.")
    author_slides: int | None = Field(default=None, description="Slides the author marked in the current version.")
    reader_menu_items: list[ArtifactReaderMenuItem] = []
    cadence_choices: list[ArtifactOption] = []
    backing_accounts: list[ArtifactBackingAccount] = []
    other_service_accounts: int = 0
    remote_tables_available: bool = False
    viewer_authors: ArtifactViewerAuthors | None = None


class ArtifactDetail(ArtifactOut, ArtifactHeadSummary):
    """``GET /api/artifacts/{id}`` — the artifact plus its head version's summary and cover."""

    viewer: ArtifactViewerContext | None = Field(
        default=None, description="Only with include=viewer: the caller's view of the artifact."
    )
    settings: ArtifactSettingsContext | None = Field(
        default=None, description="Only with include=settings: what the settings sheet needs at the caller's level."
    )

    cover_source: Literal["author", "extracted", "rendered", "generated"] | None = Field(
        default=None,
        description="Where the cover comes from: uploaded by an Editor, extracted from the head version, a screenshot Agnes took, or generated.",
    )
    cover_url: str | None = Field(
        default=None,
        description="Main-host path of the cover image (GET, read access); the h query parameter busts caches.",
    )
    brain_domain_label: str | None = Field(
        default=None, description="Name of the Memory Domain a Brain Artifact was routed to; null means Company."
    )
    brain_available: bool | None = Field(
        default=None, description="Whether this instance can add Final artifacts to the Brain."
    )
    offline_copies: bool | None = Field(
        default=None,
        description="Only in GET /api/artifacts/{id}: whether this instance lets the iPhone app save artifacts to "
        "read without a connection.",
    )
    ownership_transfer: OwnershipTransfer | None = Field(
        default=None,
        description="The pending ownership offer, present only for the owner who made it and the person it is "
        "offered to.",
    )


class ArtifactCapabilities(_Out):
    edit: bool = Field(description="The caller may change the artifact's settings (Editor or better).")
    share: bool = Field(description="The caller may change who can open it (owner or admin).")
    ask_agnes: bool = Field(description="The instance allows Ask Agnes in artifacts, so the per-artifact switch works.")
    public_links: bool = Field(
        default=True,
        description="The instance allows public links; false when artifacts.external_access is deny.",
    )


class ArtifactSpaceRef(_Out):
    id: str
    title: str


class ArtifactSpacePreviewItem(_Out):
    """One of the first members of a space the caller can read, as its card in the list draws it."""

    id: str
    title: str
    thumb: ArtifactThumb | None = Field(
        default=None,
        description="Delivery copies of the member's stored cover the caller may see; null without one or while "
        "the artifact_static_previews switch is off.",
    )


class ArtifactBestSection(_Out):
    """The section of the current document, or of one of its Pages, that best matches a semantic search."""

    heading: str = Field(
        description="Heading path of the section, levels joined by ' > '; empty before the first heading."
    )
    snippet: str = Field(description="The start of the section's text, plain text.")
    page_id: str | None = Field(
        default=None,
        description="The Page the section belongs to, for a link to /artifacts/{id}/pages/{page_id}; null for the home document.",
    )
    page_title: str | None = Field(default=None, description="Title of that Page; null for the home document.")
    section_id: str | None = Field(
        default=None,
        description=(
            "Section address: the id to pass to GET /api/artifacts/{id}/pages/{page}/sections/{section_id} "
            "(page 'home' for the home document) together with `version` = `revision`. Null when "
            "`address_unavailable` gives the reason. A locator for that revision, not a permission."
        ),
    )
    revision: int | None = Field(
        default=None, description="The revision of the home document or Page that section_id belongs to."
    )
    section_sha256: str | None = Field(
        default=None,
        description=(
            "SHA-256 of the whole section (with its subsections) at that revision; pass it as expected_sha256 "
            "to replace the section (Markdown sources only)."
        ),
    )
    address_unavailable: (
        Literal["no_markdown", "too_many_sections", "not_a_section", "no_source_access", "stale", "unavailable"] | None
    ) = Field(
        default=None,
        description=(
            "Why the section address is null: no_markdown (no retained Markdown source), too_many_sections "
            "(over the instance's section limit), not_a_section (the match is the decision log or a Page "
            "description), no_source_access (you may read the result but not its retained source), stale "
            "(the index is behind the current revision; reindexing is queued), unavailable (Pages and "
            "sections are switched off). Null when the address is set."
        ),
    )


class ArtifactListItem(ArtifactDetail):
    """One row of ``GET /api/artifacts`` — the artifact plus the caller's
    per-row projections (``null``/empty where the caller may not see them)."""

    owner_name: str | None = None
    owner_email: str | None = None
    is_space: bool | None = None
    space_member_count: int | None = None
    space_locked_count: int | None = None
    space_preview: list[str] | None = None
    space_preview_items: list[ArtifactSpacePreviewItem] | None = None
    spaces: list[ArtifactSpaceRef] | None = None
    via_group_ids: list[str] | None = None
    open_comments: int | None = None
    opens_total: int | None = None
    opens_unique: int | None = None
    my_tags: list[str] | None = None
    i_watch: bool | None = None
    search_snippet: str | None = Field(
        default=None,
        description=(
            "With a search term: a short excerpt of the document body around the match, HTML-escaped, "
            "the matched words wrapped in <mark>. Null when the match was in the title or summary."
        ),
    )
    best_section: ArtifactBestSection | None = Field(
        default=None,
        description="With a search term and semantic search on: the section of the current document that matched best.",
    )
    webhook_count: int | None = None
    head_source_type: str | None = Field(
        default=None,
        description="How the head version was written: 'markdown' for a document, 'html' for a page; null without one.",
    )
    shared_directly: bool | None = None
    new_for_me: bool | None = None
    head_topics: list[str] | None = Field(
        default=None, description="Up to two normalized topics of the head version's keywords."
    )
    all_topics: list[str] | None = Field(
        default=None,
        description="Every normalized topic of the head version's keywords, stoplist removed, no limit.",
    )
    access_label: Literal["only_owner", "selected", "everyone", "public"] | None = Field(
        default=None,
        description=(
            "Who can reach the artifact, derived server-side: public link, everyone on the instance, "
            "only the owner (no group, role or person grant), or selected people."
        ),
    )
    created_by_agent_name: str | None = Field(default=None, description="Name of the agent that created it, if any.")
    verifiable_numbers: int = Field(
        default=0,
        ge=0,
        description=(
            "How many queries of the current version are bound to an approved metric or a certified query. "
            "A count of bound queries, not of metrics or numbers; it does not say the numbers are currently "
            "verified. An artifact with at least one is a report. Always 0 while metric governance is off."
        ),
    )
    capabilities: ArtifactCapabilities | None = Field(
        default=None, description="What the caller may do with this row, so a client never has to guess."
    )
    thumb: ArtifactThumb | None = Field(
        default=None,
        description="Delivery copies of the stored cover the caller may see; null without one or while "
        "the artifact_static_previews switch is off.",
    )


class ArtifactSearchStats(_Out):
    dimensions: int = Field(description="Numbers in the vector the search turned the query into.")
    candidates: int = Field(description="Results the meaning and word ranking found together, before paging.")
    reread: int | None = Field(
        default=None, description="Results the re-ranking model reordered; absent when it did not run."
    )
    vectors_compared: int | None = Field(
        default=None,
        description=(
            "Section vectors of the whole instance the query was compared with, rounded down to two significant "
            "digits; absent below 100 vectors and when the instance ranks in its database and does not compare them all."
        ),
    )
    compare_ms: float | None = Field(default=None, description="Time that comparison took, with vectors_compared.")


class ArtifactListResponse(_Out):
    data: list[ArtifactListItem]
    total: int
    limit: int
    offset: int
    view: str
    search_mode: Literal["semantic", "degraded"] | None = Field(
        default=None,
        description=(
            "Only with better search on and a search term ranked by relevance: semantic when the results were "
            "ranked by meaning, degraded when the instance fell back to word matching."
        ),
    )
    reranked: bool | None = Field(
        default=None,
        description=(
            "Only with search_mode semantic: true when the re-ranking model reordered the best results, false when "
            "it is not configured, failed or ran out of time and the results keep the order of the meaning and word "
            "ranking combined."
        ),
    )
    search_stats: ArtifactSearchStats | None = Field(
        default=None,
        description="Only with search_mode semantic: what this search did, for showing it to the reader.",
    )
    partial: bool | None = Field(
        default=None,
        description=(
            "Only with search_mode set: true when the search deadline skipped or cut a stage (the meaning ranking, "
            "re-ranking or the match snippets), so the results are complete but carry less ranking or fewer snippets."
        ),
    )


class ArtifactFacetStatus(_Out):
    draft: int | None = Field(description="Null while the instance does not use Draft/Final.")
    final: int | None = Field(description="Null while the instance does not use Draft/Final.")
    trashed: int


class ArtifactFacetTopic(_Out):
    topic: str
    count: int


class ArtifactFacetOwner(_Out):
    user_id: str
    name: str | None = None
    count: int


class ArtifactFacetAgent(_Out):
    agent_id: str
    name: str | None = None
    count: int


class ArtifactFacetOrigin(_Out):
    origin: str
    count: int


class ArtifactFacetSpace(_Out):
    space: str
    title: str
    count: int


class ArtifactFacetLabel(_Out):
    tag: str
    count: int


class ArtifactFacetsResponse(_Out):
    status: ArtifactFacetStatus
    topics: list[ArtifactFacetTopic]
    owners: list[ArtifactFacetOwner]
    agents: list[ArtifactFacetAgent]
    made_by_my_agents: int
    origins: list[ArtifactFacetOrigin] | None = Field(
        default=None, description="Rows per origin, ignoring the origin filter; absent while confluence_import is off."
    )
    spaces: list[ArtifactFacetSpace] | None = Field(
        default=None,
        description="Rows per space the caller can read, ignoring the space filter; absent while Spaces are off.",
    )
    my_labels: list[ArtifactFacetLabel] | None = Field(
        default=None, description="The caller's private labels over the filtered rows; null for an agent credential."
    )
    total: int


class ArtifactTagCount(_Out):
    tag: str
    count: int


class ArtifactTagsResponse(_Out):
    data: list[ArtifactTagCount]


class ArtifactTagsUpdateResponse(_Out):
    artifact_id: str
    tags: list[str]


class ArtifactPersonMatch(_Out):
    user_id: str
    email: str
    name: str | None = None


class ArtifactPeopleSearchResponse(_Out):
    data: list[ArtifactPersonMatch]


class ArtifactByShareResponse(_Out):
    id: str
    share_id: str
    title: str | None = None
    status: str | None = None
    head_version: int | None = None
    url: str | None = None
    share_url: str | None = Field(
        default=None, description="Readable link on the main host; null before the first published version."
    )
    origin_checked: bool | None = Field(
        default=None, description="True when the request's `origin` matched this instance's public URL."
    )


# ---------------------------------------------------------------------------
# versions
# ---------------------------------------------------------------------------
class ArtifactVersion(_Imported):
    """One ``artifact_versions`` row."""

    artifact_id: str | None = None
    number: int
    state: str | None = None
    author_user_id: str | None = None
    author_agent_id: str | None = None
    title: str | None = None
    note: str | None = None
    base_version: int | None = None
    source_type: str | None = None
    html_key: str | None = None
    source_key: str | None = None
    html_bytes: int | None = None
    source_bytes: int | None = None
    html_sha256: str | None = None
    design_system_ref: str | None = None
    content_system_ref: str | None = None
    content_system_digest: str | None = None
    writing_style_ref: str | None = None
    writing_style_digest: str | None = None
    queries_key: str | None = None
    queries_hash: str | None = None
    summary: str | None = None
    keywords: list[str] | None = None
    summary_source: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)
    code_review_state: str | None = None
    code_review_findings: list[dict[str, Any]] | None = None
    code_review_reviewer: str | None = None
    actions: list[dict[str, Any]] | None = None
    actions_hash: str | None = None
    code_review_note: str | None = None
    code_review_binding: str | None = None
    code_review_policy: str | None = None
    code_review_run: str | None = None
    code_review_requested_at: Stamp | None = None
    code_review_reviewed_at: Stamp | None = None
    reserved_at: Stamp | None = None
    finalized_at: Stamp | None = None


class ArtifactNotice(_Out):
    code: str
    message: str


class ArtifactPublishWarning(_Out):
    code: Literal["row_check_unavailable"]
    query: str | None = Field(
        default=None, description="The query the row cap could not be checked for; null when none was checked."
    )
    reason_code: Literal[
        "deadline", "engine_error", "no_account", "not_started", "not_checked_viewer_mode", "byte_limit"
    ] = Field(description="Why the check did not run; never carries engine or query text.")
    reason: str = Field(description="A fixed sentence for reason_code.")


_COMPOSED_DESCRIPTION = (
    "Only when the version was published from parts: the hash of each part (design, behaviour, content, each "
    "dataset) and of the compiled page."
)


_WARNINGS_DESCRIPTION = (
    "Live-data queries this publish could not check against their row cap: the publish went through and a "
    "reader whose result is over the cap sees an error."
)


class ArtifactCreated(ArtifactOut):
    notices: list[ArtifactNotice] = Field(default_factory=list)
    warnings: list[ArtifactPublishWarning] = Field(default_factory=list, description=_WARNINGS_DESCRIPTION)
    composed: dict[str, Any] | None = Field(default=None, description=_COMPOSED_DESCRIPTION)


class ArtifactVersionPublished(ArtifactVersion, ArtifactReaderUrls):
    """``POST /api/artifacts/{id}/versions`` — the new version plus the reader URLs.

    ``head_version`` is the version readers see now and ``head_pinned`` says
    whether the head is pinned, in which case it is not the new version.
    """

    head_version: int | None = None
    head_pinned: bool = False
    notices: list[ArtifactNotice] = Field(default_factory=list)
    warnings: list[ArtifactPublishWarning] = Field(default_factory=list, description=_WARNINGS_DESCRIPTION)
    composed: dict[str, Any] | None = Field(default=None, description=_COMPOSED_DESCRIPTION)


class ArtifactVersionListed(ArtifactVersion):
    author_name: str | None = Field(default=None, description="The person's name, or the agent's, who published it.")


class ArtifactVersionsResponse(_Out):
    data: list[ArtifactVersionListed]
    head_version: int | None = None
    reader_version: int | None = Field(
        default=None,
        description="The version readers see when it differs from the current version: per-reader data mode, "
        "while the current version's security check has not approved it.",
    )
    may_publish: bool


class ArtifactSummarySuggestion(_Out):
    summary: str | None = None
    keywords: list[str]
    suggestion_token: str


class ArtifactEmbedCodesResponse(_Out):
    codes: dict[str, str] = Field(description="version number -> one-time code")
    expires_in: int
    frames: dict[str, str] | None = Field(
        default=None,
        description=(
            "purpose=view only: version number -> frame ticket. Pass it as `frame` to "
            "GET /api/artifacts/{artifact_id}/data-status to learn whether the frame opened with that code still "
            "has live data."
        ),
    )


class ArtifactDataHeld(_Out):
    state: str
    message: str


class ArtifactDataContact(_Out):
    owner_name: str | None = None
    owner_email: str | None = None
    support: bool = False


class ArtifactDataError(_Out):
    query: str | None = None
    code: Literal["access_policy", "refresh_failed", "row_cap_exceeded"]
    message: str = Field(description="An approved reader-facing sentence; never the error text of the query.")


class ArtifactDataRefusal(_Out):
    query: str | None = None
    kind: str
    source: str | None = None
    source_id: str | None = Field(default=None, description="The source to connect, when it is a valid id.")
    refreshed_at: str | None = None


class ArtifactDataMissingColumn(_Out):
    query: str | None = None
    column: str = Field(description="`<input>.<column>` of a certified query's MCP input, absent from every row.")


class ArtifactDataAttempt(_Out):
    at: str
    outcome: Literal["succeeded", "failed"]


class ArtifactDataRefreshState(_Out):
    state: Literal["idle", "queued", "running", "unobservable"] = Field(
        description=(
            "shared: the worker job is queued or running; viewer with fetches: this reader's fetch run is running; "
            "unobservable: a viewer refresh runs inside the reader's own request and cannot be seen from here."
        )
    )


class ArtifactFrameState(_Out):
    state: Literal["connected", "disconnected", "unknown"] = Field(
        description=(
            "Whether the frame opened with the given frame ticket still has live data: unknown when no valid "
            "ticket for this caller and version was given."
        )
    )
    reason: Literal["session_ended", "sharing_changed", "queries_changed", "password_changed"] | None = None


class ArtifactQueryTiming(_Out):
    result_duration_ms: int | None = Field(
        default=None,
        description="How long the run that produced the result shown took, in milliseconds; null when not measured.",
    )
    last_attempt_duration_ms: int | None = Field(
        default=None,
        description="How long the latest attempt took, failed ones included, in milliseconds; null when not measured.",
    )
    last_attempt_status: Literal["succeeded", "failed"] | None = Field(
        default=None,
        description="Whether the latest attempt produced the result shown; failed keeps an earlier result, if any.",
    )


class _ArtifactDataStatusFields(_Out):
    mode: Literal["none", "shared", "viewer"]
    version: int
    reader: Literal["self", "view_as", "non_interactive"] = Field(
        description="self: the person in their own browser session; anyone else gets no per-reader state."
    )
    held: ArtifactDataHeld | None = None
    readers_note: str | None = Field(default=None, description="Managers only: which version readers see.")
    contact: ArtifactDataContact | None = None
    can_refresh: bool = False
    next_allowed_at: str | None = None
    refresh_min_interval_s: int | None = None
    has_fetches: bool = False
    refreshed_at: str | None = None
    oldest_refreshed_at: str | None = None
    stale_seconds: int | None = None
    last_attempt_at: str | None = None
    truncated: bool = False
    incomplete: bool = False
    stale: bool = False
    last_error: ArtifactDataError | None = None
    refusals: list[ArtifactDataRefusal] = []
    missing_columns: list[ArtifactDataMissingColumn] = []
    oldest_as_of: str | None = Field(
        default=None, description="When the oldest numbers shown were fetched (their as_of, else their refresh)."
    )
    as_of_due: bool = Field(
        default=False, description="The oldest numbers shown are older than one cadence or from an earlier UTC day."
    )
    failed_updates: list[str] = Field(
        default_factory=list, description="Queries that still show numbers although their last update failed."
    )
    withheld: list[str] = Field(default_factory=list, description="Queries whose numbers are not shown.")
    not_computed: list[str] = Field(default_factory=list, description="Queries with no numbers yet.")
    last_attempt: ArtifactDataAttempt | None = None
    refresh: ArtifactDataRefreshState | None = None


class ArtifactDataStatus(_ArtifactDataStatusFields):
    """Live-data state of one version for the caller, as the reader host would answer that caller's frame."""

    frame: ArtifactFrameState


class ArtifactLiveDataQueryStatus(ArtifactQueryTiming):
    name: str
    state: Literal["ready", "withheld", "failed", "refused", "not_run", "computed_on_read"] = Field(
        description=(
            "ready: a result is shown (last_attempt_status says whether the latest attempt failed); withheld: a "
            "result exists but is not shown, and its counts and timing are hidden; failed: the latest attempt left "
            "no result; refused: the caller's access refuses it; not_run: no attempt on record (for personal "
            "results, none kept); computed_on_read: each read computes this query for you and nothing is kept."
        )
    )
    row_count: int | None = None
    refreshed_at: str | None = None
    stale_seconds: int | None = Field(default=None, description="Age of the result shown, in seconds.")
    last_attempt_at: str | None = None
    error: ArtifactDataError | None = None
    refusal_kind: str | None = None


class ArtifactLiveDataStatus(_ArtifactDataStatusFields):
    """Live-data state of one version for the calling person, token or agent, with each query's state and timing."""

    scope: Literal["shared", "personal", "none"] = Field(
        description=(
            "shared: the artifact's one shared result; personal: the calling person's own results; none: nothing "
            "this credential may observe."
        )
    )
    reason: (
        Literal[
            "no_live_data",
            "held",
            "not_observable_to_this_credential",
            "never_run",
            "no_kept_result",
            "version_not_current",
            "computed_on_read",
        ]
        | None
    ) = Field(
        default=None,
        description=(
            "Why there is nothing to report: no_live_data (data mode none), held (the version's security check), "
            "not_observable_to_this_credential (per-reader results belong to the person in their own browser "
            "session), never_run (shared: no query ran under the current settings), no_kept_result (personal: "
            "nothing is kept for you, because nothing ran yet or what ran has expired), version_not_current "
            "(live data belongs to served_version, not the version asked for), computed_on_read (personal: each "
            "read computes your numbers and nothing is kept, so there is no state to report)."
        ),
    )
    served_version: int | None = Field(
        default=None, description="The version whose live data readers get and this answer describes."
    )
    queries: list[ArtifactLiveDataQueryStatus] = []


class ArtifactDataProgressFetch(_Out):
    name: str
    source: str | None = None
    pages_received: int = 0
    pages_expected: int | None = None
    state: str


class ArtifactDataProgress(_Out):
    state: Literal["idle", "running"]
    phase: str | None = None
    started_at: str | None = None
    fetches: list[ArtifactDataProgressFetch] = []


class ArtifactPresencePerson(_Out):
    u: str = Field(description="Stable for one person in one room, without exposing their id.")
    name: str
    colour: str


class ArtifactPresenceRoster(_Out):
    enabled: bool
    visibility: Literal["unset", "visible", "hidden"]
    count: int = 0
    people: list[ArtifactPresencePerson] = []
    head_version: int | None = Field(
        default=None, description="The newest version the caller may read now, so the viewer can say one was published."
    )


class ArtifactLiveCursorsChoice(_Out):
    visibility: Literal["unset", "visible", "hidden"]


class ArtifactDiffStats(_Out):
    added: int
    removed: int


class ArtifactQueriesChange(_Out):
    added: list[str]
    removed: list[str]
    changed: list[str]


class ArtifactQueriesDiff(_Out):
    changed: bool
    queries: ArtifactQueriesChange
    unified: str | None = Field(default=None, description="The SQL diff — Editors only.")


class ArtifactDiffJson(_Out):
    """``?fmt=json``; ``unified`` and ``html`` answer ``text/plain`` / ``text/html``."""

    from_: int = Field(alias="from")
    to: int
    kind: str
    stats: ArtifactDiffStats
    unified: str
    queries_diff: ArtifactQueriesDiff


# ---------------------------------------------------------------------------
# readership, webhooks
# ---------------------------------------------------------------------------
class ArtifactReadsSummary(_Out):
    readers: int
    unique_readers: int
    anonymous: int
    total: int
    last_read_at: Stamp | None = None
    by_version: dict[int, int]


class ArtifactRead(_Out):
    """One ``artifact_reads`` row."""

    id: str | None = None
    artifact_id: str | None = None
    version_number: int | None = None
    user_id: str | None = None
    guest_id: str | None = None
    anonymous: bool | None = None
    source: str | None = None
    read_at: Stamp | None = None
    window_bucket: Stamp | None = None


class ArtifactReader(_Out):
    user_id: str | None = None
    guest_id: str | None = None
    anonymous: bool
    opens: int
    last_read_at: Stamp | None = None
    version_number: int | None = None
    kind: str
    name: str | None = None
    email: str | None = None


class ArtifactReadsResponse(_Out):
    summary: ArtifactReadsSummary
    recent: list[ArtifactRead]
    readers: list[ArtifactReader]


class ArtifactVisitReader(_Out):
    """Who a visit belongs to: a signed-in person, or ``Anonymous`` for a public-link reader."""

    kind: Literal["user", "anonymous"]
    name: str
    user_id: str | None = None
    email: str | None = None


class ArtifactVisit(_Out):
    """One measured document load. ``utm`` holds the short
    names (``source``, ``medium``, ``campaign``, ``term``, ``content``) that
    the link carried; ``scroll_mode`` ``none`` means scroll was not measurable."""

    id: str
    page_id: str | None = None
    page_title: str | None = None
    version_number: int | None = None
    utm: dict[str, str]
    active_seconds: int
    scroll_max_pct: int | None = None
    scroll_mode: Literal["document", "element", "none"]
    interacted: bool
    started_at: Stamp
    last_report_at: Stamp
    closed_at: Stamp | None = None
    reader: ArtifactVisitReader


class ArtifactVisitsResponse(_Out):
    visits: list[ArtifactVisit]
    total: int
    limit: int
    offset: int


class ArtifactWebhook(_Out):
    """A webhook row without its signing key; ``secret`` only on create."""

    id: str
    artifact_id: str | None = None
    url: str | None = None
    events: list[str] | None = None
    active: bool | None = None
    created_by: str | None = None
    created_at: Stamp | None = None
    failures: int | None = None
    auth_header_name: str | None = Field(default=None, description="The configured request header's name, if any.")
    auth_header_set: bool | None = Field(default=None, description="Whether an auth header is configured.")
    secret: str | None = Field(default=None, description="The signing key — returned once, on create.")


class ArtifactWebhooksResponse(_Out):
    data: list[ArtifactWebhook]


class DeliveryTestResult(_Out):
    """A synchronous test delivery — the receiver's answer, not an API error.
    An agent watch channel's test answers ``job_id`` / ``run_id`` instead of
    ``status_code`` / ``duration_ms``."""

    ok: bool
    status_code: int | None = None
    error: str | None = None
    duration_ms: int | None = None
    job_id: str | None = None
    run_id: str | None = None


# ---------------------------------------------------------------------------
# live data, code review
# ---------------------------------------------------------------------------
class ArtifactCertifiedLock(_Out):
    query_name: str
    certified_query_slug: str
    certification_id: str
    certified_at: str
    locked_at: str
    locked_by_email: str | None = None
    behind: bool = Field(description="A newer certification or a changed definition exists.")
    revoked: bool = Field(description="The locked certification was revoked, so the entry shows no rows.")
    in_use: bool = Field(description="The current version has an entry of that name over this certified query.")


class ArtifactDataSettings(_Out):
    data_mode: str
    data_identity_user_id: str | None = None
    refresh_min_interval_s: int
    remote_allowed: bool
    public_snapshot_allowed: bool
    share_generation: int
    certified_locks: list[ArtifactCertifiedLock] = Field(
        default_factory=list,
        description="Version locks of certified query entries, unused ones included.",
    )


class ArtifactDataQuery(ArtifactQueryTiming):
    name: str
    description: str | None = None
    max_rows: int | None = None
    refreshed_at: str | None = None
    stale_seconds: int | None = None
    row_count: int | None = None
    truncated: bool | None = Field(
        default=None, description="Always false: a query over its row cap is an error, never part of its rows."
    )
    last_error: str | None = None
    error_code: str | None = Field(
        default=None, description="row_cap_exceeded when the query returns more rows than its cap; no rows are shown."
    )
    last_attempt_at: str | None = None
    withheld: bool | None = Field(
        default=None,
        description="True when a result exists but is not shown to you; its counts and timing are hidden.",
    )
    sql: str | None = Field(default=None, description="Editors only.")
    certified_query: str | None = Field(
        default=None, description="Editors only: the certified query this entry runs, by slug."
    )
    locked: bool | None = Field(
        default=None, description="Editors only: the certified entry is kept on one version of its query."
    )
    behind: bool | None = Field(
        default=None, description="Editors only: a newer version of the query is certified or its definition changed."
    )
    revoked: bool | None = Field(
        default=None, description="Editors only: the locked version was revoked, so the entry shows no rows."
    )
    parameters: list[dict[str, Any]] | None = Field(
        default=None,
        description=(
            "Reader parameters a sql entry declares (name, type, default, min, max, allowed), with relative dates "
            "resolved for today; run the entry with your own values through `POST .../data/{name}/runs` `params`."
        ),
    )
    over: str | None = Field(default=None, description='"fetches" for a query over the artifact\'s MCP tool fetches.')
    complete: bool | None = Field(
        default=None, description="False when the fetched data behind this query may be incomplete."
    )
    completeness: dict[str, Any] | None = Field(
        default=None,
        description="Your own last run: {complete, reason, fetches: {name: {complete, pages, rows, reason}}}.",
    )
    stale: bool | None = Field(default=None, description="True when an earlier result is shown after a failed run.")
    run_date: str | None = Field(default=None, description="The UTC date the fetch arguments were resolved for.")
    as_of: str | None = Field(
        default=None,
        description="Certified entries with MCP inputs: when the shown numbers' data was fetched (data_as_of).",
    )
    attempt: dict[str, Any] | None = Field(
        default=None,
        description="Set when the latest refresh failed and the earlier result is still shown: {at, state, reason}.",
    )
    missing_columns: dict[str, list[str]] | None = Field(
        default=None,
        description="Columns of a certified query's MCP inputs that no row of your answer had, by input name.",
    )
    refusal: dict[str, Any] | None = Field(
        default=None,
        description="Why the numbers are not shown: {kind: needs_connection | forbidden | unavailable | "
        "budget_exhausted, source, connect_url?}.",
    )


class ArtifactDataFetch(_Out):
    name: str
    source: str
    tool: str
    rows_path: str
    columns: list[dict[str, Any]]
    paging: dict[str, Any] | None = None
    max_pages: int
    missing_rows_are_empty: bool = False
    key_column: str | None = None


class ArtifactVerification(_Out):
    status: str = Field(description="verified, unverified or lapsed.")
    reason: str | None = None
    kind: str
    metric_id: str | None = None
    metric_name: str | None = None
    approved_by_email: str | None = None
    certified_query_slug: str | None = None
    certified_query_title: str | None = None
    certified_by_email: str | None = None
    check_health: str | None = None
    last_check_at: str | None = None
    locked: bool | None = Field(
        default=None, description="A certified entry its author keeps on one version of the query."
    )
    behind: bool | None = Field(
        default=None, description="The locked version is older than the newest certification or definition."
    )
    missing_columns: dict[str, list[str]] | None = Field(
        default=None,
        description="Columns of a certified query's MCP inputs that no row of your answer had, by input name.",
    )
    data_as_of: str | None = None
    expires_at: str | None = None
    checked_at: str
    result_id: str | None = None


class ArtifactVerificationDetail(_Out):
    approval_id: str | None = None
    certification_id: str | None = None
    definition_hash: str | None = None
    compiled_sql: str | None = None
    params_echo: dict[str, Any] | None = None
    params_stored: dict[str, Any] | None = None
    resolved: dict[str, Any] | None = None
    compiler_version: int | None = None
    dependencies: list[dict[str, Any]] = Field(default_factory=list)


class ArtifactDataSnapshot(ArtifactQueryTiming):
    columns: list[Any] | None = None
    rows: list[Any] | None = None
    row_count: int | None = None
    truncated: bool | None = Field(
        default=None, description="Always false: a query over its row cap is an error, never part of its rows."
    )
    refreshed_at: str | None = None
    stale_seconds: int | None = None
    generation: int | None = None
    last_error: str | None = None
    error_code: str | None = Field(
        default=None,
        description="row_cap_exceeded when this query returns more rows than its cap: no rows, the reason in "
        "last_error, sibling queries unaffected.",
    )
    hint: str | None = Field(default=None, description="What to change when error_code is set.")
    verification: ArtifactVerification | None = None
    verification_detail: ArtifactVerificationDetail | None = Field(
        default=None,
        description="Compiled SQL and the tables read; only for a caller who may read every one of those tables.",
    )


class ArtifactDataResponse(_Out):
    mode: str
    queries: list[ArtifactDataQuery]
    generation: int
    refresh_min_interval_s: int
    can_refresh: bool
    next_allowed_at: str | None = None
    fetches: list[ArtifactDataFetch] | None = Field(
        default=None, description="The MCP tool fetches the queries over fetches read (viewer data mode only)."
    )
    computed_on_read: bool | None = Field(
        default=None,
        description=(
            "True when each read computes the caller's own numbers (viewer data mode): nothing is kept, no "
            "refresh is offered, and the numbers come from GET .../data/{name}."
        ),
    )
    snapshots: dict[str, ArtifactDataSnapshot | None]


class ArtifactRefreshQueued(_Out):
    job_id: str


class CodeReviewAuthor(_Out):
    user_id: str | None = None
    approved: bool
    group: str


class ArtifactCodeReview(_Out):
    artifact_id: str
    data_mode: str
    applies: bool
    version: int | None = None
    state: str | None = None
    data_released: bool
    author: CodeReviewAuthor
    author_message: str | None = None
    findings: list[dict[str, Any]]
    reviewer: str | None = None
    reviewer_display: str | None = None
    note: str | None = None
    policy: str | None = None
    current_policy: str
    requested_at: str | None = None
    reviewed_at: str | None = None
    automatic: bool
    message: str | None = None
    reader_version: int | None = Field(
        default=None,
        description="The version readers see and whose queries live data runs, when it is not the current version.",
    )
    readers_message: str | None = Field(
        default=None, description="Why readers see another version than this one, for the people who edit it."
    )
    previous_state: str | None = Field(default=None, description="On a re-run or an admin decision only.")


# ---------------------------------------------------------------------------
# Ask Agnes in Artifacts, phase 1 — agent read surface
# ---------------------------------------------------------------------------
class ArtifactPageLink(_Out):
    target: str
    resolved_page_id: str | None = None
    url: str | None = None
    status: Literal["resolved", "trashed", "unpublished", "unknown"]


class ArtifactContentResponse(_Out):
    artifact_id: str
    title: str | None = Field(default=None, description="The artifact's title — author-written, untrusted text.")
    share_id: str | None = None
    url: str | None = Field(default=None, description="Reader link; null when no reader host is configured.")
    version: int | None = None
    representation: str
    sha256: str
    total_chars: int
    offset: int
    truncated: bool
    next_offset: int | None = Field(
        default=None,
        description=(
            "Where the next page starts, on the original text; null once the page reaches the end. "
            "Page with this, never with offset + len(content)."
        ),
    )
    content: str
    links: list[ArtifactPageLink] | None = Field(
        default=None,
        description="Page links in the text with what each resolves to; absent when the text links to no page.",
    )
    links_omitted: Literal["too_large"] | None = Field(
        default=None,
        description="Set when the text is over artifacts.limits.max_link_rewrite_bytes and its links are not listed.",
    )
    html_available: bool | None = Field(
        default=None,
        description="True when this version's HTML page can be read with representation=html instead.",
    )


class ArtifactErrorConnection(_Out):
    key: str = Field(description="The source connection to connect, as Settings → Connections names it.")
    label: str = Field(description="The connection's display name.")


class ArtifactQueryResult(ArtifactQueryTiming):
    artifact_id: str | None = None
    title: str | None = Field(default=None, description="The artifact's title — author-written, untrusted text.")
    share_id: str | None = None
    url: str | None = Field(default=None, description="Reader link; null when no reader host is configured.")
    name: str
    mode: str
    columns: list[Any]
    rows: list[Any]
    row_count: int
    truncated: bool
    refreshed_at: str | None = Field(
        default=None,
        description="When the result shown was computed; null when the query failed and no result is shown.",
    )
    description: str | None = None
    error: str | None = None
    error_connection: ArtifactErrorConnection | None = Field(
        default=None,
        description=(
            "Viewer mode only: the caller's own source connection that refused the query "
            "(credential_missing or credential_expired)."
        ),
    )
    stale_seconds: int | None = Field(
        default=None, description="Age of a kept result, in seconds; absent when the read computed it."
    )
    complete: bool | None = Field(
        default=None, description="Queries over MCP tool fetches: false when the fetched data may be incomplete."
    )
    completeness: dict[str, Any] | None = Field(
        default=None, description="Queries over fetches: {complete, reason, fetches: {name: {complete, pages, rows}}}."
    )
    stale: bool | None = Field(default=None, description="Queries over fetches: an earlier result after a failed run.")
    run_date: str | None = Field(
        default=None, description="Queries over fetches and per-reader catalog queries: the UTC date the run resolved."
    )
    as_of: str | None = Field(
        default=None,
        description=(
            "Per-reader results: when the shown numbers' data was current (data_as_of of a certified entry or an "
            "approved metric where known, else when the result was computed)."
        ),
    )
    due: bool | None = Field(
        default=None,
        description=(
            "Per-reader kept results: true when the kept result is older than one refresh period or from an "
            "earlier UTC day; reads answer from the kept result and never refresh it. Absent when the read computed "
            "the result."
        ),
    )
    attempt: dict[str, Any] | None = Field(
        default=None,
        description="Set when the latest refresh failed and the earlier result is still shown: {at, state, reason}.",
    )
    refusal: dict[str, Any] | None = Field(
        default=None, description="Queries over fetches: why no numbers are shown (kind, source)."
    )
    verification: ArtifactVerification | None = None
    verification_detail: ArtifactVerificationDetail | None = Field(
        default=None,
        description="Compiled SQL and the tables read; only for a caller who may read every one of those tables.",
    )


class ArtifactFilteredRunRequest(BaseModel):
    filters: dict[str, Any] | None = Field(
        default=None,
        description=(
            'Dimension -> value or list of values: strings, numbers, booleans or {"date": "YYYY-MM-DD"}. '
            "One type per key, no nulls, no duplicates, at most 8 keys and 100 values per key. Reader filters "
            "intersect the entry's own filters, never replace them."
        ),
    )
    time_range: dict[str, Any] | None = Field(
        default=None,
        description="{from, to} ISO dates (UTC, half-open) or {last_days}; must lie within the entry's own range.",
    )
    params: dict[str, Any] | None = Field(
        default=None,
        description=(
            "For a sql entry that declares parameters: parameter name -> value, typed as declared. A date is "
            '"YYYY-MM-DD", "today", {"days_ago": N}, {"months_ago": N}, {"month_end_ago": N} or '
            '{"year_start": N}, resolved in UTC; values must lie within the declared min '
            "and max, and 'from' must not be after 'to'. Send at least one value; parameters left out take their "
            "defaults, and the defaults alone are the published result (GET .../data/{name})."
        ),
    )


class ArtifactFilteredRun(ArtifactQueryTiming):
    run_key: str = Field(
        description="The run; a fresh-... key names a run computed on read, which is not kept and cannot be polled."
    )
    status: str = Field(description="running, ready or failed.")
    name: str | None = None
    result_url: str | None = None
    max_wait_s: int | None = Field(
        default=None,
        description="On a 202 from the POST: how long the run may stay in flight, queue wait included; poll until then.",
    )
    mode: str | None = None
    columns: list[Any] | None = None
    rows: list[Any] | None = None
    row_count: int | None = None
    truncated: bool | None = None
    computed_at: str | None = None
    expires_at: str | None = None
    result_id: str | None = None
    filters: dict[str, Any] | None = Field(
        default=None,
        description="The effective filters and resolved time range, or the resolved parameters (`params`).",
    )
    error: str | None = None
    error_code: str | None = Field(
        default=None,
        description="On a failed run: row_cap_exceeded when the result would exceed the query's row cap, "
        "result_too_large when it reached the byte limit first; a run computed on read names every failure's code.",
    )
    verification: ArtifactVerification | None = None
    verification_detail: ArtifactVerificationDetail | None = None
    title: str | None = Field(default=None, description="The artifact's title — author-written, untrusted text.")
    share_id: str | None = None
    url: str | None = None


# ---------------------------------------------------------------------------
# comments
# ---------------------------------------------------------------------------
class ArtifactCommentMention(_Out):
    user_id: str
    name: str | None = None


class ArtifactCommentReactions(_Out):
    counts: dict[str, int] = Field(description="How many people gave each reaction: `up`, `down`, `heart`.")
    names: dict[str, list[str]] = Field(description="The display names of the people behind each count.")
    mine: Literal["up", "down", "heart"] | None = Field(default=None, description="The caller's own reaction.")


class ArtifactMentionablePerson(_Out):
    user_id: str
    email: str | None = None
    name: str | None = None


class ArtifactMentionablePeopleResponse(_Out):
    data: list[ArtifactMentionablePerson]


class ArtifactCommentReply(_Imported):
    id: str
    thread_id: str | None = None
    body: str
    author_user_id: str | None = None
    author_name: str | None = None
    created_at: Stamp | None = None
    mentions: list[ArtifactCommentMention] | None = None
    reactions: ArtifactCommentReactions | None = None
    mine: bool | None = None
    artifact_title: str | None = None
    url: str | None = None


class ArtifactCommentThread(_Imported):
    imported_status_by_name: str | None = None
    id: str
    artifact_id: str | None = None
    page_id: str | None = None
    page_canonical_id: str | None = None
    version_number: int | None = None
    selector: dict[str, Any] | None = None
    title: str | None = None
    body: str | None = None
    author_user_id: str | None = None
    author_name: str | None = None
    status: str | None = None
    addressed_in_version: int | None = None
    status_note: str | None = None
    status_by: str | None = None
    status_at: Stamp | None = None
    created_at: Stamp | None = None
    kind: str | None = None
    origin: str | None = None
    replies: list[ArtifactCommentReply] | None = None
    mentions: list[ArtifactCommentMention] | None = None
    reactions: ArtifactCommentReactions | None = None
    mine: bool | None = None
    anchor_stale: bool | None = Field(
        default=None,
        description="Passage threads only: true when the quoted text is no longer found exactly once in the version readers see.",
    )
    artifact_title: str | None = None
    url: str | None = None


class ArtifactCommentCounts(_Out):
    open: int
    addressed: int
    dismissed: int


class ArtifactCommentsResponse(_Out):
    data: list[ArtifactCommentThread]
    scope: str
    counts: ArtifactCommentCounts
    may_comment: bool
    may_moderate: bool
    page_passages: bool | None = Field(
        default=None,
        description="Passage comments can be made on the artifact's Pages, not only on its home document.",
    )
    guest_visibility: Literal["all", "own"] | None = Field(
        default=None,
        description="Set while invited guests can sign in to this artifact (switch `artifact_guests`): `all` when "
        "they see every thread, `own` when they see only the threads they start. Null without live guests.",
    )


# ---------------------------------------------------------------------------
# watches
# ---------------------------------------------------------------------------
class WatchChannelLastRun(_Out):
    id: str | None = None
    status: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    session_id: str | None = None
    started_at: str | None = None
    finished_at: str | None = None


class WatchChannel(_Out):
    """A watch channel without its signing key; ``secret`` only on create."""

    id: str
    user_id: str | None = None
    name: str | None = None
    target_kind: str | None = None
    url: str | None = None
    agent_id: str | None = None
    agent_slug: str | None = None
    instruction: str | None = None
    deliver_to: str | None = None
    digest_minutes: int | None = None
    active: bool | None = None
    failure_count: int | None = None
    last_delivery_at: Stamp | None = None
    last_status: str | None = None
    last_error: str | None = None
    created_at: Stamp | None = None
    is_default: bool | None = None
    auth_header_name: str | None = Field(default=None, description="The configured request header's name, if any.")
    auth_header_set: bool | None = Field(default=None, description="Whether an auth header is configured.")
    pending_count: int | None = None
    watch_count: int | None = None
    last_run: WatchChannelLastRun | None = None
    secret: str | None = Field(default=None, description="A URL channel's signing key — returned once, on create.")


class WatchSurfaces(_Out):
    agnes: bool
    telegram: bool
    slack: bool
    google_chat: bool | None = Field(default=None, description="Present only while Google Chat is on for the instance.")


class WatchSurfaceStatus(_Out):
    agnes: str
    telegram: str
    slack: str
    google_chat: str | None = Field(
        default=None,
        description="ready, not_linked, not_reachable or not_configured; "
        "present only while Google Chat is on for the instance.",
    )


class WatchChannelsResponse(_Out):
    data: list[WatchChannel]
    agent_runs_available: bool
    default_channel_id: str | None = None
    surfaces: WatchSurfaces
    surface_status: WatchSurfaceStatus
    max_channels: int
    manager_events: bool = Field(
        default=False,
        description="Read and Expiry may be added to a watch on an artifact the caller can manage.",
    )


class ArtifactWatch(_Out):
    """One watch, joined with its channel's name, state and delivery status."""

    id: str
    artifact_id: str | None = None
    artifact_title: str | None = Field(default=None, description="GET /api/me/artifact-watches only.")
    user_id: str | None = None
    channel_id: str | None = None
    events: list[str] | None = None
    last_status: str | None = None
    last_error: str | None = None
    last_event_at: Stamp | None = None
    created_at: Stamp | None = None
    channel_name: str | None = None
    target_kind: str | None = None
    channel_active: bool | None = None
    digest_minutes: int | None = None
    agent_slug: str | None = None
    deliver_to: str | None = None
    channel_is_default: bool | None = None
    channel_last_status: str | None = None
    channel_last_error: str | None = None
    channel_last_delivery_at: Stamp | None = None


class MyWatchesResponse(_Out):
    data: list[ArtifactWatch]


class ArtifactWatchesResponse(_Out):
    data: list[ArtifactWatch]
    scope: str


# ---------------------------------------------------------------------------
# admin
# ---------------------------------------------------------------------------
class ArtifactUsageTotals(_Out):
    artifacts: int
    versions: int
    bytes: int


class ArtifactOwnerUsage(ArtifactUsageTotals):
    owner_user_id: str


class ArtifactStoreStatus(_Out):
    ok: bool
    backend: str | None = None
    endpoint: str | None = None
    bucket: str | None = None
    credential_source: str
    error: Literal["auth", "not_found", "timeout", "unreachable", "misconfigured", "unknown"] | None = None
    error_class: str | None = None
    latency_ms: int
    checked_at: datetime | None = None
    write_checked: bool = False


class ArtifactUsageResponse(_Out):
    owners: list[ArtifactOwnerUsage]
    instance: ArtifactUsageTotals
    bucket: str | None = None
    store: ArtifactStoreStatus | None = None


class SummariesModelInfo(_Out):
    configured: bool
    provider: str | None = None
    model: str | None = None
    endpoint: str | None = None


class SummariesSettingsResponse(_Out):
    llm_enabled: bool
    locked_by_env: str | None = None
    model: SummariesModelInfo


class CodeReviewModelOption(_Out):
    id: str
    label: str


class CodeReviewModelsResponse(_Out):
    provider: str | None = Field(default=None, description="anthropic | openai_compat | vertex; null = none configured")
    default_model: str | None = Field(default=None, description="the model in the AI settings (used when empty)")
    current_model: str = Field(description="the saved artifacts.code_review.model; empty = the default")
    models: list[CodeReviewModelOption]
    source: str = Field(description="provider (listed live) | curated (derived from the code)")


class CodeReviewModelTestResponse(_Out):
    ok: bool
    provider: str | None = None
    model: str | None = None
    latency_ms: int | None = None
    reason: str | None = Field(default=None, description="short failure code; null when ok")
    detail: str


class ArtifactsGcResponse(_Out):
    status: str = Field(description="queued | skipped")
    jobs: dict[str, str] | None = Field(default=None, description="job kind -> job id, when queued")
    reason: str | None = Field(default=None, description="why it was skipped")


# ---------------------------------------------------------------------------
# design systems
# ---------------------------------------------------------------------------
class DesignSystemOut(_Out):
    id: str
    slug: str | None = None
    name: str | None = None
    description: str | None = None
    owner_user_id: str | None = None
    owner_email: str | None = None
    owner_name: str | None = None
    guide_url: str | None = Field(
        default=None, description="Rendered style guide on the reader host; null when no reader host is configured."
    )
    forked_from: dict[str, Any] | None = None
    next_version: int | None = None
    head_version: int | None = None
    created_at: Stamp | None = None
    updated_at: Stamp | None = None
    swatches: dict[str, str | list[str]] | None = Field(
        default=None,
        description="The head version's role values (colours, font stacks, radius, chart palette); "
        "absent when there is no version or its bundle cannot be read.",
    )
    font_links: list[str] | None = Field(
        default=None,
        description="Stylesheets that load the head version's fonts, as URLs the app can link: "
        "only Agnes's bundled font stylesheet; external font links are never emitted.",
    )


class DesignSystemResolved(_Out):
    ref: str = Field(description="The canonical, immutable reference: the design system's id and a version number.")
    name: str
    version: int
    head_version: int | None = None
    page_fonts: dict[str, str] = Field(
        default_factory=dict,
        description="Bundled font families the page takes from this version, by role (heading, body); a role the "
        "design system does not name in a bundled family is absent and the page uses its default.",
    )


class DesignSystemsListResponse(_Out):
    data: list[DesignSystemOut]
    reader_host_configured: bool = Field(
        default=False, description="Whether artifacts.host is set — governs each row's guide_url."
    )


class DesignSystemExampleOut(_Out):
    slug: str
    name: str
    description: str | None = None


class DesignSystemExamplesResponse(_Out):
    data: list[DesignSystemExampleOut]


class DesignSystemVersionSummary(_Out):
    number: int
    bundle_bytes: int | None = None
    author_user_id: str | None = None
    created_at: Stamp | None = None


class DesignSystemDetail(DesignSystemOut):
    versions: list[DesignSystemVersionSummary]


class DesignSystemVersionCreated(_Out):
    design_system_id: str | None = None
    number: int
    bundle_key: str | None = None
    bundle_sha256: str | None = None
    bundle_bytes: int | None = None
    author_user_id: str | None = None
    created_at: Stamp | None = None
    warnings: list[dict[str, str]]


class DesignSystemCreated(DesignSystemOut):
    version: DesignSystemVersionCreated | None = None


class ArtifactLinkItem(_Out):
    id: str
    title: str
    status: str | None
    kind: str = Field(description="reference (found in the document's own links) or related (added by hand).")
    source_version: int | None = Field(
        default=None, description="For a reference: the version of the linking artifact the link was found in."
    )
    created_at: Stamp | None = None


class ArtifactLinksResponse(_Out):
    related: list[ArtifactLinkItem]
    references: list[ArtifactLinkItem]
    referenced_by: list[ArtifactLinkItem]


class ArtifactNearbyOpen(_Out):
    tool: Literal["artifact_page_section_read", "artifact_page_read", "artifact_read"] = Field(
        description="The read tool that opens the matched place: the exact Page section when its id is known, "
        "otherwise the Page or the home document, where the snippet says what to look for."
    )
    artifact_id: str
    page_id: str | None = None
    section_id: str | None = None


class ArtifactNearbyPair(_Out):
    source_heading: str = Field(description="Heading path of the matched section of the source; empty without one.")
    source_page_id: str | None = Field(
        default=None, description="The source section's Page; null for the home document."
    )
    heading: str = Field(description="Heading path of the matched section of the result; empty without one.")
    page_id: str | None = Field(default=None, description="The result section's Page; null for the home document.")
    snippet: str = Field(description="The start of the result section as plain text, at most 240 characters.")
    open: ArtifactNearbyOpen


class ArtifactNearbyTopPair(_Out):
    source_heading: str = Field(description="Last part of the source section's heading path; empty without one.")
    heading: str = Field(description="Last part of the result section's heading path; empty without one.")


class ArtifactNearbyExplanation(_Out):
    coverage_pct: int = Field(
        description="The score as a whole percentage, 0 to 100; at section level the section similarity."
    )
    top_pair: ArtifactNearbyTopPair | None = Field(default=None, description="The strongest matched pair.")
    shared_terms: list[str] = Field(
        description="Up to 6 lower-case words or two-word phrases found in both sides of the matched pairs, "
        "excluding stopwords, numbers and words of the titles and headings, most frequent first; may be empty."
    )
    sentence: str = Field(description="One English sentence built from the three fields above.")


class ArtifactNearbyItem(_Out):
    artifact_id: str
    title: str
    page_id: str | None = Field(default=None, description="The Page compared, at Page and section level.")
    page_title: str | None = None
    score: float = Field(
        description="Share of the source covered by the result, 0 to 1, weighted by section length. "
        "Directional, and not a probability of a duplicate."
    )
    matched: int = Field(description="How many source sections found a close section in the result.")
    already_linked: bool = Field(description="A reference or related link already joins the two artifacts.")
    pairs: list[ArtifactNearbyPair]
    explanation: ArtifactNearbyExplanation = Field(
        description="Why the result is close, computed from the matched sections without calling a model."
    )


class ArtifactNearbySource(_Out):
    artifact_id: str
    page_id: str | None = None
    heading: str | None = None


class ArtifactNearbyIndex(_Out):
    status: Literal["ok", "not_configured", "pending", "model_changed", "not_indexable", "deadline", "unavailable"]
    reason: str | None = None
    partial: bool = Field(
        description="Some artifacts you may read were left out because their index is stale or built "
        "with another model."
    )


class ArtifactNearbyResponse(_Out):
    level: Literal["artifact", "page", "section"]
    source: ArtifactNearbySource
    index: ArtifactNearbyIndex
    data: list[ArtifactNearbyItem]
    has_more: bool
    next_cursor: str | None = None


class ArtifactReviewOwner(_Out):
    id: str
    name: str | None = None
    active: bool = Field(description="False when the owner's account is deactivated.")


class ArtifactReviewSpace(_Out):
    id: str
    title: str


class ArtifactReviewOpens(_Out):
    total: int
    unique: int


class ArtifactReviewSameTitle(_Out):
    count: int = Field(description="Other artifacts you may read with the same title, ignoring case and spaces.")
    ids: list[str] = Field(description="Up to 5 of their ids.")
    truncated: bool


class ArtifactReviewRow(_Out):
    id: str
    title: str
    origin: str
    owner: ArtifactReviewOwner
    spaces: list[ArtifactReviewSpace] = Field(description="The Spaces it is in that you may read.")
    original_updated_at: datetime | None = Field(
        default=None, description="The source system's last change, for an imported artifact."
    )
    last_edit_in_agnes: datetime | None = Field(
        default=None,
        description="The last change made in Agnes: for an imported artifact null until someone publishes here; "
        "otherwise the latest of the home document and its Pages.",
    )
    effective_updated_at: datetime | None = None
    age_bucket: Literal["under_90_days", "90_to_365_days", "1_to_3_years", "over_3_years", "unknown"]
    inbound_references: int = Field(
        description="References found in the home documents of other artifacts you may read. Pages are not "
        "scanned, so zero does not prove that nothing links here."
    )
    related_links: int = Field(description="Related links to or from other artifacts you may read.")
    opens_180d: ArtifactReviewOpens | None = Field(
        default=None, description="Opens in the last 180 days; null where you may not see the artifact's readership."
    )
    same_title: ArtifactReviewSameTitle
    can_trash: bool = Field(description="You may move it to the trash.")


class ArtifactReviewSpaceCount(_Out):
    id: str
    title: str
    count: int


class ArtifactReviewSummary(_Out):
    total: int
    by_origin: dict[str, int]
    owner_active: int
    owner_inactive: int
    by_age: dict[str, int]
    zero_inbound_references: int
    with_same_title: int
    by_space: list[ArtifactReviewSpaceCount] = Field(description="The 20 Spaces you may read holding most rows.")


class ArtifactReviewResponse(_Out):
    data: list[ArtifactReviewRow]
    total: int
    limit: int
    offset: int
    has_more: bool
    next_cursor: str | None = Field(default=None, description="Pass back as cursor for the next page; null at the end.")
    sort: Literal["oldest", "newest", "inbound", "opens", "title"]
    summary: ArtifactReviewSummary


class ArtifactReviewTrashRequest(BaseModel):
    """``ids`` (1-100, unique) to move to the trash; ``dry_run`` reports what would happen and changes nothing."""

    ids: list[Annotated[str, Field(min_length=1, max_length=200)]] = Field(min_length=1, max_length=100)
    dry_run: bool = False


class ArtifactReviewLinkedFrom(_Out):
    id: str
    title: str
    kind: Literal["reference", "related"]


class ArtifactReviewTrashItem(_Out):
    id: str
    result: Literal["trashed", "would_trash", "already_trashed", "forbidden", "not_found", "error"]
    code: str | None = None
    retryable: bool | None = None
    linked_from: list[ArtifactReviewLinkedFrom] | None = Field(
        default=None, description="Dry run only: up to 10 artifacts you may read that link to it."
    )
    linked_from_truncated: bool | None = None
    linked_from_error: bool | None = Field(
        default=None, description="Dry run only: true when the links could not be read; linked_from is then null."
    )


class ArtifactReviewTrashResponse(_Out):
    dry_run: bool
    data: list[ArtifactReviewTrashItem]
    counts: dict[str, int]


class ArtifactRelatedCreated(_Out):
    id: str
    title: str
    status: str | None
    created: bool


class ArtifactImportAccepted(_Out):
    artifact_id: str
    import_state: Literal["importing", "failed", "complete"]


class ArtifactImportStatus(_Out):
    artifact_id: str
    import_state: Literal["importing", "failed", "complete"]
    phase: str | None = None
    progress: dict[str, int] = Field(default_factory=dict)
    error: str | None = None
    report: dict[str, Any] | None = None


class ArtifactContextNode(_Out):
    id: str
    type: str = Field(description="Node type: artifact or decision.")
    title: str
    status: str | None = None
    outcome: str | None = Field(default=None, description="Decision nodes only: accepted, rejected or deferred.")
    superseded: bool | None = Field(default=None, description="Decision nodes only: a newer decision replaces it.")
    is_center: bool


class ArtifactContextEdge(_Out):
    source: str
    target: str
    kind: str = Field(
        description="related or reference between artifacts; decision (artifact to decision); "
        "supersedes (newer decision to older)."
    )


class ArtifactContextResponse(_Out):
    nodes: list[ArtifactContextNode]
    edges: list[ArtifactContextEdge]


class ArtifactKnowledgeArtifact(_Out):
    id: str
    share_id: str | None = None
    title: str | None = None
    status: str | None = None
    visibility: str | None = None
    head_mode: str | None = None
    head_version: int | None = None
    latest_version: int | None = Field(
        default=None, description="The newest live version, which differs from head_version while the head is pinned."
    )
    head_summary: str | None = None
    head_keywords: list[str]
    design_system_ref: str | None = None
    content_system_ref: str | None = None
    writing_style_ref: str | None = None
    data_mode: str
    updated_at: Stamp | None = None
    url: str | None = None


class ArtifactKnowledgeHeading(_Out):
    level: int
    text: str = Field(description="The heading as plain text, without Markdown markup.")
    offset: int = Field(
        description="Character offset (not bytes) where the heading starts in the Markdown source of the revision, "
        "the text artifact_read returns."
    )
    id: str | None = Field(
        default=None,
        description="The section id for the page section tools; present only when the caller may read the source.",
    )
    parent_id: str | None = Field(
        default=None, description="The id of the enclosing section; present together with id."
    )


class ArtifactKnowledgeOutline(_Out):
    version: int | None = None
    revision: int | None = Field(default=None, description="The revision the headings and offsets belong to.")
    representation: str | None = None
    total_chars: int
    status: Literal["ok", "no_source", "too_many", "unavailable"] | None = Field(
        default=None,
        description="ok when headings come from the revision's section map; no_source when the revision keeps no "
        "Markdown source; too_many when it has more sections than the instance lists; unavailable otherwise.",
    )
    error: str | None = None
    headings: list[ArtifactKnowledgeHeading]


class ArtifactKnowledgeDecision(_Out):
    id: str
    title: str | None = None
    outcome: str | None = None
    statement: str | None = None
    statement_truncated: bool
    decided_by_name: str | None = None
    decided_at: Stamp | None = None
    page_id: str | None = None
    version_number: int | None = None


class ArtifactKnowledgeDecisions(_Out):
    current: list[ArtifactKnowledgeDecision]
    superseded_count: int


class ArtifactKnowledgeComment(_Out):
    id: str
    status: str | None = None
    kind: str | None = None
    origin: str | None = None
    author_name: str | None = None
    page_id: str | None = None
    version_number: int | None = None
    addressed_in_version: int | None = None
    quote: str | None = None
    title: str | None = None
    body: str | None = None
    body_truncated: bool
    reply_count: int
    created_at: Stamp | None = None
    url: str | None = None


class ArtifactKnowledgeComments(_Out):
    scope: str | None = Field(default=None, description="all, or own when the caller sees only their own comments.")
    counts: ArtifactCommentCounts | None = None
    open: list[ArtifactKnowledgeComment]
    recent: list[ArtifactKnowledgeComment]


class ArtifactKnowledgeVersion(_Out):
    number: int
    title: str | None = None
    note: str | None = None
    author_user_id: str | None = None
    author_agent_id: str | None = None
    base_version: int | None = None
    finalized_at: Stamp | None = None


class ArtifactKnowledgeVersions(_Out):
    total: int
    data: list[ArtifactKnowledgeVersion]


class ArtifactKnowledgeQuery(_Out):
    name: str
    description: str | None = None
    refreshed_at: str | None = None
    stale_seconds: int | None = None
    row_count: int | None = None
    last_error: str | None = None
    sql: str | None = Field(default=None, description="Editors only.")


class ArtifactKnowledgeLiveData(_Out):
    mode: str
    error: str | None = None
    queries: list[ArtifactKnowledgeQuery]


class ArtifactKnowledgeOmitted(_Out):
    section: str
    count: int
    reason: str = Field(description="budget, cap, truncated or superseded.")
    mcp: str = Field(description="The MCP call that reads what was left out.")
    cli: str = Field(description="The CLI command that reads what was left out.")


class ArtifactKnowledgeAsOf(_Out):
    head_version: int | None = None
    generated_at: str


class ArtifactKnowledgePage(_Out):
    reader_url: str | None = None
    source_type: Literal["markdown", "html", "sheet"] = "markdown"
    id: str
    canonical_id: str | None = None
    kind: Literal["home", "page"] | None = None
    title: str
    head_version: int | None = None
    summary: str | None = None
    keywords: list[str] = Field(default_factory=list)
    backlink_count: int = 0
    mcp: str
    cli: str


class ArtifactKnowledgePages(_Out):
    total: int
    backlinks_complete: bool = True
    data: list[ArtifactKnowledgePage]


class ArtifactKnowledgeSpaceMember(_Out):
    group_label: str | None = None
    url: str | None = None
    id: str
    title: str
    mcp: str
    cli: str


class ArtifactKnowledgeSpace(_Out):
    navigation_enabled: bool | None = None
    index_error: Literal["space_index_too_large"] | None = Field(
        default=None,
        description="The effective index is unavailable; the knowledge bundle retains a bounded member preview and other content.",
    )
    home_mode: Literal["authored", "index"] | None = None
    index_layout: Literal["cards", "compact", "list"] | None = None
    revision: int | None = None
    index_mcp: str | None = None
    index_cli: str | None = None
    next_offset: int | None = None
    is_space: bool
    partial: bool
    members: list[ArtifactKnowledgeSpaceMember]


class ArtifactKnowledgeResponse(_Out):
    pages: ArtifactKnowledgePages
    space: ArtifactKnowledgeSpace
    artifact: ArtifactKnowledgeArtifact
    outline: ArtifactKnowledgeOutline
    decisions: ArtifactKnowledgeDecisions
    comments: ArtifactKnowledgeComments
    links: ArtifactLinksResponse
    versions: ArtifactKnowledgeVersions
    live_data: ArtifactKnowledgeLiveData | None = None
    omitted: list[ArtifactKnowledgeOmitted]
    as_of: ArtifactKnowledgeAsOf
    max_chars: int


class ArtifactReachWho(_Out):
    text: str
    detail: str | None = None


class ArtifactReachData(_Out):
    text: str
    account_id: str | None = None
    account_name: str | None = None


class ArtifactReach(_Out):
    who: ArtifactReachWho
    data: ArtifactReachData
    checks: list[ArtifactReachCheck]
    ok: bool | None = None
    password_badge: str | None = None
    password_inert_note: str | None = None


class ArtifactChatAgentOption(_Out):
    value: str
    label: str


class ArtifactChatQuestionsLimits(_Out):
    max: int
    max_chars: int


class ArtifactSharedGroup(_Out):
    id: str
    name: str
    level: str
    is_everyone: bool = False
    members: int | None = None


class ArtifactSharedPerson(_Out):
    user_id: str
    name: str
    level: str


class ArtifactCadenceChoice(_Out):
    seconds: int
    label: str


class ArtifactDataPanel(_Out):
    settings: ArtifactDataSettings | None = None
    backing_accounts: list[ArtifactBackingAccount] = Field(default_factory=list)
    other_service_accounts: int = 0
    remote_tables_available: bool = False
    viewer_authors: ArtifactViewerAuthors
    cadence_choices: list[ArtifactCadenceChoice] = Field(default_factory=list)


class ArtifactAskContext(_Out):
    title: str
    back_url: str = Field(
        description="The artifact page, or its reader link for a caller admitted only by the public link."
    )
    discuss_url: str | None = Field(
        default=None, description="The artifact's Discuss conversation; null when the caller may not start a chat."
    )


class ArtifactPageContext(_Out):
    settings_redesign_enabled: bool = False
    quick_share_enabled: bool = Field(
        default=False,
        description="Share opens the share dialog and access requests are answered with a role "
        "(rollout switch `artifact_quick_share`).",
    )
    guests_enabled: bool = Field(
        default=False,
        description="Artifact guests are rolled out on this instance (switch `artifact_guests`, Postgres only), "
        "so Editors see the Guests section.",
    )
    space_reader_enabled: bool = False
    knowledge_spaces_enabled: bool = False
    imported_first: bool = False
    confluence_import_enabled: bool = False
    is_space: bool = False
    has_pages: bool = False
    level: Literal["read", "contribute", "manage", "owner", "admin"]
    is_owner: bool
    is_page_admin: bool
    owner_label: str
    threads_open: int
    my_tags: list[str] | None = Field(
        default=None, description="The caller's private labels; null when labels are unavailable or it is in the trash."
    )
    can_edit_summary: bool
    summary_ai_available: bool
    tags_link_to_list: bool
    public_links: bool
    ask_url: str | None = None
    fold_url: str | None = Field(
        default=None, description="Chat that folds a comment into a new version; Editors on a live artifact only."
    )
    edit: ArtifactEditEntry | None = None
    page_edit: ArtifactEditEntry | None = Field(
        default=None,
        description="The edit entry of the Page named by the page query parameter; null when it cannot be edited.",
    )
    reach: ArtifactReach
    chat_switch: bool = False
    remind_agent_ref: str | None = Field(default=None, description="Editors only: the reminder agent's slug.")
    author_slides: int | None = Field(
        default=None, description="Editors only: slides the head version marks itself; 0 when it marks none."
    )
    chat_agent_options: list[ArtifactChatAgentOption] = Field(default_factory=list)
    chat_questions_limits: ArtifactChatQuestionsLimits | None = None
    reader_menu_items: list[ArtifactReaderMenuItem] = Field(default_factory=list)
    data_panel: ArtifactDataPanel | None = None
    shared_groups: list[ArtifactSharedGroup] = Field(default_factory=list)
    shared_people: list[ArtifactSharedPerson] = Field(
        default_factory=list, description="Direct (per-person) grants; named to the owner or an admin only."
    )
    shared_people_count: int = Field(default=0, description="How many people the artifact is shared with directly.")
    head_content_system: ArtifactHeadSystem | None = Field(
        default=None, description="The content system the head version was written with; null when it has none."
    )
    head_design_system: ArtifactHeadSystem | None = Field(
        default=None, description="The design system the head version was written with; null when it has none."
    )
