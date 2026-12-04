from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from src.search.words import words

logger = logging.getLogger(__name__)

SWITCH = "ontology_query_map"
NODE_TYPE_SOURCE = "ontology_node_type:"
AGNES_VENDOR = "AGNES"
TTL_S = 10.0
MAX_EXPANSIONS = 8

_cache: dict[str, Any] = {"at": 0.0, "value": None}

T = TypeVar("T")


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
        glossary = data.get("glossary") if isinstance(data, Mapping) else None
        if isinstance(glossary, list):
            out.extend(item for item in glossary if isinstance(item, Mapping))
    return out


def terms_from_models(models: Iterable[Mapping[str, Any]]) -> list[Term]:
    definitions: dict[str, str] = {}
    synonyms: dict[str, list[str]] = {}
    for entry in models:
        model = entry.get("model") if isinstance(entry.get("model"), Mapping) else entry
        if not isinstance(model, Mapping):
            continue
        node_types: set[str] = set()
        for dataset in model.get("datasets") or []:
            if not isinstance(dataset, Mapping) or not str(dataset.get("source") or "").startswith(NODE_TYPE_SOURCE):
                continue
            name = str(dataset.get("name") or "")
            if name:
                node_types.add(name)
                definitions.setdefault(name, str(dataset.get("description") or ""))
                synonyms.setdefault(name, [])
        for item in _glossary(model):
            name = str(item.get("term") or "")
            if name not in node_types:
                continue
            if not definitions.get(name):
                definitions[name] = str(item.get("definition") or "")
            known = synonyms[name]
            see_also = item.get("see_also")
            for synonym in see_also if isinstance(see_also, list) else []:
                if str(synonym) and str(synonym) not in known:
                    known.append(str(synonym))
    return [Term(name, definitions.get(name, ""), tuple(synonyms.get(name, ()))) for name in definitions]


def _has_ontology(row: Mapping[str, Any]) -> bool:
    document = row.get("document_json")
    if isinstance(document, str):
        try:
            document = json.loads(document)
        except ValueError:
            return False
    models = document.get("semantic_model") if isinstance(document, Mapping) else None
    return any(
        str(dataset.get("source") or "").startswith(NODE_TYPE_SOURCE)
        for model in models or []
        if isinstance(model, Mapping)
        for dataset in model.get("datasets") or []
        if isinstance(dataset, Mapping)
    )


def _ontology_state() -> tuple[list[dict[str, Any]], list[Term]]:
    now = time.monotonic()
    cached = _cache["value"]
    if cached is not None and now - _cache["at"] < TTL_S:
        return cached
    from src.repositories import semantic_model_repo
    from src.repositories.graph_resolution_pg import ontology_models_from_rows
    from src.semantic.effective import effective_rows

    rows = [row for row in effective_rows(semantic_model_repo().list_all()) if _has_ontology(row)]
    value = (rows, terms_from_models(ontology_models_from_rows(rows)))
    _cache.update(at=now, value=value)
    return value


def clear_cache() -> None:
    _cache.update(at=0.0, value=None)


def readable_terms(rows: Iterable[dict[str, Any]], principal: Any, conn: Any) -> list[Term]:
    from app.api.semantic_models import _can_read_model
    from src.repositories.graph_resolution_pg import ontology_models_from_rows

    return terms_from_models(ontology_models_from_rows(row for row in rows if _can_read_model(principal, row, conn)))


def _contains(tokens: Sequence[str], name: Sequence[str]) -> bool:
    width = len(name)
    return any(list(tokens[i : i + width]) == list(name) for i in range(len(tokens) - width + 1))


def _named(query: str, terms: Iterable[Term]) -> Iterator[list[list[str]]]:
    tokens = words(query)
    if not tokens:
        return
    for term in terms:
        names = [n for n in (words(name) for name in term.names) if n]
        if len(names) >= 2 and any(_contains(tokens, n) for n in names):
            yield names


def synonym_groups(query: str, terms: Iterable[Term]) -> list[list[list[str]]]:
    return list(_named(query, terms))


def expansions(query: str, terms: Iterable[Term]) -> list[str]:
    present = set(words(query))
    out: list[str] = []
    for names in _named(query, terms):
        for name in names:
            phrase = " ".join(name)
            if not set(name) <= present and phrase not in out:
                out.append(phrase)
    return out[:MAX_EXPANSIONS]


def _when_on(compute: Callable[[], T], off: T) -> T:
    from app.switches import switch_value

    if not switch_value(SWITCH):
        return off
    try:
        return compute()
    except Exception:
        logger.warning("ontology query map: terms unavailable, going on without them", exc_info=True)
        return off


def visible_terms(principal: Any, conn: Any) -> list[Term]:
    return _when_on(lambda: readable_terms(_ontology_state()[0], principal, conn), [])


def active_expansions(query: str, scope: Any) -> tuple[list[str], list[list[list[str]]]]:
    off: tuple[list[str], list[list[list[str]]]] = ([], [])

    def compute() -> tuple[list[str], list[list[list[str]]]]:
        rows, all_terms = _ontology_state()
        if not synonym_groups(query, all_terms):
            return off
        readable = readable_terms(rows, scope.principal, scope.conn)
        return expansions(query, readable), synonym_groups(query, readable)

    return _when_on(compute, off)


def other_names(mentions: Sequence[str], scope: Any) -> list[str]:
    wanted = [words(mention) for mention in mentions]

    def named(terms: Iterable[Term]) -> list[Term]:
        return [term for term in terms if any(words(name) in wanted for name in term.names)]

    def compute() -> list[str]:
        rows, all_terms = _ontology_state()
        if not named(all_terms):
            return []
        return [name for term in named(readable_terms(rows, scope.principal, scope.conn)) for name in term.names]

    return _when_on(compute, [])
