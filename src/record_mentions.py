from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from src.organisation_list import ORGANISATION, OrganisationIndex
from src.source_anchors import RecordEdge

MENTIONS = "mentions"
MIN_DISTINCTIVE_LENGTH = 5
_DISTINCTIVE = re.compile(r"[_\d\s]")
_TABLE_COLUMN_END = r"\.[a-z_]\w*(?![\w\-]|\.\w)"


def is_distinctive(name: str) -> bool:
    return len(name) >= MIN_DISTINCTIVE_LENGTH and bool(_DISTINCTIVE.search(name))


def _text_pattern(name: str, *, table: bool) -> re.Pattern[str]:
    escaped = re.escape(name)
    if is_distinctive(name):
        return re.compile(rf"(?<![\w.\-]){escaped}(?![\w\-])")
    forms = [f"`{escaped}`"]
    if table:
        forms.append(f"{escaped}{_TABLE_COLUMN_END}")
    return re.compile(rf"(?<![\w.\-/])(?:{'|'.join(forms)})")


@dataclass
class MentionIndex:
    tables: dict[str, set[str]] = field(default_factory=dict)
    metrics: dict[str, set[str]] = field(default_factory=dict)
    organisations: OrganisationIndex | None = None
    linkable_organisations: frozenset[str] = frozenset()
    ambiguous: dict[tuple[str, ...], set[str]] = field(default_factory=dict)
    _patterns: dict[tuple[str, str], re.Pattern[str]] = field(default_factory=dict)

    def add_table(self, name: str | None, table_id: str) -> None:
        if name:
            self.tables.setdefault(name, set()).add(table_id)

    def add_metric(self, name: str | None, metric_id: str) -> None:
        if name:
            self.metrics.setdefault(name, set()).add(metric_id)

    def _found(self, kind: str, name: str, text: str) -> bool:
        if name not in text:
            return False
        key = (kind, name)
        pattern = self._patterns.get(key)
        if pattern is None:
            pattern = self._patterns[key] = _text_pattern(name, table=kind == "table")
        return pattern.search(text) is not None

    def _organisation_edges(self, found: tuple[set[str], set[tuple[str, ...]]], source: str) -> set[RecordEdge]:
        linked, ambiguous = found
        for core in ambiguous:
            self.ambiguous.setdefault(core, set()).add(source)
        return {
            RecordEdge(MENTIONS, ORGANISATION, row_id) for row_id in linked if row_id in self.linkable_organisations
        }

    def in_text(self, text: str, source: str = "") -> set[RecordEdge]:
        edges = {
            RecordEdge(MENTIONS, "table", table_id)
            for name, ids in self.tables.items()
            if self._found("table", name, text)
            for table_id in ids
        }
        edges |= {
            RecordEdge(MENTIONS, "metric", metric_id)
            for name, ids in self.metrics.items()
            if self._found("metric", name, text)
            for metric_id in ids
        }
        if self.organisations is not None:
            edges |= self._organisation_edges(self.organisations.in_text(text), source)
        return edges

    def in_entities(self, entities: Iterable[object], source: str = "") -> set[RecordEdge]:
        edges: set[RecordEdge] = set()
        entities = list(entities)
        if self.organisations is not None:
            edges |= self._organisation_edges(self.organisations.in_entities(entities), source)
        for entity in entities:
            name = str(entity or "").strip()
            table = name.split(".", 1)[0] if "." in name else name
            edges |= {RecordEdge(MENTIONS, "table", table_id) for table_id in self.tables.get(table, ())}
            edges |= {RecordEdge(MENTIONS, "metric", metric_id) for metric_id in self.metrics.get(name, ())}
        return edges
