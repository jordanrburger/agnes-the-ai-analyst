"""Admin API for on-instance conversation facet analysis (design 2026-09-14).

Three read-shaped routes. There is deliberately no "run the pipeline"
endpoint here: the analyst corpus already has
``POST /api/admin/run-session-processor?processor=facets`` and the chat
corpus is a ``session-facets`` worker job, both of which work today. A third
trigger would be a third thing to keep correct.

The estimate route is the exception — it exists because the first backfill
over an instance's whole history is the one genuinely expensive thing this
feature does, and an operator should see the cost shape before, not after.

It deliberately reports no "pending conversation" count. An earlier design
sketch assumed a ``chat_sessions_repo()`` count method that does not exist in
this codebase (there is no ``chat_sessions_repo()`` factory or ``_REGISTRY``
entry at all — the chat corpus is reached through
``app.chat.persistence.ChatRepository``, not the repository factory), and
building new repository plumbing just to produce a number the design itself
calls "deliberately approximate" is not worth it. Instead the route reports
what is already knowable — the per-conversation cost and how many
conversations are already analysed — and lets an optional ``conversations``
query parameter turn that into a total when the operator supplies one. A
fabricated total would be worse than none.

The ``topics`` routes (design 2026-09-16) are a fourth thing bolted onto the
same admin surface rather than a new module: they read/drive the clustering
tier built on top of ``session_facets`` and share this file's dependency
style (``require_admin``, the empty-state-not-error convention) with the
routes above.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.admin_session_taxonomy_health import hierarchy_enabled, refuse_unless_hierarchy, window_since
from app.auth.access import require_admin
from app.auth.super_admin import require_audit_log_access, require_transcript_access
from app.cursor import MAX_OFFSET
from app.instance_config import (
    get_memory_config,
    get_session_analysis_clustering_config,
    get_session_analysis_config,
    get_session_sensitivity_config,
)
from app.worker.kinds_session_topics import FIT_IDEMPOTENCY_KEY, last_degradation_from_jobs
from src.agent_runs import TASK_STILL_WAITING, end_reason, public_end_detail, yielded_to_wait
from src.ingest.embeddings import builtin_capability, builtin_model_name
from src.llm_pricing import call_cost_usd, known_model
from src.repositories import (
    RequiresPostgresBackend,
    agent_runs_repo,
    agent_tasks_repo,
    export_watermarks_repo,
    jobs_repo,
    session_facet_embeddings_repo,
    session_facets_repo,
    session_topics_repo,
)
from src.scheduler import format_duration_minutes
from src.session_analysis.extract import (
    extract_facets,
    parse_provider_refusal,
)
from src.session_analysis.facet_text import EMBEDDING_VERSION
from src.session_analysis.fit import clustering_available
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.prompt import (
    BRAIN_USE_SECTION,
    abridgement_note,
    ending_is_shortened,
    messages_for_model,
    system_prompt,
    transcript_for_extraction,
)
from src.session_analysis.record import (
    FAILURE_TYPES,
    OUTCOME_TYPES,
    SENTIMENTS,
    SOURCES,
    TASK_CATEGORIES,
    ConversationRecord,
    facets_prompt_version,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/session-analysis", tags=["admin-session-analysis"])


class DailyTrendRow(BaseModel):
    day: str | None
    total: int
    succeeded: int


class Breakdown(BaseModel):
    total: int
    succeeded: int
    tokens: int
    cost: float
    tool_errors: int


class ThemeRow(Breakdown):
    theme_id: str | None
    theme_name: str | None


class CategoryRow(ThemeRow):
    category_id: str | None
    category_name: str | None


class TaxonomyAvailability(BaseModel):
    available: bool
    reason: str | None


class FailureTypeRow(BaseModel):
    failure_type: str | None
    total: int


class SentimentRow(BaseModel):
    user_sentiment: str | None
    total: int


class SourceRow(BaseModel):
    source: str | None
    total: int
    succeeded: int


StartedBy = Literal["person", "automated", "api"]

_STARTED_BY_HELP = (
    "Who or what set the conversation going: `person`, `automated` (a schedule, webhook, delegation, "
    "workflow or task) or `api` (a call with an access token)."
)
_USER_ID_HELP = "Only one person's conversations (`users.id`)."
_AGENT_ID_HELP = "Only conversations with this agent (`agents.id`)."


class StartedByRow(BaseModel):
    started_by: StartedBy
    total: int
    succeeded: int


class PersonRow(BaseModel):
    user_id: str
    name: str


class AgentRow(BaseModel):
    agent_id: str
    name: str
    total: int
    succeeded: int


class BrainUseCounts(BaseModel):
    with_definition: int = Field(description="Conversations with at least one Brain definition that applied.")
    used: int = Field(description="Of those, conversations whose answer used one.")
    with_problem: int = Field(description="Of those, conversations that showed a problem with one.")
    used_and_accepted: int = Field(
        description="Of those, conversations where one was used without a problem, the task succeeded and the "
        "user did not react negatively."
    )


class BrainUseKindRow(BrainUseCounts):
    kind: Literal["metric", "glossary", "memory"]


class BrainUseSummary(BrainUseCounts):
    analysed: int = Field(description="Conversations analysed while the brain_use_metric switch was on.")
    by_kind: list[BrainUseKindRow]


class SessionAnalysisSummary(BaseModel):
    enabled: bool
    days: int
    by_day: list[DailyTrendRow]
    total: int
    succeeded: int
    technical_failures: int
    behavioral_failures: int
    probes: int
    verdict_only: int = Field(
        default=0,
        description="Conversations whose success verdict is the model's opinion alone, with no feedback, outcome "
        "or recorded error behind it.",
    )
    taxonomy: TaxonomyAvailability
    by_theme: list[ThemeRow]
    by_category: list[CategoryRow]
    by_failure_type: list[FailureTypeRow]
    by_sentiment: list[SentimentRow]
    by_source: list[SourceRow]
    correct_refusals: int = 0
    by_started_by: list[StartedByRow] = []
    by_person: list[PersonRow] = []
    by_agent: list[AgentRow] = []
    brain_use: BrainUseSummary | None = Field(
        default=None,
        description="Brain definitions used and accepted. Null while the brain_use_metric switch is off and no "
        "conversation was judged.",
    )


FacetFlag = Literal["low_confidence", "contradiction", "unplaced", "unlabelled"]


class RunEnd(BaseModel):
    trigger_kind: str
    status: str
    end_reason: str | None = None
    error_code: str | None = None
    compactions: int | None = None
    finished_at: datetime | None = None
    stop_reason: str | None = None
    local_cause: str | None = None
    api_error_status: int | None = None


class FacetRow(BaseModel):
    source: str
    thread_id: str
    user_id: str | None = None
    agent_id: str | None = None
    started_by: StartedBy | None = None
    run_end: RunEnd | None = None
    correct_refusal: bool | None = None
    conversation_start: datetime | None = None
    conversation_end: datetime | None = None
    extracted_at: datetime | None = None
    model: str | None = None
    prompt_version: int | None = None
    reconcile_version: int | None = None
    agnes_release: str | None = None
    conversation_language: str | None = None
    contains_code: bool = False
    tools_used: list[str] | None = None
    tool_count_by_name: dict[str, int] | None = None
    knowledge_signals: list[Any] | None = None
    tool_error_count: int = 0
    last_message_role: str | None = None
    assistant_responded_after_last_tool: bool = True
    final_assistant_message_complete: bool = True
    is_very_short_conversation: bool = False
    is_very_long_conversation: bool = False
    abandonment_risk_score: float = 0.0
    is_probe: bool = False
    task_summary: str | None = None
    task_label: str | None = None
    placement: str | None = None
    topic_id: str | None = None
    topic_name: str | None = None
    category_id: str | None = None
    category_name: str | None = None
    theme_id: str | None = None
    theme_name: str | None = None
    outcome_type: str | None = None
    improvement_suggestion: str | None = None
    conversation_completed: bool = False
    user_acknowledgment: bool = False
    follow_up_question: bool = False
    task_completed: bool = False
    estimated_satisfaction: int | None = None
    user_sentiment: str | None = None
    task_success_confidence: float | None = None
    explicit_feedback: str | None = None
    llm_failure_type: str | None = None
    llm_failure_detail: str | None = None
    feedback_seen_at: datetime | None = None
    task_succeeded: bool = False
    failure_type: str | None = None
    failure_detail: str | None = None
    failure_category: str | None = None
    is_technical_failure: bool = False
    success_signal_source: str | None = None
    turn_count: int | None = None
    message_count: int | None = None
    tool_call_count: int | None = None
    total_tokens: int | None = None
    total_cost: float | None = None
    flags: list[FacetFlag] = []


class FacetPage(BaseModel):
    rows: list[FacetRow]
    total: int
    limit: int
    offset: int


class SessionAnalysisAudit(BaseModel):
    enabled: bool
    days: int
    total: int
    low_confidence: int
    contradictions: int
    unplaced: int
    unlabelled: int
    verdict_only: int
    flagged: int
    low_confidence_below: float
    taxonomy: TaxonomyAvailability


class ToolUsageRow(BaseModel):
    tool: str | None
    calls: int


class ToolUsage(BaseModel):
    rows: list[ToolUsageRow]


class ClusteringAvailability(BaseModel):
    available: bool
    reason: str | None


class FacetsFailure(BaseModel):
    corpus: Literal["chat", "analyst"]
    kind: Literal["model_not_found", "auth", "quota_exhausted"]
    model: str
    detail: str
    at: str | None


class SessionAnalysisStatus(BaseModel):
    enabled: bool
    clustering: ClusteringAvailability
    corpora: list[str]
    interval_minutes: int | None
    interval_label: str | None
    max_conversations_per_run: int | None
    max_concurrent: int | None
    model: str
    analyzed_count: int
    waiting_count: int | None = None
    oldest_waiting_at: str | None = None
    skipped_unchanged_7d: int | None = None
    last_skip_at: str | None = None
    last_analyst_run: str | None
    last_failure: FacetsFailure | None
    hierarchy: bool = False
    sensitivity_enabled: bool = False


class RunCorpusDetail(BaseModel):
    corpus: str
    reason: str | None = None
    stats: dict[str, Any] | None = None


class RunResult(BaseModel):
    started: list[str]
    detail: list[RunCorpusDetail]


class BackfillEstimate(BaseModel):
    enabled: bool
    model: str
    model_priced: bool = Field(
        description="The model has a known price. Off, the figures use the costliest tier and can be far too high."
    )
    per_conversation_usd: float
    analyzed_count: int
    estimated_usd: float | None


class PromptDisclosure(BaseModel):
    prompt_version: int
    system_prompt: str
    transcript_abridgement: str
    task_categories: list[str]
    outcome_types: list[str]
    failure_types: list[str]
    sentiments: list[str]
    brain_use_section: str | None = Field(
        default=None,
        description="Added to the extraction prompt, for conversations that received a Brain definition, while "
        "the brain_use_metric switch is on.",
    )


class FaithfulExtraction(BaseModel):
    state: Literal["faithful"]
    row: FacetRow
    transcript: str
    prompt_version: int


class StaleExtraction(BaseModel):
    state: Literal["stale"]
    row: FacetRow
    current_prompt_version: int
    rendered_differently: bool = False


class GoneExtraction(BaseModel):
    state: Literal["gone"]
    row: FacetRow


ExtractionDisclosure = FaithfulExtraction | StaleExtraction | GoneExtraction


class ReextractResult(BaseModel):
    row: FacetRow | None


class CaptureResult(BaseModel):
    status: Literal["off", "stored", "unchanged", "pending", "abandoned"]
    stored_signals: int


class TopicRun(BaseModel):
    id: str
    created_at: datetime | None = None
    completed_at: datetime | None = None
    status: str
    algorithm: str | None = None
    k: int | None = None
    n_conversations: int | None = None
    random_seed: int | None = None
    n_init: int | None = None
    embedding_model: str | None = None
    embedding_version: int | None = None
    mean_distance: float | None = None
    error: str | None = None
    fit_mode: Literal["warm", "cold"] | None = None


class Topic(BaseModel):
    run_id: str
    topic_id: int
    size: int
    mean_distance: float | None = None
    medoid_source: str | None = None
    medoid_thread_id: str | None = None
    provisional_name: str | None = None
    is_misc: bool = False
    by_source: dict[str, int] = {}


class TopicDrift(BaseModel):
    total: int
    incremental: int


class TopicsOverview(BaseModel):
    available: bool
    reason: str | None
    refit_available: bool
    refit_reason: str | None
    run: TopicRun | None
    topics: list[Topic]
    drift: TopicDrift
    pending_embeddings: int


class TopicConversation(BaseModel):
    source: str
    thread_id: str
    distance: float | None = None
    assigned_by: str | None = None
    is_medoid: bool = False
    task_label: str | None = None
    task_summary: str | None = None
    task_succeeded: bool | None = None
    conversation_start: datetime | None = None


class TopicConversations(BaseModel):
    topic_id: int
    conversations: list[TopicConversation]
    reason: str | None


class RefitResult(BaseModel):
    status: Literal["enqueued", "skipped", "busy"]
    reason: str | None


#: Per-conversation token shape, used only for the backfill estimate: a
#: bounded transcript plus the context block in, a 16-field JSON object out.
#:
#: Both values err HIGH on purpose. `src/llm_pricing.py`'s posture is that a
#: guardrail which must guess should guess in the direction that stops sooner,
#: and an operator sizing a backfill should find the bill at or under the
#: quote. The previous 2000/400 was set before anything had run and
#: under-quoted a real backlog by ~10% ($0.00441 actual against $0.004
#: quoted) — wrong in the direction that matters.
#:
#: Input is EMPIRICAL and deliberately above the measured ceiling, not a
#: proven bound — `MAX_TRANSCRIPT_CHARS` caps characters, and chars-to-tokens
#: has no fixed ratio, so token-dense content can sit higher than anything
#: observed. What makes it safe to size against is that the char cap means
#: input SATURATES rather than trailing off: measured over real Claude Code
#: transcripts (2026-09-16, claude-haiku-4-5) it ran 2889 mean against a 2943
#: max, with short conversations around 1236. Re-measure rather than re-guess
#: if `MAX_TRANSCRIPT_CHARS` or the prompt scaffolding changes.
_EST_INPUT_TOKENS = 3000
_EST_OUTPUT_TOKENS = 2000
_EST_SIGNALS_INPUT_TOKENS = 3500
_EST_SIGNALS_OUTPUT_TOKENS = 2000
_EST_PERSONAL_SIGNALS_INPUT_TOKENS = 6500


def _estimate_token_shape() -> tuple[int, int]:
    from src.corporate_memory.personal_capture import personal_capture_on

    if get_memory_config() is not None and personal_capture_on():
        return _EST_PERSONAL_SIGNALS_INPUT_TOKENS, _EST_SIGNALS_OUTPUT_TOKENS
    if get_memory_config() is not None:
        return _EST_SIGNALS_INPUT_TOKENS, _EST_SIGNALS_OUTPUT_TOKENS
    return _EST_INPUT_TOKENS, _EST_OUTPUT_TOKENS


def _use_pg() -> bool:
    """Resolve the active app-state backend.

    Function-local import, matching `app/startup_guards.py` and every other
    `use_pg` call site in this codebase. `tests/db_pg` flips backends with
    `importlib.reload(src.repositories)`, and while that reload re-executes
    in the same module dict — so even a stale alias would still read current
    globals — resolving the name per call keeps this module off that
    reasoning entirely.
    """
    from src.repositories import use_pg

    return use_pg()


#: Shape returned by ``/topics`` and ``/topics/{topic_id}`` whenever
#: clustering is unavailable — one literal, reused so every unavailable
#: branch answers with the exact same zeroed fields.
_EMPTY_DRIFT = {"total": 0, "incremental": 0}


def _resolved_model(cfg: dict | None) -> str:
    """The model a backfill would ACTUALLY run on.

    Not ``cfg["model"]``. That key is blank whenever the operator has not
    pinned one, and the drivers then fall through to whatever
    ``create_extractor_from_env_or_config`` resolves — typically the
    provider default. Quoting "unknown" here is not merely unhelpful: the
    price table deliberately charges an unknown model at the most expensive
    general-purpose tier, so the estimate came back several times the real
    figure (measured locally: $0.02/conversation quoted against $0.0024
    actually billed — a $500 projection for a $60 backfill). An operator
    sizing a spend would have talked themselves out of a cheap feature.

    Builds the extractor to ask it. That is a client object, not a network
    call, and it is the same resolution both drivers perform, so the number
    quoted here is the number that will be charged. Falls back to the
    configured pin, then to "unknown", if the LLM is not configured at all —
    in which case a backfill could not run anyway.
    """
    # Read the pin from the raw config, not only from `cfg`. This route is
    # meant to be called BEFORE the feature is turned on, and
    # `get_session_analysis_config()` returns None while it is off — so
    # taking the pin only from `cfg` would price the global `ai:` model and
    # quote a figure the drivers stop charging the moment someone enables it.
    pinned = (cfg or {}).get("model") or ""
    if not pinned:
        try:
            from app.instance_config import get_value

            pinned = str(get_value("session_analysis", "model", default="") or "").strip()
        except Exception:
            logger.debug("session-analysis: could not read the configured model", exc_info=True)

    try:
        from app.worker.kinds_session_facets import session_analysis_extractor

        resolved = extractor_model(session_analysis_extractor(pinned, "session_facets"))
        if resolved:
            return resolved
    except Exception:
        # No LLM configured, or a provider that will not name its model.
        logger.debug("session-analysis: could not resolve the live model", exc_info=True)

    # The pin is the next best answer: it is what the drivers apply once an
    # `ai:` block exists, so it beats quoting "unknown" — which the price
    # table deliberately charges at the most expensive tier.
    return pinned or "unknown"


_RECENT_FACETS_JOBS = 5


def _iso(value: Any) -> str | None:
    if isinstance(value, str) and value:
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if not isinstance(value, datetime):
        return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).isoformat()


def _chat_failure() -> dict | None:
    try:
        recent = jobs_repo().list(kind="session-facets", limit=_RECENT_FACETS_JOBS)
    except Exception:
        logger.debug("session-analysis: could not read recent session-facets jobs", exc_info=True)
        return None
    for job in recent:
        if job.get("status") == "done":
            return None
        if not job.get("error"):
            continue
        refusal = parse_provider_refusal(job["error"])
        if refusal is None:
            return None
        return {**refusal, "corpus": "chat", "at": _iso(job.get("finished_at") or job.get("started_at"))}
    return None


def _analyst_failure() -> dict | None:
    try:
        from src.repositories import audit_repo

        rows = audit_repo().query_actions(["run_session_processor:facets"], limit=1)
    except Exception:
        logger.debug("session-analysis: could not read the last analyst processor run", exc_info=True)
        return None
    if not rows:
        return None
    refusal = parse_provider_refusal(_run_params(rows[0]).get("provider_refused"))
    if refusal is None:
        return None
    return {**refusal, "corpus": "analyst", "at": _iso(rows[0].get("timestamp"))}


def _run_params(row: dict) -> dict:
    params = row.get("params") or {}
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return {}
    return params if isinstance(params, dict) else {}


def _unchanged_skips(cfg: dict | None) -> dict | None:
    if cfg is None or "analyst" not in cfg["corpora"]:
        return None
    from src.repositories import audit_repo

    count, last = 0, None
    cursor = None
    since = datetime.now(UTC) - timedelta(days=7)
    try:
        while True:
            rows, cursor = audit_repo().query(
                since=since, action="run_session_processor:facets", cursor=cursor, limit=500
            )
            for row in rows:
                store = _run_params(row).get("store")
                if not isinstance(store, dict):
                    continue
                count += int(store.get("skipped_unchanged") or 0)
                at = store.get("last_skip_at")
                if isinstance(at, str) and (last is None or at > last):
                    last = at
            if cursor is None:
                break
    except Exception:
        logger.debug("session-analysis: could not read the unchanged-skip counts", exc_info=True)
        return None
    return {"count": count, "last": last}


def _last_failure() -> dict | None:
    failures = [f for f in (_chat_failure(), _analyst_failure()) if f is not None]
    return max(failures, key=lambda f: f["at"] or "") if failures else None


def _repo() -> Any:
    """Indirection so tests can substitute a fake without a database."""
    return session_facets_repo()


def _taxonomy(repo: Any) -> dict:
    if repo.taxonomy_live():
        return {"available": True, "reason": None}
    _cfg, reason = _clustering_availability(needs_embedder=False)
    return {
        "available": False,
        "reason": reason
        or "Conversation Topics are placed in Categories after each topic refit, and none has finished yet",
    }


@router.get("/summary", response_model=SessionAnalysisSummary)
def summary(
    days: int = Query(default=30, ge=1, le=365),
    source: str | None = Query(default=None),
    started_by: StartedBy | None = Query(default=None, description=_STARTED_BY_HELP),
    user_id: str | None = Query(default=None, max_length=512, description=_USER_ID_HELP),
    agent_id: str | None = Query(default=None, max_length=512, description=_AGENT_ID_HELP),
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """Aggregates for the admin page.

    Answers with ``enabled: false`` and zeroed aggregates rather than an
    error when the feature is off — the page renders an explanatory empty
    state, which is more useful than a red box.

    That promise is scoped to a Postgres instance. ``session_facets`` is
    Postgres-only, and ``_repo()`` resolves before the config is consulted,
    so on a DuckDB app-state backend this answers a typed
    ``501 requires_postgres_backend`` whether the feature is on or off. That
    is deliberate — the feature genuinely cannot run there, and a zeroed
    200 would claim otherwise — but it does mean "disabled" and
    "unsupported" are different responses, and the page treats only the
    first as an empty state.
    """
    cfg = get_session_analysis_config()
    since = window_since(days)
    repo = _repo()
    audience = {"started_by": started_by, "user_id": user_id, "agent_id": agent_id}
    data = repo.summary(since=since, source=source, **audience)
    # The trend rides along with the aggregate rather than living behind its
    # own endpoint: the page draws both at once, and two round trips for one
    # render is a slower page and a second chance for the two halves to
    # disagree about the window.
    trend = repo.daily_trend(since=since, source=source, **audience)
    breakdowns = repo.audience(since=since, source=source, **audience)
    brain_use = repo.brain_use(since=since, source=source, **audience)
    return {
        "enabled": cfg is not None,
        "days": days,
        "by_day": trend,
        "taxonomy": _taxonomy(repo),
        **data,
        **breakdowns,
        "brain_use": brain_use if brain_use["analysed"] or brain_use_on() else None,
    }


def _with_run_ends(rows: list[dict]) -> list[dict]:
    chat_threads = [row["thread_id"] for row in rows if row["source"] == "chat"]
    if not chat_threads:
        return rows
    try:
        runs = agent_runs_repo().latest_run_ends(chat_threads)
    except RequiresPostgresBackend:
        return rows
    waited = [str(run["id"]) for run in runs.values() if yielded_to_wait(run)]
    waiting = agent_tasks_repo().still_waiting_runs(waited) if waited else set()
    runs = {
        thread: {**run, TASK_STILL_WAITING: str(run["id"]) in waiting} if yielded_to_wait(run) else run
        for thread, run in runs.items()
    }
    return [
        {**row, "run_end": _run_end(runs[row["thread_id"]])}
        if row["source"] == "chat" and row["thread_id"] in runs
        else row
        for row in rows
    ]


def _run_end(run: dict) -> dict:
    detail = public_end_detail(run["end_detail"]) or {}
    return {
        "trigger_kind": run["trigger_kind"],
        "status": run["status"],
        "end_reason": end_reason(run),
        "error_code": run["error_code"],
        "compactions": run["compactions"],
        "finished_at": run["finished_at"],
        "stop_reason": detail.get("stop_reason"),
        "local_cause": detail.get("local_cause"),
        "api_error_status": detail.get("api_error_status"),
    }


@router.get("/facets", response_model=FacetPage)
def facets(
    source: str | None = Query(default=None),
    category: str | None = Query(
        default=None,
        description="Conversation Category, matched by id or name; `__unplaced__` selects analysed "
        "conversations with none.",
    ),
    succeeded: bool | None = Query(default=None),
    sentiment: str | None = Query(default=None, description="One of the SENTIMENTS vocabulary."),
    failure_type: str | None = Query(default=None, description="One of the FAILURE_TYPES vocabulary."),
    days: int | None = Query(default=None, ge=1, le=365, description="Only conversations started within N days."),
    thread_id: str | None = Query(
        default=None,
        max_length=512,
        description="One conversation by id — what the sessions browser deep-links to when an "
        "operator clicks a verdict there and wants the rest of the facets.",
    ),
    agent_id: str | None = Query(
        default=None,
        max_length=512,
        description="Only conversations driven by this agent profile (`agents.id`).",
    ),
    started_by: StartedBy | None = Query(default=None, description=_STARTED_BY_HELP),
    user_id: str | None = Query(default=None, max_length=512, description=_USER_ID_HELP),
    flag: str | None = Query(
        default=None,
        pattern="^(any|low_confidence|contradiction|unplaced|unlabelled)$",
        description="Only conversations behind one Stage-1 audit check, or `any` for the union.",
    ),
    q: str | None = Query(
        default=None,
        max_length=200,
        description="Text search over `task_label` and `task_summary`: case-insensitive, every "
        "whitespace-separated word must appear in one of the two (the first 8 words count). Needs the "
        "`session_analysis_hierarchy` switch.",
    ),
    theme: str | None = Query(
        default=None,
        max_length=64,
        description="Only conversations whose path reaches this Conversation Theme id. Needs the "
        "`session_analysis_hierarchy` switch.",
    ),
    topic: str | None = Query(
        default=None,
        max_length=64,
        description="Only conversations in this Conversation Topic id. Needs the `session_analysis_hierarchy` switch.",
    ),
    signal: Literal["knowledge_missing", "source_gap", "user_corrected", "user_taught"] | None = Query(
        default=None, description="Only conversations that raised this kind of memory signal."
    ),
    memory_reached: bool = Query(default=False, description="Only conversations a memory item reached."),
    correct_refusal: bool | None = Query(
        default=None,
        description="Only conversations marked as a Correct Refusal (`true`) or not (`false`).",
    ),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """One page of analysed conversations, newest first.

    Returns `total` alongside the page so the drill-through can say "showing
    20 of 137" — without it the page cannot tell a full last page from a
    truncated one, and cannot page at all.
    """
    q = q.strip() if q else None
    refuse_unless_hierarchy(q=q, theme=theme, topic=topic)
    since = window_since(days) if days else None
    repo = _repo()
    filters = {
        "source": source,
        "category": category,
        "succeeded": succeeded,
        "sentiment": sentiment,
        "failure_type": failure_type,
        "since": since,
        "flag": flag,
        "thread_id": thread_id,
        "agent_id": agent_id,
        "q": q or None,
        "theme": theme,
        "topic": topic,
        "started_by": started_by,
        "user_id": user_id,
        "signal": signal,
        "memory_reached": memory_reached,
        "correct_refusal": correct_refusal,
    }
    rows = _with_run_ends(repo.list_facets(limit=limit, offset=offset, with_started_by=True, **filters))
    return {
        "rows": rows,
        "total": repo.count_facets(**filters),
        "limit": limit,
        "offset": offset,
    }


@router.get("/audit", response_model=SessionAnalysisAudit)
def audit(
    days: int = Query(default=30, ge=1, le=365),
    source: str | None = Query(default=None),
    _user: dict = Depends(require_audit_log_access),
) -> dict:
    """Stage-1 quality checks: can these numbers be trusted?

    Deliberately separate from `/summary`. That one answers "what are the
    conversations about"; this one answers whether the answer is worth
    reading — a success rate means something different when most verdicts are
    the model's unaided opinion, and a taxonomy means something different
    when a large share of conversations landed in `other`.

    Every check runs over stored columns. Nothing here re-runs the model, and
    nothing here needs clustering: these are the checks that apply to facet
    extraction itself, which is the only stage this instance has.
    """
    cfg = get_session_analysis_config()
    repo = _repo()
    result = repo.audit(since=window_since(days), source=source)
    result["taxonomy"] = _taxonomy(repo)
    result["enabled"] = cfg is not None
    result["days"] = days
    return result


@router.get("/tools", response_model=ToolUsage)
def tools(
    days: int = Query(default=30, ge=1, le=365),
    source: str | None = Query(default=None),
    limit: int = Query(default=12, ge=1, le=50),
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """Most-used tools across analysed conversations."""
    return {"rows": _repo().tool_usage(since=window_since(days), source=source, limit=limit)}


def _store_backlog(cfg: dict | None) -> dict | None:
    if cfg is None or "analyst" not in cfg["corpora"] or not _use_pg():
        return None
    from services.session_processors.facets_store import store_backlog

    try:
        return store_backlog(knowledge_signals=get_memory_config() is not None)
    except Exception:
        logger.debug("session-analysis: could not read the analysis backlog", exc_info=True)
        return None


@router.get("/status", response_model=SessionAnalysisStatus)
def status(_user: dict = Depends(require_transcript_access)) -> dict:
    """What an operator needs to manage the feature, in one call.

    Deliberately separate from ``/summary``: that answers "what are the
    conversations about", this answers "is this thing on, how often does it
    run, and when did it last do anything". The page draws them in different
    places and an operator checking on a run should not re-pay for the
    aggregate.
    """
    cfg = get_session_analysis_config()
    repo = _repo()
    last_run = None
    try:
        from services.session_processors.facets_store import LEDGER_NAME
        from src.repositories import session_processor_state_repo

        state = session_processor_state_repo()
        runs = [state.max_processed_at(name) for name in ("facets", LEDGER_NAME)]
        last_run = max((run for run in runs if run is not None), default=None)
    except Exception:
        # Never let an observability read break the page that reports it.
        logger.debug("session-analysis: could not read the last processor run", exc_info=True)
    backlog = _store_backlog(cfg)
    skips = _unchanged_skips(cfg)
    interval_minutes = (cfg or {}).get("interval_minutes")
    clustering_cfg, clustering_reason = _clustering_availability()
    return {
        "enabled": cfg is not None,
        "clustering": {"available": clustering_cfg is not None, "reason": clustering_reason},
        "corpora": list((cfg or {}).get("corpora") or []),
        "interval_minutes": interval_minutes,
        # The same words the operator typed into `session_analysis.interval`,
        # formatted here rather than in the page's JS so the duration
        # vocabulary has exactly one home (src/scheduler.py).
        "interval_label": format_duration_minutes(interval_minutes) if interval_minutes else None,
        "max_conversations_per_run": (cfg or {}).get("max_conversations_per_run"),
        "max_concurrent": (cfg or {}).get("max_concurrent"),
        "model": _resolved_model(cfg),
        "analyzed_count": repo.count_rows(None),
        "waiting_count": backlog["count"] if backlog else None,
        "oldest_waiting_at": backlog["oldest"].isoformat() if backlog and backlog["oldest"] else None,
        "skipped_unchanged_7d": skips["count"] if skips else None,
        "last_skip_at": skips["last"] if skips else None,
        "last_analyst_run": last_run.isoformat() if last_run else None,
        "last_failure": _last_failure(),
        "hierarchy": hierarchy_enabled(),
        "sensitivity_enabled": get_session_sensitivity_config() is not None,
    }


class CorrectRefusalLabel(BaseModel):
    source: str
    thread_id: str
    correct_refusal: bool | None = None


class CorrectRefusalRun(BaseModel):
    dry_run: bool
    model: str | None = None
    checked: int
    marked: int
    calls: int
    failed_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    results: list[CorrectRefusalLabel]


@router.post("/correct-refusal-checks", response_model=CorrectRefusalRun)
def run_correct_refusals(
    dry_run: bool = Query(default=True, description="Classify and report, writing nothing."),
    limit: int = Query(default=50, ge=1, le=500, description="How many unchecked failed conversations to read."),
    _user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Read failed conversations for a Correct Refusal: the assistant rightly withheld what was asked, such as one person's salary or a credential. Each costs one small AI call on stored text, with no transcript. `dry_run=true` (the default) returns the labels, tokens and cost and writes nothing; `dry_run=false` stores the marks. `409 session_analysis_disabled` while session analysis is off."""
    from app.worker.kinds_session_facets import check_correct_refusals
    from src.observability.llm_context import llm_context
    from src.repositories import llm_calls_repo
    from src.session_analysis.correct_refusal import PURPOSE

    if get_session_analysis_config() is None:
        raise HTTPException(status_code=409, detail={"code": "session_analysis_disabled"})
    started = datetime.now(UTC)
    run_id = f"correct-refusal-check:{uuid.uuid4().hex}"
    with llm_context(job_id=run_id):
        outcome = check_correct_refusals(limit=limit, dry_run=dry_run)
    totals = llm_calls_repo().purpose_totals_since(
        workload="session_analysis", purpose=PURPOSE, run_id=run_id, since=started
    )
    return {
        "dry_run": dry_run,
        "model": outcome["model"] or (totals["models"][0] if totals["models"] else None),
        "checked": outcome["checked"],
        "marked": outcome["marked"],
        "calls": totals["calls"],
        "failed_calls": totals["failed"],
        "input_tokens": totals["input_tokens"],
        "output_tokens": totals["output_tokens"],
        "cost_usd": totals["cost_usd"],
        "results": outcome["results"],
    }


@router.post("/run", response_model=RunResult)
def run_now(
    corpus: str = Query(
        default="both",
        pattern="^(both|chat|analyst)$",
        description="Which corpus to process now.",
    ),
    _user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Process a batch now, without waiting for (or restarting) the scheduler.

    This is what makes the feature manageable rather than merely
    configurable: after turning it on, an operator can see real rows in the
    time it takes one batch to run, instead of restarting a service and
    waiting out a cadence.

    Both corpora are dispatched the way the scheduler dispatches them — the
    analyst one through the session-pipeline runner, the chat one as a
    queued job — so "Run now" exercises the same path the schedule will,
    not a second one that could diverge from it.
    """
    cfg = get_session_analysis_config()
    if cfg is None:
        raise HTTPException(status_code=409, detail="session_analysis is disabled")

    started: list[str] = []
    skipped: list[dict] = []

    if corpus in ("both", "analyst"):
        if "analyst" not in cfg["corpora"]:
            skipped.append({"corpus": "analyst", "reason": "not in session_analysis.corpora"})
        else:
            from app.api.admin import (
                _get_processor_run_lock,
                _session_processor_max_per_run,
                record_session_processor_run,
            )
            from services.session_processors.facets import build_facets_processor
            from services.session_processors.facets_store import run_facets_tick

            # Share the generic endpoint's lock. Without it a manual run and
            # the scheduled one can overlap and extract the same pending
            # sessions twice — two paid calls for one conversation, and the
            # facet cache cannot dedupe them because neither has written a
            # row yet when the other starts.
            proc_lock = _get_processor_run_lock("facets")
            if not proc_lock.acquire(blocking=False):
                skipped.append({"corpus": "analyst", "reason": "a facets pass is already running"})
            else:
                try:
                    # Build fresh rather than via `get_processor`: the registry
                    # is lru_cached per API process, so one built while the
                    # feature was off keeps returning None after an operator
                    # turns it on — which would make this very button report
                    # "unavailable" until the API restarted.
                    proc = build_facets_processor()
                    # Honour BOTH caps, tighter wins — exactly as the generic
                    # endpoint does. Skipping them here would mean the button
                    # that spends money is the one path with no spend limit.
                    caps = [
                        c
                        for c in (
                            getattr(proc, "max_sessions_per_run", None),
                            _session_processor_max_per_run(),
                        )
                        if isinstance(c, int) and c > 0
                    ]
                    stats = run_facets_tick(None, proc, max_sessions_per_run=min(caps) if caps else None)
                    record_session_processor_run(_user, "facets", stats)
                    started.append("analyst")
                    skipped.append(
                        {"corpus": "analyst", "stats": {k: v for k, v in stats.items() if k != "errors_detail"}}
                    )
                except Exception as exc:  # noqa: BLE001 - reported, not swallowed
                    # `build_facets_processor` raises RuntimeError when the
                    # feature is off for this corpus, and the extractor factory
                    # raises ValueError when no LLM is configured at all. Both
                    # are operator-fixable states, not server faults: report the
                    # message so the page can say what to fix. Narrowing this to
                    # RuntimeError would 500 the button on precisely the
                    # instance that has session analysis on and no LLM wired.
                    skipped.append({"corpus": "analyst", "reason": str(exc)})
                finally:
                    proc_lock.release()

    if corpus in ("both", "chat"):
        if "chat" not in cfg["corpora"]:
            skipped.append({"corpus": "chat", "reason": "not in session_analysis.corpora"})
        elif not _use_pg():
            # `jobs` is a pre-A3 DuckDB/PG pair, so `enqueue` SUCCEEDS on a
            # DuckDB instance and the job is only refused later, by the
            # handler, with the same reason. Enqueuing anyway would report
            # `started: ["chat"]` for work that cannot happen — a claim this
            # endpoint should never make. Checked up front instead of relying
            # on a `RequiresPostgresBackend` that this repo will not raise.
            skipped.append({"corpus": "chat", "reason": "requires the Postgres app-state backend"})
        else:
            from src.repositories import jobs_repo
            from src.repository_errors import RequiresPostgresBackend

            try:
                jobs_repo().enqueue(kind="session-facets", payload={}, idempotency_key="session-facets")
                started.append("chat")
            except RequiresPostgresBackend:
                # Kept as a belt-and-braces guard: a future PG-only jobs repo
                # would raise here rather than be caught by the check above.
                skipped.append({"corpus": "chat", "reason": "requires the Postgres app-state backend"})

    return {"started": started, "detail": skipped}


@router.post("/backfill/estimate", response_model=BackfillEstimate)
def backfill_estimate(
    conversations: int | None = Query(
        default=None,
        ge=0,
        description="How many conversations a hypothetical backfill would cover. "
        "Omit to get the per-conversation rate without a fabricated total.",
    ),
    _user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Report what a backfill would cost per conversation. Spends nothing.

    ``estimated_usd`` is only present when the caller supplies
    ``conversations`` — there is no reliable, cheap "how many are pending"
    count in this codebase (see module docstring), so the route never
    guesses one on the operator's behalf.
    """
    cfg = get_session_analysis_config()
    model = _resolved_model(cfg)
    repo = _repo()
    analyzed_count = repo.count_rows(None)
    input_tokens, output_tokens = _estimate_token_shape()
    per_conversation = call_cost_usd(
        model=model,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
    )
    estimated_usd = round(per_conversation * conversations, 2) if conversations is not None else None
    return {
        "enabled": cfg is not None,
        "model": model,
        "model_priced": known_model(model),
        "per_conversation_usd": round(per_conversation, 6),
        "analyzed_count": analyzed_count,
        "estimated_usd": estimated_usd,
    }


@router.get("/prompt-disclosure", response_model=PromptDisclosure)
def prompt_disclosure(_user: dict = Depends(require_transcript_access)) -> dict:
    """What actually produced these numbers: the live system prompt and the
    four closed vocabularies the model chooses from (design TEAG-37).

    Purely static — it renders the current in-process constants
    (``src/session_analysis/prompt.py`` + ``record.py``), never reconstructs
    a stored row. There is nothing to store: an instance runs exactly one
    prompt generation at a time, and this route always answers with it.

    Resolves ``knowledge_signals`` the same way both scheduled drivers do
    (``get_memory_config() is not None``, see ``_estimate_token_shape``
    above) — corporate memory being on selects the signals generation
    (``SIGNALS_PROMPT_VERSION``, the extended prompt), so a disclosure that
    always answered with the base generation would show the wrong live
    prompt on every instance with memory enabled.
    """
    from src.corporate_memory.personal_capture import personal_capture_on

    knowledge_signals = get_memory_config() is not None
    personal_signals = knowledge_signals and personal_capture_on()
    version = facets_prompt_version(knowledge_signals=knowledge_signals, personal_signals=personal_signals)
    return {
        "prompt_version": version,
        "system_prompt": system_prompt(knowledge_signals=knowledge_signals, personal_signals=personal_signals),
        "transcript_abridgement": abridgement_note(
            knowledge_signals=knowledge_signals, personal_signals=personal_signals
        ),
        "task_categories": list(TASK_CATEGORIES),
        "outcome_types": list(OUTCOME_TYPES),
        "failure_types": list(FAILURE_TYPES),
        "sentiments": list(SENTIMENTS),
        "brain_use_section": BRAIN_USE_SECTION if brain_use_on() else None,
    }


def _facet_row(source: str, thread_id: str, *, include_held: bool = False) -> dict | None:
    """The one stored row for ``(source, thread_id)``, or ``None``.

    Goes through the existing ``list_facets`` filter set (``thread_id`` is
    already a supported filter) rather than adding a new repository method —
    this is a read shape the repository already answers.
    """
    rows = _repo().list_facets(
        source=source,
        category=None,
        succeeded=None,
        sentiment=None,
        failure_type=None,
        since=None,
        flag=None,
        thread_id=thread_id,
        limit=1,
        offset=0,
        include_held=include_held,
    )
    for row in rows:
        if row.get("thread_id") == thread_id:
            return row
    return None


def _telemetry_session(thread_id: str) -> dict | None:
    if not _use_pg():
        return None
    from src.repositories import client_sessions_repo

    from src.session_telemetry.clients import STORED_CLIENTS

    store = client_sessions_repo()
    for client in STORED_CLIENTS:
        session = store.find(client, thread_id)
        if session and session["has_telemetry"]:
            return session
    return None


def _feeds_memory(thread_id: str) -> bool:
    from services.session_processors.facets_store import feeds_memory

    session = _telemetry_session(thread_id)
    return session is None or feeds_memory(session)


def _store_record(thread_id: str, reader: dict | None = None) -> ConversationRecord | None:
    session = _telemetry_session(thread_id)
    if session is None:
        return None
    from services.session_processors.facets_store import record_from_store
    from src.repositories import client_sessions_repo

    rows = client_sessions_repo().events(session["id"])
    if reader is not None:
        from app.auth.session_sensitivity import sensitivity_on, visibility
        from src.session_sensitivity.projection import project_store_rows

        vis = visibility(reader, "analyst", thread_id, owner_id=session.get("owner_user_id"))
        if sensitivity_on() and not vis.whole:
            rows, last, _ = project_store_rows(rows, vis.checked)
            if vis.kind == "none" or last is None:
                return None
    return record_from_store(session, rows)


def _shown_record(source: str, thread_id: str, reader: dict) -> ConversationRecord | None:
    from app.auth.session_sensitivity import sensitivity_on

    if source == "analyst" and sensitivity_on():
        return _locate_analyst_record(thread_id, reader)
    if source == "chat" and sensitivity_on():
        return _locate_chat_record(thread_id, reader)
    return _locate_record(source, thread_id)


def _shown_turns(turns: list[dict], reader: dict | None, owner_id: str | None, name: str) -> list[dict]:
    if reader is None:
        return turns
    from app.auth.session_sensitivity import visible_turns

    return visible_turns(reader, turns, owner_id=owner_id, name=name)[1]


def _locate_analyst_record(thread_id: str, reader: dict | None = None) -> ConversationRecord | None:
    from services.session_processors.telemetry_merge import marked_private

    record = _locate_readable_analyst_record(thread_id, reader)
    if record is None or marked_private(record.user_id, [record.thread_id]):
        return None
    return record


def _locate_readable_analyst_record(thread_id: str, reader: dict | None = None) -> ConversationRecord | None:
    """Reassemble the analyst-corpus ``ConversationRecord`` for ``thread_id``
    from the JSONL still on disk, or ``None`` when it cannot be found.

    ``thread_id`` is the session id the turns themselves carry (see
    ``services/session_processors/facets.py::record_from_turns``), not a
    filename — so the file has to be located by content, via the same
    ``usage_session_summary`` row the sessions browser already indexes by
    ``session_id``.
    """
    from datetime import datetime as _dt

    from app.api.admin_sessions import _resolve_session_target
    from services.session_pipeline.lib import parse_jsonl
    from services.session_pipeline.runner import resolve_user_id
    from services.session_processors.facets import record_from_turns
    from src.repositories import usage_repo

    if "/" in thread_id:
        dir_part, _, file_part = thread_id.partition("/")
        try:
            dir_name, path = _resolve_session_target(dir_part, file_part)
        except HTTPException:
            return None
        owner_id = resolve_user_id(dir_name)
        turns = _shown_turns(parse_jsonl(path), reader, owner_id, file_part)
        return record_from_turns(turns, thread_id=thread_id, user_id=owner_id) if turns else None
    stored = _store_record(thread_id, reader)
    if stored is not None:
        return stored
    repo = usage_repo()
    filters = {"since": _dt(1970, 1, 1, tzinfo=UTC), "q": thread_id}
    rows = repo.sessions_list(filters, sort_col="started_at", direction="DESC", limit=10, offset=0)
    for row in rows:
        if row.get("session_id") != thread_id:
            continue
        session_file = row.get("session_file") or ""
        basename = session_file.rsplit("/", 1)[-1]
        username = row.get("username") or session_file.rsplit("/", 1)[0]
        try:
            dir_name, path = _resolve_session_target(username, basename)
        except HTTPException:
            continue
        owner_id = resolve_user_id(dir_name)
        turns = _shown_turns(parse_jsonl(path), reader, owner_id, basename)
        if not turns:
            continue
        return record_from_turns(turns, thread_id=thread_id, user_id=owner_id)
    return None


def _locate_chat_record(thread_id: str, reader: dict | None = None) -> ConversationRecord | None:
    """Reassemble the chat-corpus ``ConversationRecord`` for ``thread_id``,
    or ``None`` when the conversation is no longer reachable.

    Uses ``records_for_session_ids`` (an explicit-id lookup, not a
    ``(since, until)`` window walk) — exactly the read the push sink's
    late-feedback sweep already relies on for the same reason: this thread
    id has nothing to do with any keyset position.

    Resolves ``content_mode`` the same way every other reader of this
    corpus's export shape does — ``content_export_mode(workload="chat")``,
    scrubbing through ``make_export_scrubber()`` under ``pseudonymized`` and
    refusing under ``off`` (``app/api/conversations_export.py``,
    ``app/worker/kinds_conversation_export.py``) — rather than a hardcoded
    ``"full"``, which would have been a second, unscrubbed door into content
    the configured policy withholds everywhere else.
    """
    from app.api.conversations_export import _export_denial_reason
    from app.auth.session_sensitivity import chat_message_view
    from app.worker.kinds_conversation_export import _repo_bundle
    from app.worker.kinds_session_facets import (
        record_from_conversation,
        with_public_host,
        with_run_ends,
        with_unattended,
    )
    from src.conversation_export import ConversationExportRepoBundle, records_for_session_ids
    from src.observability.content_policy import content_export_mode, make_export_scrubber

    mode = content_export_mode(workload="chat")
    if mode == "off":
        raise HTTPException(
            status_code=403,
            detail={"error": "content_export_disabled", "reason": _export_denial_reason("chat")},
        )
    anonymizer = make_export_scrubber() if mode == "pseudonymized" else None
    view = chat_message_view(reader, "session_analysis") if reader is not None else None
    bundle = ConversationExportRepoBundle(content_mode=mode, anonymizer=anonymizer, message_view=view, **_repo_bundle())
    records = records_for_session_ids(bundle, [thread_id], typed_only=True)
    if not records or records[0].get("content_hidden"):
        return None
    record = with_public_host(with_run_ends(with_unattended([record_from_conversation(records[0])])))[0]
    if anonymizer is not None and record.delivered_result:
        record = replace(record, delivered_result=anonymizer(record.delivered_result))
    return record


def _locate_record(source: str, thread_id: str) -> ConversationRecord | None:
    """Reassemble the record either corpus's driver would build today."""
    if source == "analyst":
        return _locate_analyst_record(thread_id)
    if source == "chat":
        return _locate_chat_record(thread_id)
    return None


def _build_extractor(cfg: dict) -> tuple[Any, str]:
    """The extractor + model a re-extraction would actually run on.

    Mirrors ``services/session_processors/facets.py::build_facets_processor``'s
    resolution: the model is read back OFF the extractor, never off ``cfg``,
    because a missing ``ai:`` block falls back to an env-credential
    extractor pinned to its own default and ``cfg["model"]`` would then name
    a model that never ran.
    """
    from app.worker.kinds_session_facets import session_analysis_extractor

    extractor = session_analysis_extractor(cfg.get("model"), "session_facets")
    model = extractor_model(extractor) or cfg.get("model") or "unknown"
    return extractor, model


@router.get("/facets/{source}/{thread_id}/extraction", response_model=ExtractionDisclosure)
def extraction(
    source: str,
    thread_id: str,
    user: dict = Depends(require_transcript_access),
) -> dict:
    """The per-conversation "what actually produced this" reconstruction
    (design TEAG-37).

    The raw LLM response is never stored — only the parsed/coerced fields in
    ``session_facets`` — so this is a RECONSTRUCTION, in one of three
    states, never a replay of what the model actually saw:

    * ``faithful`` — the transcript can still be located AND the stored row's
      ``prompt_version`` matches the prompt running today: the clipped
      transcript this driver would build today is shown alongside the
      stored facets.
    * ``stale`` — the transcript is still there but the prompt has moved on;
      showing today's prompt against yesterday's facets would misrepresent
      what produced them, so only the stored facets come back.
    * ``gone`` — the transcript cannot be located at all (file rotated away,
      chat window unreachable); only the stored facets come back.

    Same three states and the same field names for both corpora — nothing
    here distinguishes "analyst file missing" from "chat window
    unreachable" by wording.
    """
    if source not in SOURCES:
        raise HTTPException(status_code=400, detail=f"source must be one of {sorted(SOURCES)}")
    _guard_restricted(user, source, thread_id)
    row = _facet_row(source, thread_id, include_held=True)
    if row is None:
        raise HTTPException(status_code=404, detail="no facets stored for this conversation")

    record = _shown_record(source, thread_id, user)
    if record is None:
        return {"state": "gone", "row": row}
    knowledge_signals = get_memory_config() is not None
    personal_signals = _personal_signals(source, knowledge_signals)
    current_version = facets_prompt_version(knowledge_signals=knowledge_signals, personal_signals=personal_signals)
    if row.get("prompt_version") != current_version:
        return {"state": "stale", "row": row, "current_prompt_version": current_version}
    if not _rendered_as_today(row, record, personal_signals=personal_signals):
        return {"state": "stale", "row": row, "current_prompt_version": current_version, "rendered_differently": True}
    transcript, _truncated = transcript_for_extraction(
        record, knowledge_signals=knowledge_signals, personal_signals=personal_signals
    )
    return {
        "state": "faithful",
        "row": row,
        "transcript": transcript,
        "prompt_version": current_version,
    }


def _guard_restricted(user: dict, source: str, thread_id: str) -> None:
    from app.auth.session_sensitivity import visibility

    vis = visibility(user, source, thread_id, via="session_analysis")
    if vis.kind == "none" and vis.reason in ("pending", "unchecked_tail"):
        raise HTTPException(
            status_code=403,
            detail={
                "code": "transcript_pending",
                "message": "Session analysis has not checked this session for sensitive content yet, so it is not "
                "shown.",
            },
        )
    if vis.kind != "full":
        raise HTTPException(
            status_code=403,
            detail={
                "code": "transcript_restricted",
                "message": "Session analysis marked this session as sensitive, so only a super admin can read it.",
            },
        )


def _personal_signals(source: str, knowledge_signals: bool) -> bool:
    from src.corporate_memory.personal_capture import personal_capture_on

    return knowledge_signals and source == "chat" and personal_capture_on()


def _extracted_since(row: dict, watermark: str) -> bool:
    since = export_watermarks_repo().get(watermark)
    extracted_at = row.get("extracted_at")
    return since is not None and extracted_at is not None and extracted_at >= since[0]


def _rendered_as_today(row: dict, record: ConversationRecord, *, personal_signals: bool) -> bool:
    from app.worker.kinds_session_facets import (
        DELIVERED_RESULT_WATERMARK,
        ENDING_KEPT_WATERMARK,
        PROMPT_AUTHOR_WATERMARK,
    )

    if record.delivered_result and not _extracted_since(row, DELIVERED_RESULT_WATERMARK):
        return False
    if record.reattributed_prompts and not _extracted_since(row, PROMPT_AUTHOR_WATERMARK):
        return False
    if personal_signals and ending_is_shortened(messages_for_model(record)):
        return _extracted_since(row, ENDING_KEPT_WATERMARK)
    return True


@router.post("/facets/{source}/{thread_id}/reextract", response_model=ReextractResult)
def reextract(
    source: str,
    thread_id: str,
    user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Re-run extraction for one conversation now, synchronously.

    The counterpart to a ``stale`` reconstruction: one LLM call, blocking
    this request, then the ``session_facets`` row is overwritten with the
    fresh generation (new ``prompt_version``, refreshed facets) via the same
    ``upsert`` every driver already writes through.
    """
    if source not in SOURCES:
        raise HTTPException(status_code=400, detail=f"source must be one of {sorted(SOURCES)}")
    cfg = get_session_analysis_config()
    if cfg is None:
        raise HTTPException(status_code=409, detail="session_analysis is disabled")
    if source not in cfg["corpora"]:
        raise HTTPException(
            status_code=409,
            detail=f"the {source} corpus is not enabled for session_analysis",
        )

    _guard_restricted(user, source, thread_id)
    record = _locate_record(source, thread_id)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail="the transcript for this conversation can no longer be located; cannot re-extract",
        )
    if record.delivery_readiness == "wait":
        raise HTTPException(
            status_code=409,
            detail="the result this task run delivered has not been checked for sensitive content yet; "
            "re-extract once that check is done",
        )

    extractor, model = _build_extractor(cfg)
    knowledge_signals = get_memory_config() is not None
    personal_signals = _personal_signals(source, knowledge_signals)
    from app.worker.kinds_session_facets import (
        note_delivered_result_rendering,
        note_ending_kept_rendering,
        note_prompt_author_rendering,
    )

    if record.reattributed_prompts:
        note_prompt_author_rendering()
    if record.delivered_result:
        note_delivered_result_rendering()
    if personal_signals:
        note_ending_kept_rendering()
    definitions = _brain_definitions_for(record)
    facets = extract_facets(
        record,
        extractor,
        model=model,
        timeout_s=120.0,
        knowledge_signals=knowledge_signals,
        personal_signals=personal_signals,
        **({} if definitions is None else {"brain_definitions": definitions}),
    )
    if source == "analyst" and not _feeds_memory(thread_id):
        facets = replace(facets, knowledge_signals=())
    from src.corporate_memory.capture import analyst_mark_held

    repo = _repo()
    with analyst_mark_held(record) as private:
        stored = not private and repo.upsert(facets.to_row())
    if private:
        raise HTTPException(
            status_code=409, detail="the conversation was marked private during re-extraction; nothing was stored"
        )
    if not stored:
        raise HTTPException(
            status_code=409,
            detail=(
                "the stored facets for this conversation state come from a newer prompt version, "
                "such as the corporate memory prompt before memory was turned off; nothing was rewritten"
            ),
        )
    fresh = _facet_row(source, thread_id, include_held=True)
    return {"row": _with_run_ends([fresh])[0] if fresh else None}


def _brain_definitions_for(record: Any) -> tuple | None:
    from src.corporate_memory.brain_links import definitions_for_record

    return definitions_for_record(record)


def brain_use_on() -> bool:
    from src.corporate_memory.brain_links import brain_use_on as switched_on

    return switched_on()


CAPTURE_SECONDS = 240.0


@router.post("/facets/chat/{thread_id}/capture", response_model=CaptureResult)
def capture(
    thread_id: str,
    _user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Send one chat conversation's stored signals to corporate memory now, synchronously.

    Runs the capture the session-facets job runs, on the signals of the stored facet row, for a
    conversation the job does not capture again because it has not changed since its last capture,
    such as after a re-extraction. Returns the capture status and how many memory signals the stored row
    held, never content. `unchanged` means nothing was written: the capture failed or ran out of time
    and the stored set was kept, or a newer capture of the conversation came first. It is not queued
    for the job; calling again is safe, and a conversation that has continued is refused.
    `409` while session analysis, its chat corpus or corporate memory is off, when the stored row
    comes from a prompt without memory signals, or when the conversation has continued since the
    row was written; `404` when there is no stored row or the conversation can no longer be read.
    """
    cfg = get_session_analysis_config()
    if cfg is None:
        raise HTTPException(status_code=409, detail="session_analysis is disabled")
    if "chat" not in cfg["corpora"]:
        raise HTTPException(status_code=409, detail="the chat corpus is not enabled for session_analysis")
    if get_memory_config() is None:
        raise HTTPException(status_code=409, detail="corporate memory is off")

    from app.worker.kinds_session_facets import chat_capture_records
    from src.corporate_memory.capture import FACET_VERSIONS, CaptureStatus, retry_capture
    from src.corporate_memory.llm_client import build_memory_extractor

    row = _facet_row("chat", thread_id)
    if row is None:
        raise HTTPException(status_code=404, detail="no facets are stored for this conversation")
    if row.get("prompt_version") not in FACET_VERSIONS:
        raise HTTPException(
            status_code=409,
            detail="the stored facets come from a prompt without memory signals; re-extract the conversation first",
        )
    record = chat_capture_records([thread_id]).get(thread_id)
    if record is None or not record.has_conversation:
        raise HTTPException(status_code=404, detail="the conversation can no longer be read; cannot capture")
    if record.conversation_end != row.get("conversation_end"):
        raise HTTPException(
            status_code=409,
            detail="the conversation has continued since its facets were stored; the next run analyses and captures it",
        )
    refs = row.get("knowledge_signals") or []
    extractor = build_memory_extractor()
    status = retry_capture(
        record,
        refs,
        extractor,
        model=extractor_model(extractor) or "unknown",
        arrived_at=record.conversation_end,
        deadline=time.monotonic() + CAPTURE_SECONDS,
        recapture=True,
    )
    return {"status": "unchanged" if status is CaptureStatus.STALE else status.value, "stored_signals": len(refs)}


def _clustering_availability(*, needs_embedder: bool = True) -> tuple[dict | None, str | None]:
    """(config, unavailable_reason). Six gates, six distinct messages.

    ``needs_embedder`` mirrors ``app/worker/kinds_session_topics.py::_gate``'s
    parameter of the same name, deliberately and by the same name: an
    endpoint must not be stricter than the job it enqueues. A fit reads
    vectors that are already stored and never calls the embedder, so
    ``run_fit`` gates on ``clustering_available()`` alone (FIX 8) — and
    ``/topics/refit``, which does nothing but enqueue that job, has to gate
    the same way. Reusing the read-side gate made the manual refit
    unavailable on exactly the instance that needs it most: an embedder
    degrades, every automatic ``session-topics-assign`` tick then raises at
    its own embedder gate and can no longer job-chain the fit, so the button
    is the only remaining way to refresh a stale run over a corpus of
    perfectly good stored vectors — and it answered ``skipped`` (Devin
    review PR #2746). Reads keep the strict gate: the page SHOULD say the
    embedder is degraded, because for assignment it genuinely is.

    Nesting matters: ``get_session_analysis_config()`` is only consulted
    when ``get_session_analysis_clustering_config()`` itself came back
    ``None`` — which is exactly the one case where the two possible reasons
    ("session analysis itself is off" vs. "session analysis is on but
    clustering is off") need telling apart. Checking the base config
    unconditionally would report "session analysis is not enabled" even
    when a caller has a real clustering config in hand (as every gate test
    past the first one does), masking the other three gates entirely.

    ``builtin_capability()`` returns False BOTH when the extra is absent
    and when a load/encode already failed — and this endpoint runs in the
    api process, which has no view of a worker process's cached model at
    all. Only the persisted signal (``last_degradation_from_jobs``) can tell
    the two apart, and telling them apart is the difference between
    "rebuild your image" and "restart your worker". Checked BEFORE
    ``builtin_capability()`` for that reason.

    ``clustering_available()`` (FIX 8, Devin review PR #2746) is a SEPARATE
    check from ``builtin_capability()``, deliberately: the two guard two
    different packages (``sentence-transformers`` for the embedding model,
    ``scikit-learn`` for the fit — see ``src/session_analysis/fit.py``), and
    while ``agnes[embeddings]`` ships both together, a partial install (the
    model present, scikit-learn missing) is a real, distinguishable state —
    every ``session-topics-fit`` job silently skips (``_gate(needs_embedder=
    False)`` in ``app/worker/kinds_session_topics.py`` checks
    ``clustering_available()`` too) while this endpoint, checking only
    ``builtin_capability()``, would have reported the feature operational.
    Worded differently from the embedding-model message on purpose, so an
    operator fixing one half doesn't stop at "rebuilt the image" while the
    other package is still missing.
    """
    cfg = get_session_analysis_clustering_config()
    if cfg is None:
        if get_session_analysis_config() is None:
            return None, "session analysis is not enabled"
        return None, "session-analysis clustering is not enabled"
    # last_degradation_from_jobs(), NOT degradation_state(): the worker's
    # in-process global is invisible here, in the api process. This reads
    # the marker the assign job persisted into jobs.error, which is the only
    # channel that crosses the process boundary.
    if needs_embedder:
        degraded = last_degradation_from_jobs()
        if degraded is not None:
            return None, (
                f"the embedding model degraded on a worker at {degraded['at']} — restart the worker to recover"
            )
        if not builtin_capability():
            return (
                None,
                "clustering requires the agnes[embeddings] extra's embedding model, which the standard image ships",
            )
    if not clustering_available():
        return (
            None,
            "clustering requires the agnes[embeddings] extra's scikit-learn dependency, which the standard image ships",
        )
    # LAST, and unconditional on `needs_embedder`: resolving a PG-only repo on
    # a DuckDB instance raises, and both callers need that answer. `/topics`
    # already caught it at its own repo call, but `/topics/refit` touches only
    # `jobs_repo()` — a frozen dual-backend pair that resolves fine — so it
    # enqueued a fit that `run_fit` could only skip, and answered "enqueued"
    # to an operator for work that provably could not happen. Worse after the
    # refit gate was split out: `refit_available` then reported True on
    # DuckDB, so the page ENABLED the button (Devin review PR #2746).
    #
    # Resolved rather than asked (`use_pg()`): the question is "can this
    # instance serve these repos", and the typed error the factory raises is
    # the only answer that cannot drift from what the repos actually do.
    try:
        session_topics_repo()
    except RequiresPostgresBackend:
        return None, "requires the Postgres app-state backend"
    return cfg, None


def _unavailable_topics(reason: str, *, refit_reason: str | None) -> dict:
    """The zeroed ``/topics`` payload, carrying BOTH availability answers.

    ``reason`` is why the panel cannot render; ``refit_reason`` is why a fit
    cannot run, which is a strictly weaker condition — see ``get_topics``.
    Factored out so a future return path cannot ship one answer and forget
    the other, which is how the page came to disable a working button.
    """
    return {
        "available": False,
        "reason": reason,
        "refit_available": refit_reason is None,
        "refit_reason": refit_reason,
        "run": None,
        "topics": [],
        "drift": dict(_EMPTY_DRIFT),
        "pending_embeddings": 0,
    }


@router.get("/topics", response_model=TopicsOverview)
def get_topics(_user: dict = Depends(require_transcript_access)) -> dict:
    """Active clustering run, its topics, drift, and the pending-embedding backlog.

    Answers with ``available: false`` and zeroed fields rather than an error
    whenever clustering can't run right now — same empty-state convention as
    ``/summary`` above — and separately, an ``available: true`` empty state
    (``topics: []``) when clustering is on but no run has completed yet.
    """
    cfg, reason = _clustering_availability()
    # Answered SEPARATELY, because it is a different question: a fit clusters
    # vectors that are already stored, so it survives a degraded embedder that
    # has stopped incremental assignment dead — the exact state in which a
    # stale run most needs refitting. The page used to infer the refit
    # button's state from `available` and so disabled the one control that
    # still worked (Devin review PR #2746). Both gates live here; neither is
    # for a browser to guess at.
    _fit_cfg, refit_reason = _clustering_availability(needs_embedder=False)
    if reason is not None:
        return _unavailable_topics(reason, refit_reason=refit_reason)
    assert cfg is not None  # narrows for mypy: _clustering_availability's contract

    try:
        topics_repo = session_topics_repo()
        embeddings_repo = session_facet_embeddings_repo()
    except RequiresPostgresBackend:
        return _unavailable_topics("requires the Postgres app-state backend", refit_reason=refit_reason)

    run = topics_repo.active_run()
    # topics_for_display, NOT topics_for: the latter includes each topic's
    # 384-float centroid, which _assign_pending needs and this browser
    # response never does — see topics_for_display's docstring.
    topics_list = topics_repo.topics_for_display(run["id"]) if run else []
    if topics_list:
        # ONE extra grouped query serves two Devin-review findings on PR
        # #2746 (see topic_source_breakdown's docstring):
        #   FIX 9 — the design promises a per-topic `source` breakdown so
        #   corpus dominance under the joint single fit is visible; neither
        #   the repo nor the page provided one before this.
        #   FIX 5 — `assign_many` upserts assignment rows without ever
        #   touching `session_topics.size`, so that stored column freezes at
        #   fit time while incremental assignment keeps moving members
        #   between topics. The response must report each topic's LIVE size
        #   (the sum of its live per-source counts here), not the stale
        #   fit-time column — the stored column stays in the database as the
        #   historical, fit-time record, untouched.
        breakdown = topics_repo.topic_source_breakdown(run["id"], visible_only=True)
        for topic in topics_list:
            by_source = breakdown.get(topic["topic_id"], {})
            topic["by_source"] = by_source
            topic["size"] = sum(by_source.values())

    return {
        "available": True,
        "reason": None,
        "refit_available": refit_reason is None,
        "refit_reason": refit_reason,
        "run": run,
        "topics": topics_list,
        "drift": topics_repo.drift_for(run["id"], visible_only=True) if run else dict(_EMPTY_DRIFT),
        # Reported SEPARATELY from drift, never folded into it: drift is
        # computed over rows that already have an assignment, so a growing
        # never-embedded backlog is invisible to it.
        "pending_embeddings": embeddings_repo.pending_count(EMBEDDING_VERSION, builtin_model_name()),
    }


@router.get("/topics/{topic_id}", response_model=TopicConversations)
def get_topic_conversations(
    topic_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    _user: dict = Depends(require_transcript_access),
) -> dict:
    """Members of one topic, most representative (nearest centroid) first."""
    _cfg, reason = _clustering_availability()
    if reason is not None:
        return {"topic_id": topic_id, "conversations": [], "reason": reason}

    try:
        repo = session_topics_repo()
    except RequiresPostgresBackend:
        return {
            "topic_id": topic_id,
            "conversations": [],
            "reason": "requires the Postgres app-state backend",
        }

    run = repo.active_run()
    if run is None:
        return {"topic_id": topic_id, "conversations": [], "reason": "no active topic run"}
    return {
        "topic_id": topic_id,
        "conversations": repo.sample_conversations(run["id"], topic_id, limit),
        "reason": None,
    }


@router.post("/topics/refit", response_model=RefitResult)
def refit_topics(
    cold: bool = Query(default=False),
    _user: dict = Depends(require_admin),
    _transcripts: dict = Depends(require_transcript_access),
) -> dict:
    """Enqueue a fit under the SAME fixed key the assign job uses.

    A fit normally starts from the active run's topics (a warm refit), so they
    stay stable. ``cold=true`` asks for a cold refit instead, from scratch. A
    cold request that lands while another fit is already queued or running
    answers ``busy`` rather than joining it, since that fit may be warm.

    Sharing the key means clicking this during an automatic fit joins that
    run rather than racing a second KMeans over the same corpus — the jobs
    table's partial unique index covers status IN ('queued', 'running'). No
    manual audit write here: the route is declared in ``src.audit_posture``
    under the real action ``session_topics_refit``, so
    ``AuditFallbackMiddleware`` writes it on the handler's behalf, exactly
    as the sibling ``/run`` endpoint above already relies on for
    ``session_analysis.run``.
    """
    # needs_embedder=False, matching `run_fit`'s own `_gate(needs_embedder=
    # False)`: this enqueues a job that clusters ALREADY-STORED vectors.
    _cfg, reason = _clustering_availability(needs_embedder=False)
    if reason is not None:
        return {"status": "skipped", "reason": reason}

    payload = {"reason": "admin_requested", "mode": "cold"} if cold else {"reason": "admin_requested"}
    job = jobs_repo().enqueue("session-topics-fit", payload, idempotency_key=FIT_IDEMPOTENCY_KEY)
    if cold and job is not None and job.get("deduped") and (job.get("payload_json") or {}).get("mode") != "cold":
        return {"status": "busy", "reason": "a fit is already queued or running; ask for a cold refit when it finishes"}
    return {"status": "enqueued", "reason": None}
