from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.auth.access import require_admin
from src.audit_helpers import log_safe
from src.semantic.dataset_links import (
    DatasetLinkError,
    clear_link,
    model_dataset_statuses,
    orphaned_links,
    require_enabled,
    set_link,
    unmapped_datasets,
)

router = APIRouter(tags=["semantic"])

UnmappedReason = Literal["no_source", "not_db_schema_table", "no_registered_table", "link_target_missing"]


class DatasetLinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_id: str = Field(..., min_length=1, max_length=500)


class DatasetLinkStatusOut(BaseModel):
    dataset: str
    status: Literal["linked", "unmapped"]
    table_id: str | None
    via: Literal["manual", "automatic"] | None
    reason: UnmappedReason | None


class DatasetLinksOut(BaseModel):
    model_id: str
    datasets: list[DatasetLinkStatusOut]


class UnmappedDatasetOut(DatasetLinkStatusOut):
    model_id: str
    model_slug: str | None


class OrphanedLinkOut(BaseModel):
    model_id: str
    dataset: str
    table_id: str
    reason: Literal["link_dataset_missing"]


class UnmappedDatasetsOut(BaseModel):
    unmapped: list[UnmappedDatasetOut]
    orphaned_links: list[OrphanedLinkOut]


def _error(exc: DatasetLinkError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code, **exc.detail})


@router.get("/api/admin/semantic-dataset-links", response_model=DatasetLinksOut)
def list_dataset_links(model_id: str = Query(..., min_length=1), _: dict = Depends(require_admin)) -> DatasetLinksOut:
    """Every dataset of one semantic model with the registered table it resolves to, or why it does not."""
    try:
        return DatasetLinksOut(model_id=model_id, datasets=model_dataset_statuses(model_id))
    except DatasetLinkError as exc:
        raise _error(exc) from exc


@router.get("/api/admin/semantic-dataset-links/unmapped", response_model=UnmappedDatasetsOut)
def list_unmapped_datasets(_: dict = Depends(require_admin)) -> UnmappedDatasetsOut:
    """Datasets of every valid model that resolve to no registered table, and links whose dataset is gone."""
    try:
        require_enabled()
    except DatasetLinkError as exc:
        raise _error(exc) from exc
    return UnmappedDatasetsOut(unmapped=unmapped_datasets(), orphaned_links=orphaned_links())


@router.put("/api/admin/semantic-dataset-links", response_model=DatasetLinkStatusOut)
def put_dataset_link(
    body: DatasetLinkIn,
    model_id: str = Query(..., min_length=1),
    dataset: str = Query(..., min_length=1),
    user: dict = Depends(require_admin),
) -> DatasetLinkStatusOut:
    """Link one dataset of a semantic model to a registered table; the link survives every sync."""
    try:
        status = set_link(model_id, dataset, body.table_id, user.get("email"))
    except DatasetLinkError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=str(user["id"]),
        action="semantic_dataset_link.set",
        resource=f"semantic_model:{model_id}",
        params={"model_id": model_id, "dataset": dataset, "table_id": body.table_id},
        result="success",
    )
    return DatasetLinkStatusOut(**status)


@router.delete("/api/admin/semantic-dataset-links", status_code=204)
def delete_dataset_link(
    model_id: str = Query(..., min_length=1),
    dataset: str = Query(..., min_length=1),
    user: dict = Depends(require_admin),
) -> Response:
    """Remove a dataset's manual link; the dataset falls back to the automatic match, or becomes unmapped."""
    try:
        clear_link(model_id, dataset)
    except DatasetLinkError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=str(user["id"]),
        action="semantic_dataset_link.clear",
        resource=f"semantic_model:{model_id}",
        params={"model_id": model_id, "dataset": dataset},
        result="success",
    )
    return Response(status_code=204)
