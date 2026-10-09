from __future__ import annotations

import copy
import hashlib
import json
import logging
from collections.abc import Sequence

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


def apply_annotations(document_json: dict, annotations: Sequence[dict]) -> dict:
    document = copy.deepcopy(document_json)
    marks: dict[int, tuple[dict, list[dict]]] = {}
    for annotation in annotations:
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
    return document


def annotations_of(obj: dict) -> list[dict]:
    found: list[dict] = []
    for ext in obj.get("custom_extensions") or []:
        if not isinstance(ext, dict) or str(ext.get("vendor_name") or "").casefold() != AGNES_VENDOR.casefold():
            continue
        try:
            data = json.loads(ext.get("data") or "") if not isinstance(ext.get("data"), dict) else ext["data"]
        except (TypeError, ValueError):
            continue
        entries = data.get("annotations") if isinstance(data, dict) else None
        if isinstance(entries, list):
            found.extend(e for e in entries if isinstance(e, dict))
    return found


def caveats_of(obj: dict) -> list[str]:
    return [str(a["text"]) for a in annotations_of(obj) if a.get("op") == "append_caveat" and a.get("text")]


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
    ids = [a["id"] for a in annotations]
    document = apply_annotations(row["document_json"], annotations)
    out["annotation_ids"] = ids
    out["document_json"] = document
    out["document"] = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    out["content_hash"] = effective_hash(stored_hash, ids)
    if any(_targets_model_description(a) for a in annotations):
        try:
            out["description"] = select_model(document, str(row.get("slug") or "")).get("description")
        except AddressError:
            pass
    return out


def effective_rows(rows: Sequence[dict]) -> list[dict]:
    rows = list(rows)
    if not rows or not annotations_enabled():
        return [_effective(r, []) for r in rows]
    by_model = active_annotations_by_model([str(r.get("id")) for r in rows if r.get("id")])
    return [_effective(r, by_model.get(str(r.get("id")), [])) for r in rows]


def effective_row(row: dict) -> dict:
    return effective_rows([row])[0]
