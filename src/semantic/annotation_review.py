from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import copy
import logging
from dataclasses import dataclass, field
from typing import Any

import yaml
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError

from src.audit_helpers import log_safe
from src.knowledge_directive_scan import scan_for_agent_directives
from src.semantic.addresses import (
    Address,
    AddressError,
    canonical,
    check_op,
    parse_address,
    read_text,
    text_hash,
    write_text,
)
from src.semantic.effective import annotations_enabled, apply_annotations, effective_row
from src.semantic.ownership import is_source_owned
from src.semantic.volatile_counts import find_volatile_counts, nouns_from_document

logger = logging.getLogger(__name__)

TARGET_KIND = "semantic_model"
_ACTIONS = ("create", "update", "retire")
_LIVE = ("active", "suspended")
_EDITABLE = frozenset({"new_text"})
_MAX_TEXT = {"append_caveat": 2000, "replace_text": 4000}
_LIVE_REPLACE_INDEX = "uq_semantic_annotations_live_replace"


class AnnotationReviewError(Exception):
    def __init__(self, code: str, status: int, detail: dict | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail or {}


@dataclass
class SemanticOutcome:
    payload: dict[str, Any]
    findings: list[dict] = field(default_factory=list)
    annotation: dict | None = None
    scope: tuple[str, str | None] | None = None
    audit_action: str | None = None
    proposal_id: str | None = None


def _repos():
    from src.repositories import improvement_proposals_repo, semantic_annotations_repo, semantic_model_repo

    return improvement_proposals_repo(), semantic_annotations_repo(), semantic_model_repo()


def _source_owned_model(model_repo, model_id: str) -> dict:
    row = model_repo.get(model_id) if model_id else None
    if row is None or row.get("status") != "valid" or not isinstance(row.get("document_json"), dict):
        raise AnnotationReviewError("model_not_found", 404)
    if not is_source_owned(row):
        raise AnnotationReviewError("model_not_source_owned", 422)
    return row


def _normalised_text(text: Any) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _checked_text(op: str, text: Any, document_json: dict) -> str:
    cleaned = _normalised_text(text)
    if not cleaned:
        raise AnnotationReviewError("empty_text", 422)
    if len(cleaned) > _MAX_TEXT[op]:
        raise AnnotationReviewError("text_too_long", 422)
    counts = find_volatile_counts(cleaned, nouns_from_document(document_json))
    if counts:
        raise AnnotationReviewError("volatile_count", 422, {"counts": [c.to_dict() for c in counts]})
    return cleaned


def volatile_counts_for(payload: dict[str, Any], text: Any) -> list[dict]:
    from src.repositories import semantic_model_repo

    row = semantic_model_repo().get(str(payload.get("model_id") or "")) or {}
    document = row.get("document_json")
    cleaned = _normalised_text(text)
    nouns = nouns_from_document(document if isinstance(document, dict) else {})
    return [c.to_dict() for c in find_volatile_counts(cleaned, nouns)]


def _dry_run(document_json: dict, address: Address, op: str, text: str) -> None:
    try:
        write_text(copy.deepcopy(document_json), address, op, text)
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 422) from exc


def _same_address(stored: dict, recorded: str, address: Address) -> bool:
    try:
        return canonical(stored, parse_address(recorded)) == address
    except AddressError:
        return recorded.casefold() == str(address).casefold()


def _submitted_target(
    annotations, action: str, annotation_id: str | None, address: Address, stored: dict
) -> dict | None:
    if action == "create":
        return None
    target = annotations.get(annotation_id) if annotation_id else None
    if target is None or target["status"] not in _LIVE:
        raise AnnotationReviewError("annotation_not_live", 409)
    if not _same_address(stored, target["address"], address):
        raise AnnotationReviewError("address_mismatch", 422)
    return target


def metric_id_for_address(row: dict, parsed: Address) -> str | None:
    from src.semantic.metric_owner_routes import metric_id_for_address as resolve

    return resolve(row, parsed)


def submit_finding(
    *,
    actor_id: str,
    address: str,
    action: str,
    op: str | None,
    new_text: str | None,
    statement: str,
    annotation_id: str | None,
    supersedes_memory_item_ids: list[str],
) -> dict:
    proposals, annotations, models = _repos()
    if not annotations_enabled():
        raise AnnotationReviewError("feature_disabled", 409)
    if action not in _ACTIONS:
        raise AnnotationReviewError("invalid_action", 422)
    try:
        parsed = parse_address(address)
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 422) from exc
    row = _source_owned_model(models, parsed.model_id)
    stored = row["document_json"]
    shown = effective_row(row)["document_json"]
    try:
        parsed = canonical(stored, parsed)
        source_text = read_text(stored, parsed)
        shown_text = read_text(shown, parsed)
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 404) from exc
    target = _submitted_target(annotations, action, annotation_id, parsed, stored)
    if target is not None:
        op = target["op"]
    if op is None:
        raise AnnotationReviewError("op_required", 422)
    try:
        check_op(parsed, op)
    except AddressError as exc:
        raise AnnotationReviewError(exc.code, 422) from exc
    text = "" if action == "retire" else _checked_text(op, new_text, stored)
    if action != "retire":
        _dry_run(shown, parsed, op, text)
    if (
        op == "replace_text"
        and action == "create"
        and proposals.open_with_payload_value(
            target_kind=TARGET_KIND, key="address", value=str(parsed), reader=MemoryReader.organisation()
        )
    ):
        raise AnnotationReviewError("duplicate_open_proposal", 409)
    cleaned_statement = " ".join(str(statement or "").split())
    payload = {
        "model_id": row["id"],
        "model_source": row["source"],
        "model_source_ref": row.get("source_ref"),
        "model_slug": row["slug"],
        "address": str(parsed),
        "op": op,
        "base_text": source_text,
        "base_hash": text_hash(source_text),
        "current_text": shown_text,
        "base_document_hash": row["content_hash"],
        "new_text": text,
        "statement": cleaned_statement,
        "title": parsed.path,
        "claim": {"type": "definitional"},
        "probe_verdict": "not_runnable",
        "probe_reason": "no_probe_runner",
        "supersedes_memory_item_ids": list(dict.fromkeys(supersedes_memory_item_ids)),
        "domain_ids": [],
        "metric_id": metric_id_for_address(row, parsed),
    }
    return proposals.create(
        target_kind=TARGET_KIND,
        action=action,
        subject=cleaned_statement[:200] or str(parsed),
        payload=payload,
        target_id=target["id"] if target is not None else None,
        created_by=actor_id,
        directive_findings=[f.to_dict() for f in scan_for_agent_directives(text)],
        evidence=[{"evidence_kind": "reviewer", "user_id": actor_id, "statement": cleaned_statement}],
    )


def _payload_address(payload: dict[str, Any]) -> tuple[Address, str]:
    op = str(payload.get("op"))
    try:
        address = parse_address(str(payload.get("address") or ""))
        check_op(address, op)
    except AddressError as exc:
        raise AnnotationReviewError("invalid_payload", 422) from exc
    return address, op


def _locked_live(annotations, conn: Connection, annotation_id: str | None) -> dict:
    target = annotations.lock(annotation_id, conn=conn) if annotation_id else None
    if target is None or target.get("status") not in _LIVE:
        raise AnnotationReviewError("annotation_not_live", 409)
    return target


def _validate_effective(document_json: dict, live: list[dict], address: Address, op: str, text: str) -> None:
    from src.semantic.document_validation import validate_document

    _dry_run(document_json, address, op, text)
    candidate = {
        "id": "",
        "address": str(address),
        "op": op,
        "text": text,
        "base_hash": text_hash(read_text(document_json, address)),
    }
    document, applied = apply_annotations(document_json, [*live, candidate])
    effective = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    if "" not in applied or not validate_document(effective, accept_all_versions=True).ok:
        raise AnnotationReviewError("effective_document_invalid", 422)


def _create_annotation(annotations, conn: Connection, **values: Any) -> dict:
    try:
        return annotations.create(conn=conn, **values)
    except IntegrityError as exc:
        if _LIVE_REPLACE_INDEX in str(exc.orig):
            raise AnnotationReviewError("duplicate_live_annotation", 409) from exc
        raise


def decide_locked(
    conn: Connection,
    proposal: dict,
    *,
    decision: str,
    actor_id: str | None,
    note: str | None,
    edits: dict[str, Any] | None,
) -> SemanticOutcome:
    if not annotations_enabled():
        raise AnnotationReviewError("feature_disabled", 409)
    _, annotations, models = _repos()
    payload = dict(proposal.get("payload") or {})
    proposal_id = proposal.get("id")
    if decision == "reject":
        findings = list(proposal.get("directive_findings") or [])
        return SemanticOutcome(payload=payload, findings=findings, proposal_id=proposal_id)
    if set(edits or {}) - _EDITABLE:
        raise AnnotationReviewError("fields_not_editable", 422)
    if payload.get("probe_verdict") != "supports" and not (note or "").strip():
        raise AnnotationReviewError("verification_note_required", 422)
    row = _source_owned_model(models, str(payload.get("model_id") or ""))
    scope = (row["source"], row.get("source_ref"))
    address, op = _payload_address(payload)
    action = proposal.get("action")
    if action not in _ACTIONS:
        raise AnnotationReviewError("unsupported_action", 422)
    if action == "retire":
        retired = _locked_live(annotations, conn, proposal.get("target_id"))
        annotations.set_status(retired["id"], status="retired", reason="retired_by_proposal", conn=conn)
        return SemanticOutcome(
            payload=payload,
            annotation={**retired, "status": "retired"},
            scope=scope,
            audit_action="semantic_annotation.retire",
            proposal_id=proposal_id,
        )
    target = _locked_live(annotations, conn, proposal.get("target_id")) if action == "update" else None
    stored = row["document_json"]
    try:
        current = read_text(stored, address)
    except AddressError as exc:
        raise AnnotationReviewError("address_not_found", 409) from exc
    if text_hash(current) != payload.get("base_hash"):
        raise AnnotationReviewError("base_changed", 409)
    proposed = edits["new_text"] if edits and "new_text" in edits else payload.get("new_text")
    payload["new_text"] = _checked_text(op, proposed, stored)
    findings = [f.to_dict() for f in scan_for_agent_directives(payload["new_text"])]
    if target is not None:
        annotations.set_status(target["id"], status="superseded", reason="superseded_by_proposal", conn=conn)
    elif op == "replace_text" and annotations.has_live_replace(str(address), conn=conn):
        raise AnnotationReviewError("duplicate_live_annotation", 409)
    live = [
        a
        for a in annotations.live_by_model([row["id"]]).get(row["id"], [])
        if target is None or a["id"] != target["id"]
    ]
    _validate_effective(stored, live, address, op, payload["new_text"])
    created = _create_annotation(
        annotations,
        conn,
        model_id=row["id"],
        model_source=row["source"],
        model_source_ref=row.get("source_ref"),
        model_slug=row["slug"],
        address=str(address),
        upstream_id=None,
        op=op,
        text=payload["new_text"],
        base_text=current,
        base_hash=text_hash(current),
        proposal_id=proposal_id,
        created_by=actor_id,
        supersedes_id=target["id"] if target is not None else None,
    )
    return SemanticOutcome(
        payload=payload,
        findings=findings,
        annotation=created,
        scope=scope,
        audit_action="semantic_annotation.supersede" if target is not None else "semantic_annotation.apply",
        proposal_id=proposal_id,
    )


def after_decision(outcome: SemanticOutcome, *, actor_id: str | None, decided_as: str | None = None) -> None:
    if outcome.annotation is None or outcome.scope is None or outcome.audit_action is None:
        return
    log_safe(
        user_id=actor_id,
        action=outcome.audit_action,
        resource=f"semantic_annotation:{outcome.annotation['id']}",
        params={
            "model_id": outcome.annotation.get("model_id"),
            "address": outcome.annotation.get("address"),
            "proposal_id": outcome.proposal_id,
            "as": decided_as,
        },
        result="success",
    )
    from src.semantic.scope_projection import project_source_scope

    try:
        project_source_scope(*outcome.scope)
    except Exception:
        logger.exception(
            "re-projection after a semantic annotation decision failed for %s; the next sync retries it",
            outcome.scope,
        )
