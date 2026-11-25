from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from src.search.words import words

logger = logging.getLogger(__name__)

SWITCH = "ontology_query_map"
NODE_TYPE_SOURCE = "ontology_node_type:"
AGNES_VENDOR = "AGNES"
TTL_S = 60.0
MAX_EXPANSIONS = 6

_cache: dict[str, Any] = {"at": 0.0, "value": None}


@dataclass(frozen=True)
class Term:
    name: str
    definition: str
    synonyms: tuple[str, ...]

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.synonyms)


def _glossary(model: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    out: list[Mapping[str, Any]] = []
    for extension in model.get("custom_extensions") or []:
        if not isinstance(extension, Mapping) or extension.get("vendor_name") != AGNES_VENDOR:
            continue
        data = extension.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                continue
        if isinstance(data, Mapping):
            out.extend(item for item in data.get("glossary") or [] if isinstance(item, Mapping))
    return out


def terms_from_models(models: Iterable[Mapping[str, Any]]) -> list[Term]:
    definitions: dict[str, str] = {}
    synonyms: dict[str, list[str]] = {}
    for entry in models:
        model = entry.get("model") if isinstance(entry.get("model"), Mapping) else entry
        if not isinstance(model, Mapping):
            continue
        for dataset in model.get("datasets") or []:
            if not isinstance(dataset, Mapping) or not str(dataset.get("source") or "").startswith(NODE_TYPE_SOURCE):
                continue
            name = str(dataset.get("name") or "")
            if name:
                definitions.setdefault(name, str(dataset.get("description") or ""))
                synonyms.setdefault(name, [])
        for item in _glossary(model):
            name = str(item.get("term") or "")
            if not name:
                continue
            if not definitions.get(name):
                definitions[name] = str(item.get("definition") or "")
            known = synonyms.setdefault(name, [])
            known.extend(str(s) for s in item.get("see_also") or [] if str(s) and str(s) not in known)
    return [Term(name, definitions.get(name, ""), tuple(synonyms.get(name, ()))) for name in definitions]


def _load_models() -> list[dict[str, Any]]:
    from src.repositories import semantic_model_repo
    from src.repositories.graph_resolution_pg import ontology_models_from_rows
    from src.semantic.effective import effective_rows

    return ontology_models_from_rows(effective_rows(semantic_model_repo().list_all()))


def load_terms() -> list[Term]:
    now = time.monotonic()
    cached = _cache["value"]
    if cached is not None and now - _cache["at"] < TTL_S:
        return cached
    value = terms_from_models(_load_models())
    _cache.update(at=now, value=value)
    return value


def clear_cache() -> None:
    _cache.update(at=0.0, value=None)


def _contains(tokens: Sequence[str], name: Sequence[str]) -> bool:
    width = len(name)
    return any(list(tokens[i : i + width]) == list(name) for i in range(len(tokens) - width + 1))


def expansions(query: str, terms: Iterable[Term]) -> list[str]:
    tokens = words(query)
    if not tokens:
        return []
    present = set(tokens)
    out: list[str] = []
    for term in terms:
        names = [n for n in (words(name) for name in term.names) if n]
        if len(names) < 2 or not any(_contains(tokens, n) for n in names):
            continue
        for name in names:
            phrase = " ".join(name)
            if not set(name) <= present and phrase not in out:
                out.append(phrase)
    return out[:MAX_EXPANSIONS]


def active_expansions(query: str) -> list[str]:
    from app.switches import switch_value

    if not switch_value(SWITCH):
        return []
    try:
        return expansions(query, load_terms())
    except Exception:
        logger.warning("ontology query map: terms unavailable, searching without them", exc_info=True)
        return []
