from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from typing import Any

from src.semantic.addresses import glossary_entries

logger = logging.getLogger(__name__)

SOURCE_GAP = "source_gap"
VALID_MODEL = "valid"
_NOISE = re.compile(r"[`'\"\[\]()]")
_SPACING = re.compile(r"[\s_]+")
_KIND_SUFFIXES = (" table", " column", " field", " metric", " dataset", " glossary term", " term")


def normalise_name(value: Any) -> str:
    return _SPACING.sub(" ", _NOISE.sub("", str(value or "")).casefold()).strip()


def _singular(name: str) -> str:
    return name[:-1] if name.endswith("s") and not name.endswith("ss") else name


def _dataset_names(dataset: Mapping) -> set[str]:
    names = {normalise_name(dataset.get("name"))}
    source = normalise_name(dataset.get("source"))
    if source:
        names.update({source, source.rsplit(".", 1)[-1]})
    fields = [normalise_name(f.get("name")) for f in dataset.get("fields") or [] if isinstance(f, Mapping)]
    return names | {f"{owner}.{field}" for owner in set(names) for field in fields if owner and field}


def model_names(model: Mapping) -> set[str]:
    names: set[str] = set()
    for dataset in model.get("datasets") or []:
        if isinstance(dataset, Mapping):
            names |= _dataset_names(dataset)
    for metric in model.get("metrics") or []:
        if isinstance(metric, Mapping):
            names.add(normalise_name(metric.get("name")))
    names.update(normalise_name(entry.get("term")) for entry in glossary_entries(dict(model)))
    return {_singular(name) for name in names} - {""}


def semantic_layer_names(rows: Iterable[Mapping]) -> frozenset[str]:
    names: set[str] = set()
    for row in rows:
        document = row.get("document_json")
        if row.get("status") != VALID_MODEL or not isinstance(document, Mapping):
            continue
        for model in document.get("semantic_model") or []:
            if isinstance(model, Mapping):
                names |= model_names(model)
    return frozenset(names)


def load_semantic_layer_names() -> frozenset[str]:
    from src.repositories import semantic_model_repo

    try:
        return semantic_layer_names(semantic_model_repo().list_all())
    except Exception:
        logger.exception("memory-improvement: semantic models unreadable; no source gap is held for them")
        return frozenset()


def _variants(entity: Any) -> set[str]:
    name = normalise_name(entity)
    variants = {name}
    for suffix in _KIND_SUFFIXES:
        if name.endswith(suffix):
            variants.add(name[: -len(suffix)].strip())
    variants.update(v.split(".", 1)[0] for v in list(variants) if "." in v)
    return {_singular(v) for v in variants} - {""}


def belongs_to_semantic_layer(signal: Mapping, names: frozenset[str]) -> bool:
    if signal.get("signal_kind") != SOURCE_GAP or not names:
        return False
    return any(_variants(entity) & names for entity in signal.get("entities") or [])
