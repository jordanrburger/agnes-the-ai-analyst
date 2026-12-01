from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, WithJsonSchema

from app.api.artifacts import _actor, _require_read, _service, _translate
from app.artifacts.access import human_id, require_artifact_level, require_artifacts_enabled
from app.auth.dependencies import get_current_user
from src.artifacts.artifact_edit import MAX_KEY_CHARS, MAX_OPS, MAX_OUTLINE_LIMIT
from src.artifacts.composed_publish import MAX_PART_PAGE_CHARS, PART_PAGE_CHARS
from src.artifacts.edit_ops import ops_schema, take_schema
from src.artifacts.errors import ArtifactError
from src.audit_helpers import log_safe


def _require_switch(user: Any = Depends(get_current_user)) -> None:
    from src.artifacts.artifact_edit import enabled

    if not enabled():
        raise HTTPException(
            status_code=404,
            detail={
                "error": "artifact_content_and_design_separation_disabled",
                "message": "Editing artifacts this way is turned off on this instance",
            },
        )


_require_look_lock_owner = require_artifact_level(
    "owner",
    message="Only the artifact's owner can lock or unlock its look.",
    hint="Ask the artifact's owner to lock or unlock it.",
)


_require_manage = require_artifact_level("manage")


def _require_working_copy_manager(
    request: Request, artifact_id: str = Path(), user: Any = Depends(get_current_user)
) -> tuple[Any, dict, str]:
    from src.artifacts.html_working_copies import enabled as panel_enabled

    if not panel_enabled():
        raise HTTPException(
            status_code=404,
            detail={
                "error": "artifact_agnes_panel_disabled",
                "message": "Working copies are turned off on this instance",
            },
        )
    try:
        return _require_manage(request, artifact_id, user)
    except HTTPException as exc:
        if exc.status_code == 403:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"}) from exc
        raise


router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(require_artifacts_enabled), Depends(_require_switch)],
)


class EditRequest(BaseModel):
    base_version: int = Field(ge=1)
    from_version: int | None = Field(default=None, ge=1)
    ops: Annotated[list[dict[str, Any]], WithJsonSchema(ops_schema())] = Field(max_length=MAX_OPS)
    idempotency_key: str = Field(min_length=1, max_length=MAX_KEY_CHARS)
    note: str | None = None
    take: Annotated[dict[str, int] | None, WithJsonSchema(take_schema())] = None
    to: Literal["version", "working_copy"] = "version"


class PartHashes(BaseModel):
    before_sha256: str | None = None
    after_sha256: str | None = None


class CompanionHashes(PartHashes):
    state: Literal["none", "patched"]


class EditParts(BaseModel):
    html: PartHashes
    companion: CompanionHashes


class PartChange(PartHashes):
    changed: bool


class ComposedEditParts(BaseModel):
    design: PartChange
    behaviour: PartChange
    content: PartChange
    data: dict[str, PartChange]
    html: PartHashes


class AgainstBase(BaseModel):
    design_unchanged: bool
    behaviour_unchanged: bool


class EditReceipt(BaseModel):
    version: int
    from_version: int | None = None
    base_version: int | None = None
    pinned_head: int | None = None
    parts: EditParts | ComposedEditParts
    markup_unchanged: bool
    text_changes: int
    notice: str
    kind: Literal["composed"] | None = None
    design_unchanged: bool | None = None
    behaviour_unchanged: bool | None = None
    structure_unchanged: bool | None = None
    data_changed: list[str] | None = None
    taken: dict[str, int] | None = None
    against_base: AgainstBase | None = None
    warnings: list[str] | None = None
    metadata_changed: list[Literal["title", "summary", "keywords"]] | None = None
    summary: str


class EditResult(BaseModel):
    artifact_id: str
    published_version: int
    head_version: int | None = None
    head_pinned: bool
    replayed: bool
    receipt: EditReceipt


class WorkingCopyEditResult(BaseModel):
    artifact_id: str
    target: Literal["working_copy"]
    working_copy_id: str | None = None
    working_copy_revision: int
    base_version: int
    head_version: int | None = None
    head_pinned: bool
    readers_see_version: int | None = None
    replayed: bool
    receipt: dict[str, Any]


class WorkingCopyRevision(BaseModel):
    revision: int
    before_revision: int | None = None
    content_sha256: str
    text_changes: int | None = None
    summary: str | None = None
    restored_from: int | None = None
    undid: int | None = None
    chat_session_id: str | None = None
    turn_id: str | None = None
    created_at: datetime | None = None


class WorkingCopyTurn(BaseModel):
    chat_session_id: str
    turn_id: str
    before_revision: int
    after_revision: int
    clean: bool
    undoable: bool | None = Field(
        default=None,
        description="False when a later change edits the same text, so this one can't be undone on its own.",
    )


class WorkingCopyChangeItem(BaseModel):
    old: str = ""
    new: str = ""
    before: str = ""


class WorkingCopyChanges(BaseModel):
    text: int = 0
    formatting: int = 0
    items: list[WorkingCopyChangeItem] = []


class WorkingCopyRead(BaseModel):
    id: str
    artifact_id: str
    kind: Literal["html", "composed", "markdown"]
    base_version: int
    head_version: int | None = None
    head_pinned: bool
    readers_see_version: int | None = None
    stale: bool
    revision: int
    created_at: datetime | None = None
    updated_at: datetime | None = None
    revisions: list[WorkingCopyRevision]
    turns: list[WorkingCopyTurn] = []
    has_changes: bool = True
    changes: WorkingCopyChanges = WorkingCopyChanges()


class WorkingCopyPublishRequest(BaseModel):
    expected_revision: int = Field(ge=1)
    overwrite: bool = False
    note: str | None = Field(default=None, max_length=2000)
    working_copy_id: str | None = Field(default=None, max_length=64)


class WorkingCopyPublishResult(BaseModel):
    artifact_id: str
    published_version: int
    from_revision: int
    overwrote: bool
    working_copy_discarded: bool
    replayed: bool


class WorkingCopyRestoreRequest(BaseModel):
    revision: int = Field(ge=0)
    expected_revision: int = Field(ge=1)
    only: int | None = Field(
        default=None,
        ge=1,
        description="Undo just the change that made this revision from `revision`, keeping later changes.",
    )
    working_copy_id: str | None = Field(
        default=None,
        max_length=64,
        description="The working copy this restore is for; a copy discarded and replaced since answers 404.",
    )


class OutlineSpan(BaseModel):
    id: str
    index: int
    text: str
    chars: int
    truncated: bool
    path: str
    heading: str | None = None
    before: str | None = None
    after: str | None = None
    duplicates: int
    occurrence: int
    section_id: str | None = Field(
        default=None,
        description="The home section this text belongs to, for the page section tools; null unless the caller may "
        "read the source and the page's headings align exactly with the section map of this version.",
    )


class VersionOutline(BaseModel):
    artifact_id: str
    version: int
    working_copy_revision: int | None = None
    kind: Literal["html", "markdown"]
    html_sha256: str
    total_spans: int
    data: list[OutlineSpan]
    has_more: bool
    next_cursor: str | None = None


class ComposedOutlineBlock(BaseModel):
    id: str
    tag: str
    parent: str | None = None
    depth: int
    text: str
    chars: int
    truncated: bool
    dataset: str | None = None
    duplicates: int
    occurrence: int
    section_id: str | None = Field(
        default=None,
        description="The home section this block belongs to, for the page section tools; null unless the caller may "
        "read the source and the content's headings align exactly with the section map of this version.",
    )


class OutlineDataset(BaseModel):
    name: str
    sha256: str
    bytes: int
    schema_: dict[str, Any] = Field(alias="schema", serialization_alias="schema")
    rows: int | None = None

    model_config = ConfigDict(populate_by_name=True)


class OutlinePart(BaseModel):
    part: Literal["design", "behaviour", "content"]
    sha256: str
    bytes: int


class LookLock(BaseModel):
    locked: bool
    design_sha256: str | None = None
    behaviour_sha256: str | None = None
    version: int | None = None
    locked_at: str | None = None


class ComposedOutline(BaseModel):
    artifact_id: str
    version: int
    working_copy_revision: int | None = None
    kind: Literal["composed"]
    html_sha256: str | None = None
    manifest_sha256: str
    design_system: str | None = None
    parts: list[OutlinePart]
    datasets: list[OutlineDataset]
    look_lock: LookLock
    total_blocks: int
    data: list[ComposedOutlineBlock]
    has_more: bool
    next_cursor: str | None = None


class PartRead(BaseModel):
    artifact_id: str
    version: int
    working_copy_revision: int | None = None
    part: Literal["design", "behaviour", "content", "data", "manifest"]
    name: str | None = None
    sha256: str
    media_type: str
    total_chars: int
    offset: int
    text: str
    next_offset: int | None = None


class LockRequest(BaseModel):
    locked: bool


class LockResult(LookLock):
    artifact_id: str


@router.post("/{artifact_id}/edits", response_model=EditResult | WorkingCopyEditResult)
def create_edit(
    body: EditRequest, request: Request, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)
) -> dict:
    """Apply edit operations to one version of an HTML artifact and publish the result as the new version.

    Editor access or an agent content grant. `ops` holds the operations, each typed in the schema; on a
    single HTML page the only one is `{"op": "replace_text", "old": ..., "new": ...}` or `{"op": "replace_text", "span": ..., "new": ...}` with a
    span id from `GET .../versions/{n}/outline`. `old` is text exactly as a reader sees it and must match once
    inside one text node; text in scripts, styles, comments, attributes, the page title, form fields, templates
    and SVG is never changed, and every byte outside the matched text stays as it was. `from_version` (default
    `base_version`) is the version whose page is edited; `base_version` must be the newest version
    (`409 base_not_head`). A Markdown companion is patched the same way or the edit is refused with
    `409 companion_conflict`. Every success answers with a server receipt: the hashes of the page and the
    companion before and after, whether markup stayed byte for byte, the number of text changes and, when the
    head is pinned elsewhere, the version readers still see. Retrying with the same `idempotency_key` returns
    the first receipt; the same key with a different request answers `409 idempotency_conflict`. An unknown
    operation answers `422 unsupported_op` listing the supported ones; an operation with a missing or unknown
    field answers `422 invalid_edit` with that operation's `required_fields`, `optional_fields` and one valid
    `example`. The receipt's `summary` is one sentence ready to quote and its `notice` names the render step
    (`POST /api/render-jobs`), because how the page looks is not checked. Answers
    `404 artifact_content_and_design_separation_disabled` while the switch is off.

    `{"op": "set_meta", "title"?, "summary"?, "keywords"?}` (at most one per edit, on single HTML and composed
    versions) changes the published version's title, summary or keywords in the same new version as the other
    operations, or alone. The values not sent are the newest version's, never `from_version`'s; an empty
    `summary` or `keywords` clears it and an empty `title` answers `422 invalid_edit`. It never changes access,
    data, mode or design. Sending a title needs Editor access. The receipt's `metadata_changed` lists the fields
    that differ from the newest version. `to: working_copy` refuses it with `422 invalid_edit`.

    On a composed version the operations also include `set_text {block_id, text}`, `insert_block {html, after?,
    before?}`, `delete_block {block_id}`, `set_block {block_id, html}`, `set_data {dataset, json_pointer, value}`,
    `put_data {dataset, json}` (`json: null` removes the dataset) and `patch_part {part: design|behaviour, old,
    new}`; they apply in order. `take {design?: N, behaviour?: N}` copies those parts from version N first and is
    refused with `422 take_incompatible` when they refer to blocks, datasets or components the content lacks.
    The composed receipt adds `design_unchanged`, `behaviour_unchanged`, `structure_unchanged`, `data_changed`
    and per-part hashes. A locked look answers `409 look_locked` when the design or behaviour part would change.

    `to` is `version` (default, the behaviour above) or `working_copy`: the edit then lands in the caller's private
    working copy of this artifact, started from the newest version on the first edit, and nothing is published;
    readers keep seeing the version they see now. It needs manage access (`403 insufficient_level` otherwise) and
    does not wait for a publish in flight. The answer is `{artifact_id, target: "working_copy",
    working_copy_revision, base_version, head_version, head_pinned, readers_see_version, replayed, receipt}` with no
    `published_version`; the receipt's `summary` is one plain sentence ready to quote.
    `base_version` must be the version the working copy started from (`409 base_not_head` otherwise); `take` and
    `from_version` do not apply. Publish the copy with `POST .../working-copy/publish`. On a Markdown artifact the copy is the
    Editor's web-editor draft (needs `artifact_web_editor`) and only `replace_text` with `old` applies, the text on one
    line outside code, links and math (`409 text_not_found`, `409 text_ambiguous`). Needs the working-copy
    switch (`404 artifact_agnes_panel_disabled` while it is off).
    """
    from src.artifacts.artifact_edit import ArtifactEditor, request_digest, validate
    from src.artifacts.composed_edit import validate_take

    from app.chat.edit_attribution import edit_attribution

    user, pub, level = ctx
    chat_session_id, turn_id = edit_attribution(request, user) if body.to == "working_copy" else (None, None)
    try:
        take = validate_take(body.take)
        ops, _, note, base, source = validate(
            body.ops,
            body.idempotency_key,
            body.note,
            body.base_version,
            body.from_version,
            allow_empty=take is not None,
        )
        result = ArtifactEditor(svc).edit(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            base_version=body.base_version,
            from_version=body.from_version,
            ops=body.ops,
            idempotency_key=body.idempotency_key,
            note=body.note,
            take=body.take,
            to=body.to,
            chat_session_id=chat_session_id,
            turn_id=turn_id,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if body.to == "working_copy":
        log_safe(
            user_id=human_id(user),
            action="artifact.working_copy.edit",
            resource=pub["id"],
            params={
                "working_copy_revision": result["working_copy_revision"],
                "ops": len(ops),
                "base_version": base,
                "kind": result["receipt"].get("kind") or "html",
                "replayed": result["replayed"],
                "request_sha256": request_digest(ops, base, source, note, take),
            },
        )
        return result
    receipt = result["receipt"]
    log_safe(
        user_id=human_id(user),
        action="artifact.version.submit",
        resource=pub["id"],
        params={
            "number": result["published_version"],
            "operation": "edit",
            "ops": len(ops),
            "from_version": source,
            "base_version": base,
            "companion": (receipt["parts"].get("companion") or {}).get("state", "derived"),
            "kind": receipt.get("kind") or "html",
            "taken": sorted(take) if take else None,
            "metadata_changed": receipt.get("metadata_changed"),
            "replayed": result["replayed"],
            "request_sha256": request_digest(ops, base, source, note, take),
        },
    )
    return result


@router.get("/{artifact_id}/versions/{number}/outline", response_model=VersionOutline | ComposedOutline)
def version_outline(
    number: int,
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=200, ge=1, le=MAX_OUTLINE_LIMIT),
    working_copy: bool = Query(default=False),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """The editable text spans of one version of an HTML artifact, paged.

    Any reader. The spans are in `data`, paged with `limit` and the opaque `next_cursor` while `has_more` is true
    (`400 invalid_cursor` for a cursor this outline did not issue). Each span is the text of one text node as a reader sees it (trimmed, at most 300 characters
    shown, `truncated` when longer) with an opaque `id` that `POST .../edits` accepts as
    `{"op": "replace_text", "span": id, "new": ...}`. Span ids belong to this version's exact page and are
    refused for any other. Each span also says where it is: `index` (its place in reading order), `path`
    (the enclosing elements, nearest last, such as `body > div.card > p`), `heading` (the text of the nearest
    heading before it), and `duplicates` with `occurrence` (how many spans have the same text and which one this
    is); a span whose text repeats also carries `before` and `after`, the end of the previous span's text and
    the start of the next one's. `section_id` names the home section the text belongs to (a heading's own text
    belongs to its section, text before the first heading to the intro section); it is null unless the caller
    may read the source (manage level or an agent content grant, with `artifact_knowledge_spaces` on) and every
    heading of the page lines up with the version's section map (same count, levels and plain text, in order).
    It is a structural pointer for the page section tools, not proof that the two texts say the same; edits still
    go through span ids. Text in scripts, styles, comments, attributes, the page title, form fields,
    templates and SVG is not listed. A Markdown version answers `409 not_an_html_version`. Answers
    `404 artifact_content_and_design_separation_disabled` while the switch is off.

    A composed version answers `kind: "composed"` instead: its blocks with ids, tag, parent, a text preview and
    `duplicates` with `occurrence` for repeated text, `section_id` under the same rule (null for a block that holds
    text of more than one section; the generated title and Datasets sections of the reading text are never named),
    its datasets with name, hash, size and column schema, its design, behaviour and content parts with hashes,
    and the state of the look lock, with the blocks paged in `data` like the spans (`limit`, `cursor`).

    `working_copy=true` outlines the caller's own working copy at its current revision instead (`number` is
    ignored; the answer's `version` is the version the copy started from and `working_copy_revision` its
    revision); the span ids belong to that revision's page (a Markdown artifact answers `kind: "markdown"`; its span ids are not accepted, send `old`) and `POST .../edits` with `to: "working_copy"`
    accepts them. While the caller has none yet it lists the head version with `working_copy_revision` 0, whose span
    ids the first `to: "working_copy"` edit accepts. `404 artifact_agnes_panel_disabled`
    while the working-copy switch is off.
    """
    from src.artifacts.artifact_edit import ArtifactEditor

    user, pub, level = ctx
    if working_copy:
        from src.artifacts.agnes_working_copy import AgnesWorkingCopies

        try:
            return AgnesWorkingCopies(svc).outline(
                actor=_actor(user, level=level), artifact_id=pub["id"], cursor=cursor, limit=limit
            )
        except ArtifactError as exc:
            raise _translate(exc) from exc
    try:
        return ArtifactEditor(svc).outline(
            actor=_actor(user, level=level), artifact_id=pub["id"], version=number, cursor=cursor, limit=limit
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.get("/{artifact_id}/versions/{number}/parts/{part}", response_model=PartRead)
def read_part(
    number: int,
    part: Literal["design", "behaviour", "content", "data", "manifest"],
    name: str | None = Query(default=None, max_length=64),
    offset: int = Query(default=0, ge=0, le=1_000_000_000),
    limit: int = Query(default=PART_PAGE_CHARS, ge=1, le=MAX_PART_PAGE_CHARS),
    working_copy: bool = Query(default=False),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """One part of a composed version, as stored; any reader.

    `part` is `design` (an object with `system`, `bundle` and `css`), `behaviour` (the author's script),
    `content` (the tagged HTML with block ids), `data` with `name` (one dataset as JSON) or `manifest` (part
    names to hashes, design provenance, compiler and the compiled page's hash). The part comes back as `text`
    (JSON parts as compact JSON), `limit` characters from `offset`; continue with `next_offset` while it is
    set. Datasets are part of the
    artifact: every reader can read them. A version that is not composed answers `409 not_composed`, an
    unknown dataset `404 part_not_found`. Charged like a content read. Answers
    `404 artifact_content_and_design_separation_disabled` while the switch is off. `working_copy=true` reads the
    part from the caller's own composed working copy (`number` is ignored; the answer adds
    `working_copy_revision`).
    """
    from src.artifacts.artifact_edit import ArtifactEditor
    from src.artifacts.composed_publish import ComposedArtifacts

    user, pub, level = ctx
    if working_copy:
        from src.artifacts.agnes_working_copy import AgnesWorkingCopies

        try:
            return AgnesWorkingCopies(svc).part(
                actor=_actor(user, level=level),
                artifact_id=pub["id"],
                part=part,
                name=name,
                offset=offset,
                limit=limit,
            )
        except ArtifactError as exc:
            raise _translate(exc) from exc
    try:
        editor = ArtifactEditor(svc)
        editor._readable(_actor(user, level=level), pub["id"])
        svc._refuse_if_trashed(pub)
        editor._version(pub["id"], number)
        composed = ComposedArtifacts(svc)
        loaded = composed.load(pub["id"], number)
        if loaded is None:
            raise ArtifactError(
                "not_composed",
                409,
                f"v{number} is not a composed version; it has no parts",
                hint="list its text with artifact_outline (CLI: agnes artifact outline) or read the artifact itself",
            )
        svc.charge_export(pub["id"], svc._actor_key(_actor(user, level=level)), once_per=f"part:{number}:{part}:{name}")
        return {"artifact_id": pub["id"], "version": number, **composed.part(loaded, part, name, offset, limit)}
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.put("/{artifact_id}/look-lock", response_model=LockResult)
def set_look_lock(
    body: LockRequest, ctx: Any = Depends(_require_look_lock_owner), svc: Any = Depends(_service)
) -> dict:
    """Lock or unlock the look of a composed artifact; the owner only.

    `{"locked": true}` stores the hashes of the design and behaviour parts of the version readers see (the
    head, pinned or latest); from then on
    every publish of this artifact whose design or behaviour part differs (an edit with `patch_part`, `take` or
    a `from_version` with another design, an update with parts, an update with a whole HTML page or Markdown) is
    refused with `409 look_locked` until the owner sends `{"locked": false}`. Text and data edits keep working.
    Pinning the head, or deleting versions so that the head moves, to a version with other parts is refused
    the same way. The lock covers the two parts, not how the page looks. A head version that is not composed answers
    `409 not_composed`. Answers `404 artifact_content_and_design_separation_disabled` while the switch is off.
    """
    from src.artifacts.composed_publish import ComposedArtifacts

    user, pub, level = ctx
    try:
        result = ComposedArtifacts(svc).set_lock(
            actor=_actor(user, level=level), artifact_id=pub["id"], locked=body.locked
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.look_lock.set",
        resource=pub["id"],
        params={"locked": result["locked"], "version": result.get("version")},
    )
    return result


@router.get("/{artifact_id}/working-copy", response_model=WorkingCopyRead)
def get_working_copy(ctx: Any = Depends(_require_working_copy_manager), svc: Any = Depends(_service)) -> dict:
    """The caller's own working copy of this artifact, with its kept revisions; the owner of the copy with manage access.

    A working copy is the private page that edits with `to: "working_copy"` build up; readers never see it. The
    answer carries `revision` (the number to send as `expected_revision`), `base_version` (the version it started
    from), `head_version` (the newest version now),
    `head_pinned` (true when readers see a pinned version, not the newest), `readers_see_version` (the version
    readers see now), `stale` (true when `base_version` and `head_version` differ), `has_changes` (false when its
    content is again what it started from, as after undoing every change), `changes` (`text` and `formatting`:
    how many text changes and formatting-only changes, such as bold or a heading, differ from the start), `kind` (`html`,
    `composed` or `markdown`), `updated_at` and `revisions`, newest first, each with `revision`, `created_at`,
    `chat_session_id`, `turn_id`, `restored_from`, `text_changes` and the receipt `summary`. Someone without
    manage access, and a caller with no working copy, get `404`. Answers `404 artifact_agnes_panel_disabled` while
    the switch is off.
    """
    from src.artifacts.agnes_working_copy import AgnesWorkingCopies

    user, pub, level = ctx
    try:
        return AgnesWorkingCopies(svc).get(actor=_actor(user, level=level), artifact_id=pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc


@router.delete("/{artifact_id}/working-copy", status_code=204, response_class=Response)
def discard_working_copy(ctx: Any = Depends(_require_working_copy_manager), svc: Any = Depends(_service)) -> Response:
    """Discard the caller's working copy of this artifact with every revision it kept; manage access, `204`.

    Nothing was published, so readers see no change. `404 working_copy_not_found` when there is none.
    """
    from src.artifacts.agnes_working_copy import AgnesWorkingCopies

    user, pub, level = ctx
    try:
        AgnesWorkingCopies(svc).discard(actor=_actor(user, level=level), artifact_id=pub["id"])
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(user_id=human_id(user), action="artifact.working_copy.delete", resource=pub["id"], params={})
    return Response(status_code=204)


@router.post("/{artifact_id}/working-copy/restore", response_model=WorkingCopyEditResult)
def restore_working_copy(
    body: WorkingCopyRestoreRequest,
    ctx: Any = Depends(_require_working_copy_manager),
    svc: Any = Depends(_service),
) -> dict:
    """Make the working copy's content equal to a kept earlier revision, as a new revision; manage access.

    `revision` is the kept revision to return to and `expected_revision` the revision the caller last saw: if the
    copy has moved on the answer is `409 working_copy_revision_mismatch`. A revision that is no longer kept answers
    `404 working_copy_revision_not_found`. The answer has the same shape as an edit with `to: "working_copy"`.
    With `only`, just the change from `revision` to `only` is undone and later changes stay; when a later change
    edits the same text the answer is `409 working_copy_undo_overlaps`. With `working_copy_id`, a copy that was
    discarded and replaced since answers `404 working_copy_not_found`.
    """
    from src.artifacts.agnes_working_copy import AgnesWorkingCopies

    user, pub, level = ctx
    try:
        result = AgnesWorkingCopies(svc).restore(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            revision=body.revision,
            expected_revision=body.expected_revision,
            only=body.only,
            working_copy_id=body.working_copy_id,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="artifact.working_copy.restore",
        resource=pub["id"],
        params={"restored_from": body.revision, "working_copy_revision": result["working_copy_revision"]},
    )
    return result


@router.post("/{artifact_id}/working-copy/publish", response_model=WorkingCopyPublishResult)
def publish_working_copy(
    body: WorkingCopyPublishRequest,
    ctx: Any = Depends(_require_working_copy_manager),
    svc: Any = Depends(_service),
) -> dict:
    """Publish the working copy's current revision as the artifact's new version, then discard the copy; manage access.

    `expected_revision` must be the copy's current revision (`409 working_copy_revision_mismatch` otherwise).
    When a newer version was published after the copy started the answer is `409 working_copy_stale` with
    `head_version` and `base_version`, unless `overwrite` is true, which publishes the copy on top of the newer
    version and replaces its content. The new version keeps the artifact's design system and the summary an
    author wrote. Without a `note` the version's note is a plain summary such as `Edited with Agnes: 7% \u2192 8%`.
    Send `working_copy_id` (the `id` of `GET .../working-copy`) to make a retry safe: a retry of a publish that
    already succeeded for that copy returns the same result with `replayed: true`; without it, or with the id of
    another copy, a retry finds no working copy (`404 working_copy_not_found`).
    """
    from src.artifacts.agnes_working_copy import AgnesWorkingCopies

    user, pub, level = ctx
    try:
        result = AgnesWorkingCopies(svc).publish(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            expected_revision=body.expected_revision,
            overwrite=body.overwrite,
            note=body.note,
            working_copy_id=body.working_copy_id,
            user=user,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
    if not result["replayed"]:
        log_safe(
            user_id=human_id(user),
            action="artifact.version.submit",
            resource=pub["id"],
            params={
                "number": result["published_version"],
                "operation": "working_copy_publish",
                "from_revision": result["from_revision"],
                "overwrote": result["overwrote"],
            },
        )
    return result
