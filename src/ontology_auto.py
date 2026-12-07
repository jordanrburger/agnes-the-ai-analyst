from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from src.ontology_proposal import (
    DOCUMENT_CHARS,
    SAMPLE_CANDIDATES,
    SAMPLE_MAX,
    SYSTEM_PROMPT,
    additions_prompt,
    build_prompt,
    call_model,
    make_extractor,
    new_suggestions,
    pick_sample,
    proposal_to_ontology,
    safe_filename,
)

logger = logging.getLogger(__name__)

SWITCH = "ontology_auto_proposal"
COOLDOWN = timedelta(hours=24)
SAMPLE_CHUNKS = 10
DRAFT_NAME = "Proposed ontology"


def _has_types(draft: dict[str, Any] | None) -> bool:
    return bool(draft and (draft.get("node_types") or draft.get("edge_types")))


def _target(drafts: list[dict[str, Any]]) -> dict[str, Any] | None:
    filled = [draft for draft in drafts if _has_types(draft)]
    if filled:
        return max(filled, key=lambda draft: draft["updated_at"])
    return next((draft for draft in drafts if draft.get("created_by") is None), None)


def _documents_everyone_reads(seen_until: str | None) -> list[dict[str, Any]]:
    from src.grant_scopes import EVERYONE_TARGET_ID
    from app.services.library_sharing import current_share_group_ids
    from src.audience_classes import tiered_collection_ids
    from src.ingest.document_source_access import reserved_collection_ids
    from src.repositories import corpus_files_repo, file_corpora_repo
    from src.sharepoint_access.scope import sp_enforced_now

    withheld = reserved_collection_ids() | tiered_collection_ids()
    per_document_access = sp_enforced_now()
    since = datetime.fromisoformat(seen_until) if seen_until else None
    found: list[dict[str, Any]] = []
    for corpus in file_corpora_repo().list(limit=10_000):
        collection_id = corpus["id"]
        if collection_id in withheld:
            continue
        if EVERYONE_TARGET_ID not in current_share_group_ids("collection", collection_id):
            continue
        for row in corpus_files_repo().list_for_corpus(
            collection_id, limit=SAMPLE_CANDIDATES, status="indexed", order="updated"
        ):
            if per_document_access and row.get("sp_origin") == "sharepoint":
                continue
            if since and row["updated_at"] <= since:
                continue
            found.append(row)
    return found


def _sample(rows: list[dict[str, Any]]) -> list[tuple[dict[str, str], str]]:
    from src.repositories import corpus_chunks_repo

    sources: list[tuple[dict[str, str], str]] = []
    for row in pick_sample(rows, len(rows)):
        parts = [part.strip() for part in corpus_chunks_repo().list_text_for_file(row["id"], limit=SAMPLE_CHUNKS)]
        text = "\n\n".join(part for part in parts if part)
        if text:
            reference = {
                "collection_id": row["corpus_id"],
                "file_id": row["id"],
                "name": safe_filename(row.get("filename")),
            }
            sources.append((reference, text[:DOCUMENT_CHARS]))
        if len(sources) == SAMPLE_MAX:
            break
    return sources


def run(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    from app.instance_config import graph_enabled
    from app.switches import switch_value
    from src.repositories import ontology_drafts_repo, use_pg

    if not (switch_value(SWITCH) and use_pg() and graph_enabled()):
        return {"skipped": "off"}
    repo = ontology_drafts_repo()
    with repo.exclusive_run() as acquired:
        return _run(repo) if acquired else {"skipped": "already_running"}


def _run(repo: Any) -> dict[str, Any]:
    from connectors.sharepoint.facts_gate import ontology_saved
    from connectors.sharepoint.facts_pass_limits import facts_spend_cap_state

    drafts = repo.list()
    draft = _target(drafts)
    auto = dict((draft or {}).get("auto") or {})
    for key in ("ran_at", "seen_until"):
        marks = [row["auto"][key] for row in drafts if row.get("auto", {}).get(key)]
        if marks:
            auto[key] = max(marks)
    now = datetime.now(timezone.utc)
    if auto.get("ran_at") and now - datetime.fromisoformat(auto["ran_at"]) < COOLDOWN:
        return {"skipped": "cooldown"}
    adding = _has_types(draft)
    if not adding and ontology_saved():
        return {"skipped": "published_without_draft"}
    rows = _documents_everyone_reads(auto.get("seen_until") if adding else None)
    if not rows:
        return {"skipped": "no_new_documents"}
    if facts_spend_cap_state()["status"] != "under_cap":
        return {"skipped": "spend_cap"}
    sources = _sample(rows)
    if not sources:
        return {"skipped": "no_new_documents"}
    if draft is None:
        draft = repo.create(name=DRAFT_NAME)
    ran_at = now.isoformat()
    repo.edit_auto(draft["id"], lambda row: {**row["auto"], "ran_at": ran_at})

    node_types, edge_types = draft.get("node_types") or {}, draft.get("edge_types") or {}
    result = call_model(
        make_extractor(default_tier="light"),
        build_prompt(sources),
        system=additions_prompt(node_types, edge_types) if adding else SYSTEM_PROMPT,
        user_id=None,
        draft_id=draft["id"],
        max_attempts=1,
    )
    seen_until = max(row["updated_at"] for row in rows).isoformat()
    if adding:
        found: list[dict[str, Any]] = []

        def add(row: dict[str, Any]) -> dict[str, Any]:
            current = {**auto, **row["auto"], "seen_until": seen_until}
            found.extend(
                new_suggestions(
                    result,
                    sources=sources,
                    node_types=row["node_types"],
                    edge_types=row["edge_types"],
                    auto=current,
                )
            )
            replaced = {item["name"] for item in found if item["kind"] == "relationship"}
            kept = [
                item
                for item in current.get("suggestions") or []
                if not (item["kind"] == "relationship" and item["name"] in replaced)
            ]
            return {**current, "suggestions": [*kept, *found]}

        repo.edit_auto(draft["id"], add)
        return {"suggested": len(found)}
    ontology = proposal_to_ontology(result, fallback_name=draft["name"], sources=sources)
    if ontology["node_types"]:
        updated = repo.update(
            draft["id"],
            node_types=ontology["node_types"],
            edge_types=ontology["edge_types"],
            document_sample=[reference for reference, _ in sources],
            leftover_report=f"Drafted by the model from {len(sources)} sampled documents; review every type before saving.",
            expected_updated_at=draft["updated_at"],
        )
        if updated is None:
            return {"skipped": "draft_changed"}
    repo.edit_auto(draft["id"], lambda row: {**row["auto"], "seen_until": seen_until})
    if not ontology["node_types"]:
        return {"skipped": "empty_proposal"}
    return {"proposed": len(ontology["node_types"]) + len(ontology["edge_types"])}
