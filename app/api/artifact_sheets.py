from __future__ import annotations

import base64
import binascii
from collections.abc import Callable
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field

from app.api.artifacts import _actor, _guard_widening
from app.api.artifacts_models import ArtifactOut
from app.artifacts import access as pub_access
from app.artifacts.access import human_id
from app.auth.dependencies import get_current_user
from src.artifacts.errors import ArtifactError
from src.artifacts.sheets.drafts import SheetDrafts, sheet_drafts, switch_on
from src.artifacts.sheets.errors import SheetEngineBusy, SheetEngineError
from src.audit_helpers import log_safe

router = APIRouter(
    prefix="/api/artifacts",
    tags=["artifacts"],
    dependencies=[Depends(pub_access.require_artifacts_enabled)],
)

_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
_NO_STORE = {"Cache-Control": "no-store"}


class SheetTab(BaseModel):
    name: str
    rows: int
    cols: int


class SheetErrorCell(BaseModel):
    sheet: str
    cell: str
    error: str


class SheetImportReport(BaseModel):
    dropped: list[str] = Field(description="Workbook features the import dropped, such as charts or macros.")
    error_cells: list[SheetErrorCell] = Field(description="Up to 200 cells whose formula evaluates to an error.")
    error_cell_count: int


class SheetCreated(BaseModel):
    artifact: ArtifactOut
    import_report: SheetImportReport | None = Field(
        default=None, description="What the uploaded xlsx lost on import; null when the Sheet started empty."
    )


class SheetDraftOut(BaseModel):
    revision: int
    generation: int = Field(description="Bumped by reset, replacement import, rebase and engine migration.")
    base_version: int = Field(description="The latest live version the draft derives from.")
    engine_version: str
    tabs: list[SheetTab]
    cell_count: int
    latest_version: int | None = Field(default=None, description="The latest live version of the artifact.")
    published_revision: int | None = None


class SheetRangeCell(BaseModel):
    value: Any = None
    formatted: str
    formula: str | None = None


class SheetRange(BaseModel):
    sheet: str
    range: str
    rows: list[list[SheetRangeCell]]
    revision: int
    generation: int


class SheetChanges(BaseModel):
    from_revision: int
    to_revision: int
    generation: int
    engine_version: str
    reload: bool = Field(description="True when the caller must reload the workbook instead of applying the diffs.")
    diffs: list[str] = Field(description="Base64 engine diffs in revision order, from_revision + 1 to to_revision.")


class SheetCellIn(BaseModel):
    sheet: str | int = Field(description="The tab name, or its position from 0.")
    cell: str = Field(description="A cell address such as B7.")
    input: str = Field(description='A value, or a formula starting with "="; an empty string clears the cell.')


class SheetApplyIn(BaseModel):
    base_revision: int
    generation: int
    mutation_id: str = Field(description="Chosen by the client and kept across retries of the same change.")
    cells: list[SheetCellIn] | None = None
    diffs: str | None = Field(default=None, description="Base64 of the editor's engine diff bytes.")
    engine_version: str | None = Field(default=None, description="The engine version the diffs were made with.")


class SheetChangedCell(BaseModel):
    sheet: str
    cell: str
    value: Any = None
    formula: str | None = None


class SheetApplied(BaseModel):
    revision: int
    generation: int
    changed: list[SheetChangedCell]
    changed_truncated: bool
    replayed: bool = Field(description="True when this mutation_id was already stored and nothing was applied again.")


class SheetDraftMoved(BaseModel):
    revision: int
    generation: int
    base_version: int


class SheetImported(SheetDraftMoved):
    import_report: SheetImportReport


class SheetExpected(BaseModel):
    expected_revision: int
    generation: int


class SheetResetIn(SheetExpected):
    to_version: int


class SheetPublished(BaseModel):
    version: int
    reader_visible: bool = Field(description="False when another version is pinned for readers.")
    url: str | None = None


def _sheets_on(user: Any = Depends(get_current_user)) -> None:
    if not switch_on():
        raise HTTPException(
            status_code=404,
            detail={"error": "artifact_sheets_disabled", "message": "Sheets are turned off on this instance"},
        )


_require_read = pub_access.require_artifact_level("read")


def _drafts() -> SheetDrafts:
    from src.artifacts.store import ArtifactsStoreUnavailable

    pub_access.ensure_artifacts_enabled()
    try:
        return sheet_drafts()
    except ArtifactsStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail={"error": "storage_unavailable", "message": str(exc)}) from exc


def _run(call: Callable[[], Any]) -> Any:
    from src.artifacts.store import ArtifactsStoreUnavailable

    try:
        return call()
    except ArtifactError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from exc
    except SheetEngineError as exc:
        detail: dict[str, Any] = {"error": exc.code, "message": exc.message}
        limit = getattr(exc, "limit", None)
        if limit:
            detail["limit"] = limit
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, SheetEngineBusy) else None
        raise HTTPException(status_code=exc.status, detail=detail, headers=headers) from exc
    except ArtifactsStoreUnavailable as exc:
        raise HTTPException(status_code=503, detail={"error": "storage_unavailable", "message": str(exc)}) from exc


def _ctx_actor(ctx: Any) -> tuple[Any, dict, dict]:
    user, pub, level = ctx
    return user, pub, _actor(user, level=level)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "no-store"


def _refuse_non_person(user: Any) -> None:
    pub_access.require_person(user)
    if isinstance(user, dict) and user.get("pat_kind") == "agent_pat":
        raise HTTPException(
            status_code=403,
            detail={"error": "principal_not_supported", "message": "resetting a Sheet draft needs a person"},
        )


def _read_upload(upload: UploadFile) -> bytes:
    data = upload.file.read()
    if not data:
        raise HTTPException(status_code=422, detail={"error": "sheet_invalid_workbook", "message": "the file is empty"})
    return data


def _audit(user: Any, action: str, artifact_id: str, params: dict[str, Any]) -> None:
    log_safe(user_id=human_id(user), action=action, resource=artifact_id, params=params)


@router.post("/sheets", status_code=201, response_model=SheetCreated, dependencies=[Depends(_sheets_on)])
def create_sheet(
    request: Request,
    title: str = Form(..., min_length=1, max_length=200),
    file: UploadFile | None = File(default=None),
    visibility: str | None = Form(default=None),
    instance_audience: str | None = Form(default=None),
    password: str | None = Form(default=None),
    user: Any = Depends(get_current_user),
    drafts: SheetDrafts = Depends(_drafts),
) -> dict:
    """Create a private Sheet, empty or from an uploaded xlsx file, with its first version and its draft."""
    from app.auth.session_principal import AgentPrincipal

    if not isinstance(user, AgentPrincipal):
        pub_access.require_person(user)
    if visibility is not None or instance_audience is not None or password is not None:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "invalid_content",
                "message": "a Sheet is created private",
                "hint": "share it from its settings after it is created",
            },
        )
    _guard_widening(request, user, visibility="instance", audience="shared", current={})
    xlsx = None if file is None else _read_upload(file)
    result = _run(lambda: drafts.create(_actor(user), title=title.strip() or "Sheet", xlsx=xlsx))
    artifact = result["artifact"]
    _audit(
        user,
        "artifact.sheet.create",
        artifact["id"],
        {"imported": xlsx is not None, "bytes": len(xlsx or b""), "version": artifact.get("head_version")},
    )
    return result


@router.get("/{artifact_id}/sheet", response_model=SheetDraftOut)
def get_sheet_draft(
    artifact_id: str, response: Response, ctx: Any = Depends(_require_read), drafts: SheetDrafts = Depends(_drafts)
) -> dict:
    """The shared Sheet draft: revision, generation, base version, engine version and tabs. Editors only."""
    _user, _pub, actor = _ctx_actor(ctx)
    _no_store(response)
    return _run(lambda: drafts.summary(actor, artifact_id))


@router.get(
    "/{artifact_id}/sheet/workbook",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}, _XLSX: {}}}},
)
def get_sheet_workbook(
    artifact_id: str,
    fmt: Literal["native", "xlsx"] = Query(default="native", alias="format"),
    ctx: Any = Depends(_require_read),
    drafts: SheetDrafts = Depends(_drafts),
) -> Response:
    """The draft workbook as engine bytes (native) or xlsx, with X-Sheet-Revision, X-Sheet-Generation and X-Sheet-Engine-Version from the same row."""
    _user, _pub, actor = _ctx_actor(ctx)
    snapshot = _run(lambda: drafts.workbook(actor, artifact_id, fmt))
    headers = {
        **_NO_STORE,
        "X-Sheet-Revision": str(snapshot["revision"]),
        "X-Sheet-Generation": str(snapshot["generation"]),
        "X-Sheet-Engine-Version": str(snapshot["engine_version"]),
    }
    if fmt == "xlsx":
        headers["Content-Disposition"] = f'attachment; filename="{artifact_id}-draft.xlsx"'
    media_type = _XLSX if fmt == "xlsx" else "application/octet-stream"
    return Response(content=snapshot["workbook"], media_type=media_type, headers=headers)


@router.get("/{artifact_id}/sheet/range", response_model=SheetRange)
def get_sheet_range(
    artifact_id: str,
    response: Response,
    range_a1: str = Query(alias="range", min_length=2, max_length=32, description="An A1 range such as B2:D7."),
    sheet: str | None = Query(default=None, max_length=31, description="The tab name; the first tab when omitted."),
    ctx: Any = Depends(_require_read),
    drafts: SheetDrafts = Depends(_drafts),
) -> dict:
    """Values, formatted text and formulas of up to 10,000 cells of the draft. Editors only."""
    _user, _pub, actor = _ctx_actor(ctx)
    _no_store(response)
    selector: str | int = sheet if sheet else 0
    return _run(lambda: drafts.read_range(actor, artifact_id, selector, range_a1))


@router.get("/{artifact_id}/sheet/changes", response_model=SheetChanges)
def get_sheet_changes(
    artifact_id: str,
    response: Response,
    since: int = Query(ge=0),
    generation: int = Query(ge=1),
    ctx: Any = Depends(_require_read),
    drafts: SheetDrafts = Depends(_drafts),
) -> dict:
    """The draft changes after revision `since`, read in one snapshot; `reload` tells the editor to reload instead."""
    _user, _pub, actor = _ctx_actor(ctx)
    _no_store(response)
    result = _run(lambda: drafts.changes(actor, artifact_id, since=since, generation=generation))
    return {**result, "diffs": [base64.b64encode(d).decode("ascii") for d in result["diffs"]]}


@router.post("/{artifact_id}/sheet/apply", response_model=SheetApplied, dependencies=[Depends(_sheets_on)])
def apply_sheet_change(
    artifact_id: str,
    body: SheetApplyIn,
    response: Response,
    ctx: Any = Depends(_require_read),
    drafts: SheetDrafts = Depends(_drafts),
) -> dict:
    """Write cells or an editor diff to the draft, only against its exact current revision and generation."""
    user, _pub, actor = _ctx_actor(ctx)
    _no_store(response)
    diffs = None
    if body.diffs is not None:
        try:
            diffs = base64.b64decode(body.diffs, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail={"error": "sheet_invalid_input", "message": "diffs is not valid base64"}
            ) from exc
    cells = None if body.cells is None else [cell.model_dump() for cell in body.cells]
    result = _run(
        lambda: drafts.apply(
            actor,
            artifact_id,
            base_revision=body.base_revision,
            generation=body.generation,
            mutation_id=body.mutation_id,
            cells=cells,
            diffs=diffs,
            engine_version=body.engine_version,
        )
    )
    _audit(
        user,
        "artifact.sheet.write",
        artifact_id,
        {
            "revision": result["revision"],
            "generation": result["generation"],
            "cells": len(cells or []),
            "diff_bytes": len(diffs or b""),
            "replayed": result["replayed"],
        },
    )
    return result


@router.post("/{artifact_id}/sheet/import", response_model=SheetImported, dependencies=[Depends(_sheets_on)])
def import_sheet_workbook(
    artifact_id: str,
    file: UploadFile = File(...),
    expected_revision: int = Form(...),
    generation: int = Form(...),
    ctx: Any = Depends(_require_read),
    drafts: SheetDrafts = Depends(_drafts),
) -> dict:
    """Replace the draft workbook with an uploaded xlsx file; starts a new generation."""
    user, _pub, actor = _ctx_actor(ctx)
    xlsx = _read_upload(file)
    result = _run(
        lambda: drafts.import_replace(
            actor, artifact_id, xlsx, expected_revision=expected_revision, generation=generation
        )
    )
    _audit(
        user,
        "artifact.sheet.import",
        artifact_id,
        {"revision": result["revision"], "generation": result["generation"], "bytes": len(xlsx)},
    )
    return result


@router.post("/{artifact_id}/sheet/publish", response_model=SheetPublished, dependencies=[Depends(_sheets_on)])
def publish_sheet_draft(
    artifact_id: str,
    body: SheetExpected,
    ctx: Any = Depends(_require_read),
    drafts: SheetDrafts = Depends(_drafts),
) -> dict:
    """Publish the draft at exactly this revision and generation as a version; a retry returns the same version."""
    user, _pub, actor = _ctx_actor(ctx)
    result = _run(
        lambda: drafts.publish(actor, artifact_id, expected_revision=body.expected_revision, generation=body.generation)
    )
    _audit(
        user,
        "artifact.sheet.publish",
        artifact_id,
        {
            "revision": body.expected_revision,
            "generation": body.generation,
            "version": result["version"],
            "reader_visible": result["reader_visible"],
        },
    )
    return result


@router.post("/{artifact_id}/sheet/reset", response_model=SheetDraftMoved, dependencies=[Depends(_sheets_on)])
def reset_sheet_draft(
    artifact_id: str,
    body: SheetResetIn,
    ctx: Any = Depends(_require_read),
    drafts: SheetDrafts = Depends(_drafts),
) -> dict:
    """Replace the draft with a live version's workbook, based on the latest live version. People with manage access only."""
    user, _pub, actor = _ctx_actor(ctx)
    _refuse_non_person(user)
    result = _run(
        lambda: drafts.reset(
            actor,
            artifact_id,
            to_version=body.to_version,
            expected_revision=body.expected_revision,
            generation=body.generation,
        )
    )
    _audit(
        user,
        "artifact.sheet.reset",
        artifact_id,
        {"to_version": body.to_version, "revision": result["revision"], "generation": result["generation"]},
    )
    return result


@router.post("/{artifact_id}/sheet/rebase", response_model=SheetDraftMoved, dependencies=[Depends(_sheets_on)])
def rebase_sheet_draft(
    artifact_id: str,
    body: SheetExpected,
    ctx: Any = Depends(_require_read),
    drafts: SheetDrafts = Depends(_drafts),
) -> dict:
    """Keep the draft workbook and base it on the latest live version, so it can be published on top."""
    user, _pub, actor = _ctx_actor(ctx)
    result = _run(
        lambda: drafts.rebase(actor, artifact_id, expected_revision=body.expected_revision, generation=body.generation)
    )
    _audit(
        user,
        "artifact.sheet.rebase",
        artifact_id,
        {"revision": result["revision"], "generation": result["generation"], "base_version": result["base_version"]},
    )
    return result
