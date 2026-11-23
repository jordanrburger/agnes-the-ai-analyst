from __future__ import annotations

import unicodedata
from datetime import UTC, date, datetime, time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from app.api.admin_session_history import history_window
from app.api.admin_session_taxonomy_health import TaxonomyNodeHealth, require_hierarchy, window_since
from app.auth.access import require_admin
from app.auth.super_admin import require_transcript_access
from app.instance_config import get_memory_config, get_session_analysis_clustering_config
from src.audit_helpers import log_safe
from src.corporate_memory.impact import empty_node_impact, node_impact
from src.repositories import session_taxonomy_repo, session_topics_repo
from src.repositories.session_taxonomy_pg import TaxonomyEditRefused
from src.session_analysis.history import TrendRange, weekly_series

router = APIRouter(
    prefix="/api/admin/session-analysis/taxonomy",
    tags=["admin-session-analysis"],
    dependencies=[Depends(require_hierarchy)],
)

Level = Literal["theme", "category", "topic"]
NodeStatus = Literal["active", "dormant", "retired", "merged"]
EventKind = Literal[
    "created", "renamed", "description_changed", "moved", "merged", "split", "dormant", "reactivated", "retired"
]

_REFUSAL_STATUS = {"not_found": 404, "conflict": 409, "invalid": 422}


class TaxonomyTrendPoint(BaseModel):
    since: datetime
    until: datetime
    conversations: int
    success_rate: float | None
    small_sample: bool = Field(
        default=False,
        description="Fewer conversations that week than `min_rate_count` on /history: read the rate as noise.",
    )


class TaxonomyNodeImpact(BaseModel):
    attributed: int
    attributed_succeeded: int
    attributed_success_rate: float | None
    unattributed: int
    unattributed_succeeded: int
    unattributed_success_rate: float | None


class TaxonomyNode(BaseModel):
    id: str
    level: Level
    parent_id: str | None
    name: str | None
    description: str | None
    name_pinned: bool
    status: NodeStatus
    merged_into_id: str | None
    absent_cold_refits: int
    created_at: datetime
    updated_at: datetime
    named_at: datetime | None
    first_run_id: str | None
    last_run_id: str | None
    conversations: int = Field(
        default=0,
        description="Placed conversations in the active run under this node, all time. For the window, read `health.conversations`.",
    )
    health: TaxonomyNodeHealth | None = Field(
        default=None, description="Per-node health over the trailing `days` window; null for a retired or merged node."
    )
    trend: list[TaxonomyTrendPoint] | None = Field(
        default=None,
        description="Weekly conversations and success rate over `trend_range`, oldest first; only with `trend`.",
    )
    impact: TaxonomyNodeImpact | None = Field(
        default=None,
        description="Success with and without a corporate memory item under this node over the same window: conversations an item reached (delivered to them, returned by a search or cited) beside those in the same Conversation Topics that none reached. Not a measure of effect: who an item reaches is not random, and reaching a conversation does not mean it was used. Null while corporate memory is off.",
    )


class TaxonomyRun(BaseModel):
    id: str
    fit_mode: str
    completed_at: datetime | None
    k: int | None
    n_conversations: int | None


class TaxonomyPlacement(BaseModel):
    placed: int
    unplaced: int
    probe: int


class TaxonomyTree(BaseModel):
    run: TaxonomyRun | None
    placement: TaxonomyPlacement
    days: int
    nodes: list[TaxonomyNode]


class TaxonomyConversation(BaseModel):
    source: str
    thread_id: str
    distance: float | None
    task_label: str | None
    task_summary: str | None
    task_succeeded: bool | None
    conversation_start: datetime | None


class TaxonomyNodeDetail(BaseModel):
    days: int
    node: TaxonomyNode
    path: list[TaxonomyNode]
    children: list[TaxonomyNode]
    conversations: list[TaxonomyConversation]
    conversations_total: int


class TaxonomyEvent(BaseModel):
    id: str
    created_at: datetime
    kind: str
    node_id: str
    related_node_id: str | None
    run_id: str | None
    actor_user_id: str | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class TaxonomyEvents(BaseModel):
    events: list[TaxonomyEvent]


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    return " ".join("".join(" " if unicodedata.category(ch)[0] == "C" else ch for ch in value).split())


class RenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=600)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        cleaned = _clean_text(value) or ""
        if not cleaned:
            raise ValueError("name must contain visible text")
        return cleaned

    @field_validator("description")
    @classmethod
    def _description(cls, value: str | None) -> str | None:
        return _clean_text(value)


class MoveRequest(BaseModel):
    parent_id: str = Field(min_length=1, max_length=64)


class MergeRequest(BaseModel):
    into_id: str = Field(min_length=1, max_length=64)


class TaxonomyEditResult(BaseModel):
    node: TaxonomyNode
    changed: bool


class RebuildResult(BaseModel):
    status: Literal["enqueued", "skipped"]
    reason: str | None


def _detail(node_id: str) -> dict[str, Any]:
    detail = session_taxonomy_repo().node(node_id)
    if detail is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": f"no taxonomy node {node_id}"})
    return detail


_DAYS = Query(default=30, ge=1, le=365, description="Window, in days, for each node's health.")


def _with_health(nodes: list[dict[str, Any]], days: int) -> list[dict[str, Any]]:
    until = datetime.now(UTC)
    since = window_since(days)
    repo = session_taxonomy_repo()
    levels = {node["level"] for node in nodes}
    health = {
        row["node_id"]: row
        for level in sorted(levels)
        for row in repo.node_health(level=level, since=since, until=until, window_on="conversation_start")
    }
    impact = _impact(since, until)
    return [
        {
            **node,
            "health": health.get(node["id"]),
            "impact": None
            if impact is None or node["id"] not in health
            else impact.get(node["id"], empty_node_impact()),
        }
        for node in nodes
    ]


def _impact(since: datetime, until: datetime) -> dict[str, dict[str, Any]] | None:
    if get_memory_config() is None:
        return None
    from app.switches import switch_value

    return node_impact(since=since, until=until, interactive_only=bool(switch_value("memory_impact_interactive_only")))


def _with_trend(nodes: list[dict[str, Any]], trend_range: TrendRange) -> list[dict[str, Any]]:
    window = history_window(trend_range)
    repo = session_taxonomy_repo()
    buckets: dict[str, dict[int, dict[str, int]]] = {}
    for level in sorted({node["level"] for node in nodes}):
        buckets.update(repo.node_weekly_trend(level=level, since=window["since"], until=window["until"]))
    return [
        {
            **node,
            "trend": [
                {key: point[key] for key in ("since", "until", "conversations", "success_rate", "small_sample")}
                for point in weekly_series(
                    buckets.get(node["id"], {}), since=window["since"], until=window["until"], people=False
                )
            ],
        }
        for node in nodes
    ]


def _run_summary() -> dict[str, Any] | None:
    run = session_topics_repo().active_run()
    if run is None:
        return None
    return {key: run.get(key) for key in ("id", "fit_mode", "completed_at", "k", "n_conversations")}


@router.get("", response_model=TaxonomyTree)
def get_tree(
    days: int = _DAYS,
    trend: bool = Query(
        default=False,
        description="Add each node's weekly success over `trend_range`. Needs the `session_analysis_hierarchy` switch.",
    ),
    trend_range: TrendRange = Query(
        default="4w",
        description="With `trend`: 4w (the last four weeks), 3m (13 weeks), launch (since the launch date) "
        "or all (since the first analysed conversation).",
    ),
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """The live Conversation Taxonomy: every active or dormant Theme, Category and Topic with its conversation count and health.

    `conversations` is all time; `health` covers the `days` window, the same
    one `/summary` uses. `placement` is all time and counts the analysed conversations that have a Conversation
    Category (`placed`), have none (`unplaced`: outside every Topic, not yet
    grouped, or in a Topic with no Category yet), or were set aside as probe
    and test traffic (`probe`).
    """
    tree = session_taxonomy_repo().tree()
    nodes = _with_health(tree["nodes"], days)
    return {
        "run": _run_summary(),
        "placement": tree["placement"],
        "days": days,
        "nodes": _with_trend(nodes, trend_range) if trend else nodes,
    }


@router.get("/nodes/{node_id}", response_model=TaxonomyNodeDetail)
def get_node(
    node_id: str,
    limit: int = Query(default=20, ge=0, le=200, description="How many member conversations to return."),
    days: int = _DAYS,
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """One node with its path, its live child nodes and its member conversations, nearest the Topic centre first."""
    repo = session_taxonomy_repo()
    detail = _detail(node_id)
    conversations, total = repo.node_conversations(node_id, limit=limit) if limit else ([], 0)
    if not limit:
        total = detail["node"]["conversations"]
    path, node, children = detail["path"], detail["node"], detail["children"]
    healthy = _with_health([*path, node, *children], days)
    return {
        "days": days,
        "node": healthy[len(path)],
        "path": healthy[: len(path)],
        "children": healthy[len(path) + 1 :],
        "conversations": conversations,
        "conversations_total": total,
    }


def _start(value: date | None) -> datetime | None:
    return datetime.combine(value, time.min, tzinfo=UTC) if value is not None else None


@router.get("/events", response_model=TaxonomyEvents)
def get_events(
    since: date | None = Query(default=None, description="Only events on or after this day (UTC)."),
    until: date | None = Query(default=None, description="Only events before this day (UTC)."),
    kind: Annotated[list[EventKind] | None, Query(description="Only events of these kinds.")] = None,
    node_id: str | None = Query(default=None, max_length=64, description="Only events naming this node."),
    limit: int = Query(default=200, ge=1, le=1000),
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """Taxonomy events, newest first: what was created, renamed, moved, merged, split, went dormant or was retired."""
    if since is not None and until is not None and until <= since:
        raise HTTPException(status_code=422, detail={"code": "invalid", "message": "until must be after since"})
    events = session_taxonomy_repo().events(
        since=_start(since),
        until=_start(until),
        kinds=tuple(kind) if kind else None,
        node_id=node_id,
        limit=limit,
    )
    return {"events": events}


def _edit(action: str, user: dict, node_id: str, params: dict[str, Any], call: Any) -> dict:
    try:
        changed = call()
    except TaxonomyEditRefused as exc:
        raise HTTPException(
            status_code=_REFUSAL_STATUS.get(exc.code, 409), detail={"code": exc.code, "message": exc.detail}
        ) from exc
    log_safe(
        user_id=user.get("id"),
        action=action,
        resource=f"session_taxonomy_node:{node_id}",
        params={"node_id": node_id, "changed": changed, **params},
        result="success",
    )
    return {"node": _detail(node_id)["node"], "changed": changed}


@router.post("/nodes/{node_id}/rename", response_model=TaxonomyEditResult)
def rename_node(
    node_id: str,
    body: RenameRequest,
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Rename a node and pin the name, so later regroupings keep it."""
    repo = session_taxonomy_repo()
    return _edit(
        "session_analysis.taxonomy.rename",
        user,
        node_id,
        {"name": body.name},
        lambda: repo.rename(
            node_id, name=body.name, description=body.description, actor_user_id=user["id"], now=datetime.now(UTC)
        ),
    )


@router.post("/nodes/{node_id}/move", response_model=TaxonomyEditResult)
def move_node(
    node_id: str,
    body: MoveRequest,
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Move a Topic to another active Category, or a Category to another active Theme."""
    repo = session_taxonomy_repo()
    return _edit(
        "session_analysis.taxonomy.move",
        user,
        node_id,
        {"parent_id": body.parent_id},
        lambda: repo.move(node_id, parent_id=body.parent_id, actor_user_id=user["id"], now=datetime.now(UTC)),
    )


@router.post("/nodes/{node_id}/merge", response_model=TaxonomyEditResult)
def merge_node(
    node_id: str,
    body: MergeRequest,
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Merge this node into another node at the same level; its children move to the survivor."""
    repo = session_taxonomy_repo()
    return _edit(
        "session_analysis.taxonomy.merge",
        user,
        node_id,
        {"into_id": body.into_id},
        lambda: repo.merge(node_id, into_id=body.into_id, actor_user_id=user["id"], now=datetime.now(UTC)),
    )


@router.post("/nodes/{node_id}/retire", response_model=TaxonomyEditResult)
def retire_node(
    node_id: str,
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Retire a node. Its children lose their parent, so its conversations are Unplaced until they are placed again."""
    repo = session_taxonomy_repo()
    return _edit(
        "session_analysis.taxonomy.retire",
        user,
        node_id,
        {},
        lambda: repo.retire(node_id, actor_user_id=user["id"], now=datetime.now(UTC)),
    )


@router.post("/rebuilds", response_model=RebuildResult)
def rebuild_categories(
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Queue a rebuild of the Categories and Themes over the named Topics.

    The job reruns grouping with the current Categories and Themes in view,
    keeps pinned nodes where they are, and records every change as a
    taxonomy event naming this admin.
    """
    from app.worker.kinds_session_taxonomy import enqueue_rebuild

    if get_session_analysis_clustering_config() is None:
        return {"status": "skipped", "reason": "session-analysis clustering is not enabled"}
    run = session_topics_repo().active_run()
    if run is None:
        return {"status": "skipped", "reason": "no active clustering run"}
    if not session_taxonomy_repo().taxonomy_view(run["id"]).categories:
        return {
            "status": "skipped",
            "reason": "there are no Conversation Categories yet; the first naming pass groups the Topics",
        }
    job = enqueue_rebuild(user["id"])
    log_safe(
        user_id=user.get("id"),
        action="session_analysis.taxonomy.rebuild",
        resource=f"session_topic_run:{run['id']}",
        params={"run_id": run["id"], "joined_queued_job": bool(job and job.get("deduped"))},
        result="success",
    )
    return {"status": "enqueued", "reason": None}
