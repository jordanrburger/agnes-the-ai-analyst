import base64
import logging
import re
import unicodedata
from collections.abc import Iterable
from datetime import UTC, datetime
from functools import cached_property
from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.metric_approvals import require_metric_governance
from app.api.metric_catalog_models import OwnerRef
from app.auth.access import is_admin_session, require_admin
from app.auth.dependencies import _get_db, get_current_user, require_person_credential
from app.auth.session_principal import PRINCIPAL_TYPES
from src.audit_helpers import client_kind_from_user, log_safe
from src.query_inputs import InputRelation, input_refusal
from src.rbac import get_accessible_tables, table_not_in_stack_message
from src.repositories import (
    certified_queries_repo,
    metric_reference_links_repo,
    metric_repo,
    table_registry_repo,
    users_repo,
)
from src.repositories.certified_queries_pg import DefinitionChanged, SlugTaken
from src.semantic import certified_query as binder
from src.semantic import certified_query_checks as checks
from src.semantic import certified_query_inputs as query_inputs
from src.semantic import certified_result as results
from src.semantic.certified_query import CertifiedQueryError
from src.semantic.execution_category import CategorizedHTTPException, execution_failure_category

logger = logging.getLogger(__name__)

router = APIRouter(tags=["certified-queries"], dependencies=[Depends(require_metric_governance)])
admin_router = APIRouter(
    tags=["certified-queries"], dependencies=[Depends(require_admin), Depends(require_metric_governance)]
)

EXECUTION_TIMEOUT_S = 60
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
_HEX_ID = re.compile(r"^[0-9a-f]{32}$")
MAX_LIST = 500
STATE_CERTIFIED = "certified"
STATE_STALE = "stale"
STATE_UNCERTIFIED = "uncertified"
DEFAULT_RUN_MAX_ROWS = 1000


class CertifiedQueryCreateBody(BaseModel):
    slug: str = Field(min_length=1, max_length=63)
    title: str = Field(min_length=1, max_length=200)
    question: str = Field(min_length=1, max_length=2000)
    sql: str = Field(min_length=1, max_length=binder.MAX_SQL_CHARS)
    parameters: list[dict[str, Any]] = Field(default_factory=list)
    inputs: list[dict[str, Any]] = Field(
        default_factory=list,
        description="MCP tool calls the SQL reads by name, each an Artifact fetch spec whose string arguments may "
        'bind a declared parameter as "$name". Needs the certified_query_mcp_inputs switch.',
    )
    metric_id: str | None = Field(default=None, max_length=256)


class CertifiedQueryUpdateBody(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    question: str | None = Field(default=None, min_length=1, max_length=2000)
    sql: str | None = Field(default=None, min_length=1, max_length=binder.MAX_SQL_CHARS)
    parameters: list[dict[str, Any]] | None = None
    inputs: list[dict[str, Any]] | None = None
    metric_id: str | None = Field(default=None, max_length=256)


class CertifiedQueryOwnerBody(BaseModel):
    owner: str = Field(min_length=1, max_length=320)


class CertifiedQueryRefreshPolicyBody(BaseModel):
    refresh_on_open: bool


class CertifiedQueryCertifyBody(BaseModel):
    reference_params: dict[str, Any] = Field(default_factory=dict)
    expected_result: dict[str, Any]
    tolerance: dict[str, Any] | None = None
    expected_definition_hash: str = Field(min_length=1, max_length=128)


class CertifiedQueryRevokeBody(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class CertifiedQueryCertification(BaseModel):
    state: Literal["certified", "stale", "uncertified"]
    reason: str | None = None
    certification_id: str | None = None
    definition_hash: str | None = None
    reference_owner: OwnerRef | None = None
    certified_by: str | None = None
    certified_by_email: str | None = None
    certified_at: datetime | None = None
    admin_override: bool | None = None


class CertifiedQueryCapabilities(BaseModel):
    can_manage: bool


class CertifiedQueryReference(BaseModel):
    certification_id: str
    params: dict[str, Any]
    expected_result: dict[str, Any]
    tolerance: dict[str, Any]
    input_fingerprints: dict[str, dict[str, Any]] | None = Field(
        default=None,
        description="Per input name, the data this certification was made on: {row_count, rows_sha256, fetched_at}. "
        "Null for a query without inputs and for a certification made before fingerprints were stored.",
    )


class CertifiedQuerySummary(BaseModel):
    id: str
    slug: str
    title: str
    question: str
    parameters: list[dict[str, Any]]
    metric_id: str | None = Field(
        default=None,
        description="Informational label only. It couples nothing; a metric is coupled to a query on the metric "
        "(PUT /api/metric-approvals/{metric_id}/reference) and those metrics are listed in linked_metric_ids.",
    )
    owner: OwnerRef | None = None
    definition_hash: str
    refresh_on_open: bool = Field(
        default=False,
        description="Whether a report refreshes this query's numbers when a reader opens it, while the "
        "certification is current and its daily check is healthy.",
    )
    created_by: str
    created_by_email: str | None = None
    created_at: datetime
    updated_at: datetime
    certification: CertifiedQueryCertification
    capabilities: CertifiedQueryCapabilities


class CertifiedQueryCheckHealth(BaseModel):
    health: Literal["healthy", "missing", "lapsed"]
    reason: str | None = None
    status: Literal["ok", "mismatch", "error"] | None = None
    last_check_at: datetime | None = None
    next_sweep_at: datetime | None = Field(
        default=None,
        description="Estimate of the next scheduled check sweep; null when no artifact uses the query and it "
        "has no inputs, because such a query is not checked automatically.",
    )
    inputs_changed: list[str] | None = Field(
        default=None,
        description="Names of the inputs whose rows in the last check differ from the rows the query was certified "
        "on, sorted; null for a query without inputs. It never changes the check status.",
    )


class CertifiedQueryDetail(CertifiedQuerySummary):
    sql: str
    inputs: list[dict[str, Any]] = Field(
        default_factory=list, description="The declared MCP inputs the SQL reads by name; empty when none."
    )
    reference: CertifiedQueryReference | None = None
    linked_metric_ids: list[str] = Field(default_factory=list)
    check: CertifiedQueryCheckHealth | None = None


class CertifiedQueryCheckQueued(BaseModel):
    status: Literal["queued"]
    certification_id: str
    job_id: str | None = None


class CertifiedQueryRunBody(BaseModel):
    params: dict[str, Any] = Field(
        default_factory=dict, description="A value for each declared parameter; a parameter left out takes its default."
    )


class CertifiedQueryInputMeta(BaseModel):
    name: str
    row_count: int
    pages: int
    complete: bool = Field(description="Always true: a run never uses an input whose whole answer did not arrive.")
    fetched_at: datetime
    missing_columns: list[str] = Field(
        default_factory=list,
        description="Declared columns whose path was in no row of the answer; the run loaded them as empty values, "
        "so a number computed from them is not the certified one.",
    )


class CertifiedQueryRunResult(BaseModel):
    id: str
    slug: str
    columns: list[str]
    rows: list[list[Any]]
    row_count: int
    truncated: bool = Field(description="True when the result had more rows than certified_queries.run_max_rows.")
    row_scope: dict[str, Any] | None = Field(
        default=None,
        description="Present when an access policy filtered the rows of a table the query read, as on POST "
        "/api/query: {policied_tables, note}. The result is then the caller's slice, not the certified whole.",
    )
    certification: CertifiedQueryCertification
    check: CertifiedQueryCheckHealth | None = None
    inputs_meta: list[CertifiedQueryInputMeta] = Field(
        default_factory=list, description="One entry per input, fetched by this run; empty for a query without inputs."
    )
    source: Literal["server"] = Field(default="server", description="Where the answer came from: always the server.")


class CertifiedQueryList(BaseModel):
    data: list[CertifiedQuerySummary]
    has_more: bool
    next_cursor: str | None = None


def _coded(status_code: int, code: str, message: str, **extra: Any) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message, **extra})


def _validated_title(title: str) -> str:
    title = title.strip()
    if all(ch.isspace() or unicodedata.category(ch) == "Cf" for ch in title):
        raise _coded(
            400, "certified_query_title_empty", "a certified query needs a title with at least one visible character"
        )
    return title


def _execution_failed(message: str, category: str | None) -> CategorizedHTTPException:
    return CategorizedHTTPException(
        422, {"code": "reference_execution_failed", "message": message}, failure_category=category
    )


def _invalid(exc: CertifiedQueryError) -> HTTPException:
    return _coded(422, exc.code, exc.message, **exc.extra)


def _pg_ready(user: dict = Depends(require_person_credential)) -> dict:
    certified_queries_repo()
    return user


def _pg_ready_admin(user: dict = Depends(require_admin), _person: dict = Depends(require_person_credential)) -> dict:
    certified_queries_repo()
    return user


def _pg_ready_read(user: Any = Depends(get_current_user)) -> Any:
    certified_queries_repo()
    return user


class _CatalogSnapshot:
    def __init__(self) -> None:
        self._repo = table_registry_repo()
        self._rows = list(self._repo.list_all())

    def list_all(self) -> list[dict[str, Any]]:
        return self._rows

    def __getattr__(self, name: str) -> Any:
        return getattr(self._repo, name)


def _query_tables(sql: str, catalog: _CatalogSnapshot, input_names: frozenset[str]) -> list[str] | None:
    from app.api.query import UnresolvedTableDependency, resolve_table_dependencies

    try:
        return resolve_table_dependencies(binder.dependency_sql(sql), catalog=catalog, skip_names=input_names)
    except (UnresolvedTableDependency, CertifiedQueryError):
        return None


class _Reach:
    def __init__(self, user: Any, conn: duckdb.DuckDBPyConnection | None):
        self.user = user
        self.conn = conn
        self.allowed = get_accessible_tables(user, conn)
        self.allowed_set = None if self.allowed is None else set(self.allowed)

    @cached_property
    def catalog(self) -> _CatalogSnapshot:
        return _CatalogSnapshot()

    def readable(self, sql: str, input_names: frozenset[str] = frozenset()) -> bool:
        if self.allowed_set is None:
            return True
        tables = _query_tables(sql, self.catalog, input_names)
        return tables is not None and all(t in self.allowed_set for t in tables)

    def require(self, sql: str, input_names: frozenset[str] = frozenset()) -> None:
        if self.allowed_set is None:
            return
        from app.api.query import UnresolvedTableDependency, resolve_table_dependencies

        try:
            tables = resolve_table_dependencies(
                binder.dependency_sql(sql), catalog=self.catalog, skip_names=input_names
            )
        except UnresolvedTableDependency as exc:
            raise _coded(422, "unresolved_table", f"cannot resolve table reference {exc.reference!r}") from None
        except CertifiedQueryError as exc:
            raise _invalid(exc) from None
        for table in tables:
            if table not in self.allowed_set:
                raise HTTPException(status_code=403, detail=table_not_in_stack_message(table, self.user))


def can_manage(user: Any, query: dict[str, Any]) -> bool:
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        return False
    if is_admin_session(user):
        return True
    return query.get("owner_user_id") is not None and user.get("id") == query["owner_user_id"]


def can_see_reference(user: Any, cert: dict[str, Any]) -> bool:
    if isinstance(user, PRINCIPAL_TYPES) or not isinstance(user, dict):
        return False
    return is_admin_session(user) or user.get("id") == cert["reference_owner_user_id"]


def _certification_block(
    query: dict[str, Any], cert: dict[str, Any] | None, people: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    if cert is None:
        return {"state": STATE_UNCERTIFIED}
    reason = None
    if cert["definition_hash"] != query["definition_hash"]:
        reason = "definition_changed"
    elif cert["reference_owner_user_id"] != query.get("owner_user_id"):
        reason = "owner_changed"
    return {
        "state": STATE_STALE if reason else STATE_CERTIFIED,
        "reason": reason,
        "certification_id": cert["id"],
        "definition_hash": cert["definition_hash"],
        "reference_owner": {
            "user_id": cert["reference_owner_user_id"],
            "email": _person(people, cert["reference_owner_user_id"]).get("email"),
        },
        "certified_by": cert["certified_by"],
        "certified_by_email": _person(people, cert["certified_by"]).get("email"),
        "certified_at": cert["certified_at"],
        "admin_override": cert["admin_override"],
    }


def _person(people: dict[str, dict[str, Any]], user_id: str | None) -> dict[str, Any]:
    return people.get(user_id or "") or {}


def _people(queries: list[dict[str, Any]], certs: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    ids: set[str] = set()
    for q in queries:
        ids.add(q["created_by"])
        if q.get("owner_user_id"):
            ids.add(q["owner_user_id"])
    for c in certs.values():
        ids.add(c["certified_by"])
        ids.add(c["reference_owner_user_id"])
    return users_repo().get_info_by_ids(sorted(ids)) if ids else {}


def _summary(
    query: dict[str, Any], cert: dict[str, Any] | None, people: dict[str, dict[str, Any]], user: Any
) -> dict[str, Any]:
    owner_id = query.get("owner_user_id")
    return {
        "id": query["id"],
        "slug": query["slug"],
        "title": query["title"],
        "question": query["question"],
        "parameters": query["parameters"],
        "metric_id": query.get("metric_id"),
        "owner": {
            "user_id": owner_id,
            "email": _person(people, owner_id).get("email"),
            "name": _person(people, owner_id).get("name"),
        }
        if owner_id
        else None,
        "definition_hash": query["definition_hash"],
        "refresh_on_open": bool(query.get("refresh_on_open")),
        "created_by": query["created_by"],
        "created_by_email": _person(people, query["created_by"]).get("email"),
        "created_at": query["created_at"],
        "updated_at": query["updated_at"],
        "certification": _certification_block(query, cert, people),
        "capabilities": {"can_manage": can_manage(user, query)},
    }


def _linked_metric_ids(query_id: str, user: Any, reach: _Reach) -> list[str]:
    from app.api.metric_catalog import readable_metric

    links = metric_reference_links_repo().list_for_query(query_id)
    return [link["metric_id"] for link in links if readable_metric(link["metric_id"], user, reach.conn) is not None]


def _check_health(query: dict[str, Any], cert: dict[str, Any] | None) -> dict[str, Any] | None:
    if cert is None:
        return None
    now = datetime.now(UTC)
    check = certified_queries_repo().get_check(cert["id"])
    health = checks.evaluate_health(query, cert, check, now).as_dict()
    health["next_sweep_at"] = checks.next_scheduled_sweep(query["id"], now)
    if query.get("inputs"):
        health["inputs_changed"] = query_inputs.inputs_changed(check)
    return health


def _detail(query: dict[str, Any], user: Any, reach: _Reach) -> dict[str, Any]:
    repo = certified_queries_repo()
    cert = repo.newest_active_certifications([query["id"]]).get(query["id"])
    people = _people([query], {query["id"]: cert} if cert else {})
    body = _summary(query, cert, people, user)
    body["sql"] = query["sql"]
    body["inputs"] = query.get("inputs") or []
    body["reference"] = None
    body["linked_metric_ids"] = _linked_metric_ids(query["id"], user, reach)
    body["check"] = _check_health(query, cert)
    if cert is not None and can_see_reference(user, cert):
        body["reference"] = {
            "certification_id": cert["id"],
            "params": cert["reference_params"],
            "expected_result": cert["expected_result"],
            "tolerance": cert["tolerance"],
            "input_fingerprints": cert.get("input_fingerprints"),
        }
    return body


def _find(ref: str) -> dict[str, Any] | None:
    repo = certified_queries_repo()
    query = repo.get(ref) if _HEX_ID.match(ref) else None
    return query or repo.get_by_slug(ref)


def readable_certified_query(query_id: str, user: Any, conn: duckdb.DuckDBPyConnection | None) -> dict[str, Any] | None:
    query = certified_queries_repo().get(query_id)
    if query is None or not readable_query_ids([query], user, conn):
        return None
    return query


def readable_query_ids(
    queries: Iterable[dict[str, Any]], user: Any, conn: duckdb.DuckDBPyConnection | None
) -> set[str]:
    queries = list(queries)
    if not queries:
        return set()
    reach = _Reach(user, conn)
    return {str(q["id"]) for q in queries if reach.readable(q["sql"], query_inputs.names(q.get("inputs")))}


def _load_visible(ref: str, reach: _Reach) -> dict[str, Any]:
    query = _find(ref)
    if query is None or not reach.readable(query["sql"], query_inputs.names(query.get("inputs"))):
        raise _coded(404, "certified_query_not_found", "no such certified query")
    return query


def _load_managed(ref: str, user: Any, reach: _Reach) -> dict[str, Any]:
    query = _load_visible(ref, reach)
    if not can_manage(user, query):
        raise _coded(403, "certified_query_forbidden", "only the query owner or an admin can do that")
    reach.require(query["sql"], query_inputs.names(query.get("inputs")))
    return query


def normalize_run_max_rows(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("certified_queries.run_max_rows must be a whole number of rows, at least 1")
    try:
        rows = int(value)
    except ValueError:
        raise ValueError("certified_queries.run_max_rows must be a whole number of rows, at least 1") from None
    if rows < 1:
        raise ValueError("certified_queries.run_max_rows must be a whole number of rows, at least 1")
    return rows


def run_max_rows() -> int:
    from app.api.query import _max_query_rows
    from app.instance_config import get_value

    raw = get_value("certified_queries", "run_max_rows", default=DEFAULT_RUN_MAX_ROWS)
    try:
        rows = normalize_run_max_rows(raw)
    except ValueError:
        logger.warning(
            "certified_queries.run_max_rows %r is not a positive number; using %s", raw, DEFAULT_RUN_MAX_ROWS
        )
        rows = DEFAULT_RUN_MAX_ROWS
    return min(rows, _max_query_rows())


def _inputs_disabled() -> HTTPException:
    return _coded(422, "feature_disabled", "MCP inputs of certified queries are turned off on this instance")


def _input_refused(exc: CertifiedQueryError) -> HTTPException:
    return _coded(403 if exc.code == query_inputs.INPUT_FORBIDDEN else 422, exc.code, exc.message, **exc.extra)


def _validated_definition(
    sql: str, raw_parameters: Any, raw_inputs: Any, metric_id: str | None, reach: _Reach
) -> tuple[list[binder.ParamSpec], list[dict[str, Any]], dict[str, Any], str]:
    from src.artifacts.queries import InvalidQueries, validate_manifest

    if raw_inputs and not query_inputs.enabled():
        raise _inputs_disabled()
    try:
        specs = binder.normalize_parameters(raw_parameters)
        parsed = binder.parse_template(sql)
        fetches = query_inputs.normalize_inputs(raw_inputs)
        bound = query_inputs.check_bindings(fetches, specs)
        binder.check_declarations(parsed, specs, bound)
        query_inputs.check_names(fetches, reach.catalog.list_all())
        dependency = binder.dependency_sql(sql)
    except CertifiedQueryError as exc:
        raise _invalid(exc) from None
    stored = query_inputs.stored(fetches)
    input_names = query_inputs.names(stored)
    try:
        validate_manifest([{"name": "certified_query", "sql": dependency}], remote_allowed=False, catalog=reach.catalog)
    except InvalidQueries as exc:
        findings = getattr(exc, "findings", None) or []
        message = findings[0]["error"] if findings else str(exc)
        raise _coded(422, "invalid_sql", str(message)[:500]) from None
    reach.require(sql, input_names)
    if metric_id is not None and metric_repo().get(metric_id) is None:
        raise _coded(422, "metric_not_found", f"metric '{metric_id}' does not exist")
    try:
        query_inputs.admit(fetches, specs, reach.user)
    except CertifiedQueryError as exc:
        raise _input_refused(exc) from None
    snapshot = binder.definition_snapshot(parsed.canonical_sql(), specs, metric_id, stored)
    return specs, stored, snapshot, binder.hash_snapshot(snapshot)


def _resolve_owner(reference: str) -> dict[str, Any]:
    users = users_repo()
    row = users.get_by_id(reference) or users.get_by_email_ci(reference)
    if row is None or row.get("active") is False:
        raise _coded(404, "owner_not_found", "no active user matches that email or id")
    return row


def _detail_text(detail: Any) -> str:
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("reason") or detail.get("error") or str(detail)
    return str(detail)[:500]


def _fetch_inputs_as_owner(
    query: dict[str, Any], specs: list[binder.ParamSpec], values: dict[str, Any], owner: dict[str, Any]
) -> query_inputs.FetchedInputs:
    try:
        return query_inputs.fetch(query, specs, values, owner, query_inputs.RUN_CERTIFY)
    except CertifiedQueryError as exc:
        raise _invalid(exc) from None


def _run_as_owner(owner: dict[str, Any], sql: str, inputs: dict[str, InputRelation] | None = None) -> results.Tabular:
    from app.api.query import run_catalog_query

    try:
        outcome = run_catalog_query(
            sql,
            user=owner,
            max_rows=results.MAX_ROWS,
            timeout_s=EXECUTION_TIMEOUT_S,
            shared_identity=False,
            inputs=inputs,
        )
    except HTTPException as exc:
        refused = input_refusal(exc.detail)
        if refused is not None:
            raise _coded(422, refused["error"], _detail_text(refused), input=refused.get("input")) from None
        raise _execution_failed(_detail_text(exc.detail), getattr(exc, "failure_category", None)) from None
    except Exception as exc:  # noqa: BLE001
        raise _execution_failed(_detail_text(str(exc)), execution_failure_category(exc)) from None
    if outcome.truncated:
        reason = getattr(outcome, "truncated_reason", None)
        limit = getattr(outcome, "truncated_limit", None)
        if reason == "row_ceiling" and limit is not None:
            guidance = (
                "Narrow the reference run or ask an admin to raise the ceiling."
                if limit < results.MAX_ROWS
                else f"Narrow the reference run to its fixed limit of {results.MAX_ROWS:,} rows."
            )
            message = f"the reference run reached the server row ceiling query.max_rows of {limit:,}. {guidance}"
        elif reason == "size_cap" and limit is not None:
            message = (
                f"the reference run reached the answer size cap query.max_result_bytes ({limit:,} bytes). "
                "Select fewer columns or narrow the reference run."
            )
        else:
            message = f"the query returned more than {results.MAX_ROWS} rows. Narrow the reference run."
        raise _coded(422, "result_too_large", message)
    try:
        return results.normalize_actual([str(c) for c in outcome.columns], outcome.rows)
    except CertifiedQueryError as exc:
        raise _invalid(exc) from None


def _audit(user: dict, action: str, query_id: str, **params: Any) -> None:
    log_safe(
        user_id=user.get("id"),
        action=action,
        resource=f"certified_query:{query_id}",
        params=params,
        result="success",
        client_kind=client_kind_from_user(user),
    )


def _search_text(query: dict[str, Any]) -> str:
    fields = (query["title"], query["slug"], query["question"], query.get("metric_id") or "")
    return "\n".join(fields).casefold()


def _encode_cursor(query: dict[str, Any]) -> str:
    raw = f"{query['created_at'].isoformat()}|{query['id']}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def readable_certified_queries(
    user: Any,
    conn: duckdb.DuckDBPyConnection | None,
    *,
    q: str | None,
    state: str,
    after: tuple[datetime, str] | None = None,
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    reach = _Reach(user, conn)
    repo = certified_queries_repo()
    rows = sorted(repo.list_active(), key=lambda row: (row["created_at"], row["id"]))
    if after is not None:
        rows = [row for row in rows if (row["created_at"], row["id"]) > after]
    rows = [row for row in rows if reach.readable(row["sql"], query_inputs.names(row.get("inputs")))]
    needle = (q or "").strip().casefold()
    if needle:
        rows = [row for row in rows if needle in _search_text(row)]
    certs = repo.newest_active_certifications([row["id"] for row in rows])
    people = _people(rows, certs)
    pairs = [(row, _summary(row, certs.get(row["id"]), people, user)) for row in rows]
    if state != "all":
        pairs = [(row, s) for row, s in pairs if s["certification"]["state"] == state]
    return pairs


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        stamp, query_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|", 1)
        return datetime.fromisoformat(stamp), query_id
    except (ValueError, UnicodeError):
        raise _coded(422, "invalid_cursor", "the cursor is not one this endpoint returned") from None


@router.get("/api/certified-queries", response_model=CertifiedQueryList)
def list_certified_queries(
    owner: Literal["all", "mine"] = Query("all"),
    state: Literal["all", "certified", "stale", "uncertified"] = Query("all"),
    q: str | None = Query(None, max_length=200),
    metric_id: str | None = Query(None, max_length=256),
    limit: int = Query(100, ge=1, le=MAX_LIST),
    cursor: str | None = Query(None, max_length=200),
    user: Any = Depends(_pg_ready_read),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """List certified queries the caller can read, with their certification state.

    A query is listed only when the caller can read every table its SQL reads.
    `q` keeps queries whose title, slug, question or metric id contains it (case-insensitive)
    and `metric_id` keeps those linked to that metric; both apply after the visibility rule.
    Metadata only: the SQL and the reference result are on the detail route.
    Pages follow `next_cursor` while `has_more` is true.
    """
    after = _decode_cursor(cursor) if cursor else None
    pairs = readable_certified_queries(user, conn, q=q, state=state, after=after)
    if owner == "mine":
        pairs = [(row, s) for row, s in pairs if isinstance(user, dict) and row.get("owner_user_id") == user.get("id")]
    if metric_id:
        coupled = metric_reference_links_repo().get(metric_id)
        coupled_id = coupled["certified_query_id"] if coupled else None
        pairs = [(row, s) for row, s in pairs if row.get("metric_id") == metric_id or row["id"] == coupled_id]
    page = pairs[:limit]
    has_more = len(pairs) > limit
    last = page[-1][0] if page else None
    return {
        "data": [s for _, s in page],
        "has_more": has_more,
        "next_cursor": _encode_cursor(last) if has_more and last else None,
    }


@router.post("/api/certified-queries", response_model=CertifiedQueryDetail, status_code=201)
def create_certified_query(
    body: CertifiedQueryCreateBody,
    user: dict = Depends(_pg_ready),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Create a certified query: a parameterised SELECT with a question it answers.

    The query starts uncertified and without an owner. Placeholders are `$name`
    and are accepted only where a value stands; every one must be declared in
    `parameters` and every declared parameter must be used, in the SQL or as a
    `"$name"` argument of an input. Each input is checked as the caller: a read-only
    passthrough tool of a source with per-person sign-in that the caller may call.
    """
    title = _validated_title(body.title)
    if not SLUG_RE.match(body.slug) or _HEX_ID.match(body.slug):
        raise _coded(422, "invalid_slug", "slug must be lowercase letters, digits, '-' or '_' and not look like an id")
    reach = _Reach(user, conn)
    specs, stored_inputs, snapshot, digest = _validated_definition(
        body.sql, body.parameters, body.inputs, body.metric_id, reach
    )
    try:
        row = certified_queries_repo().create(
            slug=body.slug,
            title=title,
            question=body.question,
            sql=body.sql,
            parameters=[s.as_dict() for s in specs],
            inputs=stored_inputs,
            metric_id=body.metric_id,
            definition=snapshot,
            definition_hash=digest,
            canon_version=binder.CANON_VERSION,
            created_by=user["id"],
        )
    except SlugTaken:
        raise _coded(409, "slug_taken", "a certified query with that slug already exists") from None
    _audit(
        user, "certified_query.create", row["id"], slug=row["slug"], definition_hash=digest, inputs=len(stored_inputs)
    )
    return _detail(row, user, reach)


@router.get("/api/certified-queries/{query_id}", response_model=CertifiedQueryDetail)
def get_certified_query(
    query_id: str,
    user: Any = Depends(_pg_ready_read),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """One certified query: SQL, parameters and, for a caller allowed to see it, the reference result."""
    reach = _Reach(user, conn)
    return _detail(_load_visible(query_id, reach), user, reach)


@router.patch("/api/certified-queries/{query_id}", response_model=CertifiedQueryDetail)
def update_certified_query(
    query_id: str,
    body: CertifiedQueryUpdateBody,
    user: dict = Depends(_pg_ready),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Edit a certified query (owner or admin).

    A change to the SQL, the parameters, the inputs or the metric changes the definition hash,
    so the current certification stops being current until the query is certified again.
    Sending `inputs` checks every input again as the caller.
    """
    reach = _Reach(user, conn)
    query = _load_managed(query_id, user, reach)
    sent = body.model_fields_set
    fields: dict[str, Any] = {k: getattr(body, k) for k in ("title", "question") if k in sent and getattr(body, k)}
    if body.title is not None:
        fields["title"] = _validated_title(body.title)
    sql = body.sql if "sql" in sent and body.sql else query["sql"]
    parameters = body.parameters if "parameters" in sent and body.parameters is not None else query["parameters"]
    metric_id = body.metric_id if "metric_id" in sent else query.get("metric_id")
    inputs_sent = "inputs" in sent and body.inputs is not None
    inputs = body.inputs if inputs_sent else query.get("inputs") or []
    if inputs_sent or sql != query["sql"] or parameters != query["parameters"] or metric_id != query.get("metric_id"):
        specs, stored_inputs, snapshot, digest = _validated_definition(sql, parameters, inputs, metric_id, reach)
        fields.update(
            sql=sql,
            parameters=[s.as_dict() for s in specs],
            inputs=stored_inputs,
            metric_id=metric_id,
            definition=snapshot,
            definition_hash=digest,
            canon_version=binder.CANON_VERSION,
        )
    row = certified_queries_repo().update(query["id"], **fields) if fields else query
    if row is None:
        raise _coded(404, "certified_query_not_found", "no such certified query")
    _audit(
        user,
        "certified_query.update",
        row["id"],
        fields=sorted(fields),
        previous_definition_hash=query["definition_hash"],
        definition_hash=row["definition_hash"],
    )
    return _detail(row, user, reach)


@router.put("/api/certified-queries/{query_id}/refresh-policy", response_model=CertifiedQueryDetail)
def set_certified_query_refresh_policy(
    query_id: str,
    body: CertifiedQueryRefreshPolicyBody,
    user: dict = Depends(_pg_ready),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Set whether reports refresh this query's numbers when a reader opens them (owner or admin).

    The setting sits outside the definition hash: changing it never touches the
    certification. A report entry is refreshed on open only while the certification
    is current and its daily check is healthy.
    """
    reach = _Reach(user, conn)
    query = _load_managed(query_id, user, reach)
    row = certified_queries_repo().set_refresh_on_open(query["id"], body.refresh_on_open)
    if row is None:
        raise _coded(404, "certified_query_not_found", "no such certified query")
    _audit(
        user,
        "certified_query.refresh_policy_update",
        row["id"],
        refresh_on_open=bool(row["refresh_on_open"]),
        previous_refresh_on_open=bool(query.get("refresh_on_open")),
    )
    return _detail(row, user, reach)


@router.delete("/api/certified-queries/{query_id}", status_code=204)
def delete_certified_query(
    query_id: str,
    user: dict = Depends(_pg_ready),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Delete a certified query (owner or admin). Its certifications are revoked and kept as history."""
    reach = _Reach(user, conn)
    query = _load_managed(query_id, user, reach)
    revoked = certified_queries_repo().soft_delete(query["id"], user["id"])
    if revoked is None:
        raise _coded(404, "certified_query_not_found", "no such certified query")
    _audit(user, "certified_query.delete", query["id"], slug=query["slug"], revoked_certification_ids=revoked)


@router.put("/api/certified-queries/{query_id}/certification", response_model=CertifiedQueryDetail)
def certify_certified_query(
    query_id: str,
    body: CertifiedQueryCertifyBody,
    user: dict = Depends(_pg_ready),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Certify a query against a reference result (owner or admin).

    The query is run as its assigned owner with `reference_params` and compared with
    `expected_result` under `tolerance`. A mismatch answers 422 `reference_mismatch` with a
    bounded diff, a run that fails answers 422 `reference_execution_failed`, and 409
    `definition_changed` means the definition or the owner moved since the review.
    A query with inputs first calls each input's tool as the owner, with the owner's own
    sign-in; an input that fails or returns only part of its rows answers 422 with an
    `input_*` code, the `input` name, `fetch_kind` and `fetch_reason`.
    """
    reach = _Reach(user, conn)
    query = _load_managed(query_id, user, reach)
    has_inputs = bool(query.get("inputs"))
    if has_inputs and not query_inputs.enabled():
        raise _inputs_disabled()
    owner_id = query.get("owner_user_id")
    if owner_id is None:
        raise _coded(409, "owner_required", "an admin must assign an owner to the query before it is certified")
    owner = users_repo().get_by_id(owner_id)
    if owner is None or owner.get("active") is False:
        raise _coded(409, "owner_unavailable", "the query owner is not an active account")
    if body.expected_definition_hash != query["definition_hash"]:
        raise _coded(
            409,
            "definition_changed",
            "the query changed since it was reviewed",
            current_definition_hash=query["definition_hash"],
        )
    try:
        specs = binder.normalize_parameters(query["parameters"])
        template = binder.parse_template(query["sql"])
        input_bindings = query_inputs.bound_names(query.get("inputs"), specs)
        bound = binder.bind(query["sql"], specs, body.reference_params, input_bindings)
        expected = results.normalize_expected(body.expected_result)
        tolerance = results.parse_tolerance(body.tolerance)
        results.require_order_for_tolerance(expected, tolerance, template.ordered)
    except CertifiedQueryError as exc:
        raise _invalid(exc) from None
    from src.artifacts.queries import InvalidQueries, validate_manifest

    catalog = query_inputs.InputSkippingCatalog(reach.catalog, query_inputs.names(query.get("inputs")))
    try:
        validate_manifest([{"name": "certified_query", "sql": bound.sql}], remote_allowed=False, catalog=catalog)
    except InvalidQueries as exc:
        findings = getattr(exc, "findings", None) or []
        raise _coded(422, "invalid_sql", str(findings[0]["error"] if findings else exc)[:500]) from None
    fetched = _fetch_inputs_as_owner(query, specs, bound.values, owner) if has_inputs else None
    actual = _run_as_owner(owner, bound.sql, fetched.relations if fetched is not None else None)
    try:
        comparison = results.compare(expected, actual, ordered=template.ordered, tolerance=tolerance)
    except CertifiedQueryError as exc:
        raise _invalid(exc) from None
    if not comparison.match:
        raise _coded(422, "reference_mismatch", "the result does not match the expected result", diff=comparison.diff)
    admin_override = user["id"] != owner_id
    try:
        cert = certified_queries_repo().certify(
            query_id=query["id"],
            expected_definition_hash=body.expected_definition_hash,
            owner_user_id=owner_id,
            reference_params=bound.values,
            expected_result={"columns": expected.columns, "rows": expected.rows},
            tolerance=tolerance.as_dict(),
            certified_by=user["id"],
            admin_override=admin_override,
            input_fingerprints=fetched.fingerprints if fetched is not None else None,
        )
    except DefinitionChanged:
        raise _coded(409, "definition_changed", "the query or its owner changed while it was being checked") from None
    _audit(
        user,
        "certified_query.certify",
        query["id"],
        certification_id=cert["id"],
        definition_hash=cert["definition_hash"],
        owner_user_id=owner_id,
        admin_override=admin_override,
        rows=len(expected.rows),
    )
    checks.enqueue_check_after_certify(query["id"], cert["id"])
    fresh = certified_queries_repo().get(query["id"]) or query
    return _detail(fresh, user, reach)


@router.post("/api/certified-queries/{query_id}/certification/revoke", response_model=CertifiedQueryDetail)
def revoke_certification(
    query_id: str,
    body: CertifiedQueryRevokeBody,
    user: dict = Depends(_pg_ready),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Revoke the query's certifications (owner or admin). The rows stay as history."""
    reach = _Reach(user, conn)
    query = _load_managed(query_id, user, reach)
    revoked = certified_queries_repo().revoke_active(query["id"], user["id"], body.reason)
    if not revoked:
        raise _coded(404, "no_active_certification", "the query has no certification to revoke")
    _audit(user, "certified_query.revoke", query["id"], certification_ids=revoked, reason_chars=len(body.reason))
    return _detail(query, user, reach)


def _run_caller_id(user: Any) -> str | None:
    from app.api.mcp_policy import caller_authority

    authority = caller_authority(user)
    return authority.driver_user_id or authority.user_id


def _fetch_inputs_as_caller(
    query: dict[str, Any], specs: list[binder.ParamSpec], values: dict[str, Any], user: Any, request: Request
) -> query_inputs.FetchedInputs:
    from app.api.mcp_passthrough import _resolve_agent_or_503
    from app.api.mcp_policy import agent_call_authority

    authority = agent_call_authority(user, _resolve_agent_or_503(user, request))
    try:
        query_inputs.admit_run(query, specs, values, authority)
    except CertifiedQueryError as exc:
        raise _input_refused(exc) from None
    try:
        return query_inputs.fetch(query, specs, values, authority, query_inputs.RUN_REQUESTED)
    except CertifiedQueryError as exc:
        raise _invalid(exc) from None


@router.post("/api/certified-queries/{query_id}/run", response_model=CertifiedQueryRunResult)
def run_certified_query(
    query_id: str,
    body: CertifiedQueryRunBody,
    request: Request,
    user: Any = Depends(_pg_ready_read),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    """Run a certified query as the caller and return its rows with its certification state.

    The parameters are bound into the query's SQL, which is never changed otherwise. The run uses
    the caller's own table grants; each input calls its tool with the caller's tool grants and the
    caller's own sign-in to the source, never another person's. Every run fetches its inputs again.
    Any state runs: `certification` and `check` say whether the number is certified and whether its
    last daily check passed. `row_scope` is set, as on `POST /api/query`, when an access policy
    filtered the rows: the result is then the caller's slice. Rows beyond
    `certified_queries.run_max_rows` are cut off and `truncated` is true. An input that fails, is refused, throttled, capped or incomplete answers
    with its `input_*` code and no rows (`input_needs_connection` carries `connect_url`). While the
    `certified_query_mcp_inputs` switch is off a query with inputs answers `404 feature_disabled`.
    """
    from app.api.query import query_timeout_s, run_catalog_query
    from src.artifacts.queries import InvalidQueries, validate_manifest

    reach = _Reach(user, conn)
    query = _load_visible(query_id, reach)
    has_inputs = bool(query.get("inputs"))
    if has_inputs and not query_inputs.enabled():
        raise _coded(
            404,
            "feature_disabled",
            "MCP inputs of certified queries are turned off on this instance",
            switch=query_inputs.SWITCH,
        )
    input_names = query_inputs.names(query.get("inputs"))
    try:
        specs = binder.normalize_parameters(query["parameters"])
        bound = binder.bind(query["sql"], specs, body.params, query_inputs.bound_names(query.get("inputs"), specs))
    except CertifiedQueryError as exc:
        raise _invalid(exc) from None
    reach.require(query["sql"], input_names)
    catalog = query_inputs.InputSkippingCatalog(reach.catalog, input_names)
    try:
        validate_manifest([{"name": "certified_query", "sql": bound.sql}], remote_allowed=False, catalog=catalog)
    except InvalidQueries as exc:
        findings = getattr(exc, "findings", None) or []
        raise _coded(422, "invalid_sql", str(findings[0]["error"] if findings else exc)[:500]) from None
    fetched = _fetch_inputs_as_caller(query, specs, bound.values, user, request) if has_inputs else None
    try:
        outcome = run_catalog_query(
            bound.sql,
            user=user,
            max_rows=run_max_rows(),
            timeout_s=query_timeout_s(),
            conn=conn,
            shared_identity=False,
            inputs=fetched.relations if fetched is not None else None,
        )
    except HTTPException as exc:
        refused = input_refusal(exc.detail)
        if refused is not None:
            raise _coded(422, refused["error"], _detail_text(refused), input=refused.get("input")) from None
        raise
    cert = certified_queries_repo().newest_active_certifications([query["id"]]).get(query["id"])
    certification = _certification_block(query, cert, _people([query], {query["id"]: cert} if cert else {}))
    rows = [list(row) for row in outcome.rows]
    log_safe(
        user_id=_run_caller_id(user),
        action="certified_query.run",
        resource=f"certified_query:{query['id']}",
        params={
            "definition_hash": query["definition_hash"],
            "certification_state": certification["state"],
            "rows": len(rows),
            "truncated": bool(outcome.truncated),
            "policied_tables": (outcome.row_scope or {}).get("policied_tables") or [],
            "inputs": sorted(input_names),
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return {
        "id": query["id"],
        "slug": query["slug"],
        "columns": [str(c) for c in outcome.columns],
        "rows": rows,
        "row_count": len(rows),
        "truncated": bool(outcome.truncated),
        "row_scope": outcome.row_scope,
        "certification": certification,
        "check": _check_health(query, cert),
        "inputs_meta": [
            {
                "name": name,
                "row_count": fetched.detail[name]["rows"],
                "pages": fetched.detail[name]["pages"],
                "complete": True,
                "fetched_at": fetched.fetched_at,
                "missing_columns": fetched.detail[name].get("missing_columns", []),
            }
            for name in fetched.detail
        ]
        if fetched is not None
        else [],
        "source": "server",
    }


@admin_router.post(
    "/api/admin/certified-queries/{query_id}/check", response_model=CertifiedQueryCheckQueued, status_code=202
)
def request_certified_query_check(
    query_id: str,
    user: dict = Depends(_pg_ready_admin),
):
    """Queue an immediate check of a certified query's current certification (admin only).

    The worker runs the reference parameters as the certification's owner and compares the
    result with the stored expected result; read the outcome in `check` on the query detail.
    """
    query = _find(query_id)
    if query is None:
        raise _coded(404, "certified_query_not_found", "no such certified query")
    cert = certified_queries_repo().newest_active_certifications([query["id"]]).get(query["id"])
    if cert is None:
        raise _coded(404, "no_active_certification", "the query has no certification to check")
    job = checks.enqueue_check(cert["id"])
    _audit(user, "certified_query.check_request", query["id"], certification_id=cert["id"])
    return {"status": "queued", "certification_id": cert["id"], "job_id": job.get("id")}


@admin_router.put("/api/admin/certified-query-owners/{query_id}", response_model=CertifiedQuerySummary)
def assign_certified_query_owner(
    query_id: str,
    body: CertifiedQueryOwnerBody,
    user: dict = Depends(_pg_ready_admin),
):
    """Assign (or replace) the owner of a certified query (admin only).

    The query runs as its owner when it is certified, so a new owner makes the
    existing certification stale until it is repeated.
    """
    query = _find(query_id)
    if query is None:
        raise _coded(404, "certified_query_not_found", "no such certified query")
    target = _resolve_owner(body.owner)
    row = certified_queries_repo().set_owner(query["id"], target["id"])
    if row is None:
        raise _coded(404, "certified_query_not_found", "no such certified query")
    _audit(
        user,
        "certified_query.owner_assign",
        query["id"],
        owner_user_id=target["id"],
        previous_owner_user_id=query.get("owner_user_id"),
    )
    cert = certified_queries_repo().newest_active_certifications([row["id"]]).get(row["id"])
    return _summary(row, cert, _people([row], {row["id"]: cert} if cert else {}), user)


@admin_router.delete("/api/admin/certified-query-owners/{query_id}", status_code=204)
def remove_certified_query_owner(
    query_id: str,
    user: dict = Depends(_pg_ready_admin),
):
    """Remove the owner of a certified query (admin only). The current certification becomes stale."""
    query = _find(query_id)
    if query is None or query.get("owner_user_id") is None:
        raise _coded(404, "owner_not_set", "the query has no owner")
    certified_queries_repo().set_owner(query["id"], None)
    _audit(user, "certified_query.owner_remove", query["id"], previous_owner_user_id=query["owner_user_id"])
