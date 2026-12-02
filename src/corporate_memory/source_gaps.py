from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from src.semantic.addresses import glossary_entries

logger = logging.getLogger(__name__)

SOURCE_GAP = "source_gap"
GAP_FIX = "fix"
GAP_KNOWLEDGE = "knowledge"
GAP_KINDS = (GAP_FIX, GAP_KNOWLEDGE)
DEFINITIONS_UNREADABLE = "agreed definitions could not be read"
VALID_MODEL = "valid"
_NOISE = re.compile(r"[`'\"\[\]()]")
_SPACING = re.compile(r"[\s_]+")
_KIND_SUFFIXES = (" table", " column", " field", " metric", " dataset", " glossary term", " term")


def normalise_name(value: Any) -> str:
    return _SPACING.sub(" ", _NOISE.sub("", str(value or "")).casefold()).strip()


def _singular(name: str) -> str:
    return name[:-1] if name.endswith("s") and not name.endswith(("ss", "us", "is")) else name


@dataclass(frozen=True)
class SemanticCoverage:
    names: frozenset[str] = frozenset()
    unmodelled_tables: frozenset[str] = frozenset()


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


def _table_forms(row: Mapping) -> set[str]:
    return {_singular(normalise_name(row.get(key))) for key in ("id", "name")} - {""}


def unmodelled_tables(rows: Iterable[Mapping], names: frozenset[str]) -> frozenset[str]:
    tables: set[str] = set()
    for row in rows:
        tables |= _table_forms(row) - names
    return frozenset(tables)


def coverage_from(
    model_rows: Iterable[Mapping], covered_tables: Iterable[Mapping], uncovered_tables: Iterable[Mapping]
) -> SemanticCoverage:
    declared = semantic_layer_names(model_rows)
    names = set(declared)
    for row in covered_tables:
        names |= _table_forms(row)
    return SemanticCoverage(frozenset(names), unmodelled_tables(uncovered_tables, declared))


def load_semantic_coverage() -> SemanticCoverage:
    from src.repositories import semantic_model_repo, table_registry_repo
    from src.semantic_coverage import tables_without_semantic_coverage

    try:
        uncovered = tables_without_semantic_coverage()
        uncovered_ids = {row["id"] for row in uncovered}
        covered = [row for row in table_registry_repo().list_all() if row["id"] not in uncovered_ids]
        return coverage_from(semantic_model_repo().list_all(), covered, uncovered)
    except Exception:
        logger.exception("memory-improvement: semantic models unreadable; no source gap is held for them")
        return SemanticCoverage()


def _unqualified_variants(entity: Any) -> set[str]:
    name = normalise_name(entity)
    variants = {name}
    for suffix in _KIND_SUFFIXES:
        if name.endswith(suffix):
            variants.add(name[: -len(suffix)].strip())
    variants.update(v.rsplit("/", 1)[-1] for v in list(variants) if "/" in v)
    return variants


def _term_variants(entity: Any) -> set[str]:
    return {_singular(v) for v in _unqualified_variants(entity)} - {""}


def _variants(entity: Any) -> set[str]:
    variants = _unqualified_variants(entity)
    variants.update(v.split(".", 1)[0] for v in list(variants) if "." in v)
    return {_singular(v) for v in variants} - {""}


def belongs_to_semantic_layer(signal: Mapping, coverage: SemanticCoverage) -> bool:
    if signal.get("signal_kind") != SOURCE_GAP or not coverage.names:
        return False
    named = [_variants(entity) for entity in signal.get("entities") or []]
    if any(variants & coverage.unmodelled_tables for variants in named):
        return False
    return any(variants & coverage.names for variants in named)


def defined_term_guard_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value("memory_defined_term_guard"))


@dataclass(frozen=True, order=True)
class AgreedTerm:
    kind: str
    name: str
    key: str


METRIC_TERM = "metric"
GLOSSARY_TERM = "glossary term"


def _add(index: dict[str, set[AgreedTerm]], names: Iterable[str], term: AgreedTerm) -> None:
    for name in names:
        if name:
            index.setdefault(name, set()).add(term)


def _model_terms(row: Mapping, catalog: Mapping[str, str]) -> Iterable[tuple[str, AgreedTerm]]:
    from src.semantic.projection import projected_metric_id

    document = row.get("document_json")
    if row.get("status") != VALID_MODEL or not isinstance(document, Mapping):
        return
    for model in document.get("semantic_model") or []:
        if not isinstance(model, Mapping):
            continue
        for metric in (m for m in model.get("metrics") or [] if isinstance(m, Mapping)):
            name = str(metric.get("name") or "").strip()
            key = projected_metric_id(str(row.get("source") or ""), row.get("source_ref"), dict(model), name)
            yield _singular(normalise_name(name)), AgreedTerm(METRIC_TERM, catalog.get(key) or name, key)
        for entry in glossary_entries(dict(model)):
            term = str(entry.get("term") or "").strip()
            key = f"{row.get('id')}#glossary:{term}"
            yield _singular(normalise_name(term)), AgreedTerm(GLOSSARY_TERM, term, key)


def defined_term_index(
    model_rows: Iterable[Mapping], metric_rows: Iterable[Mapping]
) -> dict[str, frozenset[AgreedTerm]]:
    metric_rows = list(metric_rows)
    catalog = {
        str(row.get("id")): str(row.get("display_name") or row.get("name") or row.get("id") or "").strip()
        for row in metric_rows
    }
    index: dict[str, set[AgreedTerm]] = {}
    for row in model_rows:
        for name, term in _model_terms(row, catalog):
            _add(index, [name], term)
    for row in metric_rows:
        term = AgreedTerm(METRIC_TERM, catalog[str(row.get("id"))], str(row.get("id")))
        for key in ("id", "name", "display_name"):
            _add(index, _term_variants(row.get(key)), term)
    return {name: frozenset(terms) for name, terms in index.items()}


def defined_term_names(model_rows: Iterable[Mapping], metric_rows: Iterable[Mapping]) -> frozenset[str]:
    return frozenset(defined_term_index(model_rows, metric_rows))


def read_defined_term_index() -> dict[str, frozenset[AgreedTerm]] | None:
    from src.repositories import metric_repo, semantic_model_repo

    try:
        return defined_term_index(semantic_model_repo().list_all(), metric_repo().list())
    except Exception:
        logger.exception("memory-improvement: agreed definitions unreadable; every lesson this run waits for a person")
        return None


def load_defined_terms() -> frozenset[str] | None:
    if not defined_term_guard_on():
        return frozenset()
    index = read_defined_term_index()
    return None if index is None else frozenset(index)


def defined_terms_named(entities: Iterable[Any], terms: frozenset[str]) -> list[str]:
    return sorted({str(entity).strip() for entity in entities if _term_variants(entity) & terms})


def agreed_terms_matched(entity: Any, index: Mapping[str, frozenset[AgreedTerm]]) -> list[AgreedTerm]:
    return sorted({term for name in _term_variants(entity) for term in index.get(name, ())})


def gap_kind(payload: Mapping[str, Any]) -> str:
    from src.corporate_memory.improvement_prompt import STATEMENT_FINDING

    kind = payload.get("gap_kind")
    if kind in GAP_KINDS:
        return str(kind)
    return GAP_FIX if payload.get("statement_kind") == STATEMENT_FINDING else GAP_KNOWLEDGE
