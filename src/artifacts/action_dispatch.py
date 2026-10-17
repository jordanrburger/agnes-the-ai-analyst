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


def admit(session_id: str, frame: dict[str, Any], generation: int) -> Admission:
    from app.api.mcp_policy import ActionPolicyUnavailable
    from src.agent_action_policy import argument_violation
    from src.repositories import chat_session_repo

    run = _runs().get_by_session(session_id)
    if run is None or run["status"] != "running":
        return _refuse_admission("This action is no longer running.")
    session = chat_session_repo().get_session(session_id)
    agent_id = getattr(session, "agent_id", None)
    name = frame.get("tool")
    if not agent_id or not isinstance(name, str) or not name.startswith(AGNES_TOOL_PREFIX):
        return _refuse_admission("This tool is not part of the action.")
    try:
        resolved = resolve_policy_tool(str(agent_id), name[len(AGNES_TOOL_PREFIX) :])
    except ActionPolicyUnavailable:
        return _refuse_admission("The action policy could not be checked right now.")
    if resolved is None:
        return _refuse_admission("This tool is not allowed by the agent's action policy.")
    tool, source, constraints = resolved
    try:
        normalized = normalize_arguments(frame.get("arguments"))
    except ArgumentsRefused as exc:
        return _refuse_admission(f"The call cannot be approved: {exc}.")
    if not is_mutating(tool):
        return Admission("allow_read")
    if contains_secret(normalized.value):
        return _refuse_admission("The call carries a credential as an argument; connections supply their own.")
    if len(normalized.canonical.encode("utf-8")) > call_max_bytes():
        return _refuse_admission("The call is too large to show in full, so it cannot be approved.")
    if argument_violation(constraints, normalized.value):
        return _refuse_admission("The arguments are outside the agent's action policy.")
    preview = {
        "source": source.get("name") or source["id"],
        "tool": tool["exposed_name"],
        "tool_id": tool["tool_id"],
        "arguments": normalized.value,
        "args_hash": normalized.digest,
    }
    outcome, row = _repo().register_pending(
        run_id=run["id"],
        session_id=session_id,
        approval_id=str(frame.get("request_id") or ""),
        runner_generation=generation,
        source_id=source["id"],
        tool_id=tool["tool_id"],
        args_hash=normalized.digest,
        arguments=normalized.value,
        preview=preview,
        ttl_seconds=_runner_window(frame),
    )
    if outcome == "registered" and row is not None:
        return Admission("register", external_call=preview)
    if outcome == "spent":
        return _refuse_admission("This action already made its one change.")
    if outcome == "busy":
        return _refuse_admission("Another change is already waiting for approval in this action.")
    return _refuse_admission("This approval request was already seen.")


def _runner_window(frame: dict[str, Any]) -> int:
    configured = approval_ttl_seconds()
    announced = frame.get("timeout_seconds")
    if isinstance(announced, int) and not isinstance(announced, bool) and announced > 0:
        return min(configured, announced)
    return configured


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


async def _deliver(
    manager: Any, session_id: str, approval_id: str, decision: str, sender_email: str
) -> tuple[bool, str]:
    if manager is not None:
        delivery = await manager.deliver_approval_decision(
            session_id, approval_id, decision, sender_email=sender_email, action_run=True
        )
        return bool(delivery.delivered), str(delivery.outcome.value)
    from app.chat import inbound, routing

    owner = await asyncio.to_thread(routing.owner_of, session_id)
    if owner is None:
        return False, "no_destination"
    try:
        await inbound.publish_control(
            session_id,
            "approval",
            extra={"request_id": approval_id, "decision": decision, "sender": sender_email},
        )
    except inbound.InboundPublishFailed:
        return False, "failed"
    return True, "published"


async def answer(
    manager: Any,
    artifact: dict,
    reader: dict,
    run_id: str,
    approval_id: str,
    decision: str,
    http_request: Any = None,
) -> dict[str, Any]:
    from src.artifacts import action_runs, actions

    def check() -> dict[str, Any]:
        actions.require_enabled()
        run = _runs().get(run_id)
        if run is None or run["artifact_id"] != artifact["id"] or run["reader_user_id"] != str(reader["id"]):
            raise action_runs._refuse("action_run_not_found", 404, "no such action run")
        if run["status"] != "running" or not run.get("session_id"):
            raise action_runs._refuse("action_run_not_active", 409, "this action is not waiting for anything")
        if not action_runs.payload_allowed(artifact, reader, http_request):
            raise action_runs._refuse(
                "action_access_changed", 403, "you no longer have access to the numbers this action was built from"
            )
        version = action_runs._head_version(artifact)
        if int(version["number"]) != int(run["version_number"]):
            raise action_runs._refuse(
                "action_version_changed", 409, "the report was republished after this action started"
            )
        declared = action_runs._declared(version, run["action_id"])
        action_runs._check_template(declared, reader, frozen_fingerprint=run["template_fingerprint"])
        row = _repo().get_by_approval(run["session_id"], approval_id)
        if row is None or row["run_id"] != run_id:
            raise action_runs._refuse("approval_not_found", 404, "no such approval")
        return {"run": run, "row": row}

    checked = await asyncio.to_thread(check)
    run, row = checked["run"], checked["row"]
    session_id = run["session_id"]
    if decision == "allow":
        authorized = await asyncio.to_thread(_repo().authorize, session_id, approval_id)
        if authorized is None:
            raise action_runs._refuse(
                "approval_not_pending", 409, "this approval was already answered, has expired or was withdrawn"
            )
    else:
        retired = await asyncio.to_thread(_repo().retire, session_id, approval_id, "denied")
        if retired is None:
            raise action_runs._refuse(
                "approval_not_pending", 409, "this approval was already answered, has expired or was withdrawn"
            )
    delivered, outcome = await _deliver(manager, session_id, approval_id, decision, reader["email"])
    if decision == "allow" and not delivered:
        await asyncio.to_thread(_repo().retire, session_id, approval_id, "delivery_failed")
    if decision == "deny" and not delivered:
        await asyncio.to_thread(_repo().note_undelivered_denial, session_id, approval_id)
    final = await asyncio.to_thread(_repo().get_by_approval, session_id, approval_id)
    return {
        "approval_id": approval_id,
        "decision": decision,
        "delivered": delivered,
        "outcome": outcome,
        "state": (final or row)["state"],
        "resolved": bool(final and final.get("runner_decision")),
    }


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


def prepare_guard(
    authority: Any,
    tool: dict[str, Any],
    source: dict[str, Any],
    arguments: Any,
    recheck: Callable[[dict[str, Any], dict[str, Any], dict[str, Any]], None],
) -> DispatchGuard | None:
    if not getattr(authority, "action_mode", False) or not is_mutating(tool):
        return None
    session_id = getattr(authority, "session_id", None)
    if not session_id:
        raise DispatchRefused("action_session_unknown", "This call does not belong to a running action.")
    run = _runs().get_by_session(session_id)
    if run is None or run["status"] != "running":
        raise DispatchRefused("action_not_running", "This action is no longer running.")
    try:
        normalized = normalize_arguments(arguments)
    except ArgumentsRefused as exc:
        raise DispatchRefused("arguments_refused", f"The call cannot be made: {exc}.") from exc
    return DispatchGuard(
        session_id=session_id,
        run_id=run["id"],
        tool=tool,
        source=source,
        normalized=normalized,
        recheck=recheck,
    )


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
