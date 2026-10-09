from __future__ import annotations

from collections.abc import Sequence

from src.audit_helpers import log_safe
from src.semantic.addresses import AddressError, parse_address, read_text, text_hash
from src.semantic.effective import annotations_enabled, apply_annotations

ACTIVE = "active"
LIVE_STATUSES = ("active", "suspended")


def _annotations_repo():
    from src.repositories import RequiresPostgresBackend, semantic_annotations_repo

    try:
        return semantic_annotations_repo()
    except RequiresPostgresBackend:
        return None


def _drift(document: dict, annotation: dict) -> tuple[str, str] | None:
    try:
        current = read_text(document, parse_address(annotation["address"]))
    except AddressError:
        return "orphaned", "address_not_found"
    if annotation.get("status") == ACTIVE and text_hash(current) != annotation["base_hash"]:
        return "suspended", "base_changed"
    return None


def _moved(repo, annotation: dict, model_id: str, status: str, reason: str) -> bool:
    if not repo.set_status(annotation["id"], status=status, reason=reason):
        return False
    log_safe(
        user_id=None,
        action="semantic_annotation.suspend" if status == "suspended" else "semantic_annotation.orphan",
        resource=f"semantic_annotation:{annotation['id']}",
        params={"model_id": model_id, "address": annotation["address"], "reason": reason},
        result="success",
    )
    return True


def _projectable(annotation: dict) -> bool:
    try:
        segments = parse_address(annotation["address"]).segments
    except AddressError:
        return True
    return not segments or segments[0][0] != "glossary"


def projected_document(document: dict, annotations: Sequence[dict]) -> dict:
    return apply_annotations(document, [a for a in annotations if _projectable(a)])[0]


def effective_scope_documents(pairs: Sequence[tuple[str, dict]], *, reconcile: bool) -> list[dict]:
    pairs = list(pairs)
    enabled = annotations_enabled()
    if not pairs or not (reconcile or enabled):
        return [document for _, document in pairs]
    repo = _annotations_repo()
    if repo is None:
        return [document for _, document in pairs]
    by_model = repo.live_by_model(
        [model_id for model_id, _ in pairs], statuses=LIVE_STATUSES if reconcile else (ACTIVE,)
    )
    out: list[dict] = []
    for model_id, document in pairs:
        served: list[dict] = []
        for annotation in by_model.get(model_id, []):
            moved = _drift(document, annotation) if reconcile else None
            if moved is not None:
                _moved(repo, annotation, model_id, *moved)
            elif annotation.get("status") == ACTIVE:
                served.append(annotation)
        out.append(projected_document(document, served) if served and enabled else document)
    return out


def _scope_rows(source: str, source_ref: str | None) -> list[dict]:
    from src.repositories import semantic_model_repo

    rows = semantic_model_repo().list_all(source=source, source_ref=source_ref)
    if source_ref is None:
        rows = [r for r in rows if not r.get("source_ref")]
    return rows


def _present_model_ids(source: str, source_ref: str | None) -> set[str]:
    return {r["id"] for r in _scope_rows(source, source_ref)}


def orphan_pruned(source: str, source_ref: str | None) -> int:
    repo = _annotations_repo()
    if repo is None:
        return 0
    present = _present_model_ids(source, source_ref)
    live = repo.live_for_scope(source, source_ref)
    absent = [a for a in live if a["model_id"] not in present]
    repo.clear_model_missing(
        [a["id"] for a in live if a["model_id"] in present and a.get("model_missing_since") is not None]
    )
    repo.mark_model_missing([a["id"] for a in absent if a.get("model_missing_since") is None])
    return sum(
        _moved(repo, annotation, annotation["model_id"], "orphaned", "model_removed")
        for annotation in absent
        if annotation.get("model_missing_since") is not None
    )


def project_source_scope(source: str, source_ref: str | None):
    from src.semantic.projection import project_document

    rows = _scope_rows(source, source_ref)
    usable = [
        r for r in rows if r.get("status") == "valid" and r.get("sync_mode") != "detached" and r.get("document_json")
    ]
    if not usable:
        return None
    documents = effective_scope_documents([(r["id"], r["document_json"]) for r in usable], reconcile=False)
    merged = {"semantic_model": [m for doc in documents for m in (doc.get("semantic_model") or [])]}
    return project_document(
        merged, source=source, source_ref=source_ref, safe_prune=True, partial=len(usable) < len(rows)
    )
