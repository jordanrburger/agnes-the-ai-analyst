from __future__ import annotations

import contextlib
import fnmatch
import hashlib
import logging
import re
import threading
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from src.source_access.refusals import SourceAccessRefusal

logger = logging.getLogger(__name__)

INCOMPLETE_REFERENCE_COUNT = 50

UNVERIFIED_HINT = (
    "BigQuery did not give Agnes a complete list of the tables this statement reads (for example, it reads more "
    f"than {INCOMPLETE_REFERENCE_COUNT - 1} tables), so Agnes does not run it under the service identity while "
    "some BigQuery tables read as each person. Rewrite it as a single SELECT over fewer registered tables."
)

UNREPORTED_HINT = (
    "BigQuery reported no tables for this statement, or for a view it reads, so Agnes does not run it under the "
    "service identity while some BigQuery tables read as each person. If it reads a view over a view in a linked "
    "dataset, BigQuery does not report that view's source tables: an admin can make the view read its source "
    "tables directly, or have the share expose the table rather than a view."
)

_UNREPORTED = "no tables reported"
_INCOMPLETE = "incomplete table list"

UNPARSED_HINT = (
    "Agnes could not read which tables this statement names, so it does not run it under the service identity "
    "while some BigQuery tables read as each person. Rewrite it as a single standard-SQL SELECT."
)

DRY_RUN_FAILED_HINT = (
    "BigQuery could not check this statement, so Agnes does not run it under the service identity while some "
    "BigQuery tables read as each person. Fix the statement and retry."
)

SERVICE_ACCOUNT_FORBIDDEN_HINT = (
    "Agnes's service account is not allowed to read a table this statement references in BigQuery. An admin has to "
    "grant the service account read access to that table, or switch the table to read as each person (passthrough)."
)

SERVICE_ACCOUNT_JOB_FORBIDDEN_HINT = (
    "Agnes's service account is not allowed to run the BigQuery check for this statement in its billing project. An "
    "admin has to grant the service account permission to run jobs there (bigquery.jobs.create)."
)

SERVICE_ACCOUNT_REFUSED_HINT = (
    "BigQuery refused Agnes's service account for this statement. An admin can find BigQuery's reason in the "
    "Agnes server log."
)

_JOB_CREATE_DENIED = re.compile(
    r"bigquery\.jobs\.create\b|\bcreat\w*\s+(a\s+)?(query\s+)?jobs?\b",
    re.IGNORECASE,
)

_TABLE_READ_DENIED = re.compile(
    r"access denied:\s*(table|dataset|view)\b"
    r"|permission to query table"
    r"|bigquery\.(tables\.getdata|tables\.get|datasets\.get)\b",
    re.IGNORECASE,
)

INFORMATION_SCHEMA_HINT = (
    "BigQuery's INFORMATION_SCHEMA views and dataset metadata tables (__TABLES__, __TABLES_SUMMARY__) show other "
    "people's statements and metadata, so Agnes does not read them under the service identity while some BigQuery "
    "tables read as each person."
)

MAX_STATEMENT_BYTES = 256 * 1024

TOO_LARGE_HINT = (
    f"This statement is larger than {MAX_STATEMENT_BYTES // 1024} KiB, too large for Agnes to verify which tables it "
    "reads, so Agnes does not run it under the service identity while some BigQuery tables read as each person. "
    "Split it into smaller statements."
)

PASSTHROUGH_REFERENCE_HINT = (
    "This statement reads a BigQuery table that reads as each person (passthrough) under a name Agnes did not "
    "route to your own credential. Reference it by its registered name in a statement of its own."
)

Reference = tuple[str, str, str]
NamedReference = tuple[str | None, str | None, str]

_WILDCARD = re.compile(r"[*?\[]")
_LEGACY_SQL_PREFIX = re.compile(r"#\s*legacysql", re.IGNORECASE)
_SYNTHESIZED = re.compile(r"__tmp", re.IGNORECASE)
_DATASET_METADATA_TABLES = frozenset({"__TABLES__", "__TABLES_SUMMARY__"})

_DRY_RUNS: ContextVar[dict[str, DryRun] | None] = ContextVar("service_bq_dry_runs", default=None)
_BASES: ContextVar[SourceBases | None] = ContextVar("service_bq_source_bases", default=None)

_OBJECT_TYPES: dict[Reference, str] = {}
_OBJECT_TYPES_VERSION: list[str] = [""]
_OBJECT_TYPES_LOCK = threading.Lock()

_UNSAFE_PATH_CHARACTERS = re.compile(r"[`\\\s]")
_UNSAFE_TABLE_CHARACTERS = re.compile(r"[`\\\t\n\r\f\v]")


class UnparseableStatement(ValueError):
    pass


class InformationSchemaReference(UnparseableStatement):
    pass


class StatementTooLarge(UnparseableStatement):
    pass


@dataclass(frozen=True)
class DryRun:
    bytes: int
    referenced: tuple[Reference, ...] | None
    statement_type: str | None


@dataclass(frozen=True)
class ReferenceVerdict:
    service: tuple[str, ...] = ()
    passthrough: tuple[str, ...] = ()
    unregistered: tuple[str, ...] = ()
    unverified: str | None = None
    unreported: tuple[str, ...] = ()

    def merged(self, other: ReferenceVerdict) -> ReferenceVerdict:
        return ReferenceVerdict(
            service=tuple(sorted(set(self.service) | set(other.service))),
            passthrough=tuple(sorted(set(self.passthrough) | set(other.passthrough))),
            unregistered=tuple(sorted(set(self.unregistered) | set(other.unregistered))),
            unverified=self.unverified or other.unverified,
            unreported=tuple(sorted(set(self.unreported) | set(other.unreported))),
        )


@dataclass(frozen=True)
class _Target:
    label: str
    project: str | None
    dataset: str
    table: str
    passthrough: bool


@dataclass
class SourceBases:
    references: set[NamedReference] = field(default_factory=set)
    statements: set[str] = field(default_factory=set)
    seen: bool = False
    complete: bool = True

    def record(self) -> list[list[str | None]] | None:
        if not (self.seen and self.complete):
            return None
        return [list(ref) for ref in sorted(self.references, key=lambda ref: tuple(part or "" for part in ref))]


def _reference_of(table: Any) -> Reference | None:
    project = getattr(table, "project", None)
    dataset = getattr(table, "dataset_id", None)
    table_id = getattr(table, "table_id", None)
    if not all(isinstance(v, str) and v for v in (project, dataset, table_id)):
        return None
    return (project, dataset, table_id)


def dry_run_of(job: Any) -> DryRun:
    raw = getattr(job, "referenced_tables", None)
    referenced: tuple[Reference, ...] | None = None
    if isinstance(raw, (list, tuple)):
        refs = [_reference_of(t) for t in raw]
        referenced = None if any(r is None for r in refs) else tuple(r for r in refs if r is not None)
    statement_type = getattr(job, "statement_type", None)
    total = getattr(job, "total_bytes_processed", None)
    return DryRun(
        bytes=int(total or 0) if isinstance(total, (int, float, str)) else 0,
        referenced=referenced,
        statement_type=statement_type if isinstance(statement_type, str) else None,
    )


def _is_service_access(bq: Any) -> bool:
    from connectors.bigquery.delegated import UserBqAccess

    return not isinstance(bq, UserBqAccess)


def service_dry_run(
    bq: Any,
    sql: str,
    *,
    labels: dict[str, str] | None = None,
    query_parameters: list | None = None,
) -> DryRun:
    from connectors.bigquery.access import dry_run_query_job

    job = dry_run_query_job(bq, sql, labels=labels, query_parameters=query_parameters)
    result = dry_run_of(job)
    if not _is_service_access(bq):
        return result
    memo = _DRY_RUNS.get()
    if memo is not None and not query_parameters:
        memo[sql] = result
    _note_source_bases(bq, sql, result)
    return result


@contextlib.contextmanager
def statement_scope() -> Iterator[None]:
    token = _DRY_RUNS.set({})
    try:
        yield
    finally:
        _DRY_RUNS.reset(token)


@contextlib.contextmanager
def collect_source_bases() -> Iterator[SourceBases]:
    collector = SourceBases()
    token = _BASES.set(collector)
    try:
        yield collector
    finally:
        _BASES.reset(token)


def _note_source_bases(bq: Any, sql: str, result: DryRun) -> None:
    collector = _BASES.get()
    if collector is None:
        return
    collector.seen = True
    collector.statements.add(sql)
    referenced = result.referenced
    if referenced is None or len(referenced) >= INCOMPLETE_REFERENCE_COUNT:
        collector.complete = False
    else:
        collector.references.update(referenced)
    try:
        billing = getattr(getattr(bq, "projects", None), "billing", None)
        collector.references.update(named_references(sql, job_project=str(billing or "") or None))
    except UnparseableStatement:
        collector.complete = False


def _record_service_statement(
    bq: Any, sql: str, *, labels: dict[str, str] | None, query_parameters: list | None
) -> None:
    collector = _BASES.get()
    if collector is None or sql in collector.statements:
        return
    try:
        service_dry_run(bq, sql, labels=labels, query_parameters=query_parameters)
    except Exception:
        logger.warning("service BigQuery statement: the dry run that records its tables failed", exc_info=True)
        collector.seen = True
        collector.complete = False


def _visible_cte_names(table: Any, scopes: dict[int, frozenset[str]]) -> frozenset[str]:
    chain: list[Any] = []
    node = table.parent
    while node is not None and id(node) not in scopes:
        chain.append(node)
        node = node.parent
    visible = scopes[id(node)] if node is not None else frozenset()
    for scope in reversed(chain):
        clause = scope.args.get("with_") if hasattr(scope, "args") else None
        if clause is not None:
            names = {str(cte.alias_or_name).lower() for cte in clause.expressions if cte.alias_or_name}
            if not names <= visible:
                visible = visible | names
        scopes[id(scope)] = visible
    return visible


_SERVICE_DIALECT: list[Any] = []


def _service_dialect() -> Any:
    if not _SERVICE_DIALECT:
        from sqlglot.dialects.bigquery import BigQuery
        from sqlglot.parsers.bigquery import BigQueryParser

        class _TablePathParser(BigQueryParser):
            SUPPORTS_IMPLICIT_UNNEST = False

        class AgnesServiceStatementBigQuery(BigQuery):
            Parser = _TablePathParser

        _SERVICE_DIALECT.append(AgnesServiceStatementBigQuery)
    return _SERVICE_DIALECT[0]


_TABLE_CHARACTER_CATEGORIES = frozenset(
    {"Lu", "Ll", "Lt", "Lm", "Lo", "Mn", "Mc", "Me", "Nd", "Nl", "No", "Pc", "Pd", "Zs"}
)
_DATASET = re.compile(r"[A-Za-z0-9_]+")
_PROJECT = re.compile(r"(?:[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*:)?[A-Za-z][A-Za-z0-9-]*")
_REGION_OR_PROJECT = re.compile(r"[A-Za-z0-9_-]+")


def _plain_table_name(text: str) -> bool:
    body = text.removesuffix("*")
    if not body:
        return text == "*"
    if body != body.strip():
        return False
    return all(unicodedata.category(c) in _TABLE_CHARACTER_CATEGORIES for c in body)


def _raw_parts(table: Any) -> list[str] | None:
    from sqlglot import exp

    if isinstance(table.this, exp.Func):
        return None
    parts: list[str] = []
    for part in table.parts:
        if not isinstance(part, exp.Identifier):
            raise UnparseableStatement(f"table name part {type(part).__name__}")
        text = str(part.this)
        if "\\" in text:
            raise UnparseableStatement("escaped identifier")
        parts.extend(text.split(".") if part.quoted else [text])
    return [p.strip() for p in parts]


def _split_project(parts: list[str]) -> tuple[str | None, list[str]]:
    scoped = [i for i, p in enumerate(parts) if ":" in p]
    if not scoped:
        return None, parts
    index = scoped[0]
    if len(scoped) > 1 or parts[index].count(":") != 1 or index >= len(parts) - 2:
        raise UnparseableStatement("malformed domain-scoped project")
    project = ".".join(parts[: index + 1])
    if not _PROJECT.fullmatch(project):
        raise UnparseableStatement("malformed domain-scoped project")
    return project, parts[index + 1 :]


def is_project_id(project: str | None) -> bool:
    return bool(project) and bool(_PROJECT.fullmatch(str(project)))


def _table_reference(
    table: Any,
    *,
    job_project: str | None,
    refuse_information_schema: bool,
    scopes: dict[int, frozenset[str]],
) -> NamedReference | None:
    raw = _raw_parts(table)
    if raw is None:
        return None
    if not raw or any(not p for p in raw):
        raise UnparseableStatement("empty table name part")
    project, parts = _split_project(raw)
    if any(p.upper() == "INFORMATION_SCHEMA" for p in parts[:-1]):
        if refuse_information_schema:
            raise InformationSchemaReference("INFORMATION_SCHEMA reference")
        if not (_plain_table_name(parts[-1]) and all(_REGION_OR_PROJECT.fullmatch(p) for p in parts[:-1])):
            raise UnparseableStatement("INFORMATION_SCHEMA name outside the identifier grammar")
        return None
    if refuse_information_schema and parts[-1].upper() in _DATASET_METADATA_TABLES:
        raise InformationSchemaReference("dataset metadata table reference")
    if project is not None:
        if len(parts) != 2:
            raise UnparseableStatement("domain-scoped project without dataset.table")
        parts = [project, *parts]
    if len(parts) > 3:
        raise UnparseableStatement("more than three name parts")
    if not _plain_table_name(parts[-1]):
        raise UnparseableStatement("table name outside the identifier grammar")
    if len(parts) >= 2 and not _DATASET.fullmatch(parts[-2]):
        raise UnparseableStatement("dataset name outside the identifier grammar")
    if len(parts) == 3 and not _PROJECT.fullmatch(parts[0]):
        raise UnparseableStatement("project name outside the identifier grammar")
    if len(parts) == 1:
        if parts[0].lower() in _visible_cte_names(table, scopes):
            return None
        raise UnparseableStatement("a one-part table name that is not a common table expression in scope")
    if len(parts) == 2:
        return (job_project or None, parts[0], parts[1])
    return (parts[0], parts[1], parts[2])


@dataclass(frozen=True)
class NamedObjects:
    references: tuple[NamedReference, ...]
    loose: frozenset[NamedReference]


def named_references(
    sql: str, *, job_project: str | None, refuse_information_schema: bool = False
) -> tuple[NamedReference, ...]:
    return named_objects(sql, job_project=job_project, refuse_information_schema=refuse_information_schema).references


def named_objects(sql: str, *, job_project: str | None, refuse_information_schema: bool = False) -> NamedObjects:
    import sqlglot
    from sqlglot import exp

    if len((sql or "").encode("utf-8")) > MAX_STATEMENT_BYTES:
        raise StatementTooLarge("statement too large to verify")
    if _LEGACY_SQL_PREFIX.search(sql or ""):
        raise UnparseableStatement("legacy SQL")
    try:
        statements = [s for s in sqlglot.parse(sql, read=_service_dialect()) if s is not None]
    except Exception as exc:
        raise UnparseableStatement(str(exc)) from exc
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise UnparseableStatement("not a single query")
    statement = statements[0]
    _refuse_synthesized_names(statement, sql)
    found: dict[NamedReference, None] = {}
    plain: set[NamedReference] = set()
    parsed: set[tuple[str, ...]] = set()
    scopes: dict[int, frozenset[str]] = {}
    ranges = _range_variables(statement)
    for table in statement.find_all(exp.Table):
        raw = _raw_parts(table)
        if raw:
            parsed.add(tuple(p.lower() for p in raw))
        ref = _table_reference(
            table, job_project=job_project, refuse_information_schema=refuse_information_schema, scopes=scopes
        )
        if ref is not None:
            found[ref] = None
            if isinstance(table.parent, (exp.From, exp.Join)) and not (raw and raw[0].lower() in ranges):
                plain.add(ref)
    _refuse_dropped_tables(sql, parsed)
    return NamedObjects(references=tuple(found), loose=frozenset(found) - plain)


def _range_variables(statement: Any) -> frozenset[str]:
    from sqlglot import exp

    names = {str(alias.name).lower() for alias in statement.find_all(exp.TableAlias) if alias.name}
    names |= {str(table.name).lower() for table in statement.find_all(exp.Table) if table.name and not table.alias}
    return frozenset(names)


def _refuse_synthesized_names(statement: Any, sql: str) -> None:
    from sqlglot import exp

    from src.sql_masking import mask_engine_sql

    written = mask_engine_sql(sql or "", dialect="bigquery", mask_identifiers=False).lower()
    for node in statement.find_all(exp.Table, exp.TableAlias):
        name = str(node.name or "")
        if _SYNTHESIZED.match(name) and name.lower() not in written:
            raise UnparseableStatement("the parser rewrote the statement into names it does not contain")


def _refuse_dropped_tables(sql: str, parsed: set[tuple[str, ...]]) -> None:
    from src.source_access.catalog_names import table_position_names

    try:
        lexed = table_position_names(sql)
    except ValueError as exc:
        raise UnparseableStatement(str(exc)) from exc
    for parts in lexed:
        if len(parts) >= 2 and tuple(p.lower() for p in parts) not in parsed:
            raise UnparseableStatement("a table the statement names is missing from its parse")


def _same_project(a: str | None, b: str | None) -> bool:
    return a is None or b is None or a.lower() == b.lower()


def _table_matches(target_table: str, named_table: str, *, case_sensitive: bool) -> bool:
    if _WILDCARD.search(named_table):
        return fnmatch.fnmatchcase(target_table.lower(), named_table.lower())
    if case_sensitive:
        return target_table == named_table
    return target_table.lower() == named_table.lower()


class RegistryTargets:
    def __init__(self, targets: Iterable[_Target]) -> None:
        self._targets = tuple(targets)
        digest = hashlib.sha256()
        for t in sorted((t for t in self._targets if t.passthrough), key=lambda t: (t.label, str(t))):
            digest.update(repr((t.label, t.project, t.dataset, t.table)).encode())
        self.version = digest.hexdigest()

    @classmethod
    def from_rows(
        cls, rows: Iterable[Mapping[str, Any]], *, resolver: Any, default_project: str | None
    ) -> RegistryTargets:
        from connectors.bigquery.access import bq_row_target
        from src.source_access.modes import is_bigquery_row

        targets: list[_Target] = []
        for row in rows:
            if not is_bigquery_row(row):
                continue
            is_passthrough = resolver.is_protected(row)
            if (row.get("query_mode") or "") == "materialized" and not is_passthrough:
                continue
            label = str(row.get("name") or row.get("id") or "")
            dataset, table, project = bq_row_target(dict(row))
            if dataset and table:
                resolved = project or default_project or None
                if is_passthrough and not is_project_id(resolved):
                    resolved = None
                targets.append(_Target(label, resolved, str(dataset), str(table), is_passthrough))
            if is_passthrough and row.get("bucket") and row.get("source_table"):
                fallback = default_project if is_project_id(default_project) else None
                targets.append(_Target(label, fallback, str(row["bucket"]), str(row["source_table"]), True))
        return cls(targets)

    @classmethod
    def load(cls, snapshot: Any = None) -> RegistryTargets:
        from src.source_access.modes import ModeResolver, current_snapshot

        snapshot = snapshot or current_snapshot()
        return cls.from_rows(snapshot.rows, resolver=ModeResolver(snapshot), default_project=snapshot.default_project)

    def passthrough_labels(self, refs: Iterable[NamedReference]) -> tuple[str, ...]:
        return self.classify_named(refs).passthrough

    def _passthrough_hits(self, ref: NamedReference) -> list[_Target]:
        project, dataset, table = ref
        return [
            t
            for t in self._targets
            if t.passthrough
            and _same_project(project, t.project)
            and (dataset is None or dataset.lower() == t.dataset.lower())
            and _table_matches(t.table, table, case_sensitive=False)
        ]

    def _service_labels(self, ref: NamedReference) -> set[str]:
        project, dataset, table = ref
        if dataset is None or _WILDCARD.search(table):
            return set()
        return {
            t.label
            for t in self._targets
            if not t.passthrough
            and _same_project(project, t.project)
            and dataset == t.dataset
            and _table_matches(t.table, table, case_sensitive=True)
        }

    def classify_named(self, refs: Iterable[NamedReference]) -> ReferenceVerdict:
        service: set[str] = set()
        passthrough: set[str] = set()
        unregistered: set[str] = set()
        for ref in refs:
            hits = self._passthrough_hits(ref)
            if hits:
                passthrough.update(t.label for t in hits)
                continue
            labels = self._service_labels(ref)
            if labels:
                service.update(labels)
            else:
                unregistered.add(".".join(p for p in ref if p))
        return ReferenceVerdict(
            service=tuple(sorted(service)),
            passthrough=tuple(sorted(passthrough)),
            unregistered=tuple(sorted(unregistered)),
        )

    def classify_referenced(
        self, dry_run: DryRun, *, object_type: Callable[[Reference], str | None]
    ) -> ReferenceVerdict:
        refs = dry_run.referenced
        statement_type = (dry_run.statement_type or "").upper()
        if refs == () and statement_type == "SELECT":
            return ReferenceVerdict(unverified=_UNREPORTED)
        if not refs or len(refs) >= INCOMPLETE_REFERENCE_COUNT or statement_type != "SELECT":
            return ReferenceVerdict(unverified=_INCOMPLETE)
        service: set[str] = set()
        passthrough: set[str] = set()
        unregistered: set[str] = set()
        for ref in refs:
            project, dataset, table = ref
            tables = [
                t
                for t in self._passthrough_hits(ref)
                if not _is_view(object_type((t.project or project, t.dataset, t.table)))
            ]
            if tables:
                passthrough.update(t.label for t in tables)
                continue
            labels = self._service_labels(ref)
            if labels:
                service.update(labels)
            else:
                unregistered.add(f"{project}.{dataset}.{table}")
        return ReferenceVerdict(
            service=tuple(sorted(service)),
            passthrough=tuple(sorted(passthrough)),
            unregistered=tuple(sorted(unregistered)),
        )

    def classify_unreported(
        self,
        named: NamedObjects,
        dry_run: DryRun,
        *,
        probe: Callable[[NamedReference, bool], DryRun | None],
        object_type: Callable[[Reference], str | None],
    ) -> ReferenceVerdict:
        reported = dry_run.referenced or ()
        verdict = ReferenceVerdict()
        for ref in named.references:
            if _listed(ref, reported):
                continue
            if any(p is not None and _UNSAFE_TABLE_CHARACTERS.search(p) for p in ref):
                return ReferenceVerdict(unverified=_INCOMPLETE)
            probed = probe(ref, ref in named.loose)
            if probed is None:
                continue
            found = self.classify_referenced(probed, object_type=object_type)
            if found.unverified:
                return ReferenceVerdict(
                    unverified=found.unverified, unreported=tuple(sorted(self._service_labels(ref)))
                )
            verdict = verdict.merged(found)
        return verdict


def _listed(ref: NamedReference, reported: Iterable[Reference]) -> bool:
    project, dataset, table = ref
    return any(
        _same_project(project, r[0]) and dataset == r[1] and _table_matches(r[2], table, case_sensitive=True)
        for r in reported
    )


def _object_probe_sql(ref: Iterable[str | None], *, filter_column: str | None = None) -> str:
    where = f" WHERE `{filter_column}` IS NOT NULL" if filter_column else ""
    return f"SELECT 1 FROM `{'.'.join(p for p in ref if p)}`{where}"


def _object_dry_run(run: Callable[[str], DryRun], ref: Iterable[str | None]) -> DryRun:
    from connectors.bigquery.access import plain_partition_filter_column

    try:
        return run(_object_probe_sql(ref))
    except Exception as exc:
        column = plain_partition_filter_column(exc)
        if column is None:
            raise
    result = run(_object_probe_sql(ref, filter_column=column))
    memo = _DRY_RUNS.get()
    if memo is not None:
        memo[_object_probe_sql(ref)] = result
    return result


def _names_information_schema(refs: Iterable[Reference] | None) -> bool:
    return any(
        "INFORMATION_SCHEMA" in part.upper() or part.upper() in _DATASET_METADATA_TABLES
        for ref in refs or ()
        for part in ref
    )


def _is_view(object_type: str | None) -> bool:
    return (object_type or "").strip().upper() == "VIEW"


def object_type_lookup(bq: Any, version: str) -> Callable[[Reference], str | None]:
    def _lookup(target: Reference) -> str | None:
        key = (target[0].lower(), target[1], target[2])
        with _OBJECT_TYPES_LOCK:
            if _OBJECT_TYPES_VERSION[0] != version:
                _OBJECT_TYPES.clear()
                _OBJECT_TYPES_VERSION[0] = version
            known = _OBJECT_TYPES.get(key)
        if known is not None:
            return known
        from connectors.bigquery.access import bq_object_type

        found = bq_object_type(bq, *target)
        if found and not _is_view(found):
            with _OBJECT_TYPES_LOCK:
                if _OBJECT_TYPES_VERSION[0] == version:
                    _OBJECT_TYPES[key] = found
        return found

    return _lookup


def gate_active(snapshot: Any = None) -> bool:
    from src.source_access.modes import current_snapshot

    return bool((snapshot or current_snapshot()).protected_rows())


def _refuse(user: Any, verdict: ReferenceVerdict) -> None:
    from app.auth.session_binding import acting_user_id
    from src.source_access.refusals import mixed_enforcement_refusal, tables_visible_to

    if verdict.passthrough:
        if verdict.service:
            raise mixed_enforcement_refusal(user, passthrough=verdict.passthrough, service=verdict.service)
        named = {"tables": list(verdict.passthrough)} if tables_visible_to(user, verdict.passthrough) else {}
        raise SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=PASSTHROUGH_REFERENCE_HINT,
            user_id=acting_user_id(user),
            variant="passthrough_reference",
            **named,
        )
    if verdict.unverified:
        logger.info("service BigQuery statement refused: the dry run gave %s", verdict.unverified)
        hint = UNREPORTED_HINT if verdict.unverified == _UNREPORTED else UNVERIFIED_HINT
        views = list(verdict.unreported)
        shown: dict[str, Any] = {"tables": views} if views and tables_visible_to(user, views) else {}
        raise SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=hint,
            user_id=acting_user_id(user),
            variant="unreported_tables" if verdict.unverified == _UNREPORTED else "unverified_tables",
            **shown,
        )


def classify_statement(
    sql: str,
    dry_run: Callable[[], DryRun],
    *,
    user: Any,
    job_project: str | None,
    targets: RegistryTargets,
    object_type: Callable[[Reference], str | None],
    probe: Callable[[NamedReference, bool], DryRun | None],
    refuse_information_schema: bool = False,
) -> ReferenceVerdict:
    from app.auth.session_binding import acting_user_id
    from src.source_access.catalog_names import refuse_pipe_syntax

    refuse_pipe_syntax(user, sql)
    try:
        named = named_objects(sql, job_project=job_project, refuse_information_schema=refuse_information_schema)
    except InformationSchemaReference as err:
        logger.info("service BigQuery statement refused: names INFORMATION_SCHEMA")
        raise SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=INFORMATION_SCHEMA_HINT,
            user_id=acting_user_id(user),
            variant="information_schema",
        ) from err
    except StatementTooLarge as err:
        logger.info("service BigQuery statement refused: larger than %d bytes", MAX_STATEMENT_BYTES)
        raise SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=TOO_LARGE_HINT,
            user_id=acting_user_id(user),
            variant="statement_too_large",
        ) from err
    except UnparseableStatement as exc:
        logger.info("service BigQuery statement refused: unparseable (%s)", exc)
        raise SourceAccessRefusal(
            "passthrough_path_unsupported", hint=UNPARSED_HINT, user_id=acting_user_id(user), variant="unparsed"
        ) from exc
    first = targets.classify_named(named.references)
    _refuse(user, first)

    def _refuse_metadata(refs: Iterable[Reference] | None) -> None:
        if refuse_information_schema and _names_information_schema(refs):
            logger.info("service BigQuery statement refused: reads INFORMATION_SCHEMA")
            raise SourceAccessRefusal(
                "passthrough_path_unsupported",
                hint=INFORMATION_SCHEMA_HINT,
                user_id=acting_user_id(user),
                variant="information_schema",
            )

    def _checked_probe(ref: NamedReference, loose: bool) -> DryRun | None:
        probed = probe(ref, loose)
        if probed is not None:
            _refuse_metadata(probed.referenced)
        return probed

    checked = dry_run()
    _refuse_metadata(checked.referenced)
    verdict = first.merged(targets.classify_referenced(checked, object_type=object_type))
    _refuse(user, verdict)
    verdict = verdict.merged(targets.classify_unreported(named, checked, probe=_checked_probe, object_type=object_type))
    _refuse(user, verdict)
    return verdict


def _forbidden_hint(message: str) -> str:
    if _TABLE_READ_DENIED.search(message):
        return SERVICE_ACCOUNT_FORBIDDEN_HINT
    if _JOB_CREATE_DENIED.search(message):
        return SERVICE_ACCOUNT_JOB_FORBIDDEN_HINT
    return SERVICE_ACCOUNT_REFUSED_HINT


def _dry_run_refusal(user: Any, exc: Exception) -> SourceAccessRefusal:
    from app.auth.session_binding import acting_user_id
    from connectors.bigquery.access import BqAccessError

    logger.warning("service BigQuery statement refused: the dry run failed (%s)", type(exc).__name__)
    if isinstance(exc, BqAccessError) and exc.kind == "bq_bad_request":
        return SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=DRY_RUN_FAILED_HINT,
            status_code=400,
            user_id=acting_user_id(user),
            variant="dry_run_failed",
            bigquery_error=str(exc.message)[:1000],
        )
    if isinstance(exc, BqAccessError) and exc.kind == "bq_forbidden":
        logger.warning("service BigQuery dry run forbidden: %s", str(exc.message)[:1000])
        return SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=_forbidden_hint(str(exc.message)),
            user_id=acting_user_id(user),
            variant="service_account_forbidden",
        )
    return SourceAccessRefusal(
        "passthrough_path_unsupported", hint=DRY_RUN_FAILED_HINT, user_id=acting_user_id(user), variant="dry_run_failed"
    )


def assert_service_statement(
    user: Any,
    bq: Any,
    sql: str,
    *,
    labels: dict[str, str] | None = None,
    query_parameters: list | None = None,
    refuse_information_schema: bool = False,
) -> ReferenceVerdict | None:
    from src.source_access.modes import current_snapshot

    snapshot = current_snapshot()
    if not gate_active(snapshot):
        _record_service_statement(bq, sql, labels=labels, query_parameters=query_parameters)
        return None
    targets = RegistryTargets.load(snapshot)

    def _run(statement: str, parameters: list | None) -> DryRun:
        memo = _DRY_RUNS.get()
        known = memo.get(statement) if memo is not None and not parameters else None
        if known is not None:
            _note_source_bases(bq, statement, known)
            return known
        return service_dry_run(bq, statement, labels=labels, query_parameters=parameters)

    def _dry_run() -> DryRun:
        try:
            return _run(sql, query_parameters)
        except Exception as exc:
            raise _dry_run_refusal(user, exc) from exc

    from connectors.bigquery.access import dry_run_rejected_statement

    def _probe(ref: NamedReference, loose: bool) -> DryRun | None:
        try:
            return _object_dry_run(lambda statement: _run(statement, None), ref)
        except Exception as exc:
            if loose and dry_run_rejected_statement(exc):
                return None
            raise _dry_run_refusal(user, exc) from exc

    return classify_statement(
        sql,
        _dry_run,
        user=user,
        job_project=str(bq.projects.billing or "") or None,
        targets=targets,
        object_type=object_type_lookup(bq, targets.version),
        probe=_probe,
        refuse_information_schema=refuse_information_schema,
    )


def _service_row_target(row: Mapping[str, Any], default_project: str | None, bq: Any) -> Reference | None:
    from connectors.bigquery.access import bq_row_target

    dataset, table, project = bq_row_target(dict(row))
    project = project or default_project or getattr(getattr(bq, "projects", None), "data", None)
    parts = [str(p or "") for p in (project, dataset, table)]
    if not all(parts) or parts[2] != parts[2].strip():
        return None
    if any(_UNSAFE_PATH_CHARACTERS.search(p) for p in parts[:2]) or _UNSAFE_TABLE_CHARACTERS.search(parts[2]):
        return None
    return (parts[0], parts[1], parts[2])


def assert_service_rows_admissible(user: Any, rows: Iterable[Mapping[str, Any]], *, bq: Any = None) -> None:
    from src.source_access.modes import current_snapshot, is_bigquery_row

    snapshot = current_snapshot()
    if not gate_active(snapshot):
        return
    candidates = [
        r
        for r in rows
        if is_bigquery_row(r) and (r.get("query_mode") or "") == "remote" and not snapshot.is_protected(r)
    ]
    if not candidates:
        return
    targets = RegistryTargets.load(snapshot)
    for row in candidates:
        _admit_service_row(user, row, snapshot=snapshot, targets=targets, bq=bq)


def _service_access(user: Any, bq: Any) -> Any:
    if bq is not None:
        return bq
    from connectors.bigquery.access import get_bq_access

    try:
        return get_bq_access()
    except Exception as exc:
        raise _dry_run_refusal(user, exc) from exc


def _admit_service_row(user: Any, row: Mapping[str, Any], *, snapshot: Any, targets: RegistryTargets, bq: Any) -> None:
    from app.auth.session_binding import acting_user_id

    label = str(row.get("name") or row.get("id") or "")
    bq = _service_access(user, bq)
    target = _service_row_target(row, snapshot.default_project, bq)
    if target is None:
        raise SourceAccessRefusal(
            "passthrough_path_unsupported",
            hint=DRY_RUN_FAILED_HINT,
            user_id=acting_user_id(user),
            variant="dry_run_failed",
        )
    try:
        checked = _object_dry_run(lambda statement: service_dry_run(bq, statement), target)
    except Exception as exc:
        raise _dry_run_refusal(user, exc) from exc
    verdict = targets.classify_referenced(checked, object_type=object_type_lookup(bq, targets.version))
    if verdict.passthrough:
        logger.info("service BigQuery table %r refused: BigQuery reports a passthrough table behind it", label)
        _refuse(user, ReferenceVerdict(service=(label,), passthrough=verdict.passthrough))
    _refuse(user, verdict)
