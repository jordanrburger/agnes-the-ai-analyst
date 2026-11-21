from __future__ import annotations

import logging
import math
import random
import re
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

logger = logging.getLogger(__name__)

NATIVE_PREVIEW_SWITCH = "access_policy_native_preview"
DEFAULT_MAX_PERSONAS = 10
DEFAULT_MAX_BYTES = 10 * 2**30
BASE_SAMPLE_PARAMETER = "__agnes_policy_base"
DAY_PARAMETER = "__agnes_sample_days"
_SAMPLE_BUDGET_DIVISOR = 16
_MIN_SAMPLE_PERCENT = 0.01
_DATE_COLUMN_TYPES = ("DATE", "DATETIME", "TIMESTAMP")
_MAX_DATE_COLUMNS = 4
_MAX_WINDOW_DRY_RUNS = 32
_MAX_RANDOM_DAY_DRAWS = 8
_MAX_WINDOW_DAYS = 7
_PRUNED_FRACTION = 0.1
_HISTORY_PROBE_OFFSETS = (1, 2, 4, 8, 16, 32, 64, 128, 256, 512, 1024, 2048)

_MIB = 2**20
_DAY_WINDOW_TYPES = ("VIEW", "MATERIALIZED_VIEW")
_PARTITION_FILTER_ERROR = re.compile(r"without a filter over column\(s\) '([^']+)'")

SAMPLE_SKIPPED_REASONS = (
    "identity_only_policy",
    "sampling_unsupported",
    "no_partitioned_window",
    "window_too_expensive",
    "window_price_unknown",
    "window_failed",
)


class NativePreviewRefused(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}")


class NativePreviewFailed(Exception):
    def __init__(self, cause: Exception) -> None:
        self.cause = cause
        super().__init__(type(cause).__name__)


class _WindowUnavailable(Exception):
    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


def native_preview_applies(row: dict) -> bool:
    if row.get("query_mode") != "remote" or row.get("source_type") != "bigquery":
        return False
    from app.switches import switch_value

    return bool(switch_value(NATIVE_PREVIEW_SWITCH))


def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


def preview_caps() -> tuple[int, int]:
    from app.instance_config import get_value

    personas = _positive_int(
        get_value("access_policies", "native_preview_max_personas", default=DEFAULT_MAX_PERSONAS),
        DEFAULT_MAX_PERSONAS,
    )
    max_bytes = _positive_int(
        get_value("access_policies", "native_preview_max_bytes", default=DEFAULT_MAX_BYTES), DEFAULT_MAX_BYTES
    )
    return max(1, personas), max_bytes


@dataclass
class NativePersona:
    label: str
    user_id: str | None = None
    user_email: str | None = None
    groups: list[str] = field(default_factory=list)


@dataclass
class NativePersonaResult:
    rows_visible: int | None
    sample_rows: list[dict[str, Any]]
    base_sample_comparable: bool
    error: Exception | None = None
    row_verdict: str | None = None


@dataclass
class NativePreviewResult:
    rows_total: int
    columns: list[dict[str, Any]]
    base_sample_rows: list[dict[str, Any]]
    personas: list[NativePersonaResult]
    estimated_bytes: int | None
    bytes_billed: int
    job_ids: list[str]
    sample_method: str | None
    sample_percent: float | None
    sample_skipped_reason: str | None = None
    sample_column: str | None = None
    sample_days: list[str] = field(default_factory=list)
    estimate_source: str = "dry_run"
    object_type: str | None = None
    count_filter_column: str | None = None

    @property
    def has_sample(self) -> bool:
        return self.sample_method is not None

    def execution(self) -> dict[str, Any]:
        return {
            "dialect": "bigquery",
            "estimated_bytes": None if self.estimated_bytes is None else int(self.estimated_bytes),
            "estimate_source": self.estimate_source,
            "object_type": self.object_type,
            "count_filter_column": self.count_filter_column,
            "bytes_billed": int(self.bytes_billed),
            "job_ids": list(self.job_ids),
            "sample_method": self.sample_method,
            "sample_percent": self.sample_percent,
            "sample_skipped_reason": self.sample_skipped_reason,
            "sample_column": self.sample_column,
            "sample_days": list(self.sample_days),
        }


@dataclass
class _Window:
    sql: str
    query_parameters: list
    estimated_bytes: int
    method: str
    max_bytes_billed: int | None = None
    percent: float | None = None
    column: str | None = None
    days: list[str] = field(default_factory=list)


def _bq_name_lookups(exclude_names: set[str]) -> list[tuple[str, str, str, str | None]]:
    from connectors.bigquery.access import bq_row_target
    from src.repositories import table_registry_repo

    lookups: list[tuple[str, str, str, str | None]] = []
    for r in table_registry_repo().list_by_source("bigquery"):
        if (r.get("query_mode") or "") != "remote":
            continue
        name = r.get("name")
        if not name or name.lower() in exclude_names:
            continue
        dataset, table, project = bq_row_target(r)
        if not (dataset and table):
            continue
        lookups.append((str(name), dataset, table, project))
    return lookups


def _physical_path(row: dict, bq: Any) -> str:
    from connectors.bigquery.access import bq_row_target
    from src.identifier_validation import validate_quoted_identifier

    dataset, table, project = bq_row_target(row)
    project = project or bq.projects.data
    if not (project and dataset and table):
        raise NativePreviewRefused(
            "policy_preview_native_unavailable",
            f"table {row.get('id')!r} has no resolvable BigQuery path (dataset and source table are required)",
        )
    if not (
        validate_quoted_identifier(project, "project")
        and validate_quoted_identifier(dataset, "dataset")
        and validate_quoted_identifier(table, "table")
    ):
        raise NativePreviewRefused(
            "policy_preview_native_unavailable",
            f"table {row.get('id')!r} has a BigQuery path that cannot be addressed safely",
        )
    return f"`{project}.{dataset}.{table}`"


class NativePolicyPreview:
    def __init__(
        self,
        *,
        row: dict,
        user: dict,
        bq: Any,
        policy_sql: str,
        referenced: set,
        sample_limit: int,
    ) -> None:
        from app.api.admin import _policy_preview_names, _policy_preview_sample_is_redirectable
        from app.api.query import _rewrite_bq_table_refs_to_native
        from connectors.bigquery.access import bq_row_target
        from connectors.bigquery.labels import job_labels_for
        from src.access_policy import policy_filters_by_identity_only, transpile_policy_sql
        from src.identifier_validation import validate_quoted_identifier

        self.row = row
        self.table_id = str(row["id"])
        self.user = user
        self.bq = bq
        self.policy_sql = policy_sql
        self.referenced = set(referenced)
        self.sample_limit = int(sample_limit)
        self.labels = job_labels_for(user, "query")
        self.identity_only = policy_filters_by_identity_only(policy_sql)
        self.random = random.Random()
        self.view_name, self.alias_names = _policy_preview_names(row)
        if not all(validate_quoted_identifier(n, "table name") for n in (self.view_name, *self.alias_names)):
            raise NativePreviewRefused(
                "policy_preview_native_unavailable",
                f"table {self.table_id!r} has a name that cannot be addressed safely",
            )
        self.path = _physical_path(row, bq)
        self.table_ref = self.path.strip("`")
        self.filter_column: str | None = None
        self.object_type: str | None = None
        self.num_bytes = 0
        self.price_source = "dry_run"
        self.transpiled_sql = transpile_policy_sql(policy_sql, table_id=self.table_id, dialect="bigquery")

        own_names = {self.view_name.lower(), *(a.lower() for a in self.alias_names)}
        project = bq.projects.data
        others = _bq_name_lookups(own_names)
        dataset, table, row_project = bq_row_target(row)
        own_lookups = [(n, dataset, table, row_project) for n in (self.view_name, *self.alias_names)]
        self.native_sql = _rewrite_bq_table_refs_to_native(self.transpiled_sql, [*others, *own_lookups], project)
        self.redirectable = _policy_preview_sample_is_redirectable(policy_sql, (self.view_name, *self.alias_names))
        self.shadowed_sql = (
            _rewrite_bq_table_refs_to_native(self.transpiled_sql, others, project) if self.redirectable else None
        )

    def _persona_params(self, persona: NativePersona) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if "user_email" in self.referenced:
            params["user_email"] = persona.user_email
        if "user_id" in self.referenced:
            params["user_id"] = persona.user_id
        if "user_groups" in self.referenced:
            params["user_groups"] = list(persona.groups)
        return params

    def _query_parameters(self, persona: NativePersona, extra: list | None = None) -> list:
        from connectors.bigquery.access import bq_query_parameters_from_policy_params

        return [*bq_query_parameters_from_policy_params(self._persona_params(persona)), *(extra or [])]

    def _relation(self) -> tuple[str, str, str]:
        if self.filter_column is None:
            return "", self.native_sql, ""
        if self.shadowed_sql is not None:
            return self._shadow(self.full_probe_sql()), self.shadowed_sql, ""
        return "", self.native_sql, self._source_where()

    def _shadow(self, source: str) -> str:
        ctes = ", ".join(f"`{n}` AS ({source})" for n in (self.view_name, *self.alias_names))
        return f"WITH {ctes} "

    def _source_where(self) -> str:
        return f" WHERE `{self.filter_column}` IS NOT NULL" if self.filter_column else ""

    def count_sql(self) -> str:
        prefix, relation, where = self._relation()
        return f"{prefix}SELECT COUNT(*) FROM ({relation}) AS __agnes_policy_preview__{where}"

    def probe_sql(self) -> str:
        prefix, relation, where = self._relation()
        return f"{prefix}SELECT * FROM ({relation}) AS __agnes_policy_preview__{where} LIMIT 0"

    def total_sql(self) -> str:
        return f"SELECT COUNT(*) FROM {self.path}{self._source_where()}"

    def full_probe_sql(self) -> str:
        return f"SELECT * FROM {self.path}{self._source_where()}"

    def policied_sample_sql(self) -> str:
        prefix, relation, where = self._relation()
        return f"{prefix}SELECT * FROM ({relation}) AS __agnes_policy_preview__{where} LIMIT {int(self.sample_limit)}"

    def base_sample_sql(self, percent: float | None) -> str:
        sample = f" TABLESAMPLE SYSTEM ({percent:g} PERCENT)" if percent is not None else ""
        return f"SELECT * FROM {self.path}{sample}{self._source_where()} LIMIT {int(self.sample_limit)}"

    def _shadowed_sample(self, source: str) -> str:
        return (
            f"{self._shadow(source)}SELECT * FROM ({self.shadowed_sql}) AS __agnes_policy_preview__ "
            f"LIMIT {int(self.sample_limit)}"
        )

    def shadowed_sample_sql(self) -> str:
        return self._shadowed_sample(f"SELECT * FROM UNNEST(@{BASE_SAMPLE_PARAMETER})")

    def _dry_run(self, sql: str, query_parameters: list | None = None) -> Any:
        from connectors.bigquery.access import dry_run_query_job

        try:
            return dry_run_query_job(self.bq, sql, labels=self.labels, query_parameters=query_parameters or [])
        except Exception as exc:
            raise NativePreviewFailed(exc) from exc

    def _run(self, sql: str, query_parameters: list, *, max_bytes: int, sink: dict[str, Any]) -> Any:
        self._assert_service_statement(sql, query_parameters)
        return self._execute(sql, query_parameters, max_bytes=max_bytes, sink=sink)

    def _run_shadowed_sample(
        self, persona: NativePersona, base_param: Any, *, max_bytes: int, sink: dict[str, Any]
    ) -> Any:
        self._assert_service_statement(self._shadowed_sample(self.full_probe_sql()), self._query_parameters(persona))
        return self._execute(
            self.shadowed_sample_sql(), self._query_parameters(persona, [base_param]), max_bytes=max_bytes, sink=sink
        )

    def _assert_service_statement(self, sql: str, query_parameters: list) -> None:
        from src.source_access import bq_references
        from src.source_access.refusals import SourceAccessRefusal

        try:
            bq_references.assert_service_statement(
                self.user, self.bq, sql, labels=self.labels, query_parameters=query_parameters
            )
        except SourceAccessRefusal:
            raise
        except Exception as exc:
            raise NativePreviewFailed(exc) from exc

    def _execute(self, sql: str, query_parameters: list, *, max_bytes: int, sink: dict[str, Any]) -> Any:
        from connectors.bigquery.access import run_bq_query_to_arrow
        from src.source_access.refusals import SourceAccessRefusal

        try:
            table, job_info = run_bq_query_to_arrow(
                self.bq,
                sql,
                labels=self.labels,
                query_parameters=query_parameters,
                max_bytes_billed=max_bytes or None,
            )
        except SourceAccessRefusal:
            raise
        except Exception as exc:
            raise NativePreviewFailed(exc) from exc
        job_id = (job_info or {}).get("bq_job_id")
        if job_id:
            sink["job_ids"].append(str(job_id))
        billed = (job_info or {}).get("bytes_billed")
        if isinstance(billed, (int, float)):
            sink["bytes_billed"] += int(billed)
        return table

    def _sample_percent(self, full_bytes: int, budget: int) -> float | None:
        if full_bytes <= budget:
            return None
        return max(_MIN_SAMPLE_PERCENT, math.floor(100.0 * budget / full_bytes * 100) / 100)

    def _block_window(self, full_bytes: int, budget: int) -> _Window | None:
        percent = self._sample_percent(full_bytes, budget)
        if percent is None:
            sql = self.base_sample_sql(None)
            return _Window(sql, [], _bytes_of(self._dry_run(sql)), "limit")
        if self.object_type in _DAY_WINDOW_TYPES:
            return None
        sql = self.base_sample_sql(percent)
        try:
            estimated = _bytes_of(self._dry_run(sql))
        except NativePreviewFailed:
            logger.info("access-policy native preview: TABLESAMPLE refused for %s", self.table_id)
            return None
        unsampled = max(int(full_bytes), self.num_bytes, 1)
        limit = math.ceil(unsampled / _MIB) * _MIB
        return _Window(sql, [], estimated, "tablesample", max_bytes_billed=limit, percent=percent)

    def _day_window_sql(self, column: Any, days: list[date]) -> tuple[str, list]:
        from connectors.bigquery.access import bq_date_array_parameter, bq_datetime_parameter, bq_timestamp_parameter

        quoted = f"`{column.name}`"
        tail = f"ORDER BY RAND() LIMIT {int(self.sample_limit)}"
        column_type = str(column.field_type).upper()
        extra = (
            f" AND `{self.filter_column}` IS NOT NULL"
            if self.filter_column and self.filter_column != column.name
            else ""
        )
        if column_type == "DATE":
            sql = f"SELECT * FROM {self.path} WHERE {quoted} IN UNNEST(@{DAY_PARAMETER}){extra} {tail}"
            return sql, [bq_date_array_parameter(DAY_PARAMETER, days)]
        is_timestamp = column_type == "TIMESTAMP"
        parameter = bq_timestamp_parameter if is_timestamp else bq_datetime_parameter
        ranges = []
        params = []
        for i, day in enumerate(days):
            start = datetime.combine(day, time.min, tzinfo=UTC if is_timestamp else None)
            ranges.append(f"({quoted} >= @{DAY_PARAMETER}_{i}_start AND {quoted} < @{DAY_PARAMETER}_{i}_end)")
            params.append(parameter(f"{DAY_PARAMETER}_{i}_start", start))
            params.append(parameter(f"{DAY_PARAMETER}_{i}_end", start + timedelta(days=1)))
        return f"SELECT * FROM {self.path} WHERE ({' OR '.join(ranges)}){extra} {tail}", params

    def _day_window(self, schema: Any, full_bytes: int, budget: int) -> _Window:
        from src.identifier_validation import validate_quoted_identifier

        candidates = [
            f
            for f in (schema or [])
            if str(getattr(f, "field_type", "") or "").upper() in _DATE_COLUMN_TYPES
            and str(getattr(f, "mode", "") or "").upper() != "REPEATED"
            and validate_quoted_identifier(f.name, "column")
        ][:_MAX_DATE_COLUMNS]
        if not candidates:
            raise _WindowUnavailable("sampling_unsupported")
        dry_runs = 0
        over_budget = False

        def day_bytes(column: Any, day: date) -> int | None:
            nonlocal dry_runs
            dry_runs += 1
            sql, params = self._day_window_sql(column, [day])
            try:
                return _bytes_of(self._dry_run(sql, params))
            except NativePreviewFailed:
                return None

        today = datetime.now(UTC).date()
        for column in candidates:
            if dry_runs >= _MAX_WINDOW_DRY_RUNS:
                break
            first = day_bytes(column, today)
            if first is None or first > full_bytes * _PRUNED_FRACTION:
                continue
            with_data: dict[date, int] = {today: first} if first > 0 else {}
            for offset in _HISTORY_PROBE_OFFSETS:
                if dry_runs >= _MAX_WINDOW_DRY_RUNS:
                    break
                day = today - timedelta(days=offset)
                found = day_bytes(column, day)
                if found:
                    with_data[day] = found
            if not with_data:
                continue
            oldest = min(with_data)
            span = (max(with_data) - oldest).days
            draws = 0
            while span > 0 and draws < _MAX_RANDOM_DAY_DRAWS and dry_runs < _MAX_WINDOW_DRY_RUNS:
                draws += 1
                day = oldest + timedelta(days=self.random.randint(0, span))
                if day in with_data:
                    continue
                found = day_bytes(column, day)
                if found:
                    with_data[day] = found
            pool = list(with_data.items())
            self.random.shuffle(pool)
            chosen: list[date] = []
            spent = 0
            for day, cost in pool:
                if spent + cost > budget:
                    continue
                chosen.append(day)
                spent += cost
                if len(chosen) >= _MAX_WINDOW_DAYS:
                    break
            if not chosen:
                over_budget = True
                continue
            chosen.sort()
            sql, params = self._day_window_sql(column, chosen)
            try:
                estimated = _bytes_of(self._dry_run(sql, params))
            except NativePreviewFailed:
                continue
            return _Window(
                sql, params, estimated, "partition_days", column=column.name, days=[d.isoformat() for d in chosen]
            )
        raise _WindowUnavailable("window_too_expensive" if over_budget else "no_partitioned_window")

    def _plan_window(
        self,
        first: NativePersona,
        persona_count: int,
        max_bytes: int,
        counts_estimate: int,
        full_bytes: int,
        base_schema: Any,
    ) -> tuple[_Window, Any, int]:
        from connectors.bigquery.access import BqRowsUnencodable, bq_rows_query_parameter

        if not base_schema:
            raise _WindowUnavailable("sampling_unsupported")
        budget = (max_bytes or DEFAULT_MAX_BYTES) // _SAMPLE_BUDGET_DIVISOR
        try:
            window = self._block_window(full_bytes, budget) or self._day_window(base_schema, full_bytes, budget)
        except NativePreviewFailed:
            raise _WindowUnavailable("sampling_unsupported")

        base_param: Any = None
        sample_bytes = 0
        if self.shadowed_sql is not None:
            try:
                base_param = bq_rows_query_parameter(BASE_SAMPLE_PARAMETER, base_schema, [{}])
                sample_bytes = _bytes_of(
                    self._dry_run(self.shadowed_sample_sql(), self._query_parameters(first, [base_param]))
                )
            except (BqRowsUnencodable, NativePreviewFailed):
                logger.info("access-policy native preview: base window not encodable for %s", self.table_id)
                base_param = None
        if base_param is None:
            try:
                sample_bytes = _bytes_of(self._dry_run(self.policied_sample_sql(), self._query_parameters(first)))
            except NativePreviewFailed:
                raise _WindowUnavailable("sampling_unsupported")
        cost = window.estimated_bytes + persona_count * sample_bytes
        if max_bytes and counts_estimate + cost > max_bytes:
            raise _WindowUnavailable("window_too_expensive")
        return window, base_param, cost

    def _require_filter(self, column: str | None) -> None:
        from src.identifier_validation import validate_quoted_identifier

        if not column or "," in column or not validate_quoted_identifier(column, "column"):
            named = f" ({column})" if column else ""
            raise NativePreviewRefused(
                "policy_preview_partition_filter_required",
                f"table {self.table_id!r} on bigquery answers only a query that filters its partition "
                f"column{named}, and the preview cannot add that filter to its counts",
            )
        self.filter_column = column

    def _price_counts(self, first: NativePersona) -> tuple[Any, int | None, int | None]:
        for _attempt in range(2):
            try:
                probe = self._dry_run(self.probe_sql(), self._query_parameters(first))
                count_estimate = _estimate_of(self._dry_run(self.count_sql(), self._query_parameters(first)))
                total_estimate = _estimate_of(self._dry_run(self.total_sql()))
                return probe, count_estimate, total_estimate
            except NativePreviewFailed as exc:
                required = _partition_filter_column(exc.cause)
                if required is None:
                    raise
                if self.filter_column is not None:
                    raise NativePreviewRefused(
                        "policy_preview_partition_filter_required",
                        f"table {self.table_id!r} on bigquery answers only a query that filters its partition "
                        f"column ({required}); the preview counts rows where {self.filter_column} is not null, "
                        "which this policy does not allow",
                    ) from exc
                self._require_filter(required)
        raise AssertionError("unreachable")

    def _verdict(self, rows_visible: int | None, rows_total: int) -> str | None:
        if not self.identity_only or rows_visible is None:
            return None
        if rows_visible == 0:
            return "no_rows"
        return "all_rows" if rows_visible == rows_total else "some_rows"

    def _run_persona(
        self,
        persona: NativePersona,
        window: _Window | None,
        base_param: Any,
        comparable: bool,
        max_bytes: int,
        sink: dict[str, Any],
    ) -> NativePersonaResult:
        rows_visible = _count_of(
            self._run(self.count_sql(), self._query_parameters(persona), max_bytes=max_bytes, sink=sink)
        )
        sample_rows: list[dict[str, Any]] = []
        if window is not None and base_param is not None:
            sample_rows = _records(self._run_shadowed_sample(persona, base_param, max_bytes=max_bytes, sink=sink))
        elif window is not None:
            sample_rows = _records(
                self._run(self.policied_sample_sql(), self._query_parameters(persona), max_bytes=max_bytes, sink=sink)
            )
        return NativePersonaResult(rows_visible, sample_rows, comparable)

    def run(
        self, personas: list[NativePersona], *, with_samples: bool = True, continue_on_persona_error: bool = False
    ) -> NativePreviewResult:
        from src.source_access import bq_references

        with bq_references.statement_scope():
            return self._run_personas(
                personas, with_samples=with_samples, continue_on_persona_error=continue_on_persona_error
            )

    def _run_personas(
        self, personas: list[NativePersona], *, with_samples: bool, continue_on_persona_error: bool
    ) -> NativePreviewResult:
        from connectors.bigquery.access import BqRowsUnencodable, bq_rows_query_parameter, bq_table_metadata

        max_personas, max_bytes = preview_caps()
        if len(personas) > max_personas:
            raise NativePreviewRefused(
                "policy_preview_too_many_personas",
                f"previewing the access policy for table {self.table_id!r} natively on bigquery would run "
                f"{len(personas)} persona(s), more than access_policies.native_preview_max_personas "
                f"({max_personas}); narrow the persona set or raise the cap",
            )
        metadata = bq_table_metadata(self.bq, self.table_ref) or {}
        self.object_type = metadata.get("table_type")
        self.num_bytes = int(metadata.get("num_bytes") or 0)
        if metadata.get("require_partition_filter"):
            self._require_filter(metadata.get("partition_field"))

        first = personas[0] if personas else NativePersona(label="")
        probe, count_estimate, total_estimate = self._price_counts(first)
        columns = [
            {"name": f.name, "type": str(getattr(f, "field_type", "") or "")}
            for f in (getattr(probe, "schema", None) or [])
        ]
        try:
            full_probe = self._dry_run(self.full_probe_sql())
            full_estimate = _estimate_of(full_probe)
            base_schema = getattr(full_probe, "schema", None)
        except NativePreviewFailed:
            full_estimate, base_schema = None, None

        blind = None in (count_estimate, total_estimate) or (bool(self.num_bytes) and not full_estimate)
        if self.object_type == "EXTERNAL" or blind:
            self.price_source = "unknown"
        estimated: int | None = None
        job_limit = max_bytes
        if self.price_source == "unknown":
            if max_bytes:
                job_limit = max(1, max_bytes // (1 + len(personas)))
        else:
            estimated = int(total_estimate or 0) + len(personas) * int(count_estimate or 0)
            if max_bytes and estimated > max_bytes:
                raise NativePreviewRefused(
                    "policy_preview_too_expensive",
                    f"counting the rows each persona sees for table {self.table_id!r} natively on bigquery would "
                    f"process about {estimated} bytes, more than access_policies.native_preview_max_bytes "
                    f"({max_bytes}); narrow the persona set or raise the cap",
                )

        window: _Window | None = None
        skipped: str | None = None
        base_param: Any = None
        if with_samples and self.identity_only:
            skipped = "identity_only_policy"
        elif with_samples and estimated is None:
            skipped = "window_price_unknown"
        elif with_samples and estimated is not None:
            try:
                window, base_param, window_cost = self._plan_window(
                    first, len(personas), max_bytes, estimated, int(full_estimate or 0), base_schema
                )
                estimated += window_cost
            except _WindowUnavailable as exc:
                skipped = exc.reason

        sink: dict[str, Any] = {"job_ids": [], "bytes_billed": 0}
        rows_total = _count_of(self._run(self.total_sql(), [], max_bytes=job_limit, sink=sink))

        base_rows: list[dict[str, Any]] = []
        comparable = False
        if window is not None:
            window_limit = window.max_bytes_billed if (max_bytes and window.max_bytes_billed) else job_limit
            try:
                base_rows = _records(self._run(window.sql, window.query_parameters, max_bytes=window_limit, sink=sink))
            except NativePreviewFailed as exc:
                logger.info(
                    "access-policy native preview: sample window failed for %s: %s",
                    self.table_id,
                    type(exc.cause).__name__,
                )
                window = None
                skipped = "window_failed"
        if window is not None:
            if base_param is not None:
                try:
                    base_param = bq_rows_query_parameter(BASE_SAMPLE_PARAMETER, base_schema, base_rows)
                    comparable = True
                except BqRowsUnencodable:
                    base_param = None
            if base_param is None and window.method == "limit":
                comparable = len(base_rows) < self.sample_limit

        results: list[NativePersonaResult] = []
        for persona in personas:
            try:
                result = self._run_persona(persona, window, base_param, comparable, job_limit, sink)
            except NativePreviewFailed as exc:
                if not continue_on_persona_error:
                    raise
                result = NativePersonaResult(None, [], comparable, error=exc.cause)
            result.row_verdict = self._verdict(result.rows_visible, rows_total)
            results.append(result)

        return NativePreviewResult(
            rows_total=rows_total,
            columns=columns,
            base_sample_rows=base_rows,
            personas=results,
            estimated_bytes=estimated,
            bytes_billed=int(sink["bytes_billed"]),
            job_ids=list(sink["job_ids"]),
            sample_method=window.method if window is not None else None,
            sample_percent=window.percent if window is not None else None,
            sample_skipped_reason=skipped,
            sample_column=window.column if window is not None else None,
            sample_days=list(window.days) if window is not None else [],
            estimate_source=self.price_source,
            object_type=self.object_type,
            count_filter_column=self.filter_column,
        )


def _estimate_of(job: Any) -> int | None:
    total = getattr(job, "total_bytes_processed", None)
    if total is None:
        return None
    try:
        return int(total)
    except (TypeError, ValueError):
        return None


def _partition_filter_column(cause: Exception) -> str | None:
    found = _PARTITION_FILTER_ERROR.search(str(cause))
    return found.group(1) if found else None


def _bytes_of(job: Any) -> int:
    total = getattr(job, "total_bytes_processed", None)
    try:
        return int(total or 0)
    except (TypeError, ValueError):
        return 0


def _count_of(table: Any) -> int:
    rows = table.to_pylist() if hasattr(table, "to_pylist") else list(table)
    if not rows:
        return 0
    first = rows[0]
    value = next(iter(first.values())) if isinstance(first, dict) else first[0]
    return int(value or 0)


def _records(table: Any) -> list[dict[str, Any]]:
    return [dict(r) for r in table.to_pylist()]
