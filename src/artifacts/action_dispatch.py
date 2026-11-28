from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from src.artifacts import action_links

logger = logging.getLogger(__name__)

AGNES_TOOL_PREFIX = "mcp__agnes__"
EXECUTION_RETIRED = "Report actions no longer make changes on their own; open the action in chat instead."
MAX_DEPTH = 12
DEFAULT_APPROVAL_TTL_SECONDS = 300
DEFAULT_CALL_MAX_BYTES = 16384
APPROVAL_TTL_RANGE = (30, 3600)
CALL_MAX_BYTES_RANGE = (1024, 262144)


class DispatchRefused(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class ArgumentsRefused(ValueError):
    pass


def _bounded(keys: tuple[str, ...], default: int, bounds: tuple[int, int]) -> int:
    from app.instance_config import get_value

    raw = get_value("artifacts", "limits", *keys, default=default)
    if isinstance(raw, bool) or not isinstance(raw, int):
        return default
    return max(bounds[0], min(bounds[1], raw))


def approval_ttl_seconds() -> int:
    return _bounded(("action_approval_ttl_seconds",), DEFAULT_APPROVAL_TTL_SECONDS, APPROVAL_TTL_RANGE)


def call_max_bytes() -> int:
    return _bounded(("action_call_max_bytes",), DEFAULT_CALL_MAX_BYTES, CALL_MAX_BYTES_RANGE)


@dataclass(frozen=True)
class NormalizedArguments:
    value: dict[str, Any]
    canonical: str
    digest: str


def _strict(value: Any, depth: int = 0) -> None:
    if depth > MAX_DEPTH:
        raise ArgumentsRefused("arguments are nested too deeply")
    if value is None or isinstance(value, (bool, str, int)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ArgumentsRefused("arguments contain a number JSON cannot carry")
        return
    if isinstance(value, list):
        for item in value:
            _strict(item, depth + 1)
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ArgumentsRefused("argument names must be strings")
            _strict(item, depth + 1)
        return
    raise ArgumentsRefused("arguments contain a value that is not plain JSON")


def normalize_arguments(arguments: Any) -> NormalizedArguments:
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ArgumentsRefused("arguments must be an object")
    _strict(arguments)
    kept = {name: value for name, value in arguments.items() if value is not None}
    canonical = json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return NormalizedArguments(
        value=json.loads(canonical),
        canonical=canonical,
        digest=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    )


CREDENTIAL_NOUNS = (
    "password",
    "passphrase",
    "secret",
    "client_secret",
    "token",
    "access_token",
    "refresh_token",
    "bearer_token",
    "api_key",
    "apikey",
    "authorization",
    "private_key",
    "credential",
    "credentials",
)
IDENTIFIER_SUFFIXES = ("_id", "_ids", "_name", "_type", "_count", "_url", "_uri", "_label", "_kind")


def is_credential_name(name: str) -> bool:
    key = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name.strip()).lower().replace("-", "_")
    if key.endswith(IDENTIFIER_SUFFIXES):
        return False
    return any(key == noun or key.endswith("_" + noun) for noun in CREDENTIAL_NOUNS)


def contains_secret(value: Any) -> bool:
    if isinstance(value, dict):
        return any(
            (is_credential_name(name) and item is not None) or contains_secret(item) for name, item in value.items()
        )
    if isinstance(value, list):
        return any(contains_secret(item) for item in value)
    return False


def is_mutating(tool: dict[str, Any]) -> bool:
    return not (tool.get("read_only_hint") is True and not tool.get("mutating"))


def client_tool_name(source: dict[str, Any], tool: dict[str, Any]) -> str:
    return f"{source['name']}.{tool['exposed_name']}"


def _repo() -> Any:
    from src.repositories import report_action_dispatches_repo

    return report_action_dispatches_repo()


def _runs() -> Any:
    from src.repositories import report_action_runs_repo

    return report_action_runs_repo()


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


@dataclass(frozen=True)
class Admission:
    kind: str
    message: str = ""
    external_call: dict[str, Any] | None = None


def _refuse_admission(message: str) -> Admission:
    return Admission("refuse", message)


def resolve_policy_tool(
    agent_id: str, client_name: str
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]] | None:
    from app.api.mcp_policy import agent_tool_policy
    from src.repositories import mcp_sources_repo, tool_registry_repo

    policy = agent_tool_policy(agent_id) or {}
    sources: dict[str, dict[str, Any]] = {}
    for tool_id, constraints in policy.items():
        tool = tool_registry_repo().get(tool_id)
        if tool is None or not tool.get("enabled", True):
            continue
        source_id = tool["source_id"]
        if source_id not in sources:
            sources[source_id] = mcp_sources_repo().get(source_id) or {}
        source = sources[source_id]
        if source and client_tool_name(source, tool) == client_name:
            return tool, source, constraints
    return None


def retire_legacy_run(run: dict[str, Any]) -> None:
    from src.artifacts.action_runs import retire_queued_start

    if run["status"] == "running":
        retire_queued_start(run["id"])
    _repo().retire_open_for_run(run["id"], "execution_retired")


def admit(session_id: str, frame: dict[str, Any], generation: int) -> Admission:
    run = _runs().get_by_session(session_id)
    if run is not None:
        retire_legacy_run(run)
    return _refuse_admission(EXECUTION_RETIRED)


def approval_view(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    preview = row.get("preview") or {}
    return {
        "approval_id": row["approval_id"],
        "state": row["state"],
        "expires_at": _iso(row.get("expires_at")),
        "source": preview.get("source"),
        "tool": preview.get("tool"),
        "arguments": preview.get("arguments"),
        "args_hash": preview.get("args_hash"),
        "retired_reason": row.get("retired_reason"),
        "resolved": bool(row.get("runner_decision")),
    }


def open_approval(run_id: str) -> dict[str, Any] | None:
    return approval_view(_repo().latest_for_run(run_id))


def note_runner_resolution(session_id: str, approval_id: str, decision: str) -> None:
    repo = _repo()
    repo.note_runner_decision(session_id, approval_id, decision)
    if decision not in ("allow", "allow_session"):
        repo.retire(session_id, approval_id, f"runner_{decision}")


def retire_session(session_id: str, reason: str) -> int:
    return _repo().retire_open_for_session(session_id, reason)


def retire_run(run_id: str, reason: str) -> int:
    return _repo().retire_open_for_run(run_id, reason)


def write_state(run_id: str) -> str | None:
    row = _repo().consumed_for_run(run_id)
    if row is None:
        return None
    if row.get("attempt_finished_at") is not None and row.get("is_error") is False:
        return "confirmed"
    return "uncertain"


class DispatchGuard:
    def __init__(
        self,
        *,
        session_id: str,
        run_id: str,
        tool: dict[str, Any],
        source: dict[str, Any],
        normalized: NormalizedArguments,
        recheck: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], None],
    ) -> None:
        self.session_id = session_id
        self.run_id = run_id
        self.tool = tool
        self.source = source
        self.normalized = normalized
        self._recheck = recheck
        self.row: dict[str, Any] | None = None

    @property
    def arguments(self) -> dict[str, Any]:
        return self.normalized.value

    def _verify(self) -> None:
        from src.repositories import mcp_sources_repo, tool_registry_repo
        from src.repositories.tool_registry import PASSTHROUGH

        run = _runs().get_by_session(self.session_id)
        if run is None or run["id"] != self.run_id or run["status"] != "running":
            raise DispatchRefused("action_not_running", "This action is no longer running.")
        fresh = tool_registry_repo().get(self.tool["tool_id"])
        if fresh is None or fresh.get("mode") != PASSTHROUGH or not fresh.get("enabled", True):
            raise DispatchRefused("tool_unavailable", "This tool is no longer available.")
        source = mcp_sources_repo().get(fresh["source_id"])
        if source is None or not source.get("enabled", True):
            raise DispatchRefused("tool_unavailable", "This connection is no longer available.")
        self._recheck(fresh, source, self.normalized.value)

    def _consume(self) -> dict[str, Any]:
        self._verify()
        outcome, row = _repo().consume(self.session_id, self.source["id"], self.tool["tool_id"], self.normalized.digest)
        if outcome == "second_write":
            raise DispatchRefused("second_write", "This action already made its one change.")
        if outcome != "consumed" or row is None:
            raise DispatchRefused(
                "approval_required", "This change was not approved by the person who started the action."
            )
        return row

    async def before_call(self) -> None:
        try:
            self.row = await asyncio.to_thread(self._consume)
        except DispatchRefused:
            raise
        except Exception as exc:
            logger.warning("action dispatch authorization failed for session %s", self.session_id, exc_info=True)
            raise DispatchRefused("dispatch_unavailable", "The approval could not be checked right now.") from exc

    async def execute(self, call: Callable[[Callable[[], Awaitable[None]]], Awaitable[Any]]) -> Any:
        try:
            result = await call(self.before_call)
        except DispatchRefused:
            raise
        except BaseException as exc:
            if self.row is not None:
                await asyncio.shield(asyncio.to_thread(self._settle_uncertain, type(exc).__name__))
            raise
        await asyncio.shield(asyncio.to_thread(self._settle, result))
        return result

    def _settle_uncertain(self, reason: str) -> None:
        try:
            if self.row is None:
                return
            _repo().record_result(self.row["id"], is_error=None, summary=f"exception {reason}")
            from src.artifacts.action_runs import record_outcome

            record_outcome(self.run_id, "unknown", error_code="write_result_uncertain")
        except Exception:
            logger.warning("could not record an uncertain action write for run %s", self.run_id, exc_info=True)

    def _settle(self, result: Any) -> None:
        from src.artifacts.action_runs import record_outcome

        try:
            if self.row is None:
                logger.error("action write for run %s was sent without a consumed authorization", self.run_id)
                record_outcome(self.run_id, "unknown", error_code="dispatch_unconsumed")
                return
            if getattr(result, "is_error", False):
                _repo().record_result(self.row["id"], is_error=True, summary="tool_error")
                record_outcome(self.run_id, "unknown", error_code="write_result_error")
                return
            _repo().record_result(self.row["id"], is_error=False, summary="completed")
            link = action_links.external_link(self.tool.get("original_name") or "", getattr(result, "data", None))
            record_outcome(self.run_id, "succeeded", external_link=link)
        except Exception:
            logger.warning("could not record the action write for run %s", self.run_id, exc_info=True)


def _admitted_step_read(authority: Any, tool: dict[str, Any]) -> bool:
    if tool.get("mutating") is not False:
        return False
    from src.workflows.agent_claims import step_policy

    try:
        found = step_policy(getattr(authority, "session_id", None))
    except Exception:
        return False
    return found is not None and str(tool.get("tool_id") or "") in found[0]


def prepare_guard(
    authority: Any,
    tool: dict[str, Any],
    source: dict[str, Any],
    arguments: Any,
    recheck: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], None],
) -> DispatchGuard | None:
    if not getattr(authority, "action_mode", False) or not is_mutating(tool) or _admitted_step_read(authority, tool):
        return None
    session_id = getattr(authority, "session_id", None)
    if not session_id:
        raise DispatchRefused("action_session_unknown", "This call does not belong to a running action.")
    from src.workflows.agent_claims import note_step_refusal

    note_step_refusal(session_id, "execution_retired", str(tool.get("tool_id") or "") or None)
    run = _runs().get_by_session(session_id)
    if run is not None:
        retire_legacy_run(run)
    raise DispatchRefused("execution_retired", EXECUTION_RETIRED)


def action_recheck(authority: Any) -> Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], None]:
    def recheck(tool: dict[str, Any], source: dict[str, Any], arguments: dict[str, Any]) -> None:
        from app.api.mcp_policy import (
            GrantDenied,
            MutatingNotAllowed,
            OwnerLoginNotLent,
            PerUserCredentialMissing,
            ReaderSignInRequired,
            enforce_agent_tool_arguments,
            enforce_per_user_credential,
            enforce_personal_sign_in,
        )
        from connectors.mcp.client import PerUserCredentialUnavailable

        try:
            enforce_agent_tool_arguments(tool, authority, arguments)
            reader = enforce_personal_sign_in(tool, source, authority)
            enforce_per_user_credential(source, reader, agent_id=None)
        except (
            GrantDenied,
            MutatingNotAllowed,
            OwnerLoginNotLent,
            ReaderSignInRequired,
            PerUserCredentialMissing,
            PerUserCredentialUnavailable,
        ) as exc:
            raise DispatchRefused("policy_changed", str(exc)) from exc

    return recheck


async def forward_guarded(guard: DispatchGuard | None, call: Callable[[Any], Awaitable[Any]]) -> Any:
    if guard is None:
        return await call(None)
    return await guard.execute(call)
