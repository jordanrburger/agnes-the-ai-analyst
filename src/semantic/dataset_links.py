from __future__ import annotations

import copy
import json
from collections.abc import Callable
from typing import Any

from src.semantic.addresses import AGNES_VENDOR
from src.semantic.effective import resolved_table_of
from src.semantic.projection import (
    RegistrySnapshot,
    dataset_links_active,
    dataset_links_enabled,
    dataset_table_status,
    load_dataset_links,
    project_document,
)


class DatasetLinkError(Exception):
    def __init__(self, code: str, status: int, **detail: Any) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail


def require_enabled() -> None:
    if not dataset_links_enabled():
        raise DatasetLinkError("feature_disabled", 409)
    _links_repo()


def _links_repo():
    from src.repositories import semantic_dataset_links_repo

    return semantic_dataset_links_repo()


def _model_row(model_id: str) -> dict:
    from src.repositories import semantic_model_repo

    row = semantic_model_repo().get(model_id)
    if row is None:
        raise DatasetLinkError("model_not_found", 404)
    if row.get("status") != "valid" or not row.get("document_json"):
        raise DatasetLinkError("model_invalid", 409)
    return row


def _datasets(row: dict) -> list[dict]:
    found: list[dict] = []
    for model in (row.get("document_json") or {}).get("semantic_model") or []:
        if isinstance(model, dict):
            found.extend(d for d in model.get("datasets") or [] if isinstance(d, dict))
    return found


def _dataset(row: dict, name: str) -> dict:
    wanted = name.casefold()
    for dataset in _datasets(row):
        if str(dataset.get("name") or "").casefold() == wanted:
            return dataset
    raise DatasetLinkError("dataset_not_found", 404, dataset=name)


def _reproject(row: dict) -> dict:
    from src.semantic.scope_projection import effective_scope_documents

    document = effective_scope_documents([(row["id"], row["document_json"])], reconcile=False)[0]
    project_document(document, source=row["source"], source_ref=row.get("source_ref"), partial=True)
    return document


def _existing(model_id: str, dataset_name: str) -> dict | None:
    wanted = dataset_name.casefold()
    return next(
        (link for link in _links_repo().list_for_model(model_id) if link["dataset_name"].casefold() == wanted), None
    )


def _restore(model_id: str, dataset_name: str, previous: dict | None) -> None:
    if previous is None:
        _links_repo().delete(model_id=model_id, dataset_name=dataset_name)
    else:
        _links_repo().upsert(
            model_id=model_id,
            dataset_name=previous["dataset_name"],
            table_id=previous["table_id"],
            created_by=previous.get("created_by"),
        )


def _apply(row: dict, dataset: dict, change, previous: dict | None) -> None:
    from src.semantic.projection import column_table_key, prune_relinked_columns

    model_id = row["id"]
    name = str(dataset["name"])
    old_key = column_table_key(dataset, row["source"], model_id)
    change()
    try:
        document = _reproject(row)
        new_key = column_table_key(dataset, row["source"], model_id)
        if new_key != old_key:
            prune_relinked_columns(
                document, source=row["source"], source_ref=row.get("source_ref"), model_id=model_id, table_ids={old_key}
            )
    except Exception:
        _restore(model_id, name, previous)
        raise


def set_link(model_id: str, dataset_name: str, table_id: str, actor: str | None) -> dict:
    require_enabled()
    row = _model_row(model_id)
    dataset = _dataset(row, dataset_name)
    from src.repositories import table_registry_repo

    if table_registry_repo().get(table_id) is None:
        raise DatasetLinkError("table_not_registered", 422, table_id=table_id)
    name = str(dataset["name"])
    _apply(
        row,
        dataset,
        lambda: _links_repo().upsert(model_id=model_id, dataset_name=name, table_id=table_id, created_by=actor),
        _existing(model_id, name),
    )
    table_registry_repo().clear_semantic_draft_pending(table_id)
    return dataset_table_status(dataset, row["source"], model_id=model_id)


def clear_link(model_id: str, dataset_name: str) -> None:
    require_enabled()
    from src.repositories import semantic_model_repo

    row = semantic_model_repo().get(model_id)
    usable = row is not None and row.get("status") == "valid" and bool(row.get("document_json"))
    dataset = None
    if usable:
        try:
            dataset = _dataset(row, dataset_name)
        except DatasetLinkError:
            dataset = None
    name = str(dataset["name"]) if dataset else dataset_name
    previous = _existing(model_id, name)
    if previous is None:
        raise DatasetLinkError("link_not_found", 404, dataset=dataset_name)
    stored_name = previous["dataset_name"]

    def remove() -> None:
        _links_repo().delete(model_id=model_id, dataset_name=stored_name)

    if dataset is None:
        remove()
        return
    _apply(row, dataset, remove, previous)


def model_dataset_statuses(model_id: str) -> list[dict]:
    require_enabled()
    row = _model_row(model_id)
    links = load_dataset_links()
    snapshot = RegistrySnapshot()
    return [
        dataset_table_status(d, row["source"], model_id=model_id, links=links, snapshot=snapshot)
        for d in _datasets(row)
    ]


def unmapped_datasets() -> list[dict]:
    from src.repositories import semantic_model_repo

    links = load_dataset_links()
    snapshot = RegistrySnapshot()
    findings: list[dict] = []
    for row in semantic_model_repo().list_all():
        if row.get("status") != "valid" or not row.get("document_json"):
            continue
        for dataset in _datasets(row):
            status = dataset_table_status(dataset, row["source"], model_id=row["id"], links=links, snapshot=snapshot)
            if status["status"] == "unmapped":
                findings.append({"model_id": row["id"], "model_slug": row.get("slug"), **status})
    return findings


def _with_table_extension(dataset: dict, resolved: dict) -> None:
    kept = [
        ext for ext in dataset.get("custom_extensions") or [] if resolved_table_of({"custom_extensions": [ext]}) is None
    ]
    kept.append({"vendor_name": AGNES_VENDOR, "data": json.dumps({"resolved_table": resolved})})
    dataset["custom_extensions"] = kept


def with_resolved_tables(rows: list[dict], can_read_table: Callable[[str], bool] | None = None) -> list[dict]:
    from src.semantic.effective import effective_hash

    if not dataset_links_active():
        return rows
    links = load_dataset_links()
    snapshot = RegistrySnapshot()
    out: list[dict] = []
    for row in rows:
        document = row.get("document_json")
        if not isinstance(document, dict) or not row.get("id"):
            out.append(row)
            continue
        document = copy.deepcopy(document)
        manual: list[str] = []
        for model in document.get("semantic_model") or []:
            for dataset in (model.get("datasets") or []) if isinstance(model, dict) else []:
                if not isinstance(dataset, dict):
                    continue
                status = dataset_table_status(
                    dataset, row.get("source") or "", model_id=row["id"], links=links, snapshot=snapshot
                )
                resolved = {k: status[k] for k in ("status", "table_id", "via", "reason")}
                if status["via"] == "manual":
                    manual.append(f"link:{dataset.get('name')}:{status['table_id']}")
                if resolved["table_id"] and can_read_table is not None and not can_read_table(resolved["table_id"]):
                    resolved["table_id"] = None
                _with_table_extension(dataset, resolved)
        served = {**row, "document_json": document}
        if manual:
            served["content_hash"] = effective_hash(row.get("content_hash") or "", manual)
        out.append(served)
    return out


def orphaned_links() -> list[dict]:
    from src.repositories import semantic_model_repo

    rows = {r["id"]: r for r in semantic_model_repo().list_all()}
    findings: list[dict] = []
    for link in _links_repo().list_all():
        row = rows.get(link["model_id"])
        names = {str(d.get("name") or "").casefold() for d in _datasets(row)} if row else set()
        if link["dataset_name"].casefold() not in names:
            findings.append(
                {
                    "model_id": link["model_id"],
                    "dataset": link["dataset_name"],
                    "table_id": link["table_id"],
                    "reason": "link_dataset_missing",
                }
            )
    return findings
