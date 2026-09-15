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
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.auth.access import require_admin
from app.instance_config import get_session_analysis_config
from src.llm_pricing import cost_usd
from src.repositories import session_facets_repo
from src.session_analysis.llm_model import extractor_model

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/session-analysis", tags=["admin-session-analysis"])

#: Rough per-conversation token shape, used only for the backfill estimate:
#: a bounded transcript plus the context block in, a 16-field JSON object out.
_EST_INPUT_TOKENS = 2000
_EST_OUTPUT_TOKENS = 400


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
        from app.instance_config import load_instance_config
        from connectors.llm import create_extractor_from_env_or_config

        try:
            instance_config = load_instance_config()
        except (ValueError, FileNotFoundError):
            instance_config = {}
        ai_config = instance_config.get("ai") if instance_config else None
        if pinned and ai_config:
            ai_config = {**ai_config, "model": pinned}
        resolved = extractor_model(create_extractor_from_env_or_config(ai_config))
        if resolved:
            return resolved
    except Exception:
        # No LLM configured, or a provider that will not name its model.
        logger.debug("session-analysis: could not resolve the live model", exc_info=True)

    # The pin is the next best answer: it is what the drivers apply once an
    # `ai:` block exists, so it beats quoting "unknown" — which the price
    # table deliberately charges at the most expensive tier.
    return pinned or "unknown"

def _repo() -> Any:
    """Indirection so tests can substitute a fake without a database."""
    return session_facets_repo()


@router.get("/summary")
def summary(
    days: int = Query(default=30, ge=1, le=365),
    source: str | None = Query(default=None),
    _user: dict = Depends(require_admin),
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
    since = datetime.now(UTC) - timedelta(days=days)
    repo = _repo()
    data = repo.summary(since=since, source=source)
    # The trend rides along with the aggregate rather than living behind its
    # own endpoint: the page draws both at once, and two round trips for one
    # render is a slower page and a second chance for the two halves to
    # disagree about the window.
    trend = repo.daily_trend(since=since, source=source)
    return {"enabled": cfg is not None, "days": days, "by_day": trend, **data}


@router.get("/facets")
def facets(
    source: str | None = Query(default=None),
    category: str | None = Query(default=None),
    succeeded: bool | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _user: dict = Depends(require_admin),
) -> dict:
    """One page of analysed conversations, newest first."""
    rows = _repo().list_facets(
        source=source,
        category=category,
        succeeded=succeeded,
        limit=limit,
        offset=offset,
    )
    return {"rows": rows}


@router.get("/status")
def status(_user: dict = Depends(require_admin)) -> dict:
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
        from src.repositories import session_processor_state_repo

        last_run = session_processor_state_repo().max_processed_at("facets")
    except Exception:
        # Never let an observability read break the page that reports it.
        logger.debug("session-analysis: could not read the last processor run", exc_info=True)
    return {
        "enabled": cfg is not None,
        "corpora": list((cfg or {}).get("corpora") or []),
        "interval_minutes": (cfg or {}).get("interval_minutes"),
        "max_conversations_per_run": (cfg or {}).get("max_conversations_per_run"),
        "max_concurrent": (cfg or {}).get("max_concurrent"),
        "model": _resolved_model(cfg),
        "analyzed_count": repo.count_rows(None),
        "last_analyst_run": last_run.isoformat() if last_run else None,
        # The scheduler reads its job list once at start-up, so a save that
        # turns the feature on does not create a scheduled run until the
        # scheduler restarts. Surfaced rather than buried in a doc: it is the
        # single most confusing thing about managing this feature.
        "scheduler_requires_restart": True,
    }


@router.post("/run")
def run_now(
    corpus: str = Query(
        default="both",
        pattern="^(both|chat|analyst)$",
        description="Which corpus to process now.",
    ),
    _user: dict = Depends(require_admin),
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
            from services.session_pipeline.runner import run_processor
            from services.session_processors import get_processor

            proc = get_processor("facets")
            if proc is None:
                skipped.append({"corpus": "analyst", "reason": "processor unavailable (LLM not configured?)"})
            else:
                stats = run_processor(None, proc)
                started.append("analyst")
                skipped.append({"corpus": "analyst", "stats": {k: v for k, v in stats.items() if k != "errors_detail"}})

    if corpus in ("both", "chat"):
        if "chat" not in cfg["corpora"]:
            skipped.append({"corpus": "chat", "reason": "not in session_analysis.corpora"})
        else:
            from src.repositories import jobs_repo
            from src.repository_errors import RequiresPostgresBackend

            try:
                jobs_repo().enqueue(kind="session-facets", idempotency_key="session-facets")
                started.append("chat")
            except RequiresPostgresBackend:
                # A DuckDB app-state instance cannot run this feature at all.
                # Report it rather than 501-ing the whole call: the analyst
                # half above may still have done useful work.
                skipped.append({"corpus": "chat", "reason": "requires the Postgres app-state backend"})

    return {"started": started, "detail": skipped}


@router.post("/backfill/estimate")
def backfill_estimate(
    conversations: int | None = Query(
        default=None,
        ge=0,
        description="How many conversations a hypothetical backfill would cover. "
        "Omit to get the per-conversation rate without a fabricated total.",
    ),
    _user: dict = Depends(require_admin),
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
    per_conversation = cost_usd(
        model=model,
        input_tokens=_EST_INPUT_TOKENS,
        output_tokens=_EST_OUTPUT_TOKENS,
    )
    estimated_usd = round(per_conversation * conversations, 2) if conversations is not None else None
    return {
        "enabled": cfg is not None,
        "model": model,
        "per_conversation_usd": round(per_conversation, 6),
        "analyzed_count": analyzed_count,
        "estimated_usd": estimated_usd,
    }
