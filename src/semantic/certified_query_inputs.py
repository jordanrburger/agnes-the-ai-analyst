from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any

from src.artifacts.queries import CONCAT, RELATIVE_DATE, Fetch, _build_fetch, _fetch_caps, _fetch_error
from src.semantic.certified_query import NAME_RE, CertifiedQueryError, ParamSpec

SWITCH = "certified_query_mcp_inputs"
BINDING_PREFIX = "$"
INPUT_FORBIDDEN = "input_forbidden"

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


def _refused(code: str, fetch: Fetch, message: str) -> CertifiedQueryError:
    return CertifiedQueryError(code, f"input {fetch.name}: {message}", input=fetch.name)


def _admit(fetch: Fetch, specs: list[ParamSpec], user: dict[str, Any]) -> None:
    from app.api.mcp_policy import caller_authority
    from app.services.passthrough_call import (
        FORBIDDEN,
        NEEDS_CONNECTION,
        OK,
        PassthroughContext,
        check_passthrough,
    )
    from src.artifacts.mcp_fetch import resolve_tool_id
    from src.artifacts.mcp_fetch_admission import _schema_refusal, first_page_arguments
    from src.repositories import mcp_sources_repo, tool_registry_repo

    ref = fetch.tool_ref
    source = mcp_sources_repo().get_by_name(fetch.source)
    tool_id = resolve_tool_id(fetch.source, fetch.tool) if source is not None else None
    tool = tool_registry_repo().get(tool_id) if tool_id else None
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
    outcome = check_passthrough(str(tool_id), first_page_arguments(checked), context)
    if outcome.kind == OK:
        return
    if outcome.kind == FORBIDDEN:
        raise _refused(INPUT_FORBIDDEN, fetch, outcome.message or f"you may not call {ref}")
    if outcome.kind == NEEDS_CONNECTION:
        raise _refused("input_needs_connection", fetch, outcome.message or f"connect your account to {fetch.source}")
    raise _refused("input_unavailable", fetch, outcome.message or f"{ref} is not available")
