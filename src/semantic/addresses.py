from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, unquote

from src.semantic.dialect import UNKNOWN_DIALECT_METRICS_KEY

AGNES_VENDOR = "AGNES"
_LEAF_KINDS = {"dataset", "metric", "relationship", "glossary"}
_MODEL = "model"
_ATTRIBUTES = {"description", "ai_context", "definition"}
_SHAPES = {
    ("model",): {"description", "ai_context"},
    ("dataset",): {"description", "ai_context"},
    ("dataset", "field"): {"description", "ai_context"},
    ("metric",): {"description", "ai_context"},
    ("relationship",): {"ai_context"},
    ("glossary",): {"definition"},
}
_COLLECTIONS = {"dataset": "datasets", "field": "fields", "metric": "metrics", "relationship": "relationships"}


class AddressError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Address:
    model_id: str
    segments: tuple[tuple[str, str], ...]
    attribute: str

    @property
    def model_slug(self) -> str:
        return self.model_id.rsplit("/", 1)[-1]

    @property
    def path(self) -> str:
        parts = [kind if kind == _MODEL else f"{kind}:{quote(name, safe='')}" for kind, name in self.segments]
        return "/".join([*parts, self.attribute])

    def __str__(self) -> str:
        return f"{self.model_id}#{self.path}"


def parse_address(text: str) -> Address:
    model_id, sep, path = str(text).rpartition("#")
    if not sep or not model_id or not path:
        raise AddressError("invalid_address")
    parts = path.split("/")
    attribute = parts[-1]
    segments: list[tuple[str, str]] = []
    for part in parts[:-1]:
        if part == _MODEL:
            segments.append((_MODEL, ""))
            continue
        kind, colon, raw_name = part.partition(":")
        name = unquote(raw_name)
        if not colon or not name or (kind not in _LEAF_KINDS and kind != "field"):
            raise AddressError("invalid_address")
        segments.append((kind, name))
    kinds = tuple(kind for kind, _ in segments)
    if attribute not in _ATTRIBUTES or attribute not in _SHAPES.get(kinds, set()):
        raise AddressError("invalid_address")
    return Address(model_id=model_id, segments=tuple(segments), attribute=attribute)


def check_op(address: Address, op: str) -> None:
    if op == "append_caveat" and address.attribute != "ai_context":
        raise AddressError("op_not_allowed_for_attribute")
    if op not in ("append_caveat", "replace_text"):
        raise AddressError("invalid_op")


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def select_model(document_json: dict, slug: str) -> dict:
    models = [m for m in (document_json or {}).get("semantic_model") or [] if isinstance(m, dict)]
    if len(models) == 1:
        return models[0]
    for model in models:
        if str(model.get("name") or "").casefold() == slug.casefold():
            return model
    raise AddressError("address_not_found")


def _is_agnes(ext: Any) -> bool:
    return isinstance(ext, dict) and str(ext.get("vendor_name") or "").casefold() == AGNES_VENDOR.casefold()


def _decoded(ext: dict) -> dict | None:
    raw = ext.get("data")
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "")
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def glossary_entries(model: dict) -> list[dict]:
    entries: list[dict] = []
    for ext in model.get("custom_extensions") or []:
        if not _is_agnes(ext):
            continue
        data = _decoded(ext)
        glossary = data.get("glossary") if data else None
        if isinstance(glossary, list):
            entries.extend(g for g in glossary if isinstance(g, dict) and g.get("term"))
    return entries


def _named(items: Any, name: str) -> dict:
    for item in items or []:
        if isinstance(item, dict) and str(item.get("name") or "").casefold() == name.casefold():
            return item
    raise AddressError("address_not_found")


def _extension_slot(model: dict, collection: str, key: str, name: str) -> tuple[dict, dict, dict]:
    for ext in model.get("custom_extensions") or []:
        if not _is_agnes(ext):
            continue
        data = _decoded(ext)
        entries = data.get(collection) if data else None
        for entry in entries if isinstance(entries, list) else []:
            if isinstance(entry, dict) and str(entry.get(key) or "").casefold() == name.casefold():
                return ext, data, entry
    raise AddressError("address_not_found")


def _store(ext: dict, data: dict) -> None:
    ext["data"] = data if isinstance(ext.get("data"), dict) else json.dumps(data, ensure_ascii=False)


def _unknown_dialect_slot(document_json: dict, address: Address) -> tuple[dict, dict, dict] | None:
    if tuple(kind for kind, _ in address.segments) != ("metric",):
        return None
    model = select_model(document_json, address.model_slug)
    name = address.segments[0][1]
    try:
        _named(model.get("metrics"), name)
    except AddressError:
        return _extension_slot(model, UNKNOWN_DIALECT_METRICS_KEY, "name", name)
    return None


def _object(document_json: dict, address: Address) -> dict:
    slot = _unknown_dialect_slot(document_json, address)
    if slot is not None:
        return slot[2]
    current = select_model(document_json, address.model_slug)
    for kind, name in address.segments:
        if kind != _MODEL:
            current = _named(current.get(_COLLECTIONS[kind]), name)
    return current


def _glossary_slot(document_json: dict, address: Address) -> tuple[dict, dict, dict]:
    model = select_model(document_json, address.model_slug)
    return _extension_slot(model, "glossary", "term", address.segments[0][1])


def _is_glossary(address: Address) -> bool:
    return bool(address.segments) and address.segments[0][0] == "glossary"


def _lives_in_extension(document_json: dict, address: Address) -> bool:
    return _is_glossary(address) or _unknown_dialect_slot(document_json, address) is not None


def read_text(document_json: dict, address: Address) -> str:
    if _is_glossary(address):
        return str(_glossary_slot(document_json, address)[2].get("definition") or "")
    value = _object(document_json, address).get(address.attribute)
    if isinstance(value, dict):
        return str(value.get("instructions") or "")
    return str(value or "")


def _appended(current: str, text: str) -> str:
    current = current.rstrip()
    return f"{current}\n{text}" if current else text


def write_text(document_json: dict, address: Address, op: str, text: str) -> None:
    check_op(address, op)
    if _is_glossary(address):
        ext, data, entry = _glossary_slot(document_json, address)
        entry["definition"] = text
        _store(ext, data)
        return
    slot = _unknown_dialect_slot(document_json, address)
    if slot is not None:
        ext, data, entry = slot
        _write_attribute(entry, address.attribute, op, text)
        _store(ext, data)
        return
    _write_attribute(_object(document_json, address), address.attribute, op, text)


def _write_attribute(obj: dict, attribute: str, op: str, text: str) -> None:
    current = obj.get(attribute)
    if op == "replace_text":
        if isinstance(current, dict):
            raise AddressError("op_not_allowed_for_attribute")
        obj[attribute] = text
        return
    if isinstance(current, dict):
        current["instructions"] = _appended(str(current.get("instructions") or ""), text)
    elif current:
        obj[attribute] = _appended(str(current), text)
    else:
        obj[attribute] = {"instructions": text}


def provenance_owner(document_json: dict, address: Address) -> dict:
    if _lives_in_extension(document_json, address):
        return select_model(document_json, address.model_slug)
    return _object(document_json, address)


def canonical(document_json: dict, address: Address) -> Address:
    if _is_glossary(address):
        entry = _glossary_slot(document_json, address)[2]
        return Address(address.model_id, (("glossary", str(entry["term"])),), address.attribute)
    slot = _unknown_dialect_slot(document_json, address)
    if slot is not None:
        return Address(address.model_id, (("metric", str(slot[2]["name"])),), address.attribute)
    current = select_model(document_json, address.model_slug)
    segments: list[tuple[str, str]] = []
    for kind, name in address.segments:
        if kind == _MODEL:
            segments.append((_MODEL, ""))
            continue
        current = _named(current.get(_COLLECTIONS[kind]), name)
        segments.append((kind, str(current["name"])))
    return Address(address.model_id, tuple(segments), address.attribute)
