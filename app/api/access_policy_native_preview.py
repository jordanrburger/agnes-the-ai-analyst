from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)

NATIVE_PREVIEW_SWITCH = "access_policy_native_preview"
DEFAULT_MAX_PERSONAS = 10
DEFAULT_MAX_BYTES = 10 * 2**30
BASE_SAMPLE_PARAMETER = "__agnes_policy_base"
_SAMPLE_BUDGET_DIVISOR = 16
_MIN_SAMPLE_PERCENT = 0.01


class NativePreviewRefused(Exception):
    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}")


class NativePreviewFailed(Exception):
    def __init__(self, cause: Exception) -> None:
        self.cause = cause
        super().__init__(type(cause).__name__)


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


@dataclass
class NativePreviewResult:
    rows_total: int
    columns: list[dict[str, Any]]
    base_sample_rows: list[dict[str, Any]]
    personas: list[NativePersonaResult]
    estimated_bytes: int
    bytes_billed: int
    job_ids: list[str]
    sample_method: str | None
    sample_percent: float | None

    def execution(self) -> dict[str, Any]:
        return {
            "dialect": "bigquery",
            "estimated_bytes": int(self.estimated_bytes),
            "bytes_billed": int(self.bytes_billed),
            "job_ids": list(self.job_ids),
            "sample_method": self.sample_method,
            "sample_percent": self.sample_percent,
        }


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
        from src.access_policy import transpile_policy_sql
        from src.identifier_validation import validate_quoted_identifier

        self.row = row
        self.table_id = str(row["id"])
        self.user = user
        self.bq = bq
        self.policy_sql = policy_sql
        self.referenced = set(referenced)
        self.sample_limit = int(sample_limit)
        self.labels = job_labels_for(user, "query")
        self.view_name, self.alias_names = _policy_preview_names(row)
        if not all(validate_quoted_identifier(n, "table name") for n in (self.view_name, *self.alias_names)):
            raise NativePreviewRefused(
                "policy_preview_native_unavailable",
                f"table {self.table_id!r} has a name that cannot be addressed safely",
            )
        self.path = _physical_path(row, bq)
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

    def count_sql(self) -> str:
        return f"SELECT COUNT(*) FROM ({self.native_sql}) AS __agnes_policy_preview__"

    def probe_sql(self) -> str:
        return f"SELECT * FROM ({self.native_sql}) AS __agnes_policy_preview__ LIMIT 0"

    def total_sql(self) -> str:
        return f"SELECT COUNT(*) FROM {self.path}"

    def policied_sample_sql(self) -> str:
        return f"SELECT * FROM ({self.native_sql}) AS __agnes_policy_preview__ LIMIT {int(self.sample_limit)}"

    def base_sample_sql(self, percent: float | None) -> str:
        sample = f" TABLESAMPLE SYSTEM ({percent:g} PERCENT)" if percent is not None else ""
        return f"SELECT * FROM {self.path}{sample} LIMIT {int(self.sample_limit)}"

    def shadowed_sample_sql(self) -> str:
        base = f"SELECT * FROM UNNEST(@{BASE_SAMPLE_PARAMETER})"
        ctes = ", ".join(f"`{n}` AS ({base})" for n in (self.view_name, *self.alias_names))
        return f"WITH {ctes} SELECT * FROM ({self.shadowed_sql}) AS __agnes_policy_preview__ LIMIT {int(self.sample_limit)}"

    def _dry_run(self, sql: str, query_parameters: list | None = None) -> Any:
        from connectors.bigquery.access import dry_run_query_job

        try:
            return dry_run_query_job(self.bq, sql, labels=self.labels, query_parameters=query_parameters or [])
        except Exception as exc:
            raise NativePreviewFailed(exc) from exc

    def _run(self, sql: str, query_parameters: list, *, max_bytes: int, sink: dict[str, Any]) -> Any:
        from connectors.bigquery.access import run_bq_query_to_arrow
        from src.source_access import bq_references
        from src.source_access.refusals import SourceAccessRefusal

        try:
            bq_references.assert_service_statement(
                self.user, self.bq, sql, labels=self.labels, query_parameters=query_parameters
            )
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

    def _sample_percent(self, full_bytes: int, max_bytes: int) -> float | None:
        budget = (max_bytes or DEFAULT_MAX_BYTES) // _SAMPLE_BUDGET_DIVISOR
        if full_bytes <= budget:
            return None
        return max(_MIN_SAMPLE_PERCENT, math.floor(100.0 * budget / full_bytes * 100) / 100)

    def _run_persona(
        self,
        persona: NativePersona,
        with_samples: bool,
        base_param: Any,
        comparable: bool,
        max_bytes: int,
        sink: dict[str, Any],
    ) -> NativePersonaResult:
        rows_visible = _count_of(
            self._run(self.count_sql(), self._query_parameters(persona), max_bytes=max_bytes, sink=sink)
        )
        sample_rows: list[dict[str, Any]] = []
        if with_samples and base_param is not None:
            sample_rows = _records(
                self._run(
                    self.shadowed_sample_sql(),
                    self._query_parameters(persona, [base_param]),
                    max_bytes=max_bytes,
                    sink=sink,
                )
            )
        elif with_samples:
            sample_rows = _records(
                self._run(self.policied_sample_sql(), self._query_parameters(persona), max_bytes=max_bytes, sink=sink)
            )
        return NativePersonaResult(rows_visible, sample_rows, comparable)

    def run(
        self, personas: list[NativePersona], *, with_samples: bool = True, continue_on_persona_error: bool = False
    ) -> NativePreviewResult:
        from connectors.bigquery.access import BqRowsUnencodable, bq_rows_query_parameter

        max_personas, max_bytes = preview_caps()
        if len(personas) > max_personas:
            raise NativePreviewRefused(
                "policy_preview_too_many_personas",
                f"previewing the access policy for table {self.table_id!r} natively on bigquery would run "
                f"{len(personas)} persona(s), more than access_policies.native_preview_max_personas "
                f"({max_personas}); narrow the persona set or raise the cap",
            )
        first = personas[0] if personas else NativePersona(label="")
        probe = self._dry_run(self.probe_sql(), self._query_parameters(first))
        columns = [
            {"name": f.name, "type": str(getattr(f, "field_type", "") or "")}
            for f in (getattr(probe, "schema", None) or [])
        ]
        count_bytes = _bytes_of(self._dry_run(self.count_sql(), self._query_parameters(first)))
        total_bytes = _bytes_of(self._dry_run(self.total_sql()))
        estimated = total_bytes + len(personas) * count_bytes

        sample_method: str | None = None
        sample_percent: float | None = None
        base_sql: str | None = None
        base_param: Any = None
        shadowed_bytes = 0
        base_schema: Any = None
        if with_samples:
            full_probe = self._dry_run(f"SELECT * FROM {self.path}")
            full_bytes = _bytes_of(full_probe)
            base_schema = getattr(full_probe, "schema", None)
            sample_percent = self._sample_percent(full_bytes, max_bytes)
            base_bytes: int | None = None
            if sample_percent is not None:
                try:
                    reported = _bytes_of(self._dry_run(self.base_sample_sql(sample_percent)))
                    base_bytes = min(reported, math.ceil(full_bytes * sample_percent / 100.0))
                    base_sql = self.base_sample_sql(sample_percent)
                    sample_method = "tablesample"
                except NativePreviewFailed:
                    logger.info("access-policy native preview: TABLESAMPLE unavailable for %s", self.table_id)
                    sample_percent = None
            if base_sql is None:
                base_sql = self.base_sample_sql(None)
                base_bytes = _bytes_of(self._dry_run(base_sql))
                sample_method = "limit"
            estimated += int(base_bytes or 0)
            if self.shadowed_sql is not None:
                try:
                    base_param = bq_rows_query_parameter(BASE_SAMPLE_PARAMETER, base_schema, [{}])
                    shadowed_bytes = _bytes_of(
                        self._dry_run(self.shadowed_sample_sql(), self._query_parameters(first, [base_param]))
                    )
                except (BqRowsUnencodable, NativePreviewFailed):
                    logger.info("access-policy native preview: base window not encodable for %s", self.table_id)
                    base_param = None
            if base_param is None:
                shadowed_bytes = _bytes_of(self._dry_run(self.policied_sample_sql(), self._query_parameters(first)))
            estimated += len(personas) * shadowed_bytes

        if max_bytes and estimated > max_bytes:
            raise NativePreviewRefused(
                "policy_preview_too_expensive",
                f"previewing the access policy for table {self.table_id!r} natively on bigquery would process "
                f"about {estimated} bytes, more than access_policies.native_preview_max_bytes ({max_bytes}); "
                "narrow the persona set or raise the cap",
            )

        sink: dict[str, Any] = {"job_ids": [], "bytes_billed": 0}
        rows_total = _count_of(self._run(self.total_sql(), [], max_bytes=max_bytes, sink=sink))

        base_rows: list[dict[str, Any]] = []
        comparable = False
        if with_samples and base_sql is not None:
            base_table = self._run(base_sql, [], max_bytes=max_bytes, sink=sink)
            base_rows = _records(base_table)
            if base_param is not None:
                try:
                    base_param = bq_rows_query_parameter(BASE_SAMPLE_PARAMETER, base_schema, base_rows)
                    comparable = True
                except BqRowsUnencodable:
                    base_param = None
            if base_param is None and sample_method == "limit":
                comparable = len(base_rows) < self.sample_limit

        results: list[NativePersonaResult] = []
        for persona in personas:
            try:
                results.append(self._run_persona(persona, with_samples, base_param, comparable, max_bytes, sink))
            except NativePreviewFailed as exc:
                if not continue_on_persona_error:
                    raise
                results.append(NativePersonaResult(None, [], comparable, error=exc.cause))

        return NativePreviewResult(
            rows_total=rows_total,
            columns=columns,
            base_sample_rows=base_rows,
            personas=results,
            estimated_bytes=int(estimated),
            bytes_billed=int(sink["bytes_billed"]),
            job_ids=list(sink["job_ids"]),
            sample_method=sample_method,
            sample_percent=sample_percent,
        )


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
