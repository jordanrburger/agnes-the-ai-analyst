from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from src.artifacts.errors import ArtifactError
from src.artifacts.queries import Fetch, Manifest, resolve_fetch_arguments

SWITCH = "artifact_mcp_live_data"
PASSTHROUGH = "passthrough"
MAX_SCHEMA_MESSAGE_CHARS = 300


@dataclass(frozen=True, slots=True)
class Admission:
    name: str
    code: str | None = None
    message: str | None = None
    tool: dict[str, Any] | None = None
    source: dict[str, Any] | None = None
    schema_checked: bool = False

    @property
    def admitted(self) -> bool:
        return self.code is None

    def as_finding(self, index: int) -> dict[str, Any]:
        return {"index": index, "name": self.name, "kind": "fetch", "code": self.code, "error": self.message}


def enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def disabled_error() -> ArtifactError:
    return ArtifactError(
        "fetches_disabled",
        422,
        "MCP tool fetches in artifact live data are turned off on this instance",
        hint="remove fetches and the queries over them, or ask an admin to turn on artifact_mcp_live_data",
    )


def require_enabled() -> None:
    if not enabled():
        raise disabled_error()


class FetchNeedsViewerMode(ArtifactError):
    def __init__(self) -> None:
        super().__init__(
            "fetch_needs_viewer_mode",
            409,
            "fetches run as each reader with their own sign-in, so they need the viewer data mode",
            hint="use the viewer data mode, or remove the fetches before switching to shared",
        )


def needs_viewer_mode_error() -> ArtifactError:
    return FetchNeedsViewerMode()


def require_viewer_mode(data_mode: str | None, manifest: Manifest | None) -> None:
    if data_mode == "shared" and manifest is not None and manifest.fetches:
        raise needs_viewer_mode_error()


def allowed_tools() -> frozenset[str]:
    from app.instance_config import artifacts_mcp_fetch_tools

    return artifacts_mcp_fetch_tools()


def today() -> date:
    return datetime.now(UTC).date()


def first_page_arguments(fetch: Fetch, day: date | None = None) -> dict[str, Any]:
    arguments = resolve_fetch_arguments(fetch.arguments, today() if day is None else day)
    paging = fetch.paging or {}
    if "page_arg" in paging:
        arguments[paging["page_arg"]] = int(paging["start"])
    return arguments


def _refuse_retrieval(uri: str) -> Any:
    from referencing.exceptions import NoSuchResource

    raise NoSuchResource(ref=uri)


def admit_all(
    fetches: Sequence[Fetch],
    *,
    switch_on: bool | None = None,
    allowlist: Iterable[str] | None = None,
    sources_repo: Any = None,
    tools_repo: Any = None,
) -> list[Admission]:
    if not fetches:
        return []
    on = enabled() if switch_on is None else bool(switch_on)
    if not on:
        error = disabled_error()
        return [Admission(fetch.name, error.code, error.message) for fetch in fetches]
    allowed = allowed_tools() if allowlist is None else frozenset(allowlist)
    if sources_repo is None:
        from src.repositories import mcp_sources_repo

        sources_repo = mcp_sources_repo()
    if tools_repo is None:
        from src.repositories import tool_registry_repo

        tools_repo = tool_registry_repo()
    return [_admit(fetch, allowed, sources_repo, tools_repo) for fetch in fetches]


def first_refusal(fetches: Sequence[Fetch], **kwargs: Any) -> Admission | None:
    return next((a for a in admit_all(fetches, **kwargs) if not a.admitted), None)


def require_admitted(fetches: Sequence[Fetch], **kwargs: Any) -> list[Admission]:
    admissions = admit_all(fetches, **kwargs)
    refused = [(index, a) for index, a in enumerate(admissions) if not a.admitted]
    if not refused:
        return admissions
    _index, first = refused[0]
    raise ArtifactError(
        str(first.code),
        422,
        str(first.message),
        hint="an admin lists the tool in artifacts.mcp_fetch_tools; only read-only passthrough tools of a source "
        "with per-person sign-in are admitted",
        extra={"findings": [a.as_finding(index) for index, a in refused]},
    )


def require_publishable(manifest: Manifest) -> None:
    from src.artifacts.queries import InvalidQueries, fetch_limit_error

    require_enabled()
    error = fetch_limit_error(manifest)
    if error is not None:
        raise InvalidQueries([], message=error)
    require_admitted(manifest.fetches)


class PublishGate:
    def require_enabled(self) -> None:
        require_enabled()

    def admit(self, manifest: Manifest) -> None:
        require_admitted(manifest.fetches)


PUBLISH_GATE = PublishGate()


def _admit(fetch: Fetch, allowed: frozenset[str], sources_repo: Any, tools_repo: Any) -> Admission:
    ref = fetch.tool_ref
    if ref not in allowed:
        return Admission(fetch.name, "fetch_tool_not_allowed", f"{ref} is not on this instance's list of fetch tools")
    source = sources_repo.get_by_name(fetch.source)
    if source is None or not source.get("enabled", True):
        return Admission(fetch.name, "fetch_source_unavailable", f"the MCP source {fetch.source} is not available")
    if str(source.get("scope") or "shared").lower() != "per_user":
        return Admission(
            fetch.name,
            "fetch_source_not_per_user",
            f"the MCP source {fetch.source} does not sign in each person with their own account",
            source=source,
        )
    candidates = [t for t in tools_repo.list_for_source(source["id"]) or [] if t.get("original_name") == fetch.tool]
    tool = next((t for t in candidates if t.get("mode") == PASSTHROUGH), candidates[0] if candidates else None)
    if tool is None or tool.get("mode") != PASSTHROUGH or not tool.get("enabled", True):
        return Admission(fetch.name, "fetch_tool_unavailable", f"{ref} is not an enabled tool", source=source)
    if tool.get("mutating") is not False:
        return Admission(
            fetch.name, "fetch_tool_mutating", f"{ref} can change data, and a fetch may only read", tool, source
        )
    code, message = _schema_refusal(fetch, tool.get("input_schema"))
    if code is not None:
        return Admission(fetch.name, code, message, tool, source)
    return Admission(fetch.name, tool=tool, source=source, schema_checked=True)


def _schema_refusal(
    fetch: Fetch, schema: Any, ignored_paths: Collection[tuple[Any, ...]] = ()
) -> tuple[str | None, str | None]:
    unavailable = "fetch_tool_schema_unavailable"
    if not isinstance(schema, (dict, bool)):
        return unavailable, f"{fetch.tool_ref} has no stored input schema, so its arguments cannot be checked"
    try:
        arguments = first_page_arguments(fetch)
    except ValueError as exc:
        return "fetch_arguments_invalid", str(exc)
    except Exception:  # noqa: BLE001
        return "fetch_arguments_invalid", f"the arguments of fetch {fetch.name} cannot be resolved"
    import jsonschema
    from referencing import Registry

    try:
        validator_class = jsonschema.validators.validator_for(schema, default=None)
        if validator_class is None and isinstance(schema, dict) and "$schema" in schema:
            return (
                unavailable,
                f"the stored input schema of {fetch.tool_ref} names a JSON Schema dialect Agnes does not know",
            )
        if validator_class is None:
            validator_class = jsonschema.validators.validator_for(schema)
        validator_class.check_schema(schema)
        validator = validator_class(schema, registry=Registry(retrieve=_refuse_retrieval))
        errors = sorted(
            (e for e in validator.iter_errors(arguments) if not _ignorable(e, ignored_paths)),
            key=lambda e: [str(p) for p in e.absolute_path],
        )
    except Exception:  # noqa: BLE001
        return (
            unavailable,
            f"the stored input schema of {fetch.tool_ref} is not valid, so its arguments cannot be checked",
        )
    if not errors:
        return None, None
    first = errors[0]
    where = ".".join(str(p) for p in first.absolute_path) or "arguments"
    return (
        "fetch_arguments_invalid",
        f"arguments do not match the inputs of {fetch.tool_ref}: {where}: {first.message[:MAX_SCHEMA_MESSAGE_CHARS]}",
    )


def _ignorable(error: Any, prefixes: Collection[tuple[Any, ...]]) -> bool:
    path = tuple(error.absolute_path)
    if any(path[: len(prefix)] == prefix for prefix in prefixes):
        return True
    if error.validator not in ("anyOf", "oneOf") or not error.context:
        return False
    branches: dict[Any, list[Any]] = {}
    for sub in error.context:
        branches.setdefault(sub.relative_schema_path[0], []).append(sub)
    return any(all(_ignorable(sub, prefixes) for sub in subs) for subs in branches.values())
