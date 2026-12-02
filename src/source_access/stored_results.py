from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from functools import lru_cache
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
    ) -> None:
        from src.source_access.modes import ModeResolver, _FixedModes, is_bigquery_row

        bigquery = [r for r in rows if is_bigquery_row(r)]
        self.resolver = resolver or (ModeResolver() if bigquery else _FixedModes(set()))
        self.active = any(self.resolver.is_protected(r) for r in bigquery)
        self._targets = (
            RegistryTargets.from_rows(bigquery, resolver=self.resolver, default_project=default_project)
            if self.active
            else None
        )

    def withholds(self, record: Any, *, bigquery_sourced: bool = True) -> bool:
        if not self.active:
            return False
        refs = parse_record(record)
        if refs is None or self._targets is None:
            return bigquery_sourced
        return bool(self._targets.passthrough_labels(refs))

    def materialized_input_withheld(self, row: Mapping[str, Any]) -> bool:
        if not self.active or not _is_materialized_bigquery(row):
            return False
        if self.resolver.is_protected(row):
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


class _UnreadableRecord:
    def __repr__(self) -> str:
        return "UNREADABLE_RECORD"


UNREADABLE_RECORD: Any = _UnreadableRecord()


def materialized_record(table_id: str) -> Any:
    if not _use_pg():
        return None
    from src.repositories import materialized_result_bases_repo

    try:
        found = materialized_result_bases_repo().get(table_id)
    except Exception:
        logger.exception("stored service results: record of %s unreadable", table_id)
        return UNREADABLE_RECORD
    return (found or {}).get("source_bases")


def _record_union(previous: Any, new: Any) -> list[list[str | None]] | None:
    old_refs = parse_record(previous)
    new_refs = parse_record(new)
    if old_refs is None or new_refs is None:
        return None
    return _sorted_record([*old_refs, *new_refs])


class MaterializedLineage:
    def __init__(self, table_id: str) -> None:
        self.table_id = table_id

    def before_publish(self, source_bases: Any) -> None:
        if not _use_pg():
            return
        from src.repositories import materialized_result_bases_repo

        repo = materialized_result_bases_repo()
        previous = (repo.get(self.table_id) or {}).get("source_bases")
        repo.put(self.table_id, _record_union(previous, source_bases))

    def after_publish(self, source_bases: Any) -> None:
        if not _use_pg():
            return
        from src.repositories import materialized_result_bases_repo

        try:
            materialized_result_bases_repo().put(
                self.table_id, source_bases if parse_record(source_bases) is not None else None
            )
        except Exception:
            logger.exception(
                "stored service results: could not narrow the record of %s; the one written before publish stays",
                self.table_id,
            )


MATERIALIZED_FROM_PASSTHROUGH = "passthrough"
MATERIALIZED_LINEAGE_UNKNOWN = "withheld"
MATERIALIZED_RECORD_UNREADABLE = "unreadable"


def materialized_verdict(row: Mapping[str, Any] | None, *, resolver: Any = None) -> str | None:
    from src.source_access.modes import ModeResolver
    from src.source_access.refusals import is_materialized_bigquery

    if not is_materialized_bigquery(dict(row) if row else None):
        return None
    gate = (resolver or ModeResolver()).snapshot.stored_gate()
    if not gate.active:
        return None
    if gate.resolver.is_protected(row):
        return MATERIALIZED_FROM_PASSTHROUGH
    record = materialized_record(str((row or {}).get("id") or ""))
    if record is UNREADABLE_RECORD:
        return MATERIALIZED_RECORD_UNREADABLE
    refs = parse_record(record)
    if refs is None or gate._targets is None:
        if _query_names_passthrough(row, gate):
            return MATERIALIZED_FROM_PASSTHROUGH
        return MATERIALIZED_LINEAGE_UNKNOWN
    return MATERIALIZED_FROM_PASSTHROUGH if gate._targets.passthrough_labels(refs) else None


@lru_cache(maxsize=64)
def _source_query_references(sql: str, job_project: str | None) -> tuple[NamedReference, ...] | None:
    from src.source_access.bq_references import UnparseableStatement, named_references

    try:
        return named_references(sql, job_project=job_project)
    except UnparseableStatement:
        return None


def _query_names_passthrough(row: Mapping[str, Any] | None, gate: StoredResultGate) -> bool:
    sql = (row or {}).get("source_query")
    if not isinstance(sql, str) or not sql.strip() or gate._targets is None:
        return False
    refs = _source_query_references(sql, getattr(gate.resolver, "default_project", None))
    return refs is not None and bool(gate._targets.passthrough_labels(refs))


def materialized_withheld(row: Mapping[str, Any] | None, *, resolver: Any = None) -> bool:
    return materialized_verdict(row, resolver=resolver) is not None


def distribution_withheld_ids(rows: Iterable[Mapping[str, Any]]) -> set[str] | None:
    from src.source_access.modes import ModeResolver, is_bigquery_row
    from src.source_access.refusals import EnforcementUnresolvable

    bigquery = [r for r in rows if is_bigquery_row(r)]
    if not bigquery:
        return set()
    try:
        resolver = ModeResolver()
    except EnforcementUnresolvable:
        return None
    withheld: set[str] = set()
    for row in bigquery:
        if resolver.is_protected(row):
            withheld.add(str(row.get("id")))
            continue
        verdict = materialized_verdict(row, resolver=resolver)
        if verdict == MATERIALIZED_RECORD_UNREADABLE:
            return None
        if verdict is not None:
            withheld.add(str(row.get("id")))
    return withheld


def materialized_hint(table_id: str | None) -> str:
    if table_id and _use_pg() and parse_record(materialized_record(table_id)) is None:
        return STORED_MATERIALIZED_HINT
    return STORED_RESULT_FINAL_HINT
