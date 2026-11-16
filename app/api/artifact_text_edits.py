from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.api.artifacts import _actor, _require_read, _service, _translate
from app.artifacts.access import human_id, require_artifacts_enabled
from app.auth.dependencies import get_current_user
from src.artifacts.errors import ArtifactError
from src.artifacts.text_edit import MAX_KEY_CHARS, MAX_REPLACEMENTS, MAX_TEXT_CHARS, request_digest
from src.audit_helpers import log_safe


def _require_switch(user: Any = Depends(get_current_user)) -> None:
    from src.artifacts.text_edit import enabled

    if not enabled():
        raise HTTPException(
            status_code=404,
            detail={
                "error": "artifact_content_and_design_separation_disabled",
                "message": "Text edit is turned off on this instance",
            },
        )


router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(require_artifacts_enabled), Depends(_require_switch)],
)


class TextReplacement(BaseModel):
    old_text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    new_text: str = Field(max_length=MAX_TEXT_CHARS)


class TextEditRequest(BaseModel):
    base_version: int = Field(ge=1)
    replacements: list[TextReplacement] = Field(min_length=1, max_length=MAX_REPLACEMENTS)
    idempotency_key: str = Field(min_length=1, max_length=MAX_KEY_CHARS)
    note: str | None = None


class TextEditResult(BaseModel):
    artifact_id: str
    published_version: int
    replacements: int
    companion: Literal["none", "patched"]
    head_version: int | None = None
    head_pinned: bool
    pinned_head: int | None = None
    replayed: bool
    notice: str


@router.post("/{artifact_id}/text-edits", response_model=TextEditResult)
def create_text_edit(body: TextEditRequest, ctx: Any = Depends(_require_read), svc: Any = Depends(_service)) -> dict:
    """Change chosen text on the home page of an HTML artifact and publish one new version.

    Editor access or an agent content grant. Each replacement names text exactly as the page shows it
    (`old_text`, decoded, case and whitespace exact) and must match exactly once inside one text node;
    text in scripts, styles, comments, attributes, the page title, form fields, templates and SVG is never
    changed. `new_text` is plain text and is escaped once. Every byte outside the matched text stays as it
    was. A Markdown companion (`source.md`) is patched the same way or the edit is refused with
    `409 companion_conflict`. `base_version` must be the newest version (`409 base_not_head`). Retrying with
    the same `idempotency_key` returns the first result; the same key with a different request answers
    `409 idempotency_conflict`. `pinned_head` names the version readers still see when the head is pinned.
    Answers `404 artifact_content_and_design_separation_disabled` while the switch is off.
    """
    from src.artifacts.text_edit import TextEditor

    user, pub, level = ctx
    pairs = [(item.old_text, item.new_text) for item in body.replacements]
    try:
        result = TextEditor(svc).edit(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            base_version=body.base_version,
            replacements=[item.model_dump() for item in body.replacements],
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
            "operation": "text_edit",
            "replacements": len(pairs),
            "companion": result["companion"],
            "replayed": result["replayed"],
            "request_sha256": request_digest(pairs, body.base_version, body.note),
        },
    )
    return result
