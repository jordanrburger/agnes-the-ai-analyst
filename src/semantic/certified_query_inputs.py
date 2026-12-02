from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

from src.artifacts.queries import (
    CONCAT,
    RELATIVE_DATE,
    Fetch,
    _build_fetch,
    _fetch_caps,
    _fetch_error,
    decimal_type,
)
from src.query_inputs import InputRelation
from src.semantic.certified_query import NAME_RE, CertifiedQueryError, ParamSpec

SWITCH = "certified_query_mcp_inputs"
BINDING_PREFIX = "$"
INPUT_FORBIDDEN = "input_forbidden"
INPUT_NEEDS_CONNECTION = "input_needs_connection"
INPUT_UNAVAILABLE = "input_unavailable"
INPUT_TRUNCATED = "input_truncated"
INPUT_TYPE_MISMATCH = "input_type_mismatch"
INPUT_COLUMN_MISSING = "input_column_missing"
INPUT_FAILED = "input_failed"
RUN_CERTIFY = "certify"
RUN_CHECK = "check"
RUN_REQUESTED = "run"
RUN_ARTIFACT = "artifact"
VIA_PREFIX = "certified_query:"
SUBJECT = "a certified query"
KIND_CODES = {
    "needs_connection": INPUT_NEEDS_CONNECTION,
    "forbidden": INPUT_FORBIDDEN,
    "unavailable": INPUT_UNAVAILABLE,
    "throttled": "input_throttled",
    "budget_exhausted": "input_budget_exhausted",
    "deadline": "input_deadline",
    "too_large": "input_too_large",
}

Path = tuple[str | int, ...]


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def normalize_inputs(raw: Any) -> list[Fetch]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise CertifiedQueryError("input_spec_invalid", "inputs must be a list of input specs")
    cap, page_cap = _fetch_caps(False)
    if len(raw) > cap:
        raise CertifiedQueryError(
            "inputs_too_many", f"a certified query may declare at most {cap} inputs ({len(raw)} given)"
        )
    fetches: list[Fetch] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        name = item.get("name") if isinstance(item, dict) else None
        label = f"input {name}" if isinstance(name, str) else f"input {index + 1}"
        error = _fetch_error(item, page_cap)
        if error is not None:
            raise CertifiedQueryError("input_spec_invalid", f"{label}: {error}", index=index)
        assert isinstance(item, dict) and isinstance(name, str)
        if name in seen:
            raise CertifiedQueryError("input_spec_invalid", f"input {name} is declared twice", index=index)
        seen.add(name)
        fetches.append(_build_fetch(item))
    return fetches


def stored(fetches: Iterable[Fetch]) -> list[dict[str, Any]]:
    return [fetch.as_dict() for fetch in fetches]


def names(inputs: Iterable[dict[str, Any]] | None) -> frozenset[str]:
    return frozenset(str(item["name"]) for item in inputs or ())


def binding_name(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith(BINDING_PREFIX) and NAME_RE.fullmatch(value[1:]):
        return value[1:]
    return None


def bindings(arguments: Any) -> list[tuple[Path, str]]:
    found: list[tuple[Path, str]] = []

    def walk(value: Any, path: Path) -> None:
        name = binding_name(value)
        if name is not None:
            found.append((path, name))
        elif isinstance(value, dict):
            if list(value) in ([RELATIVE_DATE], [CONCAT]):
                return
            for key, item in value.items():
                walk(item, (*path, key))
        elif isinstance(value, list):
            for position, item in enumerate(value):
                walk(item, (*path, position))

    walk(arguments, ())
    return found


def check_bindings(fetches: Iterable[Fetch], specs: Iterable[ParamSpec]) -> frozenset[str]:
    declared = {spec.name for spec in specs}
    used: set[str] = set()
    for fetch in fetches:
        for path, name in bindings(fetch.arguments):
            if name not in declared:
                where = ".".join(str(p) for p in path)
                raise CertifiedQueryError(
                    "input_parameter_unknown",
                    f"input {fetch.name}: argument {where} binds ${name}, which is not a declared parameter",
                )
            used.add(name)
    return frozenset(used)


def check_names(fetches: Iterable[Fetch], catalog_rows: Iterable[dict[str, Any]]) -> None:
    taken: set[str] = set()
    for row in catalog_rows:
        for key in ("id", "name"):
            if row.get(key):
                taken.add(str(row[key]).casefold())
    for fetch in fetches:
        if fetch.name.casefold() in taken:
            raise CertifiedQueryError(
                "input_name_collision", f"input {fetch.name} has the name of a registered table; rename the input"
            )


def admission_arguments(arguments: dict[str, Any], specs: Iterable[ParamSpec]) -> tuple[dict[str, Any], list[Path]]:
    defaults = {spec.name: spec.as_dict()["default"] for spec in specs}
    unbound: list[Path] = []

    def substitute(value: Any, path: Path) -> Any:
        name = binding_name(value)
        if name is not None:
            if defaults.get(name) is None:
                unbound.append(path)
                return value
            return defaults[name]
        if isinstance(value, dict):
            if list(value) in ([RELATIVE_DATE], [CONCAT]):
                return value
            return {key: substitute(item, (*path, key)) for key, item in value.items()}
        if isinstance(value, list):
            return [substitute(item, (*path, position)) for position, item in enumerate(value)]
        return value

    return substitute(arguments, ()), unbound


def admit(fetches: Iterable[Fetch], specs: list[ParamSpec], user: dict[str, Any]) -> None:
    for fetch in fetches:
        _admit(fetch, specs, user)


def _refused(code: str, fetch: Fetch, message: str, **extra: Any) -> CertifiedQueryError:
    return CertifiedQueryError(code, f"input {fetch.name}: {message}", input=fetch.name, **extra)


def _require_own_login(fetch: Fetch, source: dict[str, Any], authority: Any) -> None:
    from app.api.mcp_policy import sign_in_plan
    from src.agent_credentials import AgentCredentialUnavailable

    if authority.channel_answer:
        from src.source_access.channel_reach import CHANNEL_DATA_HINT

        raise _refused(INPUT_FORBIDDEN, fetch, CHANNEL_DATA_HINT)
    reader = authority.driver_user_id if authority.driven_by_non_owner else authority.user_id
    try:
        signed_in, _ = sign_in_plan(source, authority)
    except AgentCredentialUnavailable:
        raise _refused(INPUT_UNAVAILABLE, fetch, f"could not check how {fetch.source} signs in for you") from None
    if not reader or signed_in != reader:
        raise _refused(
            INPUT_FORBIDDEN, fetch, f"{fetch.source} would sign in with another person's login; an input uses your own"
        )


def _admit(fetch: Fetch, specs: list[ParamSpec], user: Any) -> None:
    from src.request_memo import operation_memo

    with operation_memo():
        _admit_once(fetch, specs, user)


def _admit_once(fetch: Fetch, specs: list[ParamSpec], user: Any) -> None:
    from app.api.mcp_policy import caller_authority
    from app.services.passthrough_call import (
        FORBIDDEN,
        NEEDS_CONNECTION,
        OK,
        PassthroughContext,
        check_passthrough,
    )
    from src.artifacts.mcp_fetch import passthrough_tool
    from src.artifacts.mcp_fetch_admission import _schema_refusal, first_page_arguments
    from src import refresh_auth_cache
    from src.repositories import mcp_sources_repo

    ref = fetch.tool_ref
    source = refresh_auth_cache.mcp_source_by_name(mcp_sources_repo(), fetch.source)
    tool = passthrough_tool(source, fetch.tool)
    if source is None or not source.get("enabled", True) or tool is None or not tool.get("enabled", True):
        raise _refused("input_unavailable", fetch, f"{ref} is not an enabled passthrough tool of an enabled MCP source")
    if str(source.get("scope") or "shared").lower() != "per_user":
        raise _refused(
            "input_source_not_per_user",
            fetch,
            f"the MCP source {fetch.source} does not sign in each person with their own account",
        )
    if tool.get("mutating") is not False:
        raise _refused("input_tool_not_read_only", fetch, f"{ref} can change data, and an input may only read")
    arguments, unbound = admission_arguments(fetch.arguments, specs)
    checked = replace(fetch, arguments=arguments)
    code, message = _schema_refusal(checked, tool.get("input_schema"), ignored_paths=unbound)
    if code is not None:
        raise _refused("input_arguments_invalid", fetch, str(message))
    context = PassthroughContext(authority=caller_authority(user), reader_credential_only=True)
    outcome = check_passthrough(str(tool["tool_id"]), first_page_arguments(checked), context, loaded=(tool, source))
    if outcome.kind == OK:
        _require_own_login(fetch, source, context.authority)
        return
    if outcome.kind == FORBIDDEN:
        raise _refused(INPUT_FORBIDDEN, fetch, outcome.message or f"you may not call {ref}")
    if outcome.kind == NEEDS_CONNECTION:
        from src.artifacts.fetch_live import connect_url

        raise _refused(
            INPUT_NEEDS_CONNECTION,
            fetch,
            outcome.message or f"connect your account to {fetch.source}",
            connect_url=connect_url(source["id"]),
        )
    raise _refused("input_unavailable", fetch, outcome.message or f"{ref} is not available")


@dataclass(frozen=True)
class FetchedInputs:
    relations: dict[str, InputRelation]
    detail: dict[str, dict[str, Any]]
    fetched_at: datetime
    fingerprints: dict[str, dict[str, Any]]
    reused: bool = False


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _canonical_cell(value: Any, column_type: str) -> Any:
    if value is None:
        return None
    if column_type in ("DATE", "TIMESTAMP"):
        return value.isoformat()
    if decimal_type(column_type) is not None:
        return format(value if value else abs(value), "f")
    if isinstance(value, float) and value == 0:
        return 0.0
    return value


def rows_sha256(relation: InputRelation) -> str:
    types = [column_type for _, column_type in relation.columns]
    rows = sorted(
        _canonical([_canonical_cell(value, column_type) for value, column_type in zip(row, types)])
        for row in relation.rows
    )
    return hashlib.sha256(("[" + ",".join(rows) + "]").encode("utf-8", "surrogatepass")).hexdigest()


def _fingerprint(relation: InputRelation, fetched_at: datetime) -> dict[str, Any]:
    return {
        "row_count": len(relation.rows),
        "rows_sha256": rows_sha256(relation),
        "fetched_at": fetched_at.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z"),
    }


def check_detail(fetched: FetchedInputs, certified: Any) -> dict[str, dict[str, Any]]:
    baseline = certified if isinstance(certified, dict) else {}
    detail: dict[str, dict[str, Any]] = {}
    for name, read in fetched.detail.items():
        mark = fetched.fingerprints[name]
        before = baseline.get(name)
        changed = None
        if isinstance(before, dict):
            changed = before.get("row_count") != mark["row_count"] or before.get("rows_sha256") != mark["rows_sha256"]
        detail[name] = {
            **read,
            "rows_sha256": mark["rows_sha256"],
            "fetched_at": mark["fetched_at"],
            "changed": changed,
        }
    return detail


def inputs_changed(check: dict[str, Any] | None) -> list[str]:
    detail = (check or {}).get("detail")
    inputs = detail.get("inputs") if isinstance(detail, dict) else None
    if not isinstance(inputs, dict):
        return []
    return sorted(name for name, entry in inputs.items() if isinstance(entry, dict) and entry.get("changed") is True)


def via(query_id: str) -> str:
    return f"{VIA_PREFIX}{query_id}"


def bound_names(raw_inputs: Any, specs: Iterable[ParamSpec]) -> frozenset[str]:
    return check_bindings(normalize_inputs(raw_inputs), specs)


def bound_arguments(arguments: Any, values: dict[str, Any]) -> Any:
    name = binding_name(arguments)
    if name is not None:
        return values[name]
    if isinstance(arguments, dict):
        if list(arguments) in ([RELATIVE_DATE], [CONCAT]):
            return arguments
        return {key: bound_arguments(item, values) for key, item in arguments.items()}
    if isinstance(arguments, list):
        return [bound_arguments(item, values) for item in arguments]
    return arguments


class InputSkippingCatalog:
    def __init__(self, catalog: Any, input_names: Iterable[str]) -> None:
        self._catalog = catalog
        self._names = {name.casefold() for name in input_names}

    def _named_like_input(self, row: dict[str, Any]) -> bool:
        return any(str(row.get(key) or "").casefold() in self._names for key in ("id", "name"))

    def list_all(self) -> list[dict[str, Any]]:
        return [row for row in self._catalog.list_all() if not self._named_like_input(row)]

    def __getattr__(self, name: str) -> Any:
        return getattr(self._catalog, name)


def schema_checks(query: dict[str, Any], specs: list[ParamSpec], values: dict[str, Any]) -> list[tuple[Any, Any, Any]]:
    from src import refresh_auth_cache
    from src.artifacts.mcp_fetch import passthrough_tool
    from src.artifacts.mcp_fetch_admission import first_page_arguments
    from src.repositories import mcp_sources_repo

    checks = []
    for spec in normalize_inputs(query.get("inputs")):
        try:
            fetch = replace(spec, arguments=bound_arguments(spec.arguments, values))
            tool = passthrough_tool(refresh_auth_cache.mcp_source_by_name(mcp_sources_repo(), fetch.source), fetch.tool)
            schema = (tool or {}).get("input_schema")
            if not isinstance(schema, (dict, bool)):
                continue
            arguments, unbound = admission_arguments(fetch.arguments, specs)
            checks.append((first_page_arguments(replace(fetch, arguments=arguments)), schema, unbound))
        except Exception:  # noqa: BLE001
            continue
    return checks


def admit_run(query: dict[str, Any], specs: list[ParamSpec], values: dict[str, Any], caller: Any) -> None:
    for spec in normalize_inputs(query.get("inputs")):
        _admit(replace(spec, arguments=bound_arguments(spec.arguments, values)), specs, caller)


def _run_admission(declared: dict[str, Fetch], specs: list[ParamSpec], owner: Any) -> Callable[[dict[str, Any]], None]:
    from app.services.passthrough_call import FORBIDDEN, UNAVAILABLE
    from src.artifacts.mcp_fetch import AdmissionRefused

    def admit(fetch: dict[str, Any]) -> None:
        if not enabled():
            raise AdmissionRefused(UNAVAILABLE, "feature_disabled", "MCP inputs of certified queries are turned off")
        spec = declared.get(str(fetch.get("name")))
        if spec is None:
            raise AdmissionRefused(FORBIDDEN, "fetch_not_declared", "this call is not an input of the query")
        try:
            _admit(replace(spec, arguments=fetch.get("arguments") or {}), specs, owner)
        except CertifiedQueryError as exc:
            if exc.code == INPUT_NEEDS_CONNECTION:
                return
            kind = UNAVAILABLE if exc.code == INPUT_UNAVAILABLE else FORBIDDEN
            raise AdmissionRefused(kind, exc.code, exc.message) from None

    return admit


def _failure(result: Any) -> CertifiedQueryError | None:
    from src.artifacts.mcp_fetch import INVALID

    if result.ok and result.complete:
        return None
    if result.ok:
        code = INPUT_TRUNCATED
    elif result.kind == INVALID and result.reason == "fetch_type_error":
        code = INPUT_TYPE_MISMATCH
    else:
        code = KIND_CODES.get(result.kind, INPUT_FAILED)
    extra: dict[str, Any] = {"input": result.name, "fetch_kind": result.kind, "fetch_reason": result.reason}
    if code == INPUT_NEEDS_CONNECTION:
        from src.artifacts.fetch_live import connect_url

        extra["connect_url"] = connect_url(result.source_id)
    message = result.message or f"input {result.name} returned only part of its rows ({result.reason})"
    return CertifiedQueryError(code, message, **extra)


def _missing_columns(spec: Fetch, result: Any) -> list[str]:
    if not result.row_count:
        return []
    return [str(column["name"]) for column in spec.columns if column["name"] not in result.present_columns]


def _column_missing(spec: Fetch, missing: list[str]) -> CertifiedQueryError:
    listed = ", ".join(missing)
    noun = "column" if len(missing) == 1 else "columns"
    return CertifiedQueryError(
        INPUT_COLUMN_MISSING,
        f"input {spec.name}: {noun} {listed} missing in every row of the answer; check the column path",
        input=spec.name,
        column=missing[0],
        columns=missing,
    )


def _bound_fetches(declared: list[Fetch], values: dict[str, Any]) -> list[dict[str, Any]]:
    return [{**spec.as_dict(), "arguments": bound_arguments(spec.arguments, values)} for spec in declared]


def bound_inputs(query: dict[str, Any], values: dict[str, Any]) -> list[dict[str, Any]]:
    return _bound_fetches(normalize_inputs(query.get("inputs")), values)


def walk_keys(query: dict[str, Any], values: dict[str, Any]) -> tuple[frozenset[str], bool]:
    from app.instance_config import artifacts_limits
    from src.artifacts.mcp_fetch import walk_keys as keys_of

    return keys_of(bound_inputs(query, values), datetime.now(UTC).date(), artifacts_limits())


def fetch(
    query: dict[str, Any],
    specs: list[ParamSpec],
    values: dict[str, Any],
    owner: Any,
    run_kind: str,
    proceed: Callable[[], bool] | None = None,
) -> FetchedInputs:
    from app.instance_config import artifacts_limits
    from app.services.passthrough_call import RunAttribution, reader_context
    from src.artifacts import run_dispatch
    from src.artifacts.mcp_fetch import run_fetches, while_proceeding
    from src.request_memo import without_request_memo
    from src.run_async import run_async

    declared = normalize_inputs(query.get("inputs"))
    fetches = _bound_fetches(declared, values)
    limits = artifacts_limits()
    attribution = RunAttribution(via=via(query["id"]), run_kind=run_kind, subject=SUBJECT)
    with without_request_memo(), run_dispatch.reused() as reused:
        run = run_async(
            run_fetches(
                fetches,
                owner,
                run_date=datetime.now(UTC).date(),
                deadline=time.monotonic() + max(1, int(limits["query_timeout_s"])),
                attribution=attribution,
                admit=while_proceeding(_run_admission({spec.name: spec for spec in declared}, specs, owner), proceed),
                limits=limits,
                context_factory=reader_context,
                honour_retry_after=True,
            )
        )
    fetched_at = min([datetime.now(UTC), *reused])
    relations: dict[str, InputRelation] = {}
    detail: dict[str, dict[str, Any]] = {}
    for spec in declared:
        result = run.fetches[spec.name]
        failure = _failure(result)
        if failure is not None:
            raise failure
        missing = _missing_columns(spec, result)
        if missing and run_kind in (RUN_CERTIFY, RUN_CHECK):
            raise _column_missing(spec, missing)
        relations[spec.name] = InputRelation(columns=result.columns, rows=result.rows)
        detail[spec.name] = {"rows": result.row_count, "pages": result.pages}
        if missing:
            detail[spec.name]["missing_columns"] = missing
    fingerprints = {name: _fingerprint(relation, fetched_at) for name, relation in relations.items()}
    return FetchedInputs(relations, detail, fetched_at, fingerprints, bool(reused))
