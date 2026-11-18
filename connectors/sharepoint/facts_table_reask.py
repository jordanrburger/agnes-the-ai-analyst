"""Which table parts of a reply to ask about again, and how many times a run may.

A table part, or a document whose tables fit in one part, is asked about once
more when its reply ties under half the rows of the tables that can state a
fact. A table can state a fact when its header names, by the ontology's own
type names, the source and target entity types of a relationship type, or an
entity type and one of that type's attributes. A row is tied when one kept
fact names two of its cells, as :func:`connectors.sharepoint.facts_coverage.coverage_manifest`
measures it, so an entity with its attribute value ties its row just as an
edge between two entities does.

Re-asks are bounded per document and per run by :class:`ReaskBudget`, and
every call still draws on the run's own spend cap.

This module imports nothing but :mod:`connectors.sharepoint.facts_coverage`,
so the read-only coverage replay can bundle it and price the re-ask rate on a
real corpus before the switch is turned on.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from connectors.sharepoint.facts_coverage import coverage_manifest, segment, slugify

SWITCH = "extraction_facts_table_reask"
MIN_TIED_SHARE = 0.5
MIN_ROWS = 2
DEFAULT_MAX_PER_DOCUMENT = 2
DEFAULT_MAX_PER_RUN = 200
NODE_TYPE_SOURCE = "ontology_node_type:"
REASK_NOTE = (
    "\n\nYour earlier reply stated facts from {tied} of the {rows} rows of the tables above that state facts. "
    "Every row of each table is data: read each row and emit the NODES and EDGES it states, each quoting the "
    "row or its cell verbatim. Emit the NODES and EDGES streams now."
)


@dataclass(frozen=True)
class TableShape:
    attrs: Mapping[str, frozenset[str]]
    pairs: frozenset[tuple[str, str]]


@dataclass(frozen=True)
class Shortfall:
    rows: int
    tied: int

    def note(self) -> str:
        return REASK_NOTE.format(rows=self.rows, tied=self.tied)


@dataclass
class ReaskBudget:
    max_per_document: int = DEFAULT_MAX_PER_DOCUMENT
    max_per_run: int = DEFAULT_MAX_PER_RUN
    used: int = 0
    capped: int = 0
    per_document: dict[str, int] = field(default_factory=dict)
    lock: Any = field(default_factory=threading.Lock, repr=False, compare=False)

    def take(self, document: str) -> bool:
        with self.lock:
            taken = self.per_document.get(document, 0)
            if taken >= self.max_per_document or self.used >= self.max_per_run:
                self.capped += 1
                return False
            self.per_document[document] = taken + 1
            self.used += 1
            return True


@dataclass(frozen=True)
class TableReask:
    shape: TableShape
    budget: ReaskBudget

    def eligible(self, text: str) -> bool:
        return bool(eligible_tables(text, self.shape))

    def shortfall(
        self, text: str, nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]]
    ) -> Shortfall | None:
        return shortfall(text, nodes, edges, self.shape)


def _type_slug(name: Any) -> str:
    return slugify(str(name or ""))


def table_shape(models: Sequence[Mapping[str, Any]]) -> TableShape:
    attrs: dict[str, set[str]] = {}
    pairs: set[tuple[str, str]] = set()
    for entry in models:
        model = entry.get("model") or {}
        for dataset in model.get("datasets") or []:
            if not isinstance(dataset, Mapping) or not str(dataset.get("source") or "").startswith(NODE_TYPE_SOURCE):
                continue
            names = attrs.setdefault(_type_slug(dataset.get("name")), set())
            names.update(
                _type_slug(f.get("name"))
                for f in dataset.get("fields") or []
                if isinstance(f, Mapping) and f.get("name")
            )
        for rel in model.get("relationships") or []:
            if not isinstance(rel, Mapping) or not rel.get("from") or not rel.get("to"):
                continue
            source, target = _type_slug(rel["from"]), _type_slug(rel["to"])
            attrs.setdefault(source, set())
            attrs.setdefault(target, set())
            pairs.add((source, target))
    return TableShape({name: frozenset(values) for name, values in attrs.items()}, frozenset(pairs))


def _entity_column(header: str, shape: TableShape) -> str | None:
    for name in sorted(shape.attrs, key=len, reverse=True):
        if header in (name, name + "s", name + "es") or header.startswith(name + "-") or header.endswith("-" + name):
            return name
    return None


def _attribute_column(header: str, attrs: frozenset[str]) -> bool:
    return any(header == a or a.startswith(header + "-") or header.startswith(a + "-") for a in attrs)


def table_states_facts(cells: Sequence[str], shape: TableShape) -> bool:
    headers = [slugify(cell) for cell in cells]
    entities = {index: _entity_column(header, shape) for index, header in enumerate(headers) if header != "x"}
    typed = {index: name for index, name in entities.items() if name}
    for index, name in typed.items():
        for other, header in enumerate(headers):
            if other == index or header == "x":
                continue
            target = typed.get(other)
            if target is not None and ((name, target) in shape.pairs or (target, name) in shape.pairs):
                return True
            if target is None and _attribute_column(header, shape.attrs.get(name, frozenset())):
                return True
    return False


def eligible_tables(text: str, shape: TableShape) -> frozenset[int]:
    return frozenset(
        int(unit.table or 0)
        for unit in segment(text)
        if unit.kind == "header" and table_states_facts(unit.cells, shape)
    )


def shortfall(
    text: str, nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]], shape: TableShape
) -> Shortfall | None:
    tables = eligible_tables(text, shape)
    if not tables:
        return None
    manifest = coverage_manifest(text, nodes, edges)
    measured = [table for table in manifest["tables"] if int(table["table"]) in tables]
    rows = sum(int(table["rows"]) for table in measured)
    tied = sum(int(table["rows_tied"]) for table in measured)
    if rows < MIN_ROWS or tied >= rows * MIN_TIED_SHARE:
        return None
    return Shortfall(rows=rows, tied=tied)
