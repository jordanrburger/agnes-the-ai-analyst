from __future__ import annotations

import logging
import math
import time
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from connectors.sharepoint.document_dates import now_iso as _now_iso

logger = logging.getLogger(__name__)

DEFAULT_MAX_DOCUMENTS_PER_PASS = 1000
DEFAULT_DAILY_SPEND_CAP_USD = 50.0
FACTS_SPEND_PURPOSES = ("facts_extraction", "facts_retry", "facts_batch", "facts_second_pass")
FACTS_COST_HISTORY_DAYS = 30
_SPEND_CHECK_INTERVAL_S = 5.0
FACTS_PASS_SKIPPED_KEY = "facts_pass_skipped"
STOP_DOCUMENT_LIMIT = "document_limit"
STOP_SPEND_CAP = "spend_cap"
STOP_SPEND_UNREADABLE = "spend_cap_unreadable"
PASS_STOP_REASONS = (STOP_DOCUMENT_LIMIT, STOP_SPEND_CAP, STOP_SPEND_UNREADABLE)


def _max_documents_per_pass() -> int:
    from app.instance_config import get_value

    raw = get_value("extraction", "facts", "max_documents_per_pass", default=DEFAULT_MAX_DOCUMENTS_PER_PASS)
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_DOCUMENTS_PER_PASS
    return value if value >= 0 else DEFAULT_MAX_DOCUMENTS_PER_PASS


def _utc_day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _off_state(message: str) -> Dict[str, Any]:
    return {
        "status": "off",
        "cap_usd": None,
        "spent_usd": None,
        "resets_at": None,
        "blocks_extraction": False,
        "message": message,
    }


_spend_reading: Optional[Tuple[float, str, float]] = None


def _spent_today(now: datetime, *, cached: bool) -> float:
    global _spend_reading
    from src.repositories import llm_calls_repo

    day = _utc_day_start(now).isoformat()
    reading = _spend_reading
    if cached and reading is not None and reading[1] == day and time.monotonic() - reading[0] < _SPEND_CHECK_INTERVAL_S:
        return reading[2]
    spent = sum(
        llm_calls_repo().cost_usd_since(workload=workload, purposes=purposes, since=_utc_day_start(now))
        for workload, purposes in (("extraction", FACTS_SPEND_PURPOSES), ("semantic_layer", ("ontology_draft",)))
    )
    _spend_reading = (time.monotonic(), day, spent)
    return spent


def facts_spend_cap_state(*, cached: bool = False) -> Dict[str, Any]:
    from app.instance_config import get_value
    from app.switches import switch_value

    from src.repositories import use_pg

    if not use_pg():
        return _off_state(
            "The daily spend cap needs the Postgres app-state backend. Extraction spending is not capped."
        )
    if not switch_value("extraction_facts_spend_cap"):
        return _off_state("The daily spend cap is off. Extraction spending is not capped.")
    raw = get_value("extraction", "facts", "daily_spend_cap_usd", default=None)
    try:
        cap = float(raw) if raw is not None and raw != "" else DEFAULT_DAILY_SPEND_CAP_USD
    except (TypeError, ValueError):
        cap = math.nan
    if not math.isfinite(cap) or cap < 0:
        return {
            "status": "unreadable",
            "cap_usd": None,
            "spent_usd": None,
            "resets_at": None,
            "blocks_extraction": True,
            "message": (
                "The daily spend cap is on, but extraction.facts.daily_spend_cap_usd is not a usable amount, "
                "so extraction is stopped until an admin sets one."
            ),
        }
    if cap == 0:
        return {
            "status": "no_cap_set",
            "cap_usd": None,
            "spent_usd": None,
            "resets_at": None,
            "blocks_extraction": False,
            "message": "The daily spend cap is on, but no number is set. Extraction spending is not capped.",
        }
    now = datetime.now(timezone.utc)
    resets_at = (_utc_day_start(now) + timedelta(days=1)).isoformat()
    try:
        spent = _spent_today(now, cached=cached)
    except Exception as exc:  # noqa: BLE001 - any failure to read the ledger stops spending
        logger.warning("facts extraction: could not read today's spend (%s) — stopping", type(exc).__name__)
        return {
            "status": "unreadable",
            "cap_usd": cap,
            "spent_usd": None,
            "resets_at": resets_at,
            "blocks_extraction": True,
            "message": (
                "The daily spend cap is on, but today's spend could not be read, so extraction is stopped "
                "rather than spending without a figure."
            ),
        }
    reached = spent >= cap
    return {
        "status": "reached" if reached else "under_cap",
        "cap_usd": cap,
        "spent_usd": round(spent, 4),
        "resets_at": resets_at,
        "blocks_extraction": reached,
        "message": (
            f"Extraction has spent ${spent:.2f} today, reaching the ${cap:.2f} daily spend cap. It stops until "
            "00:00 UTC, or until an admin raises extraction.facts.daily_spend_cap_usd."
            if reached
            else f"Extraction has spent ${spent:.2f} of the ${cap:.2f} daily spend cap today."
        ),
    }


def facts_reread_cost_estimate(documents: int) -> Dict[str, Any]:
    since = datetime.now(timezone.utc) - timedelta(days=FACTS_COST_HISTORY_DAYS)
    try:
        from src.repositories import llm_calls_repo

        mean = llm_calls_repo().mean_cost_usd_per_subject_since(
            workload="extraction", purposes=FACTS_SPEND_PURPOSES, since=since
        )
    except Exception as exc:  # noqa: BLE001 - no cost history is reported, never guessed
        logger.debug("facts extraction: no cost history available (%s)", type(exc).__name__)
        mean = None
    if mean is None:
        return {"estimated_cost_usd": None, "cost_basis": "no_history"}
    return {"estimated_cost_usd": round(mean * documents, 2), "cost_basis": f"instance_mean_{FACTS_COST_HISTORY_DAYS}d"}


class PassGate:
    def __init__(self, document_limit: Optional[int]) -> None:
        self.document_limit = document_limit
        self._next_spend_check = 0.0
        self._spend_stop: Optional[str] = None

    def stop_reason(self, submitted: int) -> Optional[str]:
        now = time.monotonic()
        if now >= self._next_spend_check:
            self._next_spend_check = now + _SPEND_CHECK_INTERVAL_S
            status = facts_spend_cap_state()["status"]
            self._spend_stop = {"reached": STOP_SPEND_CAP, "unreadable": STOP_SPEND_UNREADABLE}.get(status)
        if self._spend_stop:
            return self._spend_stop
        if self.document_limit is not None and submitted >= self.document_limit:
            return STOP_DOCUMENT_LIMIT
        return None


def resolve_document_limit(max_documents: Optional[int]) -> Optional[int]:
    if max_documents is not None:
        return int(max_documents)
    return _max_documents_per_pass() or None


def facts_jobs_in_flight(connection_id: Optional[str] = None) -> List[Dict[str, Any]]:
    from src.repositories import jobs_repo

    repo = jobs_repo()
    return [
        job
        for status in ("queued", "running")
        for job in repo.list(kind="sharepoint-facts-extraction", status=status, limit=200)
        if connection_id is None or str((job.get("payload_json") or {}).get("connection_id")) == str(connection_id)
    ]


def unpartitioned_pass_in_flight(connection_id: str) -> bool:
    return any(not (job.get("payload_json") or {}).get("partition") for job in facts_jobs_in_flight(connection_id))


def note_pass_skipped(connection_id: str) -> None:
    from connectors.sharepoint.facts_extraction import facts_extraction_enabled
    from src.repositories import source_connections_repo

    if not facts_extraction_enabled():
        return
    try:
        for job in facts_jobs_in_flight(connection_id):
            payload = job.get("payload_json") or {}
            by = "trial" if payload.get("doc_ids") else "re-read" if payload.get("reread") else None
            if by:
                record = {"at": _now_iso(), "by": by, "job_id": job["id"]}
                source_connections_repo().merge_extraction(connection_id, {FACTS_PASS_SKIPPED_KEY: record})
                return
    except Exception:
        logger.warning("facts extraction: could not record a skipped pass", exc_info=True)


def clear_pass_skipped(connection: Dict[str, Any]) -> None:
    from src.repositories import source_connections_repo

    if ((connection.get("config") or {}).get("extraction") or {}).get(FACTS_PASS_SKIPPED_KEY):
        source_connections_repo().merge_extraction(str(connection["id"]), {FACTS_PASS_SKIPPED_KEY: None})


def batch_results_in_flight(connection_id: str) -> bool:
    from connectors.sharepoint.facts_extraction import load_state

    docs = load_state(connection_id)["docs"]
    return any(isinstance(entry, dict) and entry.get("status") == "batch-submitted" for entry in docs.values())


def documents_left(connection_id: str, report: Any, *, reread: bool, doc_ids: Optional[Sequence[str]]) -> int:
    if doc_ids:
        return max(0, len(set(doc_ids)) - report.docs_submitted - report.docs_unchanged)
    from connectors.sharepoint.facts_counts import count_pending_documents

    return count_pending_documents(connection_id, reread=reread)


def record_facts_stop(state: Dict[str, Any], reason: str, limit: Optional[int]) -> None:
    state["facts_last_stop"] = {"reason": reason, "limit": limit or None, "at": _now_iso()}


def stop_chain_at_document_limit(connection_id: str, limit: int, *, reread: bool) -> None:
    from connectors.sharepoint.facts_counts import count_pending_documents
    from connectors.sharepoint.facts_extraction import load_state, save_state

    state = load_state(connection_id)
    state["facts_continuation_chain"] = 0
    if count_pending_documents(connection_id, reread=reread) > 0:
        record_facts_stop(state, STOP_DOCUMENT_LIMIT, limit)
    save_state(connection_id, state)


def facts_extraction_readiness(*, named_documents: bool = False) -> Tuple[bool, Optional[Dict[str, str]]]:
    """Whether a standalone facts-extraction run can be enqueued right now
    — ``(True, None)``, or ``(False, refusal)`` where ``refusal`` names the
    switch that is off (``switch``) next to ``error``/``message``.

    The single source of truth for BOTH triggers of the
    ``sharepoint-facts-extraction`` job: the manual one
    (``app/api/admin_sharepoint.py::_facts_extraction_readiness``, which
    delegates here and turns a refusal into ``409 facts_extraction_disabled``)
    and the crawl's own streamed passes
    (``connectors.sharepoint.crawler._enqueue_streamed_facts_pass``). Both
    check it BEFORE enqueueing, so neither ever hands the worker a job that
    can only fail once claimed. The source card's pipeline cell
    (``app/web/router.py``) renders the same ``switch`` as its disabled
    reason, so the UI and the 409 can never disagree about what an admin
    has to flip.

    Lives here, not in the API module, for the same reason as
    :func:`facts_extraction_idempotency_key`: the crawler needs it and a
    connector must not import an ``app.api`` module — that is an upward
    layering dependency, and one with teeth: the API module binds
    ``source_connections_repo`` at import time, so importing it lazily from
    inside a crawl bound whatever factory was installed at that moment
    for the rest of the process.

    ``named_documents`` is the trial path: it runs with
    ``extraction.facts.enabled`` off, and every other check still applies.
    """
    from connectors.sharepoint.facts_extraction import facts_extraction_enabled, facts_surface_enabled

    if not named_documents and not facts_extraction_enabled():
        return False, {
            "error": "facts_extraction_disabled",
            "switch": "extraction.facts.enabled",
            "message": (
                "extraction.facts.enabled is off — turn it on in /admin/server-config "
                "before running a facts-extraction pass (it is the cost gate: this stage "
                "spends model tokens per document)."
            ),
        }
    if not facts_surface_enabled():
        return False, {
            "error": "facts_extraction_disabled",
            "switch": "graph.enabled",
            "message": (
                "graph.enabled is off — turn it on before running a facts-extraction pass "
                "(writing claims into a surface nothing can read is never useful)."
            ),
        }
    spend = facts_spend_cap_state()
    if spend["blocks_extraction"]:
        return False, {
            "error": "facts_spend_cap_reached",
            "switch": "extraction.facts.daily_spend_cap_usd",
            "message": spend["message"],
        }
    return True, None


def reset_facts_continuation_chain(connection_id: str) -> None:
    from connectors.sharepoint.facts_extraction import load_state, save_state

    state = load_state(connection_id)
    if state.get("facts_continuation_chain"):
        state["facts_continuation_chain"] = 0
        save_state(connection_id, state)


def bump_facts_continuation_chain(connection_id: str) -> int:
    from connectors.sharepoint.facts_extraction import load_state, save_state

    state = load_state(connection_id)
    chain = int(state.get("facts_continuation_chain") or 0) + 1
    state["facts_continuation_chain"] = chain
    save_state(connection_id, state)
    return chain
