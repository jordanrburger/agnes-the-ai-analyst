from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.artifacts import _actor, _require_read, _service, _translate
from app.artifacts.access import human_id, require_artifacts_enabled
from app.auth.dependencies import get_current_user
from src.artifacts.artifact_edit import MAX_KEY_CHARS, MAX_OPS, MAX_OUTLINE_LIMIT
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


router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(require_artifacts_enabled), Depends(_require_switch)],
)


class EditRequest(BaseModel):
    base_version: int = Field(ge=1)
    from_version: int | None = Field(default=None, ge=1)
    ops: list[dict[str, Any]] = Field(min_length=1, max_length=MAX_OPS)
    idempotency_key: str = Field(min_length=1, max_length=MAX_KEY_CHARS)
    note: str | None = None


class PartHashes(BaseModel):
    before_sha256: str | None = None
    after_sha256: str | None = None


class CompanionHashes(PartHashes):
    state: Literal["none", "patched"]


class EditParts(BaseModel):
    html: PartHashes
    companion: CompanionHashes


class EditReceipt(BaseModel):
    version: int
    from_version: int | None = None
    base_version: int | None = None
    pinned_head: int | None = None
    parts: EditParts
    markup_unchanged: bool
    text_changes: int
    notice: str


class EditResult(BaseModel):
    artifact_id: str
    published_version: int
    head_version: int | None = None
    head_pinned: bool
    replayed: bool
    receipt: EditReceipt


class OutlineSpan(BaseModel):
    id: str
    text: str
    chars: int
    truncated: bool


class VersionOutline(BaseModel):
    artifact_id: str
    version: int
    kind: Literal["html"]
    html_sha256: str
    total_spans: int
    data: list[OutlineSpan]
    has_more: bool
    next_cursor: str | None = None


@router.post("/{artifact_id}/edits", response_model=EditResult)
def create_edit(body: EditRequest, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """Apply edit operations to one version of an HTML artifact and publish the result as the new version.

    Editor access or an agent content grant. `ops` holds the operations; today the only one is
    `{"op": "replace_text", "old": ..., "new": ...}` or `{"op": "replace_text", "span": ..., "new": ...}` with a
    span id from `GET .../versions/{n}/outline`. `old` is text exactly as a reader sees it and must match once
    inside one text node; text in scripts, styles, comments, attributes, the page title, form fields, templates
    and SVG is never changed, and every byte outside the matched text stays as it was. `from_version` (default
    `base_version`) is the version whose page is edited; `base_version` must be the newest version
    (`409 base_not_head`). A Markdown companion is patched the same way or the edit is refused with
    `409 companion_conflict`. Every success answers with a server receipt: the hashes of the page and the
    companion before and after, whether markup stayed byte for byte, the number of text changes and, when the
    head is pinned elsewhere, the version readers still see. Retrying with the same `idempotency_key` returns
    the first receipt; the same key with a different request answers `409 idempotency_conflict`. An unknown
    operation answers `422 unsupported_op` listing the supported ones. Answers
    `404 artifact_content_and_design_separation_disabled` while the switch is off.
    """
    from src.artifacts.artifact_edit import ArtifactEditor, request_digest, validate

    user, pub, level = ctx
    try:
        ops, _, note, base, source = validate(
            body.ops, body.idempotency_key, body.note, body.base_version, body.from_version
        )
        result = ArtifactEditor(svc).edit(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            base_version=body.base_version,
            from_version=body.from_version,
            ops=body.ops,
            idempotency_key=body.idempotency_key,
            note=body.note,
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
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
            "companion": result["receipt"]["parts"]["companion"]["state"],
            "replayed": result["replayed"],
            "request_sha256": request_digest(ops, base, source, note),
        },
    )
    return result


@router.get("/{artifact_id}/versions/{number}/outline", response_model=VersionOutline)
def version_outline(
    number: int,
    cursor: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=200, ge=1, le=MAX_OUTLINE_LIMIT),
    ctx: Any = Depends(_require_read),
    svc: Any = Depends(_service),
) -> dict:
    """The editable text spans of one version of an HTML artifact, paged.

    Any reader. The spans are in `data`, paged with `limit` and the opaque `next_cursor` while `has_more` is true
    (`400 invalid_cursor` for a cursor this outline did not issue). Each span is the text of one text node as a reader sees it (trimmed, at most 300 characters
    shown, `truncated` when longer) with an opaque `id` that `POST .../edits` accepts as
    `{"op": "replace_text", "span": id, "new": ...}`. Span ids belong to this version's exact page and are
    refused for any other. Text in scripts, styles, comments, attributes, the page title, form fields,
    templates and SVG is not listed. A Markdown version answers `409 not_an_html_version`. Answers
    `404 artifact_content_and_design_separation_disabled` while the switch is off.
    """
    from src.artifacts.artifact_edit import ArtifactEditor

    user, pub, level = ctx
    try:
        return ArtifactEditor(svc).outline(
            actor=_actor(user, level=level), artifact_id=pub["id"], version=number, cursor=cursor, limit=limit
        )
    except ArtifactError as exc:
        raise _translate(exc) from exc
