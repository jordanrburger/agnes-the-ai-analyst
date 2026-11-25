from __future__ import annotations

import copy
import hashlib
import json
import logging
from collections.abc import Callable, Collection, Sequence
from typing import Any

import yaml

from src.semantic.addresses import (
    AGNES_VENDOR,
    AddressError,
    parse_address,
    provenance_owner,
    read_text,
    select_model,
    text_hash,
    write_text,
)

logger = logging.getLogger(__name__)


def annotations_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("semantic_annotations"))


def effective_hash(content_hash: str, annotation_ids: Sequence[str]) -> str:
    if not annotation_ids:
        return content_hash
    joined = ",".join(sorted(annotation_ids))
    return hashlib.sha256(f"{content_hash}:{joined}".encode()).hexdigest()


def _agnes_data(ext: Any) -> dict | None:
    if not isinstance(ext, dict) or str(ext.get("vendor_name") or "").casefold() != AGNES_VENDOR.casefold():
        return None
    raw = ext.get("data")
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def resolved_table_of(dataset: dict) -> dict | None:
    for ext in dataset.get("custom_extensions") or []:
        data = _agnes_data(ext)
        if data is not None and isinstance(data.get("resolved_table"), dict):
            return data["resolved_table"]
    return None


def _unmarked(ext: Any) -> Any | None:
    data = _agnes_data(ext)
    if data is None or "annotations" not in data:
        return ext
    rest = {key: value for key, value in data.items() if key != "annotations"}
    if not rest:
        return None
    return {**ext, "data": rest if isinstance(ext.get("data"), dict) else json.dumps(rest, ensure_ascii=False)}


def _strip_marks(node: Any) -> None:
    if isinstance(node, list):
        for item in node:
            _strip_marks(item)
        return
    if not isinstance(node, dict):
        return
    extensions = node.get("custom_extensions")
    if isinstance(extensions, list):
        kept = [ext for ext in (_unmarked(e) for e in extensions) if ext is not None]
        if kept or not extensions:
            node["custom_extensions"] = kept
        else:
            node.pop("custom_extensions")
    for value in node.values():
        _strip_marks(value)


def _application_order(annotations: Sequence[dict]) -> list[dict]:
    first_seen: dict[str, int] = {}
    ranked = [
        (first_seen.setdefault(str(a.get("address") or "").casefold(), len(first_seen)), a.get("op") != "replace_text")
        for a in annotations
    ]
    order = sorted(range(len(ranked)), key=ranked.__getitem__)
    return [annotations[i] for i in order]


def apply_annotations(document_json: dict, annotations: Sequence[dict]) -> tuple[dict, list[str]]:
    document = copy.deepcopy(document_json)
    _strip_marks(document)
    marks: dict[int, tuple[dict, list[dict]]] = {}
    applied: list[str] = []
    for annotation in _application_order(annotations):
        try:
            address = parse_address(annotation["address"])
            if text_hash(read_text(document_json, address)) != annotation.get("base_hash"):
                logger.warning("semantic annotation %s not applied: base_changed", annotation.get("id"))
                continue
            write_text(document, address, annotation["op"], annotation["text"])
            owner = provenance_owner(document, address)
        except AddressError as exc:
            logger.warning("semantic annotation %s not applied: %s", annotation.get("id"), exc.code)
            continue
        applied.append(annotation["id"])
        entry = {
            "id": annotation["id"],
            "address": annotation["address"],
            "op": annotation["op"],
            "proposal_id": annotation.get("proposal_id"),
            "text": annotation["text"] if annotation["op"] == "append_caveat" else None,
        }
        marks.setdefault(id(owner), (owner, []))[1].append(entry)
    for owner, entries in marks.values():
        owner.setdefault("custom_extensions", []).append(
            {"vendor_name": AGNES_VENDOR, "data": json.dumps({"annotations": entries}, ensure_ascii=False)}
        )
    return document, applied


def annotations_of(obj: dict) -> list[dict]:
    found: list[dict] = []
    for ext in obj.get("custom_extensions") or []:
        data = _agnes_data(ext)
        entries = data.get("annotations") if data is not None else None
        if isinstance(entries, list):
            found.extend(e for e in entries if isinstance(e, dict))
    return found


def _is_applied_caveat(annotation: dict, applied: set[str]) -> bool:
    return (
        isinstance(annotation.get("id"), str)
        and annotation["id"] in applied
        and annotation.get("op") == "append_caveat"
        and bool(annotation.get("text"))
    )


def caveats_of(obj: dict, applied_ids: Collection[str]) -> list[str]:
    applied = set(applied_ids)
    return [str(a["text"]) for a in annotations_of(obj) if _is_applied_caveat(a, applied)]


def _addresses_metric(annotation: dict, metric_name: str) -> bool:
    try:
        address = parse_address(str(annotation.get("address") or ""))
    except AddressError:
        return False
    return (
        len(address.segments) == 1
        and address.segments[0][0] == "metric"
        and address.segments[0][1].casefold() == metric_name.casefold()
    )


def model_metric_caveats(model: dict, metric_name: str, applied_ids: Collection[str]) -> list[str]:
    applied = set(applied_ids)
    return [
        str(a["text"])
        for a in annotations_of(model)
        if _is_applied_caveat(a, applied) and _addresses_metric(a, metric_name)
    ]


def active_annotations_by_model(model_ids: Sequence[str]) -> dict[str, list[dict]]:
    from src.repositories import RequiresPostgresBackend, semantic_annotations_repo

    try:
        repo = semantic_annotations_repo()
    except RequiresPostgresBackend:
        return {}
    return repo.live_by_model(list(model_ids))


def _targets_model_description(annotation: dict) -> bool:
    try:
        address = parse_address(annotation["address"])
    except AddressError:
        return False
    return address.segments == (("model", ""),) and address.attribute == "description"


def _effective(row: dict, annotations: list[dict]) -> dict:
    out = dict(row)
    stored_hash = row.get("content_hash") or ""
    out["document_content_hash"] = stored_hash
    out["annotation_ids"] = []
    if not annotations or not isinstance(row.get("document_json"), dict):
        return out
    document, applied = apply_annotations(row["document_json"], annotations)
    if not applied:
        return out
    out["annotation_ids"] = applied
    out["document_json"] = document
    out["document"] = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    out["content_hash"] = effective_hash(stored_hash, applied)
    applied_set = set(applied)
    if any(_targets_model_description(a) for a in annotations if a["id"] in applied_set):
        try:
            out["description"] = select_model(document, str(row.get("slug") or "")).get("description")
        except AddressError:
            pass
    return out


def effective_rows(
    rows: Sequence[dict], *, with_links: bool = False, can_read_table: Callable[[str], bool] | None = None
) -> list[dict]:
    rows = list(rows)
    if not rows or not annotations_enabled():
        served = [_effective(r, []) for r in rows]
    else:
        by_model = active_annotations_by_model([str(r.get("id")) for r in rows if r.get("id")])
        served = effective_rows_with(rows, by_model)
    if not with_links:
        return served
    from src.semantic.dataset_links import with_resolved_tables

    return with_resolved_tables(served, can_read_table)


def effective_rows_with(rows: Sequence[dict], annotations_by_model: dict[str, list[dict]]) -> list[dict]:
    if not annotations_enabled():
        return [_effective(r, []) for r in rows]
    return [_effective(r, annotations_by_model.get(str(r.get("id")), [])) for r in rows]


def effective_row(row: dict) -> dict:
    return effective_rows([row])[0]
