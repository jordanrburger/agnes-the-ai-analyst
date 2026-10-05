from __future__ import annotations

import logging
import weakref
from collections.abc import Iterable, Mapping
from typing import Any

from src.source_access.bq_references import NamedReference, RegistryTargets, SourceBases

logger = logging.getLogger(__name__)

STORED_RESULT_HINT = (
    "This result was computed under the service account, and Agnes has no record of which BigQuery tables it was "
    "built from, so it is not served while some BigQuery tables read as each person. Refresh it, or read the "
    "tables live with `agnes query`."
)

STORED_RESULT_FINAL_HINT = (
    "This result was computed under the service account from BigQuery tables that now read as each person (or "
    "from a materialized table Agnes cannot trace back to its BigQuery tables), so it is not served, and a refresh "
    "under the service account cannot rebuild it. Read the tables live with `agnes query` under your own account."
)

STORED_MATERIALIZED_HINT = (
    "This materialized table was computed under the service account, and Agnes has no record of which BigQuery "
    "tables it was built from, so it is not served while some BigQuery tables read as each person. It is served "
    "again after its next successful materialize."
)

_GATES: weakref.WeakKeyDictionary[Any, StoredResultGate] = weakref.WeakKeyDictionary()


def parse_record(record: Any) -> list[NamedReference] | None:
    if not isinstance(record, list):
        return None
    refs: list[NamedReference] = []
    for entry in record:
        if not (isinstance(entry, (list, tuple)) and len(entry) == 3):
            return None
        project, dataset, table = entry
        if not isinstance(table, str) or not table:
            return None
        if not all(part is None or isinstance(part, str) for part in (project, dataset)):
            return None
        refs.append((project or None, dataset or None, table))
    return refs


class StoredResultGate:
    def __init__(
        self,
        rows: Iterable[Mapping[str, Any]],
        *,
        resolver: Any = None,
        default_project: str | None = None,
        unreadable: bool = False,
    ) -> None:
        from src.source_access.modes import ModeResolver, is_bigquery_row

        self.resolver = resolver or ModeResolver()
        bigquery = [r for r in rows if is_bigquery_row(r)]
        self._unreadable = unreadable
        self.active = unreadable or any(self.resolver.is_passthrough(r) for r in bigquery)
        self._targets = (
            RegistryTargets.from_rows(bigquery, resolver=self.resolver, default_project=default_project)
            if self.active and not unreadable
            else None
        )

    @classmethod
    def load(cls, *, resolver: Any = None, rows: Iterable[Mapping[str, Any]] | None = None) -> StoredResultGate:
        from src.source_access.modes import default_data_project

        if rows is None:
            from src.repositories import table_registry_repo

            try:
                rows = list(table_registry_repo().list_by_source("bigquery"))
            except Exception:
                logger.exception("stored service results: registry unreadable; withholding BigQuery results")
                return cls([], resolver=resolver, unreadable=True)
        return cls(rows, resolver=resolver, default_project=default_data_project())

    @classmethod
    def for_resolver(cls, resolver: Any) -> StoredResultGate:
        if resolver is None:
            return cls.load()
        gate = _GATES.get(resolver)
        if gate is None:
            gate = cls.load(resolver=resolver)
            _GATES[resolver] = gate
        return gate

    def withholds(self, record: Any, *, bigquery_sourced: bool = True) -> bool:
        if not self.active:
            return False
        refs = parse_record(record)
        if self._unreadable or refs is None or self._targets is None:
            return bigquery_sourced
        return bool(self._targets.passthrough_labels(refs))

    def materialized_input_withheld(self, row: Mapping[str, Any]) -> bool:
        if not self.active or not _is_materialized_bigquery(row):
            return False
        if self.resolver.is_passthrough(row):
            return True
        return self.withholds(materialized_record(str(row.get("id") or "")))


def _is_materialized_bigquery(row: Mapping[str, Any] | None) -> bool:
    from src.source_access.refusals import is_materialized_bigquery

    return is_materialized_bigquery(dict(row) if row else None)


def _sorted_record(refs: Iterable[NamedReference]) -> list[list[str | None]]:
    return [list(ref) for ref in sorted(set(refs), key=lambda ref: tuple(part or "" for part in ref))]


def result_record(collected: SourceBases, rows: Iterable[Mapping[str, Any]]) -> list[list[str | None]] | None:
    from src.source_access.modes import is_bigquery_row

    bigquery = [r for r in rows if is_bigquery_row(r)]
    materialized = [r for r in bigquery if _is_materialized_bigquery(r)]
    refs: list[NamedReference] = []
    if collected.seen or len(materialized) < len(bigquery):
        own = parse_record(collected.record())
        if own is None:
            return None
        refs.extend(own)
    for row in materialized:
        inherited = parse_record(materialized_record(str(row.get("id") or "")))
        if inherited is None:
            return None
        refs.extend(inherited)
    return _sorted_record(refs)


def stored_result_hint(record: Any, rows: Iterable[Mapping[str, Any]]) -> str:
    if parse_record(record) is not None:
        return STORED_RESULT_FINAL_HINT
    for row in rows:
        if _is_materialized_bigquery(row) and parse_record(materialized_record(str(row.get("id") or ""))) is None:
            return STORED_RESULT_FINAL_HINT
    return STORED_RESULT_HINT


def _use_pg() -> bool:
    from src.repositories import use_pg

    return bool(use_pg())


def materialized_record(table_id: str) -> Any:
    if not _use_pg():
        return None
    from src.repositories import materialized_result_bases_repo

    try:
        found = materialized_result_bases_repo().get(table_id)
    except Exception:
        logger.exception("stored service results: record of %s unreadable", table_id)
        return None
    return (found or {}).get("source_bases")


def forget_materialized(table_id: str) -> None:
    if not _use_pg():
        return
    from src.repositories import materialized_result_bases_repo

    try:
        materialized_result_bases_repo().delete(table_id)
    except Exception:
        logger.exception("stored service results: could not clear the record of %s", table_id)


def record_materialized(table_id: str, source_bases: Any) -> None:
    if not _use_pg():
        return
    from src.repositories import materialized_result_bases_repo

    try:
        valid = parse_record(source_bases) is not None
        materialized_result_bases_repo().put(table_id, source_bases if valid else None)
    except Exception:
        logger.exception("stored service results: could not record the tables of %s", table_id)


def materialized_withheld(row: Mapping[str, Any] | None, *, resolver: Any = None) -> bool:
    from src.source_access.refusals import is_materialized_bigquery

    if not is_materialized_bigquery(dict(row) if row else None):
        return False
    gate = StoredResultGate.for_resolver(resolver)
    if not gate.active:
        return False
    if gate.resolver.is_passthrough(row):
        return True
    return gate.withholds(materialized_record(str((row or {}).get("id") or "")))


def materialized_hint(table_id: str | None) -> str:
    if table_id and _use_pg() and parse_record(materialized_record(table_id)) is None:
        return STORED_MATERIALIZED_HINT
    return STORED_RESULT_FINAL_HINT
