from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException
from pydantic import BaseModel, Field

from connectors.sharepoint.facts_counts import count_pending_documents
from connectors.sharepoint.facts_pass_limits import (
    facts_extraction_readiness,
    facts_jobs_in_flight,
    facts_reread_cost_estimate,
)
from connectors.sharepoint.state_store import any_facts_pass_running
from src.audit_helpers import log_safe


class FactsExtractionRunOptions(BaseModel):
    """Optional per-run overrides for one manual facts-extraction trigger.
    The body itself is optional — a bare ``POST`` runs over the whole
    corpus with the configured budget, mirroring :class:`ExtractionRunOptions`'s
    "absent means configured" contract for the crawl trigger."""

    doc_ids: Optional[List[str]] = Field(
        None,
        description=(
            "Narrow the pass to these documents only (corpus_file_sources.source_doc_id) "
            "— the 'test one document against a prompt change' path, never persisted "
            "beyond this one run. Runs with extraction.facts.enabled off and never turns "
            "on crawl chaining; a document outside this connection's collections or "
            "scope is not read."
        ),
    )
    reread: bool = Field(
        False,
        description=(
            "Read again every document extracted under an older model, prompt or ontology, plus any "
            "not read yet. Needs extraction.facts.enabled on. Sent without confirm_documents, "
            "or with a count that no longer matches, it starts nothing and answers 409 "
            "facts_reread_confirmation_required with the count and estimated cost."
        ),
    )
    confirm_documents: Optional[int] = Field(
        None,
        ge=1,
        description=(
            "The document count from the 409 answer to a reread request, sent back to start "
            "it. The run reads at most this many documents, in place of "
            "extraction.facts.max_documents_per_pass; the daily spend cap still applies."
        ),
    )
    timeout_s: Optional[int] = Field(
        None,
        ge=0,
        le=86400,
        description=(
            "Hard ceiling for this one run, seconds (0 = unbounded). Its OWN budget — "
            "see connectors.sharepoint.facts_extraction.run_standalone_facts_extraction's "
            "docstring for why this is never the crawl's extraction.timeout_s."
        ),
    )


def _reread_payload(connection_id: str, confirm_documents: Optional[int]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    documents = count_pending_documents(connection_id, reread=True)
    cost = facts_reread_cost_estimate(documents)
    if not documents or confirm_documents != documents:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "facts_reread_confirmation_required",
                "documents": documents,
                **cost,
                "message": (
                    f"This re-read would read {documents:,} {'document' if documents == 1 else 'documents'}. "
                    "Send that number back as "
                    "confirm_documents to start it."
                    if documents
                    else "No document needs a re-read: every one is on the current model, prompt and ontology."
                ),
            },
        )
    return {"reread": True, "max_documents": documents}, {"mode": "reread", "documents": documents, **cost}


def _refuse_while_a_pass_is_active(connection_id: str) -> None:
    jobs = facts_jobs_in_flight(connection_id)
    if jobs or any_facts_pass_running(connection_id):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "facts_extraction_already_running",
                "job_id": jobs[0]["id"] if jobs else None,
                "job_ids": [job["id"] for job in jobs],
                "message": "A claim extraction pass is running for this connection. Try again when it finishes.",
            },
        )


def facts_run_plan(
    connection_id: str, options: Optional[FactsExtractionRunOptions]
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    named = list(options.doc_ids or []) if options is not None else []
    reread = options is not None and options.reread
    if named and reread:
        raise HTTPException(
            status_code=422,
            detail={"error": "facts_reread_with_doc_ids", "message": "Send either doc_ids or reread, not both."},
        )

    usable, error = facts_extraction_readiness(named_documents=bool(named))
    if not usable:
        raise HTTPException(status_code=409, detail=error)

    if named or (reread and options.confirm_documents is not None):
        _refuse_while_a_pass_is_active(connection_id)

    extra_payload: Dict[str, Any] = {}
    audit_params: Optional[Dict[str, Any]] = None
    if options is not None:
        if options.doc_ids is not None:
            extra_payload["doc_ids"] = options.doc_ids
        if options.timeout_s is not None:
            extra_payload["timeout_s"] = options.timeout_s
    if named:
        documents = len(set(named))
        audit_params = {"mode": "trial", "documents": documents, **facts_reread_cost_estimate(documents)}
    if reread:
        reread_payload, audit_params = _reread_payload(connection_id, options.confirm_documents)
        extra_payload.update(reread_payload)
    return extra_payload, audit_params


def audit_facts_run(user: dict, connection_id: str, params: Optional[Dict[str, Any]]) -> None:
    if params is not None:
        log_safe(
            user_id=user.get("id"),
            action="sharepoint_facts.extraction_triggered",
            resource=f"source_connection:{connection_id}",
            params=params,
            result="success",
        )
