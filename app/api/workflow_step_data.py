from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.auth.dependencies import get_current_user
from src.workflows import data_sources, step_data

router = APIRouter(tags=["workflows"])


class StepQueryIn(BaseModel):
    sql: str = Field(min_length=1, max_length=data_sources.MAX_SQL_CHARS, description="One read-only SELECT.")


class StepSearchIn(BaseModel):
    collection: str = Field(min_length=1, max_length=200, description="A collection id or binding the step names.")
    query: str = Field(min_length=1, max_length=data_sources.MAX_SEARCH_CHARS)
    top_k: int = Field(default=data_sources.DEFAULT_TOP_K, ge=1, le=step_data.MAX_SEARCH_RESULTS)


class StepReadIn(BaseModel):
    collection: str = Field(min_length=1, max_length=200, description="A collection id or binding the step names.")
    file_id: str = Field(min_length=1, max_length=200)
    offset: int = Field(default=0, ge=0)


class StepDataLimitsOut(BaseModel):
    queries: int
    rows: int
    queries_used: int
    rows_used: int


class StepQueryOut(BaseModel):
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool
    sources: list[str]
    limits: StepDataLimitsOut


class StepSearchOut(BaseModel):
    results: list[dict[str, Any]]
    sources: list[str]
    limits: StepDataLimitsOut


class StepReadOut(BaseModel):
    file_id: str | None = None
    filename: str | None = None
    kind: str | None = None
    text: str | None = None
    truncated: bool | None = None
    offset: int | None = None
    next_offset: int | None = None
    total_chars: int | None = None
    reason: str | None = None
    sources: list[str]
    limits: StepDataLimitsOut


def _refused(exc: step_data.StepDataRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.message})


@router.post("/api/workflow-steps/data/query", response_model=StepQueryOut)
def query_step_tables(body: StepQueryIn, user: Any = Depends(get_current_user)) -> dict:
    """Run one SELECT for the agent of a running workflow step, against only the tables its step names, as the workflow's owner. Callable only from that step's own agent session; every query is kept in the run with its row count, within the step's query and row limits."""
    try:
        return step_data.run_query(step_data.session_for(user), body.sql)
    except step_data.StepDataRefused as exc:
        raise _refused(exc) from exc


@router.post("/api/workflow-steps/data/search", response_model=StepSearchOut)
def search_step_collection(body: StepSearchIn, user: Any = Depends(get_current_user)) -> dict:
    """Search one collection the running workflow step names, for that step's own agent session, as the workflow's owner. Every search is kept in the run with the number of passages it returned."""
    try:
        return step_data.search(step_data.session_for(user), body.collection, body.query, body.top_k)
    except step_data.StepDataRefused as exc:
        raise _refused(exc) from exc


@router.post("/api/workflow-steps/data/read", response_model=StepReadOut)
async def read_step_collection_file(body: StepReadIn, user: Any = Depends(get_current_user)) -> dict:
    """Read one page of a file in a collection the running workflow step names, for that step's own agent session, as the workflow's owner. Every page read is kept in the run."""
    try:
        session = await run_in_threadpool(step_data.session_for, user)
        return await step_data.read_file(session, body.collection, body.file_id, body.offset)
    except step_data.StepDataRefused as exc:
        raise _refused(exc) from exc
