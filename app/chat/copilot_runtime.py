from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
import logging
import os
import re
import shlex
import signal
import sys
import time
from collections import deque
from collections.abc import Callable, Iterable
from contextlib import AsyncExitStack, suppress
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.chat.copilot_instructions import (
    Delivery,
    WorkspaceInstructions,
    command_paths,
    context_exhausted,
    context_roots,
    context_signal,
    load_instructions,
    project_mcp_servers,
)
from app.chat.copilot_plugin_hooks import PluginHookRunner, load_plugin_hooks
from app.chat.copilot_view_image import capabilities, harness_text
from src.llm_context_windows import context_window
from src.llm_pricing import resolve_price

_MODELS = frozenset({"claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"})
_ANTHROPIC_WIRE = "anthropic"
_OPENAI_COMPLETIONS_WIRE = "openai_completions"
_OPENAI_RESPONSES_WIRE = "openai_responses"
_OPENAI_WIRES = {
    _OPENAI_COMPLETIONS_WIRE: ("completions", "/chat/completions"),
    _OPENAI_RESPONSES_WIRE: ("responses", "/responses"),
}
_PROVIDER_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@:/-]{0,127}")
_RUNTIME_PATH = "/opt/agnes-copilot/copilot-runtime"
_MAINTENANCE_DRAIN_SECONDS = 30.0
_MAINTENANCE_CLEANUP_SECONDS = 5.0
_MAINTENANCE_TRACKED_ATTEMPTS = 1024
_CONTEXT_METADATA_SECONDS = 3.0
_PAIRING_WAIT_SECONDS = 2.0
_DEFAULT_BACKGROUND_FRACTION = 0.8
_MAX_QUESTIONS = 4
_MAX_QUESTION_OPTIONS = 4
_AGNES_SERVERS = ("agnes-foundation", "agnes")
_PASSTHROUGH_SERVER = "agnes"
_ROUTING_TOOL = "request_model_tier"
_ROUTING_TIERS = {"light": 0, "standard": 1, "heavy": 2}
_ROUTING_REASONS = frozenset({"routine", "analysis", "reasoning", "verification", "recovery"})
_ROUTING_PROMPT = (
    "Model selection is part of executing this task. Start light for discovery, canonical metric lookups, "
    "data access, totals and routine tool orchestration. Use standard/analysis for ordinary comparisons and analysis. "
    "Before a critical phase deriving or assessing general invariants, proofs, counterexamples, null or "
    "negative-value edge-case validity, or an independent correctness review, you MUST call request_model_tier "
    'with tier="heavy" and reason="verification". Small data and read-only work do not remove this requirement. '
    "Ordinary metric lookups, regional totals and mechanical checks stay light; the word 'verify' alone does not "
    "make work critical. After requesting heavy, perform the critical review in the next response and deliver "
    "its concise public conclusion and limitations before requesting light/routine for a fresh mechanical requery "
    "or formatting. Do not use that response only to request a downgrade. If escalation is unavailable or denied, "
    "label the critical conclusion unverified instead of self-certifying it. A tier request does not perform or "
    "replay a business action, and its receipt does not prove which model ran. Arguments contain only a tier and "
    "closed reason code, never task content or private reasoning. This model-selection contract operates within "
    "existing scope, permissions, pins and approval requirements and does not override them. Keep private reasoning private."
)
_NATIVE_TOOLS = {
    "bash": "Bash",
    "view_image": "Read",
    "ask_user": "AskUserQuestion",
    "skill": "Skill",
    "task": "Task",
    "tool_search_tool": "ToolSearch",
    "agnes_tools_search": "ToolSearch",
    "agnes_background_run": "BackgroundRun",
    "agnes_background_update": "BackgroundRunUpdate",
    "EnterPlanMode": "EnterPlanMode",
    "ExitPlanMode": "ExitPlanMode",
}
_PLAN_TOOLS = frozenset({"EnterPlanMode", "ExitPlanMode"})
_ENTER_PLAN_DESCRIPTION = (
    "Use this tool proactively when you are about to start a non-trivial task that changes something, such as "
    "building or changing an app, an agent, a pipeline, several artifacts or files, where the approach has real "
    "choices and the user's sign-off first prevents wasted work. It moves you into plan mode: you explore and "
    "design without changing anything, then present the plan with ExitPlanMode, and the user approves it, asks "
    "for changes or rejects it on the approval card. Do not use it for simple or single-step tasks, for "
    "questions, or for research and analysis with nothing to implement."
)
_EXIT_PLAN_DESCRIPTION = (
    "Present your finished plan to the user for approval and leave plan mode. Call it only in plan mode, once "
    "the plan is complete, with the whole plan as markdown in plan. The user approves it, asks for changes or "
    "rejects it on the approval card, so do not ask in text whether the plan is fine. If they ask for changes "
    "you stay in plan mode: revise the plan and call ExitPlanMode again. If they reject it you leave plan mode "
    "without carrying the plan out."
)
_PLAN_ENTERED = (
    "Entered plan mode. Explore and design without changing anything: read files and data, compare approaches "
    "and their trade-offs, and use ask_user if you need the user's decision on the approach. Do not create, "
    "change, deploy or share anything yet and do not start background runs. When the plan is ready, present it "
    "with ExitPlanMode."
)
_PLAN_APPROVED = (
    "The user approved your plan and you have left plan mode. Carry it out now; steps that need the user's "
    "approval still ask for it."
)
_PLAN_REJECTED = (
    "The user rejected this plan and you have left plan mode. Do not carry out the plan or any part of it. "
    "Tell the user briefly that the plan was cancelled and wait for what they want next; you may plan again only "
    "when they ask for something new."
)
_PLAN_MODE_REFUSAL = (
    "You are in plan mode: do not hand work to a background run until the user approves your plan with ExitPlanMode."
)


_APPROVAL_UNAVAILABLE = (
    "This approval request is no longer waiting in the agent's session, so nothing was run. "
    "Ask the agent to do it again if it is still needed."
)
_APPROVAL_NOT_DELIVERED = (
    "Your answer could not be passed to the agent's session, so nothing was run yet. Answer the request again."
)
_DEFER_KEY: contextvars.ContextVar[str] = contextvars.ContextVar("copilot_defer_key", default="")


def _deny(reason: str, text: str | None = None) -> dict[str, Any]:
    verdict: dict[str, Any] = {"permissionDecision": "deny", "denial": reason}
    if text is not None:
        verdict["permissionDecisionReason"] = text
    return verdict


_BUILTIN_SUBAGENTS = frozenset({"general-purpose", "explore"})
_EXCLUDED_BUILTIN_SUBAGENTS = ["task", "code-review", "research", "security-review"]
_SUBAGENT_TOOLS = {
    "Bash": "bash",
    "Read": "view_image",
    "AskUserQuestion": "ask_user",
    "Skill": "skill",
    "ToolSearch": "tool_search_tool",
}
_PLUGIN_AGENT_PART = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_MAX_PLUGIN_AGENTS = 64
_MAX_PLUGIN_AGENT_PROMPT = 100_000
_BUDGET_REFUSAL_MESSAGES = {
    "budget_exhausted": (
        "This agent has used up its monthly token budget, so it cannot answer until the next month. "
        "The agent's owner can raise the monthly token cap in the agent's boundaries settings."
    ),
    "run_budget_exhausted": (
        "This run reached its run budget, so the agent was stopped. "
        "The agent's owner can raise the run budget in the agent's execution settings."
    ),
}
_RUN_REFUSAL_MESSAGES = {
    "task_yielded": "This run handed its task on and stopped here; a later run continues it.",
}


def canonical_tool(
    name: str, server: str | None = None, tool: str | None = None, *, servers: Iterable[str] = ()
) -> str | None:
    known = frozenset(servers)
    if server is not None:
        if server in known and tool and re.fullmatch(r"[A-Za-z0-9_-]+", tool):
            return f"mcp__{server}__{tool}"
        return None
    if name in _NATIVE_TOOLS:
        return _NATIVE_TOOLS[name]
    for source in sorted(known, key=len, reverse=True):
        for prefix in (f"mcp__{source}__", f"{source}-"):
            if name.startswith(prefix):
                return canonical_tool("", source, name[len(prefix) :], servers=known)
    return None


def mcp_tool_candidates(name: str, *, servers: Iterable[str]) -> list[str]:
    known = frozenset(servers)
    candidates: list[str] = []
    for source in sorted(known, key=len, reverse=True):
        for prefix in (f"mcp__{source}__", f"{source}-"):
            if name.startswith(prefix):
                candidate = canonical_tool("", source, name[len(prefix) :], servers=known)
                if candidate is not None and candidate not in candidates:
                    candidates.append(candidate)
    return candidates


def passthrough_tool(name: str, server: Any, tool: Any, *, servers: Iterable[str]) -> tuple[str, str] | None:
    known = frozenset(servers)
    if server != _PASSTHROUGH_SERVER or server not in known or not isinstance(tool, str):
        return None
    if "." not in tool or not re.fullmatch(r"[A-Za-z0-9_.-]+", tool):
        return None
    prefix = f"mcp__{server}__"
    paired = next((item for item in mcp_tool_candidates(name, servers=known) if item.startswith(prefix)), None)
    return None if paired is None else (paired, prefix + tool)


def _questions(value: Any) -> list[dict]:
    if not isinstance(value, list) or not 1 <= len(value) <= _MAX_QUESTIONS:
        return []
    questions = []
    for item in value:
        if not isinstance(item, dict) or not isinstance(item.get("question"), str) or not item["question"].strip():
            return []
        options = item.get("options")
        if not isinstance(options, list) or not 2 <= len(options) <= _MAX_QUESTION_OPTIONS:
            return []
        if not all(isinstance(option, dict) and isinstance(option.get("label"), str) for option in options):
            return []
        questions.append(
            {
                "question": item["question"],
                "header": str(item.get("header") or ""),
                "multiSelect": item.get("multiSelect") is True,
                "options": [
                    {"label": option["label"], "description": str(option.get("description") or "")}
                    for option in options
                ],
            }
        )
    if len({question["question"] for question in questions}) != len(questions):
        return []
    return questions


def _wire(value: dict) -> str:
    wire = value.get("copilot_wire", _ANTHROPIC_WIRE)
    if wire != _ANTHROPIC_WIRE and wire not in _OPENAI_WIRES:
        raise ValueError("Unsupported Copilot model provider")
    return wire


def _policy(value: dict, *, fast_conversation: bool = False) -> tuple[str, str | None]:
    from app.chat.copilot_policy import FAST_CONVERSATION_MODEL_POLICY

    model = value.get("model")
    effort = value.get("reasoning_effort")
    if _wire(value) in _OPENAI_WIRES:
        if (
            fast_conversation
            or value.get("copilot_fast_conversation", False)
            or not isinstance(model, str)
            or not _PROVIDER_MODEL.fullmatch(model)
            or effort not in {None, "low", "medium", "high"}
        ):
            raise ValueError("Unsupported Copilot provider model or reasoning effort")
        return model, effort
    if value.get("copilot_fast_conversation", False) is not fast_conversation or (
        fast_conversation
        and (
            (model, effort) != (FAST_CONVERSATION_MODEL_POLICY.model, FAST_CONVERSATION_MODEL_POLICY.reasoning_effort)
            or value.get("copilot_routing") is not None
        )
    ):
        raise ValueError("The fixed Copilot conversation role cannot change")
    if (
        not isinstance(model, str)
        or model not in _MODELS
        or not isinstance(effort, str)
        or effort not in {"low", "medium", "high", "max"}
    ):
        raise ValueError("Unsupported Copilot model or reasoning effort")
    return model, effort


def _provider(wire: str = _ANTHROPIC_WIRE, model: str | None = None) -> dict:
    base = os.environ.get("ANTHROPIC_BASE_URL", "")
    parsed = urlsplit(base)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.path != "/anthropic" or not parsed.port:
        raise ValueError("Copilot requires the Agnes loopback model relay")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Invalid Copilot model relay")
    if wire in _OPENAI_WIRES:
        return {
            "type": "openai",
            "wire_api": _OPENAI_WIRES[wire][0],
            "base_url": base[: -len("/anthropic")] + "/openai",
            "api_key": "sk-dummy-broker",
        }
    window = context_window(model.strip().lower().rsplit("/", 1)[-1]) if model else None
    return {
        "type": "anthropic",
        "base_url": base,
        "api_key": "sk-dummy-broker",
        **({"max_prompt_tokens": window} if window else {}),
    }


def _read_context(path: Path, base: Path, limit: int = 100_000) -> str:
    try:
        path.resolve().relative_to(base.resolve())
        with path.open(encoding="utf-8", errors="replace") as stream:
            return stream.read(max(0, limit))
    except (OSError, ValueError):
        return ""


def _context_roots(workdir: Path) -> list[Path]:
    return context_roots(workdir)


def _reap_process_group(group_id: int) -> None:
    try:
        while os.waitpid(-group_id, os.WNOHANG)[0]:
            pass
    except ChildProcessError:
        pass


def _model_request_handler(bridge: Any) -> Any:
    import httpx
    from copilot import CopilotRequestHandler

    class ModelRequestHandler(CopilotRequestHandler):
        async def send_request(self, request: Any, context: Any) -> Any:
            entered_ns = time.monotonic_ns()
            trace_at_entry: dict[str, Any] | None = getattr(bridge, "turn_timing", None)
            body = await request.aread()
            relay = urlsplit(bridge.provider_config()["base_url"])
            destination = urlsplit(str(request.url))
            same_origin = (destination.scheme, destination.hostname, destination.port) == (
                relay.scheme,
                relay.hostname,
                relay.port,
            )
            openai = bridge.wire in _OPENAI_WIRES
            inference = destination.path == relay.path + (_OPENAI_WIRES[bridge.wire][1] if openai else "/v1/messages")
            count_tokens = not openai and destination.path == relay.path + "/v1/messages/count_tokens"
            trace = trace_at_entry
            if (
                trace is getattr(bridge, "turn_timing", None)
                and trace is not None
                and entered_ns >= trace["origin_ns"]
                and (inference or count_tokens)
            ):
                key = "inference_handlers" if inference else "count_token_handlers"
                counters = trace["counters"]
                counters[key] = min(100_000, counters[key] + 1)
                if counters[key] == 1:
                    bridge.mark_turn_phase("first_" + key + "_enter", at_ns=entered_ns)
            maintenance = getattr(context, "interaction_type", None) == "conversation-compaction"
            allowed = (
                bridge.active
                and not bridge.cancelled
                and not bridge.closing
                and (count_tokens or not bridge.stop_signal.stop_requested.is_set())
                and request.method == "POST"
                and same_origin
                and not destination.username
                and not destination.password
                and not destination.fragment
                and (inference or count_tokens)
            )
            try:
                payload = json.loads(body)
                allowed = allowed and isinstance(payload, dict) and payload.get("model") == bridge.model
                if allowed and bridge.fast_conversation and inference:
                    allowed = (
                        isinstance(payload.get("thinking"), dict)
                        and payload["thinking"].get("type") == "adaptive"
                        and payload.get("output_config") == {"effort": "low"}
                    )
            except (ValueError, UnicodeDecodeError):
                allowed = False
            status = 403
            error_type = "permission_error"
            message = "The model request is outside this turn's authorized provider and model"
            if allowed and ((inference and bridge.routing_enabled) or bridge.fast_conversation):
                child = (
                    context is not None
                    and getattr(context, "parent_agent_id", None) is not None
                    and bool(bridge.subagent_types)
                    and context.parent_agent_id == bridge.native_session_id
                )
                allowed = (
                    context is not None
                    and hasattr(context, "parent_agent_id")
                    and (context.parent_agent_id is None or child)
                )
                allowed = allowed and bridge.native_session_id is not None
                allowed = allowed and getattr(context, "session_id", None) == bridge.native_session_id
                if bridge.fast_conversation:
                    agent_id = getattr(context, "agent_id", None)
                    allowed = (
                        allowed
                        and (
                            isinstance(agent_id, str) and bool(agent_id) and agent_id != bridge.native_session_id
                            if child
                            else agent_id == bridge.native_session_id
                        )
                        and getattr(context, "cancel_event", None) is not None
                        and not context.cancel_event.is_set()
                        and not bridge.stop_signal.stop_requested.is_set()
                    )
            if allowed and bridge.terminal:
                allowed = (
                    inference
                    and maintenance
                    and bridge.maintenance_pending()
                    and not bridge.maintenance_uncertain
                    and any(outcome is None for outcome in bridge.compaction_attempts.values())
                    and getattr(context, "session_id", None) == bridge.native_session_id
                    and bridge.native_session_id is not None
                    and getattr(context, "agent_id", None) == bridge.native_session_id
                    and hasattr(context, "parent_agent_id")
                    and context.parent_agent_id is None
                    and getattr(context, "cancel_event", None) is not None
                    and not context.cancel_event.is_set()
                )
            if allowed and inference:
                if bridge.max_model_calls is not None and bridge.model_calls >= bridge.max_model_calls:
                    allowed = False
                    status = 429
                    error_type = "rate_limit_error"
                    message = "The turn's model request limit has been reached"
                    if not bridge.terminal:
                        bridge.cause = "max_turns"
                else:
                    bridge.model_calls += 1
            if not allowed:
                if bridge.terminal:
                    bridge.uncertain_maintenance()
                else:
                    bridge.cause = bridge.cause or "model_policy_violation"
                    if bridge.cause == "model_policy_violation":
                        bridge.failed = True
                    bridge.stop_signal.request_stop()
                return httpx.Response(
                    status, json={"type": "error", "error": {"type": error_type, "message": message}}, request=request
                )
            request.headers.pop("X-Agnes-Copilot-Tier", None)
            request.headers.pop("X-Agnes-Copilot-Reason", None)
            if inference and bridge.routing_enabled:
                tier, reason = (bridge.routing_tier, bridge.routing_reason) if maintenance else bridge.provider_round()
                request.headers["X-Agnes-Copilot-Tier"] = tier
                request.headers["X-Agnes-Copilot-Reason"] = reason
            if inference:
                bridge.mark_phase("first_model_request_ms")
            turn_id, native_session_id = bridge.turn_id, bridge.native_session_id
            cancel_event = getattr(context, "cancel_event", None)

            def current_request() -> bool:
                return (
                    inference
                    and bool(turn_id)
                    and native_session_id is not None
                    and bridge.active
                    and not bridge.cancelled
                    and not bridge.closing
                    and not bridge.terminal
                    and not bridge.finished.is_set()
                    and bridge.turn_id == turn_id
                    and bridge.native_session_id == native_session_id
                    and getattr(context, "session_id", None) == native_session_id
                    and hasattr(context, "parent_agent_id")
                    and context.parent_agent_id in (None, native_session_id)
                    and cancel_event is not None
                    and not cancel_event.is_set()
                    and not bridge.stop_signal.stop_requested.is_set()
                )

            eligible = current_request()
            response = await super().send_request(request, context)
            refusal = response.headers.get("x-agnes-budget-refusal")
            if (
                eligible
                and current_request()
                and response.status_code == 429
                and response.headers.get("x-should-retry") == "false"
                and refusal in _BUDGET_REFUSAL_MESSAGES
            ):
                bridge.budget_refusal = refusal
            run_refusal = response.headers.get("x-agnes-run-refusal")
            if eligible and current_request() and response.status_code == 403 and run_refusal in _RUN_REFUSAL_MESSAGES:
                bridge.run_refusal = run_refusal
            return response

        async def open_websocket(self, context: Any) -> Any:
            raise RuntimeError("This Copilot provider only permits the loopback HTTP model relay")

    return ModelRequestHandler()


class CopilotBridge:
    def __init__(
        self,
        emit: Callable[[dict], None],
        workdir: Path,
        gate: Any,
        question_gate: Any,
        stop_signal: Any,
        budget: int,
        *,
        fast_conversation: bool = False,
    ):
        self.emit = emit
        self.workdir = workdir
        self.plugin_servers = _plugin_servers(workdir)
        self.project_servers = _project_servers(workdir, self.plugin_servers)
        self.instructions: WorkspaceInstructions | None = None
        self.loaded_instructions: dict[str, Delivery] = {}
        self.gate = gate
        self.question_gate = question_gate
        self.stop_signal = stop_signal
        self.budget = budget
        self.fast_conversation = fast_conversation
        self.context_fingerprint = ""
        self.background_runs = False
        self.plan_mode = False
        self.subagent_types: frozenset[str] = frozenset()
        self.subagent_denials: dict[str, frozenset[str]] = {}
        self.lazy_tools: Any = None
        self.finished = asyncio.Event()
        self.active = False
        self.terminal = False
        self.finalized = False
        self.processes: set[asyncio.subprocess.Process] = set()
        self.process_groups: dict[int, asyncio.subprocess.Process] = {}
        self.spawning: set[asyncio.Task[asyncio.subprocess.Process]] = set()
        self.process_cleanup_lock = asyncio.Lock()
        self.cancelled = False
        self.cause: str | None = None
        self.budget_refusal: str | None = None
        self.run_refusal: str | None = None
        self.failed = self.context_exhausted = False
        self.context_signals: set[str] = set()
        self.model_calls = 0
        self.max_model_calls: int | None = None
        self.last_activity = time.monotonic()
        self.turn_id: str | None = None
        self.model = ""
        self.wire = _ANTHROPIC_WIRE
        self.effort = ""
        self.mcp_servers: frozenset[str] = frozenset()
        self.native_servers: frozenset[str] = frozenset()
        self.tools: dict[str, str] = {}
        self.completed_tools: set[str] = set()
        self.call_inputs: dict[str, str] = {}
        self.paired_names: dict[str, str] = {}
        self.claimed_calls: set[str] = set()
        self.approved_calls: set[str] = set()
        self.call_registered = asyncio.Event()
        self.native_session_id: str | None = None
        self.diagnostics: dict[str, int | float] = {}
        self.turn_timing: dict[str, Any] | None = None
        self.routing_enabled = False
        self.routing_max_changes = 0
        self.routing_changes = 0
        self.routing_tier = "light"
        self.routing_reason = "routine"
        self.routing_pending: tuple[str, str] | None = None
        self.routing_calls: set[str] = set()
        self.compaction_attempts: dict[str, bool | None] = {}
        self.previous_compactions: deque[str] = deque(maxlen=_MAINTENANCE_TRACKED_ATTEMPTS)
        self.maintenance_uncertain = False
        self.maintenance_cleaned = False
        self.retired = False
        self.retirement_ready = False
        self.maintenance_deadline: float | None = None
        self.frame_seq = 0
        self.closing = False
        self.maintenance_interrupted = asyncio.Event()
        self.mergeable = False
        self.merge_group: Any = None
        self.follow_ups: list[dict] = []
        self.seen_user_messages: dict[str, tuple[int, int]] = {}
        self.hook_processes: set[asyncio.subprocess.Process] = set()
        self.plugin_hooks = PluginHookRunner(workdir, processes=self.hook_processes)
        self.hook_env_file = workdir / ".agnes-runtime" / "copilot" / "hook-env.sh"
        self.cards: dict[str, list[tuple[Any, dict]]] = {}
        self.parked_path = workdir / ".agnes-runtime" / "copilot" / "parked-approvals.json"
        self.parked: dict[str, dict] = {}
        self.approved_keys: set[str] = set()
        self.resumed_calls: set[str] = set()
        self.reopened_calls: set[str] = set()
        self.idle_seen = asyncio.Event()

    def provider_config(self) -> dict:
        return _provider(self.wire)

    def configured_servers(self) -> dict:
        from app.chat import runner

        return {**self.plugin_servers, **self.project_servers, **runner._agnes_mcp_servers()}

    def known_servers(self) -> frozenset[str]:
        return (
            self.mcp_servers
            | self.native_servers
            | ({"agnes-foundation"} if self.lazy_tools is not None else frozenset())
        )

    def action_mode(self) -> bool:
        from app.chat import runner

        return runner._action_mode_active()

    def mark_phase(self, name: str) -> None:
        origin = self.diagnostics.get("runner_origin_ns")
        if isinstance(origin, int):
            self.diagnostics.setdefault(name, round(max(0, time.monotonic_ns() - origin) / 1_000_000, 3))

    def mark_turn_phase(self, name: str, *, at_ns: int | None = None) -> None:
        trace = self.turn_timing
        if self.fast_conversation and trace is not None and len(trace["points_ms"]) < 32:
            point = time.monotonic_ns() if at_ns is None else at_ns
            trace["points_ms"].append((name, round((point - trace["origin_ns"]) / 1_000_000, 3)))

    def emit_turn_timing(self) -> None:
        trace = self.turn_timing
        if self.fast_conversation and trace is not None and trace["turn_id"] == self.turn_id:
            self.mark_turn_phase("turn_settled")
            trace["points_ms"].sort(key=lambda point: point[1])
            with suppress(Exception):
                print("chat_timing_v1 " + json.dumps(trace, separators=(",", ":")), file=sys.stderr, flush=True)
            self.turn_timing = None

    def begin(
        self,
        turn_id: str | None,
        model: str,
        effort: str | None,
        *,
        routing: dict | None = None,
        wire: str = _ANTHROPIC_WIRE,
    ) -> None:
        if self.fast_conversation:
            _policy(
                {
                    "model": model,
                    "reasoning_effort": effort,
                    "copilot_fast_conversation": True,
                    "copilot_routing": routing,
                },
                fast_conversation=True,
            )
        if self.retired or (self.active and self.maintenance_pending()):
            raise RuntimeError("Copilot maintenance has not settled for reuse")
        self.previous_compactions.extend(self.compaction_attempts)
        self.compaction_attempts.clear()
        self.maintenance_uncertain = False
        self.maintenance_cleaned = False
        self.maintenance_deadline = None
        self.frame_seq = 0
        self.closing = False
        self.maintenance_interrupted.clear()
        for key in (
            "maintenance_failures",
            "maintenance_cancellations",
            "maintenance_uncertainties",
            "executor_retired",
            "unpaired_tool_calls",
            "tool_denials",
        ):
            self.diagnostics[key] = 0
        self.turn_id, self.model, self.effort, self.wire = turn_id, model, effort, wire
        self.routing_enabled = routing is not None
        self.routing_max_changes = int((routing or {}).get("max_changes", 8))
        self.routing_changes = 0
        self.routing_tier, self.routing_reason = "light", "routine"
        self.routing_pending = None
        self.routing_calls.clear()
        self.finished.clear()
        self.active = True
        self.finalized = False
        self.cancelled = False
        self.terminal = False
        self.failed = self.context_exhausted = False
        self.context_signals.clear()
        self.cause = None
        self.budget_refusal = None
        self.run_refusal = None
        self.messages: list[str] = []
        self.deltas: list[str] = []
        self.mergeable = False
        self.merge_group = None
        self.follow_ups.clear()
        self.seen_user_messages.clear()
        self.tokens_in = self.tokens_out = self.cache_read = self.cache_write = 0
        self.tool_count = self.model_calls = self.compactions = 0
        self.tools.clear()
        self.completed_tools.clear()
        self.call_inputs.clear()
        self.paired_names.clear()
        self.claimed_calls.clear()
        self.approved_calls.clear()
        self.cards.clear()
        self.resumed_calls.clear()
        from app.chat import runner

        self.max_model_calls = runner._max_turns_from_env()
        self.last_activity = time.monotonic()
        if self.stop_signal is not None:
            self.stop_signal.reset()

    def maintenance_pending(self) -> bool:
        return not self.maintenance_cleaned and (
            self.maintenance_uncertain or any(outcome is None for outcome in self.compaction_attempts.values())
        )

    def uncertain_maintenance(self) -> None:
        self.maintenance_uncertain = True
        self.maintenance_interrupted.set()
        self.diagnostics["maintenance_uncertainties"] = min(
            100_000, int(self.diagnostics["maintenance_uncertainties"]) + 1
        )
        self.settle()

    def settle(self) -> None:
        if self.terminal:
            if self.maintenance_pending():
                if self.maintenance_deadline is None:
                    self.maintenance_deadline = time.monotonic() + _MAINTENANCE_DRAIN_SECONDS
                self.finished.clear()
            else:
                self.finished.set()

    def routing_active(self) -> bool:
        return (
            self.routing_enabled
            and self.active
            and not self.cancelled
            and not self.closing
            and not self.terminal
            and not self.finished.is_set()
            and not self.stop_signal.stop_requested.is_set()
            and bool(self.turn_id)
        )

    def provider_round(self) -> tuple[str, str]:
        if self.routing_pending is not None:
            self.routing_tier, self.routing_reason = self.routing_pending
            self.routing_pending = None
        return self.routing_tier, self.routing_reason

    async def request_model_tier(self, invocation: Any) -> Any:
        from copilot import ToolResult

        args = invocation.arguments
        ident = invocation.tool_call_id
        allowed = (
            self.routing_active()
            and hasattr(invocation, "agent_id")
            and invocation.agent_id is None
            and self.native_session_id is not None
            and getattr(invocation, "session_id", None) == self.native_session_id
            and isinstance(ident, str)
            and bool(ident)
            and ident not in self.routing_calls
            and isinstance(args, dict)
            and set(args) == {"tier", "reason"}
            and isinstance(args.get("tier"), str)
            and args["tier"] in _ROUTING_TIERS
            and isinstance(args.get("reason"), str)
            and args["reason"] in _ROUTING_REASONS
            and self.routing_changes < self.routing_max_changes
        )
        if not allowed:
            return ToolResult(result_type="denied", text_result_for_llm="Model tier request is unavailable")
        self.routing_calls.add(ident)
        self.routing_changes += 1
        choice = (args["tier"], args["reason"])
        if self.routing_pending is None or _ROUTING_TIERS[choice[0]] > _ROUTING_TIERS[self.routing_pending[0]]:
            self.routing_pending = choice
        return ToolResult(
            result_type="success",
            text_result_for_llm=json.dumps({"requested_tier": choice[0], "reason": choice[1]}),
        )

    async def pre_tool(self, data: dict, context: dict) -> dict:
        verdict = await self.decide_pre_tool(data, context)
        reason = verdict.pop("denial", None)
        if verdict.get("permissionDecision") == "deny":
            self.record_denial(str(data.get("toolName", "")), reason or "not_authorized")
        return verdict

    def record_denial(self, tool: str, reason: str) -> None:
        from app.chat.types import COPILOT_TOOL_DENIAL_FRAMES_PER_TURN

        count = min(100_000, int(self.diagnostics.get("tool_denials", 0)) + 1)
        self.diagnostics["tool_denials"] = count
        if count <= COPILOT_TOOL_DENIAL_FRAMES_PER_TURN:
            self.emit({"type": "tool_denied", "turn_id": self.turn_id, "tool": tool[:128], "reason": reason})

    async def decide_pre_tool(self, data: dict, context: dict) -> dict:
        from app.chat import copilot_native_tools, runner

        if data.get("toolName") == _ROUTING_TOOL:
            root = isinstance(context, dict) and context.get("agent_id", context.get("agentId")) is None
            root = root and not data.get("agentId") and not data.get("parentAgentId")
            root = root and self.native_session_id is not None and data.get("sessionId") == self.native_session_id
            return {"permissionDecision": "allow"} if self.routing_active() and root else _deny("routing_unavailable")
        candidates = mcp_tool_candidates(str(data.get("toolName", "")), servers=self.known_servers())
        name = canonical_tool(str(data.get("toolName", "")), servers=self.known_servers()) or next(
            iter(candidates), None
        )
        if name in _PLAN_TOOLS:
            root = isinstance(context, dict) and context.get("agent_id", context.get("agentId")) is None
            if (
                not root
                or data.get("agentId")
                or data.get("parentAgentId")
                or self.native_session_id is None
                or data.get("sessionId") != self.native_session_id
            ):
                return _deny("plan_mode", "Plan mode belongs to the conversation")
            if name == "ExitPlanMode" and not self.plan_mode:
                return _deny("plan_mode", "You are not in plan mode. Carry out the task, or enter plan mode first.")
        if name in {"BackgroundRun", "BackgroundRunUpdate"}:
            if self.plan_mode:
                return _deny("plan_mode", _PLAN_MODE_REFUSAL)
            root = isinstance(context, dict) and context.get("agent_id", context.get("agentId")) is None
            if (
                not self.background_runs
                or not root
                or data.get("agentId")
                or data.get("parentAgentId")
                or self.native_session_id is None
                or data.get("sessionId") != self.native_session_id
            ):
                return _deny("bound_conversation_required", "The bound conversation is required")
        if name == "Task":
            refusal = self.subagent_refusal(data)
            if refusal:
                return _deny("subagent_refused", refusal)
        child = bool(data.get("agentId") or data.get("parentAgentId"))
        rules = self.subagent_denials.get(str(data.get("agentType"))) if child else None
        if (
            name is not None
            and child
            and (
                data.get("agentType") not in self.subagent_types
                or (not name.startswith("mcp__") and _disallowed(name, rules))
            )
        ):
            return _deny("subagent_disallowed", "This subagent may not use this tool")
        if child and str(data.get("toolName", "")).startswith(copilot_native_tools.PREFIXES):
            return _deny("root_session_required", "The root session is required")
        if data.get("toolName") == "agnes_tools_search" and self.lazy_tools is None:
            return _deny("tool_discovery_unavailable", "Tool discovery is unavailable")
        if self.lazy_tools is not None and (
            data.get("toolName") == "agnes_tools_search"
            or str(data.get("toolName", "")).startswith("agnes-foundation-")
        ):
            root = isinstance(context, dict) and context.get("agent_id", context.get("agentId")) is None
            root = root and not data.get("agentId") and not data.get("parentAgentId")
            root = root and self.native_session_id is not None and data.get("sessionId") == self.native_session_id
            direct_child = (
                child
                and data.get("toolName") != "agnes_tools_search"
                and self.native_session_id is not None
                and data.get("parentAgentId") == self.native_session_id
            )
            if not root and not direct_child:
                return _deny("root_session_required", "The root session is required")
        if self.halted():
            return _deny("not_authorized", "Tool is not authorized for this session")
        raw_name = str(data.get("toolName", ""))
        unregistered = (
            self.lazy_tools is not None
            and raw_name.startswith("agnes-foundation-")
            and raw_name.removeprefix("agnes-foundation-") not in self.lazy_tools.registered
            and all(candidate.startswith("mcp__agnes-foundation__") for candidate in candidates)
        )
        if name is None or unregistered:
            return _deny(
                "unknown_tool",
                "No tool by this name exists in this session. "
                + (
                    "Find the tool you need with agnes_tools_search."
                    if self.lazy_tools is not None and not child
                    else "Use a tool from the list this session was given."
                ),
            )
        if self.action_mode() and not runner._action_mode_tool_allowed(name):
            return _deny("not_authorized", "Tool is not authorized for this session")
        self.tool_count += 1
        if self.tool_count > self.budget:
            self.cause = "tool_call_budget"
            self.emit({"type": "confirmation_required", "reason": self.cause, "budget": self.budget})
            self.stop_signal.request_stop()
            return _deny("tool_call_budget", "Tool call budget reached")
        args = data.get("toolArgs")
        args = args if isinstance(args, dict) else {}
        if self.gate is None:
            return _deny("approval_gate_unavailable", "Approval gate is unavailable")
        if name == "Bash" and not self.defers_approvals():
            return await self.pre_tool_hooks(name, args)
        tool_id = ""
        if (
            name.startswith("mcp__")
            or name in {"BackgroundRun", "BackgroundRunUpdate", "ExitPlanMode"}
            or (self.fast_conversation and data.get("toolName") == "agnes_tools_search")
        ):
            keys = [self.permission_key(candidate, args) for candidate in candidates or [name]]
            tool_id = await self.paired_call(*(keys if name.startswith("mcp__") else [self.permission_key(name, args)]))
            if tool_id and name.startswith("mcp__"):
                name = self.tools.get(tool_id, "")
            if self.halted() or (self.action_mode() and not runner._action_mode_tool_allowed(name)):
                return _deny("not_authorized", "Tool is not authorized for this session")
            if not tool_id:
                self.diagnostics["unpaired_tool_calls"] = min(
                    100_000, int(self.diagnostics.get("unpaired_tool_calls", 0)) + 1
                )
                return _deny("unpaired", "The tool call cannot be uniquely paired with its registered execution")
            self.claimed_calls.add(tool_id)
            if name.startswith("mcp__") and tool_id in self.call_inputs:
                paired_key = self.call_inputs[tool_id]
                self.paired_names[paired_key] = name if self.paired_names.get(paired_key, name) == name else ""
            if _disallowed(name, rules):
                return _deny("subagent_disallowed", "This subagent may not use this tool")
        allowed = await self.pre_tool_hooks(name, args)
        if allowed["permissionDecision"] == "deny":
            return allowed
        key = self.permission_key(str(data.get("toolName", "")), args)
        if key in self.approved_keys:
            self.approved_keys.discard(key)
            if tool_id:
                self.approved_calls.add(tool_id)
            return allowed
        token = _DEFER_KEY.set(key)
        try:
            result = await self.gate.check({"tool_name": name, "tool_input": args}, tool_id, {})
        finally:
            _DEFER_KEY.reset(token)
        verdict = result.get("hookSpecificOutput", {})
        if verdict.get("permissionDecision") == "ask":
            return {
                "permissionDecision": "ask",
                "permissionDecisionReason": verdict.get("permissionDecisionReason", ""),
            }
        if verdict.get("permissionDecision") == "deny":
            if name == "ExitPlanMode" and verdict.get("permissionDecisionReason") == runner._PLAN_COPY.denied:
                self.plan_mode = False
                return _deny("approval_denied", _PLAN_REJECTED)
            return _deny("approval_denied", verdict.get("permissionDecisionReason", "Denied"))
        if tool_id:
            self.approved_calls.add(tool_id)
        return allowed

    async def pre_tool_hooks(self, name: str, args: dict) -> dict[str, Any]:
        hooked = await self.plugin_hooks.run("PreToolUse", name, self.hook_fields(tool_name=name, tool_input=args))
        if hooked.blocked:
            return _deny("plugin_hook", hooked.reason)
        allowed: dict[str, Any] = {"permissionDecision": "allow"}
        if hooked.context:
            allowed["additionalContext"] = hooked.context
        return allowed

    def hook_fields(self, **fields: Any) -> dict:
        return {"session_id": self.native_session_id or "", **fields}

    async def post_tool(self, data: dict, context: dict) -> dict | None:
        from app.chat import runner

        args = data.get("toolArgs")
        args = args if isinstance(args, dict) else {}
        requested = str(data.get("toolName", ""))
        servers = self.known_servers()
        keys = [self.permission_key(item, args) for item in mcp_tool_candidates(requested, servers=servers)]
        paired = {self.paired_names[key] for key in keys if key in self.paired_names}
        name = (paired.pop() if len(paired) == 1 else "") or canonical_tool(requested, servers=servers)
        if name is None or self.cancelled:
            return None
        failed = "error" in data and "toolResult" not in data
        event = "PostToolUseFailure" if failed else "PostToolUse"
        outcome = data.get("error") if failed else data.get("toolResult")
        fields = {"tool_name": name, "tool_input": args, ("error" if failed else "tool_response"): outcome}
        hooked = await self.plugin_hooks.run(event, name, self.hook_fields(**fields))
        parts = (
            hooked.context,
            self.instructions_for(name, args or {}, data),
            runner.blocked_site_note(name, args, outcome),
        )
        added = "\n\n".join(part for part in parts if part)
        return {"additionalContext": added} if added else None

    def instructions_for(self, name: str, args: dict, data: dict) -> str:
        if self.instructions is None:
            return ""
        path = args.get("path")
        if name == "Bash":
            paths = command_paths(args.get("command"), self.workdir)
        elif name == "Read" and isinstance(path, str) and path:
            paths = [Path(os.path.normpath(self.workdir / path))]
        else:
            paths = []
        state = self.loaded_instructions.setdefault(str(data.get("agentId") or ""), Delivery())
        return self.instructions.context_for(paths, state)

    async def prompt_submitted(self, data: dict, context: dict) -> dict | None:
        hooked = await self.plugin_hooks.run(
            "UserPromptSubmit", None, self.hook_fields(prompt=str(data.get("prompt", "")))
        )
        if hooked.blocked:
            self.messages.append(hooked.reason)
            self.emit({"type": "token", "text": hooked.reason})
            return {"decision": "block", "reason": hooked.reason}
        return {"additionalContext": hooked.context} if hooked.context else None

    async def session_started(self, data: dict, context: dict) -> dict | None:
        source = {"new": "startup"}.get(str(data.get("source")), str(data.get("source") or "startup"))
        env: dict[str, str] = {}
        try:
            self.hook_env_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with self.hook_env_file.open("w" if source == "startup" else "a", encoding="utf-8"):
                pass
            env["CLAUDE_ENV_FILE"] = str(self.hook_env_file)
        except OSError:
            env = {}
        hooked = await self.plugin_hooks.run("SessionStart", source, self.hook_fields(source=source), env)
        return {"additionalContext": hooked.context} if hooked.context else None

    def subagent_refusal(self, data: dict) -> str:
        args = data.get("toolArgs")
        args = args if isinstance(args, dict) else {}
        if data.get("agentId") or data.get("parentAgentId") or data.get("sessionId") != self.native_session_id:
            return "A subagent cannot start another subagent"
        if args.get("agent_type") not in self.subagent_types:
            return "This subagent is not available in this session"
        if args.get("mode", "sync") != "sync":
            return "Subagents run in sync mode only"
        if args.get("model", self.model) != self.model or args.get("reasoning_effort", self.effort) != self.effort:
            return "A subagent runs on this conversation's model"
        if args.get("context_tier", "default") != "default":
            return "A subagent runs on this conversation's model"
        return ""

    def permission_key(self, name: str, args: dict) -> str:
        return name + ":" + json.dumps(args, sort_keys=True, separators=(",", ":"))

    def halted(self) -> bool:
        return (
            not self.active
            or self.cancelled
            or self.closing
            or self.terminal
            or self.stop_signal.stop_requested.is_set()
        )

    def wake_pairing(self) -> None:
        self.call_registered.set()
        self.call_registered = asyncio.Event()

    async def paired_call(self, *keys: str) -> str:
        deadline = time.monotonic() + _PAIRING_WAIT_SECONDS
        while not self.halted():
            matches = [
                (ident, value)
                for ident, value in self.call_inputs.items()
                if value in keys and ident not in self.claimed_calls
            ]
            if len({value for _ident, value in matches}) > 1:
                return ""
            ident = matches[0][0] if matches else ""
            if (
                ident
                and len({self.tools.get(other) for other, value in self.call_inputs.items() if value == matches[0][1]})
                > 1
            ):
                return ""
            remaining = deadline - time.monotonic()
            if ident or remaining <= 0:
                return ident
            waiters = {
                asyncio.ensure_future(self.call_registered.wait()),
                asyncio.ensure_future(self.stop_signal.stop_requested.wait()),
            }
            try:
                await asyncio.wait(waiters, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for waiter in waiters:
                    waiter.cancel()
        return ""

    async def permission(self, request: Any, invocation: Any) -> Any:
        from copilot import PermissionNoResult
        from copilot.generated.rpc import PermissionDecisionReject

        if getattr(request, "kind", None) == "hook":
            key = self.permission_key(str(getattr(request, "tool_name", "")), getattr(request, "tool_args", None) or {})
            tool_id = str(getattr(request, "tool_call_id", None) or "")
            if self.cards.get(key) or any(
                entry.get("key") == key and (not tool_id or entry.get("tool_call_id") == tool_id)
                for entry in self.parked.values()
            ):
                return PermissionNoResult()
        return PermissionDecisionReject(feedback="Only explicitly gated tools are authorized")

    def defers_approvals(self) -> bool:
        return self.gate is not None and getattr(self.gate, "defer", None) is not None

    def defer_card(self, req: Any, frame: dict) -> None:
        self.cards.setdefault(_DEFER_KEY.get(), []).append((req, frame))

    def park_request(self, data: dict) -> None:
        from app.chat import runner

        request = data.get("permissionRequest")
        request = request if isinstance(request, dict) else {}
        request_id = data.get("requestId")
        if request.get("kind") != "hook" or not isinstance(request_id, str) or not request_id:
            return
        key = self.permission_key(str(request.get("toolName", "")), request.get("toolArgs") or {})
        queue = self.cards.get(key)
        if not queue:
            return
        req, frame = queue.pop(0)
        if not queue:
            self.cards.pop(key, None)
        tool_id = str(request.get("toolCallId") or "")
        req = replace(req, tool_use_id=tool_id or req.tool_use_id)
        self.parked[request_id] = {
            "request": runner.approval_record(req),
            "key": key,
            "tool_call_id": tool_id,
            "tool": self.tools.get(tool_id, req.tool_name),
            "call_input": self.call_inputs.get(tool_id, ""),
            "args": request.get("toolArgs") if isinstance(request.get("toolArgs"), dict) else {},
        }
        self.save_parked()
        self.emit({**frame, "request_id": request_id, **({"tool_use_id": tool_id} if tool_id else {})})

    def save_parked(self) -> None:
        with suppress(OSError):
            self.parked_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            temporary = self.parked_path.with_suffix(".tmp")
            temporary.write_text(json.dumps(self.parked), encoding="utf-8")
            temporary.replace(self.parked_path)

    def load_parked(self, pending: Iterable[Any] | None) -> None:
        try:
            stored = json.loads(self.parked_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            stored = {}
        stored = (
            {ident: entry for ident, entry in stored.items() if isinstance(entry, dict)}
            if isinstance(stored, dict)
            else {}
        )
        if pending is None:
            self.parked = stored
            return
        self.parked = {}
        for item in pending:
            request_id = getattr(item, "request_id", None)
            if not isinstance(request_id, str) or not request_id:
                continue
            self.parked[request_id] = stored.get(request_id) or self.rebuilt_entry(getattr(item, "request", None))
        self.parked = {ident: entry for ident, entry in self.parked.items() if entry}
        self.save_parked()

    def rebuilt_entry(self, request: Any) -> dict:
        if getattr(request, "kind", None) != "hook":
            return {}
        name = str(getattr(request, "tool_name", "") or "")
        args = getattr(request, "tool_args", None)
        args = args if isinstance(args, dict) else {}
        tool_id = str(getattr(request, "tool_call_id", None) or "")
        plan = name.lower() == "exitplanmode"
        command = str(args.get("command") or "") if name.lower() == "bash" else f"{name}({json.dumps(args)[:200]})"
        return {
            "request": {
                "tool_name": "ExitPlanMode" if plan else name,
                "command": command,
                "reason": str(getattr(request, "hook_message", None) or ""),
                "session_key": "",
                "copy": "plan" if plan else "unknown",
                "plan": str(args.get("plan") or "") if plan else "",
                "tool_use_id": tool_id,
            },
            "key": self.permission_key(name, args),
            "tool_call_id": tool_id,
            "tool": name,
            "call_input": "",
            "args": args,
        }

    def park(self, request_id: str) -> None:
        if request_id not in self.parked or not self.active or self.finalized or self.finished.is_set():
            return
        self.cause = "awaiting_approval"
        self.terminal = True
        self.settle()

    async def settle_parked(self, session: Any) -> bool:
        if not self.parked or self.cause != "awaiting_approval" or session is None or not self.maintenance_pending():
            return False
        try:
            async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                for entry in self.follow_ups:
                    if entry["state"] == "steered":
                        await self.withdraw_follow_up(session, entry)
                result = await session.rpc.history.cancel_background_compaction()
            if getattr(result, "cancelled", None) is True:
                self.diagnostics["maintenance_cancellations"] = min(
                    100_000, int(self.diagnostics["maintenance_cancellations"]) + 1
                )
        except Exception:
            logging.getLogger(__name__).warning("Copilot compaction of a parked turn was not cancelled", exc_info=True)
        self.retired = True
        self.diagnostics["executor_retired"] = 1
        return True

    def resume_parked_call(self, request_id: str) -> dict | None:
        entry = self.parked.get(request_id)
        if entry is None:
            return None
        tool_id = entry.get("tool_call_id") or ""
        if tool_id:
            self.tools[tool_id] = entry.get("tool") or "unknown"
            if entry.get("call_input"):
                self.call_inputs[tool_id] = entry["call_input"]
            if tool_id not in self.reopened_calls:
                self.claimed_calls.add(tool_id)
            self.resumed_calls.add(tool_id)
            self.emit(
                {
                    "type": "tool_call",
                    "tool_use_id": tool_id,
                    "tool": self.tools[tool_id],
                    "args": entry.get("args") or {},
                    "emitted_at": time.monotonic(),
                }
            )
        return entry

    async def answer_parked(self, session: Any, request_id: str, decision: str, change: str = "") -> bool:
        from copilot.generated.rpc import (
            PermissionDecisionApproveOnce,
            PermissionDecisionReject,
            PermissionDecisionRequest,
        )

        from app.chat import runner

        entry = self.parked.get(request_id)
        if entry is None or session is None:
            return False
        req = runner.approval_from_record(entry["request"])
        resolved: list[dict] = []
        verdict = self.gate.settle(req, request_id, decision, change, resolved=resolved).get("hookSpecificOutput", {})
        tool_id = entry.get("tool_call_id") or ""
        allowed = verdict.get("permissionDecision") == "allow"
        reason = verdict.get("permissionDecisionReason", "Denied")
        if req.tool_name == "ExitPlanMode":
            rejected = not allowed and reason == runner._PLAN_COPY.denied
            self.plan_mode = not rejected
            if rejected:
                reason = _PLAN_REJECTED
        result: Any = PermissionDecisionApproveOnce() if allowed else PermissionDecisionReject(feedback=reason)
        if allowed:
            if tool_id:
                self.approved_calls.add(tool_id)
            self.approved_keys.add(entry["key"])
        try:
            await session.rpc.permissions.handle_pending_permission_request(
                PermissionDecisionRequest(request_id=request_id, result=result)
            )
        except BaseException:
            self.approved_keys.discard(entry["key"])
            if tool_id:
                self.approved_calls.discard(tool_id)
            raise
        self.parked.pop(request_id, None)
        self.reopened_calls.discard(tool_id)
        self.save_parked()
        if not allowed:
            self.record_denial(req.tool_name, "approval_denied")
        for frame in resolved:
            self.emit(frame)
        return True

    async def answer_parked_logged(self, session: Any, request_id: str, decision: str, change: str = "") -> None:
        try:
            await self.answer_parked(session, request_id, decision, change)
        except Exception:
            logging.getLogger(__name__).warning("Copilot approval answer was not accepted", exc_info=True)

    async def resume_approval(self, session: Any, resume: dict) -> None:
        from app.chat import runner

        request_id = str(resume.get("request_id", ""))
        if self.resume_parked_call(request_id) is None:
            self.emit(runner._resolved_frame(request_id, "cancelled", ""))
            self.emit({"type": "error", "kind": "approval_unavailable", "message": _APPROVAL_UNAVAILABLE})
            self.terminal = True
            self.settle()
            return
        try:
            await self.answer_parked(
                session, request_id, str(resume.get("decision", "")), str(resume.get("change") or "")
            )
        except Exception:
            logging.getLogger(__name__).warning("Copilot approval answer was not accepted", exc_info=True)
            self.emit(
                {
                    "type": "error",
                    "kind": "approval_not_delivered",
                    "message": _APPROVAL_NOT_DELIVERED,
                    "request_id": request_id,
                }
            )
            self.terminal = True
            self.settle()

    def cancel_parked(self) -> None:
        from app.chat import runner

        for request_id, entry in self.parked.items():
            self.emit(runner._resolved_frame(request_id, "cancelled", entry.get("tool_call_id") or ""))
        self.forget_parked()

    def superseded_note(self) -> str:
        from app.chat import runner

        actions = []
        for entry in self.parked.values():
            with suppress(Exception):
                actions.append(runner.approval_from_record(entry["request"]).command)
        if not actions:
            return ""
        listed = "; ".join(action for action in actions if action) or "the action you asked about"
        return (
            f"[Agnes: You asked the person to approve: {listed}. They did not answer that request and sent the "
            "message below instead, so it was not done. Handle their message first. If the action is still needed "
            "afterwards, request it again at the end of your answer; do not ask whether to request it.]\n\n"
        )

    async def supersede_parked(self, session: Any) -> str:
        note = self.superseded_note()
        if self.parked and session is not None:
            self.idle_seen.clear()
            with suppress(Exception):
                await session.abort()
                async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                    await self.idle_seen.wait()
        self.forget_parked()
        return note

    def forget_parked(self) -> None:
        for entry in self.parked.values():
            self.approved_keys.discard(entry.get("key", ""))
            self.approved_calls.discard(entry.get("tool_call_id") or "")
        self.parked.clear()
        self.save_parked()

    async def reconcile_parked(self, session: Any) -> None:
        from copilot.generated.rpc import HandlePendingToolCallRequest

        try:
            pending = await session.rpc.permissions.pending_requests()
            self.load_parked(pending.items)
        except Exception:
            logging.getLogger(__name__).warning("Copilot pending approvals could not be listed", exc_info=True)
            self.load_parked(None)
        self.reopened_calls = {
            str(entry.get("tool_call_id")) for entry in self.parked.values() if entry.get("tool_call_id")
        }
        with suppress(Exception):
            tools = await session.rpc.tools.list_pending_requests()
            for item in tools.items:
                await session.rpc.tools.handle_pending_tool_call(
                    HandlePendingToolCallRequest(
                        request_id=item.request_id,
                        error="The sandbox restarted while this tool was running; effects may have occurred.",
                    )
                )

    def root_invocation(self, invocation: Any) -> bool:
        return (
            getattr(invocation, "agent_id", None) is None
            and self.native_session_id is not None
            and invocation.session_id == self.native_session_id
        )

    async def enter_plan_mode(self, invocation: Any) -> Any:
        from copilot import ToolResult

        if self.halted() or self.action_mode() or not self.root_invocation(invocation):
            return ToolResult(result_type="denied", text_result_for_llm="Plan mode belongs to the conversation")
        self.plan_mode = True
        return ToolResult(text_result_for_llm=_PLAN_ENTERED)

    async def exit_plan_mode(self, invocation: Any) -> Any:
        from copilot import ToolResult

        if (
            self.halted()
            or not self.plan_mode
            or not self.root_invocation(invocation)
            or invocation.tool_call_id not in self.approved_calls
        ):
            return ToolResult(result_type="denied", text_result_for_llm="The plan was not approved")
        self.plan_mode = False
        return ToolResult(text_result_for_llm=_PLAN_APPROVED)

    async def ask(self, invocation: Any) -> Any:
        from copilot import ToolResult

        from app.chat import runner

        if self.halted():
            return ToolResult(result_type="denied", text_result_for_llm="Turn is not active")
        if self.action_mode():
            return ToolResult(result_type="denied", text_result_for_llm="Questions are unavailable in action mode")
        if self.question_gate is None:
            return ToolResult(result_type="failure", text_result_for_llm="Questions are unavailable in this session")
        args = invocation.arguments if isinstance(invocation.arguments, dict) else {}
        questions = _questions(args.get("questions"))
        if not questions:
            return ToolResult(
                result_type="failure",
                text_result_for_llm="Provide 1 to 4 questions, each with question text and 2 to 4 labelled options.",
            )
        outcome, answers = await self.question_gate.ask({"questions": questions})
        if outcome == "answered" and answers:
            pairs = ", ".join(
                f"{json.dumps(question, ensure_ascii=False)}={json.dumps(answer, ensure_ascii=False)}"
                for question, answer in answers.items()
            )
            return ToolResult(
                text_result_for_llm=(
                    f"User has answered your questions: {pairs}. You can now continue with the user's answers in mind."
                )
            )
        if outcome == runner.UNATTENDED:
            message = runner.QUESTION_UNATTENDED_MESSAGE
        elif outcome == "timeout":
            message = runner.question_timeout_message(self.question_gate.timeout_seconds)
        else:
            message = runner.QUESTION_DISMISSED_MESSAGE
        return ToolResult(text_result_for_llm=message)

    async def steer(self, session: Any, frame: dict) -> None:
        response = {
            "type": "steer_result",
            "turn_id": frame.get("turn_id"),
            "client_msg_id": frame.get("client_msg_id"),
            "status": "rejected",
            "reason": "too_late",
        }
        if (
            not self.active
            or self.cancelled
            or self.closing
            or self.terminal
            or self.finished.is_set()
            or not self.turn_id
            or frame.get("turn_id") != self.turn_id
        ):
            self.emit(response)
            return
        try:
            async with asyncio.timeout(5):
                await session.send(harness_text(str(frame.get("text", ""))), mode="immediate")
        except Exception:
            logging.getLogger(__name__).exception("Copilot steering acceptance is unconfirmed")
            response["status"] = "unconfirmed"
            response["reason"] = "delivery_unconfirmed"
        else:
            response["status"] = "delivered"
            response.pop("reason")
        self.emit(response)

    def answer_running(self) -> bool:
        return self.active and not (self.cancelled or self.closing or self.terminal or self.finished.is_set())

    async def merge_follow_up(self, session: Any, frame: dict) -> bool:
        from app.chat import runner

        same_group = frame.get(runner.MERGE_GROUP) == self.merge_group
        if not (self.mergeable and frame.get("mergeable") and same_group) or not self.answer_running():
            return False
        prompt = harness_text(runner._merged_prompt([str(frame.get("text", ""))], cut_short=True))
        entry = {"frame": frame, "prompt": prompt, "message_id": None, "state": "unconfirmed"}
        self.follow_ups.append(entry)
        try:
            async with asyncio.timeout(5):
                entry["message_id"] = await session.send(prompt, mode="immediate")
        except TimeoutError:
            logging.getLogger(__name__).exception("Copilot follow-up delivery is unconfirmed")
            return True
        except Exception:
            logging.getLogger(__name__).exception("Copilot follow-up was not delivered")
            entry["state"] = "failed"
            return True
        entry["state"] = "steered"
        if entry["message_id"] in self.seen_user_messages:
            self.take_follow_up(entry["message_id"], "steering")
        return True

    def take_follow_up(self, message_id: Any, delivery: Any) -> None:
        if not isinstance(message_id, str) or not message_id or delivery not in (None, "steering"):
            return
        if not self.answer_running():
            return
        entry = next(
            (e for e in self.follow_ups if e["message_id"] == message_id and e["state"] == "steered"),
            None,
        )
        if entry is None:
            self.seen_user_messages[message_id] = (len(self.messages), len(self.deltas))
            return
        from app.chat import runner

        entry["state"] = "taken"
        picked_messages, picked_deltas = self.seen_user_messages.pop(message_id, (len(self.messages), len(self.deltas)))
        kept_messages = self.messages[picked_messages:]
        kept_deltas = self.deltas[picked_deltas:]
        resend = "".join(kept_deltas) or ("" if self.deltas else "\n\n".join(kept_messages))
        self.messages[:] = kept_messages
        self.deltas[:] = kept_deltas
        self.emit(runner._follow_up_taken([entry["frame"]]))
        if resend:
            self.emit({"type": "token", "text": resend})

    async def withdraw_follow_up(self, session: Any, entry: dict) -> bool:
        from copilot.generated.rpc import QueueWithdrawMessageRequest

        try:
            async with asyncio.timeout(5):
                result = await session.rpc.queue.withdraw_message(
                    QueueWithdrawMessageRequest(expected_prompt=entry["prompt"], message_id=entry["message_id"])
                )
        except Exception:
            logging.getLogger(__name__).exception("Copilot follow-up withdrawal is unconfirmed")
            return False
        if result.removed:
            entry["state"] = "withdrawn"
        return bool(result.removed)

    def steered_follow_up(self, turn_id: Any) -> dict | None:
        return next(
            (e for e in self.follow_ups if e["frame"].get("turn_id") == turn_id and e["state"] in ("steered", "taken")),
            None,
        )

    async def view_image(self, invocation: Any) -> Any:
        from copilot import ToolResult

        from app.chat.copilot_view_image import load

        if self.action_mode() or self.halted():
            return ToolResult(result_type="denied", text_result_for_llm="Viewing images is unavailable now")
        args = invocation.arguments if isinstance(invocation.arguments, dict) else {}
        return await asyncio.to_thread(load, self.workdir, args.get("path"), model=self.model, wire=self.wire)

    async def bash(self, invocation: Any) -> Any:
        from copilot import ToolResult

        if self.action_mode():
            return ToolResult(result_type="denied", text_result_for_llm="Shell commands are unavailable in action mode")
        args = invocation.arguments if isinstance(invocation.arguments, dict) else {}
        if (
            not self.active
            or self.cancelled
            or self.closing
            or self.terminal
            or self.stop_signal.stop_requested.is_set()
            or self.gate is None
        ):
            return ToolResult(result_type="denied", text_result_for_llm="Turn is stopped or approval gate unavailable")
        verdict = (
            {}
            if self.defers_approvals()
            else await self.gate.check({"tool_name": "Bash", "tool_input": args}, invocation.tool_call_id, {})
        )
        if verdict.get("hookSpecificOutput", {}).get("permissionDecision") == "deny":
            self.record_denial("bash", "approval_denied")
            return ToolResult(
                result_type="denied",
                text_result_for_llm=verdict["hookSpecificOutput"].get("permissionDecisionReason", "Denied"),
            )
        if self.cancelled or self.closing or self.terminal or self.stop_signal.stop_requested.is_set():
            return ToolResult(result_type="denied", text_result_for_llm="Turn stopped")
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            return ToolResult(result_type="failure", text_result_for_llm="A command is required")
        deadline = max(0.1, float(os.environ.get("AGNES_PER_TOOL_CALL_SECONDS", "90")))
        spawn = asyncio.create_task(self.spawn_shell(command))
        self.spawning.add(spawn)
        spawn.add_done_callback(self.spawning.discard)
        try:
            proc = await asyncio.shield(spawn)
        except asyncio.CancelledError:
            await asyncio.shield(self.cleanup_processes())
            raise
        if self.cancelled:
            await self.kill_process(proc)
            return ToolResult(
                result_type="denied",
                text_result_for_llm="Tool interrupted before a completion result was received; effects may have occurred.",
            )
        output = bytearray()

        async def collect() -> None:
            assert proc.stdout is not None
            while chunk := await proc.stdout.read(8192):
                output.extend(chunk)
                if len(output) > 100_000:
                    del output[:-100_000]
            await proc.wait()

        try:
            async with asyncio.timeout(deadline):
                await collect()
            return ToolResult(
                result_type="success" if proc.returncode == 0 else "failure",
                text_result_for_llm=output.decode("utf-8", "replace"),
            )
        except TimeoutError:
            await self.kill_process(proc)
            return ToolResult(
                result_type="timeout", text_result_for_llm="Command deadline reached; process group stopped"
            )
        except asyncio.CancelledError:
            await self.kill_process(proc)
            raise
        finally:
            self.processes.discard(proc)

    def hook_env_prefix(self) -> str:
        try:
            if self.hook_env_file.is_file() and self.hook_env_file.stat().st_size:
                return f". {shlex.quote(str(self.hook_env_file))}\n"
        except OSError:
            pass
        return ""

    async def spawn_shell(self, command: str) -> asyncio.subprocess.Process:
        proc = await asyncio.create_subprocess_exec(
            "bash",
            "-c",
            self.hook_env_prefix() + command,
            cwd=self.workdir,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        self.processes.add(proc)
        self.process_groups[proc.pid] = proc
        return proc

    async def kill_process(self, proc: asyncio.subprocess.Process) -> None:
        async with self.process_cleanup_lock:
            if self.process_groups.get(proc.pid) is not proc:
                return
            async with asyncio.timeout(5):
                while True:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                        break
                    except ProcessLookupError:
                        break
                    except PermissionError:
                        _reap_process_group(proc.pid)
                        await asyncio.sleep(0.01)
                await proc.wait()
                while True:
                    _reap_process_group(proc.pid)
                    try:
                        os.killpg(proc.pid, 0)
                    except ProcessLookupError:
                        break
                    except PermissionError:
                        pass
                    await asyncio.sleep(0.01)
            self.process_groups.pop(proc.pid, None)

    async def cleanup_processes(self) -> None:
        if self.spawning:
            async with asyncio.timeout(5):
                await asyncio.gather(*tuple(self.spawning), return_exceptions=True)
        for proc in tuple(self.process_groups.values()):
            await self.kill_process(proc)
        await self.plugin_hooks.cleanup()

    async def stop(self, session: Any, cause: str) -> None:
        if not self.active or self.finalized or self.finished.is_set():
            return
        self.cancelled = True
        self.wake_pairing()
        self.cause = self.cause or cause
        await self.settle_session(session)

    async def settle_session(self, session: Any) -> None:
        if not self.active or self.finalized or self.retired:
            return
        self.closing = True
        self.wake_pairing()
        self.routing_pending = None
        self.routing_enabled = False
        self.routing_tier, self.routing_reason = "light", "routine"
        self.routing_changes = 0
        if self.gate is not None:
            self.gate.cancel_all()
        if self.question_gate is not None:
            self.question_gate.cancel_all()
        try:
            async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                await self.cleanup_processes()
                if self.lazy_tools is not None:
                    await self.lazy_tools.client.close_transport()
                if self.maintenance_pending():
                    result = await session.rpc.history.cancel_background_compaction()
                    if getattr(result, "cancelled", None) is True:
                        self.diagnostics["maintenance_cancellations"] = min(
                            100_000, int(self.diagnostics["maintenance_cancellations"]) + 1
                        )
                await session.abort()
                await self.finished.wait()
            self.cancel_parked()
        except Exception:
            logging.getLogger(__name__).warning(
                "Copilot session settlement requires executor retirement", exc_info=True
            )
            self.uncertain_maintenance()
            self.retired = True
            self.diagnostics["executor_retired"] = 1
        for tool_id, name in self.tools.items():
            if not tool_id or tool_id in self.completed_tools:
                continue
            self.completed_tools.add(tool_id)
            self.call_inputs.pop(tool_id, None)
            self.claimed_calls.discard(tool_id)
            self.approved_calls.discard(tool_id)
            self.emit(
                {
                    "type": "tool_result",
                    "tool_use_id": tool_id,
                    "tool": name,
                    "result": "Tool interrupted before a completion result was received; effects may have occurred.",
                    "emitted_at": time.monotonic(),
                    "is_error": True,
                }
            )

    async def retire(self, client: Any) -> None:
        if not self.retired or self.retirement_ready:
            return
        confirmed = False
        try:
            async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                await client.stop()
                if self.lazy_tools is not None:
                    await self.lazy_tools.client.close_transport()
            confirmed = True
        except Exception:
            logging.getLogger(__name__).warning("Copilot executor requires forced cleanup", exc_info=True)
            try:
                async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                    await client.force_stop()
                    if self.lazy_tools is not None:
                        await self.lazy_tools.client.close_transport()
                confirmed = True
            except Exception:
                logging.getLogger(__name__).exception("Copilot executor retirement was unconfirmed")
        self.maintenance_cleaned = confirmed
        self.retirement_ready = True
        self.settle()

    def observe(self, event: Any) -> None:
        value = event.to_dict() if hasattr(event, "to_dict") else event
        kind = value.get("type")
        data = value.get("data", {})
        data = data if isinstance(data, dict) else {}
        server_name = data.get("serverName")
        server = (
            {"agnes": "agnes", "agnes-foundation": "foundation"}.get(server_name)
            if isinstance(server_name, str)
            else None
        )
        if server is not None and not value.get("agentId"):
            if kind == "session.mcp_server_status_changed" and data.get("status") == "connected":
                self.mark_phase(f"mcp_{server}_connected_ms")
            elif kind == "session.mcp_server_tools_loaded":
                count = data.get("toolCount")
                if isinstance(count, int) and not isinstance(count, bool) and 0 <= count <= 100_000:
                    self.mark_phase(f"mcp_{server}_tools_loaded_ms")
                    self.diagnostics.setdefault(f"mcp_{server}_tools_count", count)
        if kind == "session.idle" and not value.get("agentId"):
            self.idle_seen.set()
        if not self.active:
            return
        self.last_activity = time.monotonic()
        child = bool(value.get("agentId") or data.get("agentId") or data.get("parentToolCallId"))
        signal = None if child else context_signal(kind, data)
        if signal == "within_budget":
            self.context_signals.discard("prompt_budget")
        elif signal is not None:
            self.context_signals.add(signal)
        if kind in {"session.compaction_start", "session.compaction_complete"}:
            if child or value.get("sessionId", data.get("sessionId", self.native_session_id)) != self.native_session_id:
                return
            if value.get("turnId", data.get("turnId", self.turn_id)) != self.turn_id:
                return
            ident = data.get("compactionAttemptId")
            if not isinstance(ident, str) or not ident.strip() or len(ident) > 256:
                self.uncertain_maintenance()
                return
            if ident in self.previous_compactions:
                return
            if kind == "session.compaction_start":
                if (
                    ident not in self.compaction_attempts
                    and len(self.compaction_attempts) >= _MAINTENANCE_TRACKED_ATTEMPTS
                ):
                    self.uncertain_maintenance()
                    return
                if self.closing and ident not in self.compaction_attempts:
                    self.maintenance_cleaned = False
                    self.uncertain_maintenance()
                self.compaction_attempts.setdefault(ident, None)
                self.settle()
                return
            outcome = data.get("success")
            if not isinstance(outcome, bool) or ident not in self.compaction_attempts:
                self.uncertain_maintenance()
                return
            previous = self.compaction_attempts[ident]
            if previous is not None:
                if previous != outcome:
                    self.uncertain_maintenance()
                return
            self.compaction_attempts[ident] = outcome
            self.compactions += int(outcome)
            if outcome:
                self.loaded_instructions.clear()
            self.diagnostics["maintenance_failures"] = min(
                100_000, int(self.diagnostics["maintenance_failures"]) + int(not outcome)
            )
            self.frame_seq += 1
            if self.turn_id:
                self.emit(
                    {
                        "type": "run_progress",
                        "engine": "copilot",
                        "turn_id": self.turn_id,
                        "seq": self.frame_seq,
                        "compactions": self.compactions,
                    }
                )
            self.settle()
            return
        if kind.startswith("tool.execution_") and (
            data.get("toolName") == _ROUTING_TOOL or data.get("toolCallId") in self.routing_calls
        ):
            return
        if kind == "permission.requested":
            self.park_request(data)
            return
        if kind == "tool.execution_start":
            tool_id = data.get("toolCallId", "")
            servers = self.known_servers()
            name = (
                canonical_tool(
                    data.get("toolName", ""),
                    data.get("mcpServerName"),
                    data.get("mcpToolName"),
                    servers=servers,
                )
                or "unauthorized_tool"
            )
            paired_name = name
            passthrough = passthrough_tool(
                str(data.get("toolName", "")), data.get("mcpServerName"), data.get("mcpToolName"), servers=servers
            )
            if passthrough is not None:
                paired_name, name = passthrough
            self.tools[tool_id] = name
            if tool_id and name != "unauthorized_tool":
                self.call_inputs[tool_id] = self.permission_key(paired_name, data.get("arguments") or {})
                self.wake_pairing()
            if tool_id in self.resumed_calls:
                return
            args = data.get("arguments", {})
            if name == "Task" and isinstance(args, dict):
                args = {
                    "subagent_type": args.get("agent_type"),
                    "description": args.get("description"),
                    "prompt": args.get("prompt"),
                }
            self.emit(
                {
                    "type": "tool_call",
                    "tool_use_id": tool_id,
                    "tool": name,
                    "args": args,
                    "emitted_at": time.monotonic(),
                }
            )
        elif kind == "tool.execution_complete":
            tool_id = data.get("toolCallId", "")
            if tool_id in self.completed_tools:
                return
            if tool_id:
                self.completed_tools.add(tool_id)
            self.call_inputs.pop(data.get("toolCallId", ""), None)
            self.claimed_calls.discard(data.get("toolCallId", ""))
            self.approved_calls.discard(data.get("toolCallId", ""))
            result = data.get("result") or data.get("error") or {}
            self.emit(
                {
                    "type": "tool_result",
                    "tool_use_id": data.get("toolCallId"),
                    "tool": self.tools.get(data.get("toolCallId", ""), "unknown"),
                    "result": result.get("content", result.get("message", "")),
                    "emitted_at": time.monotonic(),
                    "is_error": not data.get("success", False),
                }
            )
        if kind == "assistant.usage":
            self.tokens_in += int(data.get("inputTokens") or 0)
            self.tokens_out += int(data.get("outputTokens") or 0)
            self.cache_read += int(data.get("cacheReadTokens") or 0)
            self.cache_write += int(data.get("cacheWriteTokens") or 0)
        if child:
            return
        if kind == "user.message":
            self.take_follow_up(data.get("messageId"), data.get("delivery"))
        elif kind == "assistant.message_delta":
            text = data.get("deltaContent", "")
            self.deltas.append(text)
            if text:
                self.emit({"type": "token", "text": text})
        elif kind == "assistant.message":
            self.context_signals.clear()
            if data.get("content"):
                self.messages.append(data["content"])
                if not self.deltas:
                    self.emit({"type": "token", "text": data["content"]})
        elif kind == "session.error":
            if self.cancelled:
                return
            if self.terminal:
                self.uncertain_maintenance()
                return
            self.failed = True
            self.context_exhausted = self.context_exhausted or (
                not child and (bool(self.context_signals) or context_exhausted(data))
            )
            self.emit(self.error_frame(data))
        elif kind == "session.idle":
            self.terminal = True
            self.wake_pairing()
            self.settle()

    def error_frame(self, data: dict) -> dict:
        if self.budget_refusal:
            return {
                "type": "error",
                "kind": self.budget_refusal,
                "message": _BUDGET_REFUSAL_MESSAGES[self.budget_refusal],
            }
        if self.run_refusal:
            return {"type": "error", "kind": self.run_refusal, "message": _RUN_REFUSAL_MESSAGES[self.run_refusal]}
        if self.context_exhausted:
            from app.chat.runner import CONTEXT_EXHAUSTED_MESSAGE

            return {"type": "error", "kind": "context_exhausted", "message": CONTEXT_EXHAUSTED_MESSAGE}
        return {"type": "error", "kind": "copilot_error", "message": data.get("message", "Copilot turn failed")}

    def finish(self) -> None:
        if (
            not self.active
            or self.finalized
            or (self.retired and not self.maintenance_cleaned)
            or not self.finished.is_set()
        ):
            return
        self.finalized = True
        if self.failed and not self.cancelled:
            self.cause = self.cause or self.budget_refusal
        self.emit(
            {
                "type": "assistant_message",
                "content": "\n\n".join(self.messages) or "".join(self.deltas),
                "model": self.model,
                "reasoning_effort": self.effort,
                **(
                    {"interrupted_reason": "stopped_by_user"}
                    if self.cancelled and self.cause == "cancel_requested"
                    else {}
                ),
            }
        )
        if self.turn_id:
            self.emit(
                {
                    "type": "run_end",
                    "engine": "copilot",
                    "turn_id": self.turn_id,
                    "seq": self.frame_seq + 1,
                    "final": True,
                    "compactions": self.compactions,
                    "facts": {
                        "copilot_diagnostics": dict(self.diagnostics),
                        "local_cause": self.cause,
                        "terminal_observed": self.terminal,
                        "result_attributed": True,
                        "background_tasks_pending": (
                            None
                            if self.maintenance_uncertain and not self.maintenance_cleaned
                            else sum(outcome is None for outcome in self.compaction_attempts.values())
                            if not self.maintenance_cleaned
                            else 0
                        ),
                        "compactions_complete": not self.failed
                        and not self.maintenance_uncertain
                        and not any(outcome is None for outcome in self.compaction_attempts.values()),
                        "result_subtype": (
                            "error_max_turns"
                            if self.cause == "max_turns"
                            else "error_during_execution"
                            if self.failed
                            else "success"
                        ),
                        "stop_reason": None if self.cancelled or self.failed else "end_turn",
                        "terminal_reason": (
                            "max_turns"
                            if self.cause == "max_turns"
                            else "aborted_tools"
                            if self.cancelled and self.tools
                            else "aborted_streaming"
                            if self.cancelled or self.failed
                            else "completed"
                        ),
                        "num_turns": self.model_calls,
                        "is_error": self.failed,
                        "context_exhausted": self.context_exhausted,
                    },
                }
            )
        self.emit({"type": "done"})
        self.active = False
        self.emit_turn_timing()


def _plan_tools(bridge: CopilotBridge) -> list[Any]:
    from copilot import Tool

    return [
        Tool(
            name="EnterPlanMode",
            description=_ENTER_PLAN_DESCRIPTION,
            handler=bridge.enter_plan_mode,
            skip_permission=True,
            defer="never",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
        ),
        Tool(
            name="ExitPlanMode",
            description=_EXIT_PLAN_DESCRIPTION,
            handler=bridge.exit_plan_mode,
            skip_permission=True,
            defer="never",
            parameters={
                "type": "object",
                "properties": {"plan": {"type": "string", "minLength": 1}},
                "required": ["plan"],
                "additionalProperties": False,
            },
        ),
    ]


async def _context_info(session: Any, model: str) -> dict[str, int] | None:
    from copilot.generated.rpc import MetadataContextInfoRequest

    with suppress(Exception):
        async with asyncio.timeout(_CONTEXT_METADATA_SECONDS):
            result = await session.rpc.metadata.context_info(
                MetadataContextInfoRequest(output_token_limit=0, prompt_token_limit=0, selected_model=model),
                timeout=_CONTEXT_METADATA_SECONDS,
            )
        context = result.context_info
        if context is None or context.model_name != model:
            return None
        values = {
            key: getattr(context, key)
            for key in (
                "prompt_token_limit",
                "limit",
                "buffer_tokens",
                "compaction_threshold",
                "system_tokens",
                "tool_definitions_tokens",
                "conversation_tokens",
                "total_tokens",
            )
        }
        if any(type(value) is not int or not 0 <= value <= 2**31 - 1 for value in values.values()):
            return None
        if not values["prompt_token_limit"] or not values["limit"]:
            return None
        if values["total_tokens"] != sum(
            values[key] for key in ("system_tokens", "tool_definitions_tokens", "conversation_tokens")
        ):
            return None
        return values
    return None


def _background_fraction(model: str, context: dict[str, int] | None) -> float:
    threshold = resolve_price(model).long_prompt_tokens
    if type(threshold) is not int or threshold <= 0 or context is None:
        return _DEFAULT_BACKGROUND_FRACTION
    background = (threshold * 4 // 5) * 4 // 5
    if background <= context["system_tokens"] + context["tool_definitions_tokens"]:
        return _DEFAULT_BACKGROUND_FRACTION
    return min(_DEFAULT_BACKGROUND_FRACTION, background / context["prompt_token_limit"])


def _session_options(
    bridge: CopilotBridge,
    workdir: Path,
    policy: tuple[str, str | None],
    *,
    include_restore: bool,
    context: str,
    routing: dict | None = None,
    background_fraction: float = _DEFAULT_BACKGROUND_FRACTION,
    background_runs: bool = False,
    context_files: tuple[str, str, list[str]] | None = None,
    agent_files: list[dict] | None = None,
    wire: str = _ANTHROPIC_WIRE,
) -> tuple[dict[str, Any], str]:
    from copilot import Tool

    from app.chat import copilot_native_tools, copilot_view_image, runner

    if bridge.fast_conversation:
        _policy(
            {
                "model": policy[0],
                "reasoning_effort": policy[1],
                "copilot_fast_conversation": True,
                "copilot_routing": routing,
            },
            fast_conversation=True,
        )
    action_mode = bridge.action_mode()
    instructions, restored, skill_directories = context_files or _session_context_files(
        bridge, workdir, include_restore=include_restore
    )
    bridge.plugin_hooks = PluginHookRunner(
        workdir, None if action_mode else load_plugin_hooks(workdir), processes=bridge.hook_processes
    )
    configured_servers = bridge.configured_servers()
    if action_mode:
        configured_servers = runner._action_mode_options(configured_servers)["mcp_servers"]
    servers = {
        name: {
            **config,
            "type": "local" if config["type"] == "stdio" else config["type"],
            "tools": ["*"],
            "timeout": int((float(os.environ.get("AGNES_PER_TOOL_CALL_SECONDS", "90"))) * 1000),
        }
        for name, config in configured_servers.items()
    }
    bash = Tool(
        name="bash",
        description="Run a shell command in the session workspace with an enforced deadline.",
        handler=bridge.bash,
        overrides_built_in_tool=True,
        skip_permission=True,
        parameters={
            "type": "object",
            "properties": {"command": {"type": "string"}, "description": {"type": "string"}},
            "required": ["command"],
        },
    )
    ask = Tool(
        name="ask_user",
        description=(
            "Ask the user 1 to 4 questions in one card when you need their decision or missing information to "
            "continue. Each question has a short header (at most 12 characters), 2 to 4 options with a label and a "
            "one-line description, and multiSelect true when several options may apply. The user can also type "
            "their own answer. Put a recommended option first and end its label with (Recommended). If the user "
            "skips the questions, continue with your best judgment."
        ),
        handler=bridge.ask,
        overrides_built_in_tool=True,
        skip_permission=True,
        defer="never",
        parameters={
            "type": "object",
            "properties": {
                "questions": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": _MAX_QUESTIONS,
                    "items": {
                        "type": "object",
                        "properties": {
                            "question": {"type": "string"},
                            "header": {"type": "string"},
                            "multiSelect": {"type": "boolean"},
                            "options": {
                                "type": "array",
                                "minItems": 2,
                                "maxItems": _MAX_QUESTION_OPTIONS,
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "label": {"type": "string"},
                                        "description": {"type": "string"},
                                    },
                                    "required": ["label", "description"],
                                },
                            },
                        },
                        "required": ["question", "header", "multiSelect", "options"],
                    },
                }
            },
            "required": ["questions"],
        },
    )
    routing_tool = Tool(
        name=_ROUTING_TOOL,
        description=(
            "Select the next model tier without a business action or permission change. Use light/routine for "
            "discovery, metric lookups, totals and mechanical checks; standard/analysis for ordinary comparisons. "
            "Before general invariants, proofs, counterexamples, null/negative edge-case validity or independent "
            "correctness review, request heavy/verification even for small read-only tasks. Deliver the public "
            "critical conclusion and limits in the next response before light/routine for mechanical follow-up; "
            "do not downgrade without doing the review. If denied, mark the critical conclusion unverified. "
            "Arguments are only tier and closed reason; the receipt is not proof of the model used."
        ),
        handler=bridge.request_model_tier,
        skip_permission=True,
        defer="never",
        parameters={
            "type": "object",
            "properties": {
                "tier": {"type": "string", "enum": list(_ROUTING_TIERS)},
                "reason": {"type": "string", "enum": sorted(_ROUTING_REASONS)},
            },
            "required": ["tier", "reason"],
            "additionalProperties": False,
        },
    )
    options: dict[str, Any] = {
        "model": policy[0],
        "reasoning_effort": policy[1],
        "provider": _provider(wire, policy[0]),
        "streaming": True,
        "on_event": bridge.observe,
        "hooks": {"on_pre_tool_use": bridge.pre_tool}
        if action_mode
        else {
            "on_pre_tool_use": bridge.pre_tool,
            "on_post_tool_use": bridge.post_tool,
            "on_post_tool_use_failure": bridge.post_tool,
            "on_user_prompt_submitted": bridge.prompt_submitted,
            "on_session_start": bridge.session_started,
        },
        "on_permission_request": bridge.permission,
        "tools": [] if action_mode else [bash, ask, copilot_view_image.definition(bridge.view_image)],
        "available_tools": ["mcp:*"]
        if action_mode
        else [
            "custom:bash",
            "custom:ask_user",
            "custom:" + copilot_view_image.TOOL_NAME,
            "builtin:skill",
            "builtin:tool_search_tool",
            "mcp:*",
        ],
        "model_capabilities": copilot_view_image.capabilities(policy[0], wire),
        "mcp_servers": servers,
        "working_directory": str(workdir),
        "memory": {"enabled": False},
        "skip_embedding_retrieval": True,
        "enable_session_store": False,
        "enable_config_discovery": False,
        "enable_file_hooks": False,
        "enable_session_telemetry": False,
        "enable_host_git_operations": False,
        "skip_custom_instructions": True,
        "coauthor_enabled": False,
        "manage_schedule_enabled": False,
        "custom_agents": [],
        "excluded_builtin_agents": list(_EXCLUDED_BUILTIN_SUBAGENTS),
        "agent_directories": [],
        "plugin_directories": [],
        "instruction_directories": [],
        "hook_directories": [],
        "enable_skills": not action_mode,
        "included_builtin_skills": [],
        "skill_directories": [] if action_mode else skill_directories,
        "tool_search": {"enabled": not action_mode, "defer_threshold": 20},
        "infinite_sessions": {"enabled": True, "background_compaction_threshold": background_fraction},
    }
    if routing is not None:
        options["tools"].append(routing_tool)
        options["available_tools"].append("custom:" + _ROUTING_TOOL)
    bridge.native_servers = frozenset() if action_mode else copilot_native_tools.SERVERS
    if not action_mode:
        native_tools = copilot_native_tools.definitions(bridge)
        options["tools"].extend(native_tools)
        options["available_tools"].extend("custom:" + tool.name for tool in native_tools)
        plan_tools = _plan_tools(bridge)
        options["tools"].extend(plan_tools)
        options["available_tools"].extend("custom:" + tool.name for tool in plan_tools)
    bridge.background_runs = background_runs and not action_mode
    if bridge.background_runs:
        from app.chat.copilot_background_tools import definitions

        background_tools = definitions(bridge, _provider()["base_url"])
        options["tools"].extend(background_tools)
        options["available_tools"].extend("custom:" + tool.name for tool in background_tools)
    lazy = (
        bridge.fast_conversation
        and not action_mode
        and configured_servers.get("agnes-foundation", {}).get("type") == "http"
    )
    if lazy:
        from app.chat.copilot_lazy_tools import LazyCanonicalTools

        if bridge.lazy_tools is None:
            bridge.lazy_tools = LazyCanonicalTools(
                bridge,
                configured_servers,
                options["tools"],
                timeout=float(os.environ.get("AGNES_PER_TOOL_CALL_SECONDS", "90")),
            )
        elif bridge.lazy_tools.config != configured_servers["agnes-foundation"]:
            raise RuntimeError("The foundation relay configuration must be refreshed")
        bridge.lazy_tools.base_tools = list(options["tools"])
        options["tools"] = bridge.lazy_tools.definitions()
        options["available_tools"] = ["custom:*", "builtin:skill"]
        options["mcp_servers"] = {name: config for name, config in servers.items() if name not in _AGNES_SERVERS}
        if options["mcp_servers"]:
            options["available_tools"].append("mcp:*")
        options["tool_search"] = {"enabled": False}
    bridge.mcp_servers = frozenset(options["mcp_servers"])
    bridge.subagent_types = frozenset()
    bridge.subagent_denials = {}
    if not action_mode:
        files = _marketplace_agent_files(workdir) if agent_files is None else agent_files
        bridge.subagent_denials = {entry["name"]: _disallowed_rules(entry.get("disallowed_tools")) for entry in files}
        options["custom_agents"] = _custom_agents(files, bridge.subagent_denials, bridge.known_servers())
        options["available_tools"].append("builtin:task")
        bridge.subagent_types = _BUILTIN_SUBAGENTS | {agent["name"] for agent in options["custom_agents"]}
    prompt = [
        runner._NEXT_ACTIONS_CONTRACT,
        (
            "Use the user's language throughout the conversation and respond naturally. Answer directly from "
            "current verified context when it suffices. Honor requested brevity: a brief general explanation "
            "should use one short paragraph or up to three compact bullets, giving the core distinction first. "
            "Separate observed values from hypotheses about their causes. For a mixed request with a background task and an "
            "independent general question, when prose is allowed, answer that independent part in one or two "
            "useful sentences before calling agnes_background_run. Before other work, give a useful "
            "interpretation, decision or necessary question only when it adds value, then continue authorized "
            "tools without waiting unless an answer or approval is required. Do not pad responses with generic "
            "progress messages or repeated plans. After an admitted receipt, acknowledge the state briefly "
            "without repeating the plan or answer. Keep opaque job, run and session IDs internal unless the "
            "user requests them. Keep tool discovery, runtime, SDK and compaction details internal. "
            "Claim that work has started only after an admission receipt confirms acceptance. Preserve "
            "required approvals and output formats. Do not invent facts, results or receipts, or promise "
            "success or timing."
            if bridge.fast_conversation and not action_mode
            else "When tools are needed and prose is allowed, first write one short sentence in the user's language "
            "naming the concrete next step for this request. Then continue without waiting for a reply, preserving "
            "required approvals. Do not claim unverified results or promise success or timing. "
            "Answer tool-free questions directly."
        ),
        runner._DENIAL_PROMPT,
    ]
    if lazy:
        prompt.append(
            'Your listed tools are only a starting subset of what Agnes can do. When a request needs a capability whose concrete tool is not listed, including agent creation, skills, schedules, jobs, artifacts and external services, call agnes_tools_search first, naming the action rather than only the object, for example "share artifact" or "artifact_settings" rather than "artifact". When more_available is true and the tool you need is not in the result, search again with narrower words. Never tell the person a tool does not exist or that you cannot do something until those searches came back without it. It only discovers metadata; call the returned canonical tool separately with its required approval.'
        )
    if instructions:
        prompt.append(instructions)
    if restored:
        prompt.append(restored)
    if routing is not None:
        prompt.append(_ROUTING_PROMPT)
    if bridge.background_runs:
        from app.chat.copilot_background_tools import PROMPT

        prompt.append(PROMPT)
    options["system_message"] = {
        "mode": "replace",
        "content": copilot_view_image.harness_text("\n\n".join(prompt)),
    }
    fingerprint = hashlib.sha256(
        json.dumps(
            {
                "context": context,
                "background_compaction_threshold": background_fraction,
                "routing": routing,
                "background_runs": bridge.background_runs,
                "system": options["system_message"],
                "servers": servers,
                "skills": options["skill_directories"],
                "agents": options["custom_agents"],
                "agent_denials": {name: sorted(rules) for name, rules in bridge.subagent_denials.items()},
                **({"wire": wire} if wire != _ANTHROPIC_WIRE else {}),
                **(
                    {"max_prompt_tokens": options["provider"]["max_prompt_tokens"]}
                    if "max_prompt_tokens" in options["provider"]
                    else {}
                ),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    return options, fingerprint


def _session_context_files(
    bridge: CopilotBridge, workdir: Path, *, include_restore: bool
) -> tuple[str, str, list[str]]:
    from app.chat import runner

    restore_path = Path(runner._CONTEXT_RESTORE_PATH)
    restore_root = Path("/tmp")
    roots = _context_roots(workdir)
    candidates = [
        *_marketplace_skill_roots(workdir),
        workdir / ".claude" / "skills",
        workdir / ".agents" / "skills",
    ]
    bridge.instructions = load_instructions(workdir)
    return (
        bridge.instructions.text,
        _read_context(restore_path, restore_root) if include_restore else "",
        [
            str(path)
            for path in candidates
            if path.is_dir() and any(path.resolve().is_relative_to(root) for root in roots)
        ],
    )


def _plugin_servers(workdir: Path) -> dict[str, dict]:
    from app.chat.marketplace_payload import MARKETPLACE_TREE_SUBDIR, plugin_mcp_servers

    defaults = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/home/user"),
    }
    return {
        name: {**config, "env": {**defaults, **config["env"]}} if config["type"] == "stdio" else config
        for name, config in plugin_mcp_servers(workdir / MARKETPLACE_TREE_SUBDIR).items()
    }


def _project_servers(workdir: Path, taken: dict[str, dict]) -> dict[str, dict]:
    from app.chat import runner
    from app.chat.marketplace_payload import RESERVED_MCP_SERVER_NAMES

    defaults = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/home/user"),
    }
    reserved = {*RESERVED_MCP_SERVER_NAMES, *runner._reserved_mcp_server_names(), *_AGNES_SERVERS, *taken}
    return {
        name: {**config, "env": {**defaults, **config["env"]}, "working_directory": str(workdir)}
        if config["type"] == "stdio"
        else config
        for name, config in project_mcp_servers(workdir, reserved).items()
    }


def _marketplace_skill_roots(workdir: Path) -> list[Path]:
    from app.chat.marketplace_payload import MARKETPLACE_TREE_SUBDIR

    plugins = workdir / MARKETPLACE_TREE_SUBDIR / "plugins"
    if not plugins.is_dir() or plugins.is_symlink():
        return []
    return sorted(
        {skill_md.parent for skill_md in plugins.rglob("SKILL.md") if skill_md.is_file() and not skill_md.is_symlink()}
    )


def _marketplace_agent_files(workdir: Path) -> list[dict]:
    from app.chat.marketplace_payload import MARKETPLACE_TREE_SUBDIR, PLUGIN_ROOT_TOKEN
    from src.frontmatter import frontmatter_body_offset, parse_frontmatter
    from src.plugin_components import plugin_agent_entries

    plugins = workdir / MARKETPLACE_TREE_SUBDIR / "plugins"
    roots = _context_roots(workdir)
    if (
        not plugins.is_dir()
        or plugins.is_symlink()
        or not any(plugins.resolve().is_relative_to(root) for root in roots)
    ):
        return []
    tree = plugins.parent
    try:
        listed = json.loads(_read_context(tree / ".claude-plugin" / "marketplace.json", tree) or "{}")
    except ValueError:
        return []
    entries = listed.get("plugins") if isinstance(listed, dict) else None
    names = {
        entry["source"].removeprefix("./plugins/"): entry["name"]
        for entry in (entries if isinstance(entries, list) else [])
        if isinstance(entry, dict) and isinstance(entry.get("source"), str) and isinstance(entry.get("name"), str)
    }
    agents: dict[str, dict] = {}
    for plugin_dir in sorted(path for path in plugins.iterdir() if path.is_dir() and not path.is_symlink()):
        plugin = names.get(plugin_dir.name)
        if not isinstance(plugin, str) or not _PLUGIN_AGENT_PART.fullmatch(plugin):
            continue
        for name, agent_md in plugin_agent_entries(plugin_dir):
            if agent_md.is_symlink() or not _PLUGIN_AGENT_PART.fullmatch(name):
                continue
            text = _read_context(agent_md, plugin_dir, _MAX_PLUGIN_AGENT_PROMPT)
            body = text[frontmatter_body_offset(text) :].strip()
            if not body:
                continue
            front = parse_frontmatter(text)
            root = f"{MARKETPLACE_TREE_SUBDIR}/plugins/{plugin_dir.name}"
            qualified = f"{plugin}:{name}"
            agents.pop(qualified, None)
            agents[qualified] = {
                "name": qualified,
                "description": (front.get("description") or "").strip() or qualified,
                "prompt": body.replace(PLUGIN_ROOT_TOKEN, root),
                "tools": front.get("tools"),
                "disallowed_tools": front.get("disallowedTools"),
            }
    return list(agents.values())[:_MAX_PLUGIN_AGENTS]


def _tool_names(value: Any) -> list[str]:
    if not isinstance(value, str):
        return []
    return [part for part in re.split(r"[\s,\[\]'\"]+", re.sub(r"\([^)]*\)", "", value)) if part]


def _disallowed_rules(value: Any) -> frozenset[str]:
    rules = frozenset(_tool_names(value))
    return frozenset() if "*" in rules else rules


def _disallowed(name: str, rules: frozenset[str] | None) -> bool:
    if not rules:
        return False
    if name in rules:
        return True
    server = name.split("__")[1] if name.startswith("mcp__") else None
    return server is not None and bool({"mcp__*", f"mcp__{server}", f"mcp__{server}__*"} & rules)


def _subagent_tool(name: str, servers: frozenset[str]) -> str | None:
    if name in _SUBAGENT_TOOLS:
        return _SUBAGENT_TOOLS[name]
    server, _, tool = name.removeprefix("mcp__").partition("__")
    if name.startswith("mcp__") and server in servers and re.fullmatch(r"[A-Za-z0-9_-]+", tool):
        return f"{server}-{tool}"
    offered = f"{server}-{tool.replace('.', '-')}"
    if name.startswith("mcp__") and passthrough_tool(offered, server, tool, servers=servers) is not None:
        return offered
    return None


def _custom_agents(files: list[dict], denials: dict[str, frozenset[str]], servers: frozenset[str]) -> list[dict]:
    agents = []
    for entry in files:
        agent = {"name": entry["name"], "description": entry["description"], "prompt": entry["prompt"]}
        allowed = _tool_names(entry.get("tools"))
        if entry.get("tools") is not None and "*" not in allowed:
            tools = {
                _subagent_tool(name, servers) for name in allowed if not _disallowed(name, denials.get(entry["name"]))
            }
            agent["tools"] = sorted(name for name in tools if name is not None)
        agents.append(agent)
    return agents


async def _async_session_options(
    bridge: CopilotBridge, workdir: Path, policy: tuple[str, str | None], **options: Any
) -> tuple[dict[str, Any], str]:
    context_files = await asyncio.to_thread(
        _session_context_files, bridge, workdir, include_restore=options["include_restore"]
    )
    agent_files = await asyncio.to_thread(_marketplace_agent_files, workdir)
    return _session_options(bridge, workdir, policy, context_files=context_files, agent_files=agent_files, **options)


def _control(frame: dict, gate: Any, question_gate: Any) -> bool:
    from app.chat import runner

    kind = frame.get("type")
    if kind == "approval_decision":
        if gate is not None:
            gate.resolve(
                str(frame.get("request_id", "")), str(frame.get("decision", "")), str(frame.get("change") or "")
            )
        return True
    if kind == "question_answer":
        if question_gate is not None:
            question_gate.resolve(str(frame.get("request_id", "")), runner._question_outcome(frame))
        return True
    return False


async def copilot_agent_loop(
    queue: asyncio.Queue[dict],
    workdir: Path,
    *,
    tool_calls_per_turn: int = 50,
    gate: Any = None,
    question_gate: Any = None,
    stop_signal: Any = None,
    diagnostics: dict[str, int | float] | None = None,
    fast_conversation: bool = False,
) -> None:
    from app.chat import runner

    stop_signal = stop_signal or runner.TurnStopSignal()
    bridge = CopilotBridge(
        runner._emit,
        workdir,
        gate,
        question_gate,
        stop_signal,
        tool_calls_per_turn,
        fast_conversation=fast_conversation,
    )
    bridge.diagnostics = dict(diagnostics or {})
    bridge.mark_phase("native_loop_started_ms")
    dropped: set[str | None] = set()
    if gate is not None and not bridge.action_mode():
        gate.defer = bridge.defer_card
    answers: set[asyncio.Task] = set()

    def control(frame: dict) -> bool:
        kind = frame.get("type")
        request_id = str(frame.get("request_id", ""))
        if kind == "approval_park":
            bridge.park(request_id)
            return True
        if kind == "approval_decision" and request_id in bridge.parked:
            if bridge.active and not bridge.finished.is_set() and session is not None:
                task = asyncio.create_task(
                    bridge.answer_parked_logged(
                        session, request_id, str(frame.get("decision", "")), str(frame.get("change") or "")
                    )
                )
                answers.add(task)
                task.add_done_callback(answers.discard)
            return True
        return _control(frame, gate, question_gate)

    from copilot import CopilotClient, RuntimeConnection

    state = workdir / ".agnes-runtime" / "copilot"
    state.resolve().relative_to(workdir.resolve())
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    session_id = "agnes-" + hashlib.sha256((os.environ.get("AGNES_SESSION_ID", str(workdir))).encode()).hexdigest()[:32]
    bridge.native_session_id = session_id
    runtime = RuntimeConnection.for_stdio(path=_RUNTIME_PATH) if Path(_RUNTIME_PATH).is_file() else None
    if runtime is None:
        raise RuntimeError("Copilot runtime is missing from the sandbox image")

    def new_client() -> Any:
        owned = CopilotClient(
            connection=runtime,
            mode="empty",
            base_directory=str(state),
            working_directory=str(workdir),
            use_logged_in_user=False,
            request_handler=_model_request_handler(bridge),
        )
        return owned

    client = new_client()
    client_retired = False
    sdk_ns = time.monotonic_ns()
    async with AsyncExitStack() as resources, AsyncExitStack() as clients:

        async def close_lazy_tools() -> None:
            if bridge.lazy_tools is not None:
                await bridge.lazy_tools.aclose()

        resources.push_async_callback(close_lazy_tools)

        async def close_client(owned: Any) -> None:
            try:
                async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                    await owned.__aexit__(None, None, None)
            except Exception:
                logging.getLogger(__name__).warning("Copilot client exit requires forced cleanup", exc_info=True)
                async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                    await owned.force_stop()

        async def enter_client(owned: Any) -> None:
            await owned.__aenter__()
            clients.push_async_callback(close_client, owned)

        await enter_client(client)
        bridge.diagnostics["sdk_start_ms"] = runner._elapsed_ms(sdk_ns)
        session: Any = None
        preparing: asyncio.Task | None = None
        incoming: asyncio.Task | None = None
        pending: list[dict] = []
        turn_timings: dict[str, dict[str, Any]] = {}
        current_policy: tuple[str, str | None] | None = None
        prepared_fingerprint: str | None = None
        include_restore: bool | None = None
        current_background_fraction = _DEFAULT_BACKGROUND_FRACTION

        async def finalize_turn() -> None:
            nonlocal client_retired
            if bridge.retired:
                await bridge.retire(client)
                client_retired = True
                clients.pop_all()
                if not bridge.maintenance_cleaned:
                    raise RuntimeError("Copilot executor cleanup could not be confirmed")
            bridge.finish()
            if not bridge.finalized:
                raise RuntimeError("Copilot turn did not reach a settled final boundary")

        def next_frame() -> asyncio.Task:
            nonlocal incoming
            if incoming is None:
                incoming = asyncio.create_task(queue.get())
            return incoming

        async def refresh_lazy_config() -> None:
            configured = bridge.configured_servers().get("agnes-foundation", {})
            selected = fast_conversation and not bridge.action_mode() and configured.get("type") == "http"
            if bridge.lazy_tools is not None and (not selected or bridge.lazy_tools.config != configured):
                await bridge.lazy_tools.aclose()
                bridge.lazy_tools = None

        async def open_session(
            frame: dict, background_fraction: float = _DEFAULT_BACKGROUND_FRACTION
        ) -> tuple[Any, tuple[str, str | None], str, float]:
            nonlocal include_restore
            bridge.mark_turn_phase("session_open_enter")
            await refresh_lazy_config()
            policy = _policy(frame, fast_conversation=fast_conversation)
            listed_ns = time.monotonic_ns()
            bridge.mark_turn_phase("session_list_begin")
            exists = any(item.session_id == session_id for item in await client.list_sessions())
            bridge.mark_turn_phase("session_list_complete")
            bridge.diagnostics.setdefault("session_list_ms", runner._elapsed_ms(listed_ns))
            if include_restore is None:
                include_restore = not exists
            options_ns = time.monotonic_ns()
            options, fingerprint = await _async_session_options(
                bridge,
                workdir,
                policy,
                include_restore=include_restore,
                context=str(frame.get("copilot_context", "")),
                routing=frame.get("copilot_routing"),
                background_fraction=background_fraction,
                background_runs=frame.get("copilot_background_runs") is True,
                wire=_wire(frame),
            )
            bridge.diagnostics.setdefault("session_options_ms", runner._elapsed_ms(options_ns))
            bridge.diagnostics.setdefault("session_resumed", int(exists))
            bridge.mark_phase("session_open_started_ms")
            opened_ns = time.monotonic_ns()
            opened = None
            try:
                bridge.mark_turn_phase("session_create_or_resume_begin")
                opened = (
                    await client.resume_session(session_id, continue_pending_work=True, **options)
                    if exists
                    else await client.create_session(session_id=session_id, name=session_id, **options)
                )
                bridge.mark_turn_phase("session_create_or_resume_complete")
                bridge.mark_turn_phase("context_metadata_begin")
                context = await _context_info(opened, policy[0])
                bridge.mark_turn_phase("context_metadata_complete")
                desired = _background_fraction(policy[0], context)
                if context is None and background_fraction != _DEFAULT_BACKGROUND_FRACTION:
                    raise RuntimeError("Copilot context policy could not be confirmed")
                if (
                    context is not None
                    and abs(context["compaction_threshold"] - background_fraction * context["prompt_token_limit"]) > 1
                ):
                    raise RuntimeError("Copilot context policy could not be confirmed")
                if desired != background_fraction:
                    async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                        await opened.disconnect()
                    opened = None
                    options, fingerprint = await _async_session_options(
                        bridge,
                        workdir,
                        policy,
                        include_restore=include_restore,
                        context=str(frame.get("copilot_context", "")),
                        routing=frame.get("copilot_routing"),
                        background_fraction=desired,
                        background_runs=frame.get("copilot_background_runs") is True,
                        wire=_wire(frame),
                    )
                    opened = await client.resume_session(session_id, continue_pending_work=True, **options)
                    verified = await _context_info(opened, policy[0])
                    if (
                        context is None
                        or verified is None
                        or any(
                            context[key] != verified[key] for key in ("limit", "prompt_token_limit", "buffer_tokens")
                        )
                        or abs(verified["compaction_threshold"] - desired * verified["prompt_token_limit"]) > 1
                        or _background_fraction(policy[0], verified) != desired
                    ):
                        raise RuntimeError("Copilot context policy could not be confirmed")
                    background_fraction = desired
                if bridge.lazy_tools is not None:
                    await bridge.lazy_tools.bind(opened, resumed=exists, stop=asyncio.Event())
                if exists:
                    await bridge.reconcile_parked(opened)
                bridge.diagnostics.setdefault("session_open_ms", runner._elapsed_ms(opened_ns))
                return opened, policy, fingerprint, background_fraction
            except BaseException:
                if opened is not None:
                    try:
                        async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                            await opened.disconnect()
                    except Exception:
                        logging.getLogger(__name__).exception("Copilot preparation disconnect was unconfirmed")
                raise

        async def revalidate_session(
            owned: Any,
            frame: dict,
            previous_policy: tuple[str, str | None] | None,
            previous_fingerprint: str | None,
        ) -> tuple[Any, tuple[str, str | None], str, float]:
            policy = _policy(frame, fast_conversation=fast_conversation)
            try:
                await refresh_lazy_config()
                bridge.mark_turn_phase("context_metadata_begin")
                desired = _background_fraction(policy[0], await _context_info(owned, policy[0]))
                bridge.mark_turn_phase("context_metadata_complete")
                _, fingerprint = await _async_session_options(
                    bridge,
                    workdir,
                    policy,
                    include_restore=bool(include_restore),
                    context=str(frame.get("copilot_context", "")),
                    routing=frame.get("copilot_routing"),
                    background_fraction=desired,
                    background_runs=frame.get("copilot_background_runs") is True,
                    wire=_wire(frame),
                )
                if fingerprint != previous_fingerprint:
                    bridge.mark_turn_phase("session_reopen_begin")
                    if bridge.turn_timing is not None:
                        bridge.turn_timing["reopen_requested"] = 1
                    async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                        await owned.disconnect()
                    owned = None
                    return await open_session(frame, desired)
                if policy != previous_policy:
                    await owned.set_model(
                        policy[0],
                        reasoning_effort=policy[1],
                        model_capabilities=capabilities(policy[0], _wire(frame)),
                    )
                return owned, policy, fingerprint, desired
            except BaseException:
                if owned is not None:
                    try:
                        async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                            await owned.disconnect()
                    except Exception:
                        logging.getLogger(__name__).exception("Copilot revalidation disconnect was unconfirmed")
                raise
            finally:
                bridge.mark_turn_phase("revalidation_complete")

        def note_user_frame(frame: dict) -> None:
            target = frame.get("turn_id")
            if fast_conversation and isinstance(target, str) and target and target not in turn_timings:
                if len(turn_timings) >= 32:
                    turn_timings.pop(next(iter(turn_timings)))
                turn_timings[target] = {
                    "kind": "copilot_turn",
                    "chat_id": os.environ.get("AGNES_SESSION_ID", ""),
                    "turn_id": target,
                    "origin_ns": time.monotonic_ns(),
                    "points_ms": [("frame_accepted", 0)],
                    "fingerprint_changed": 0,
                    "policy_changed": 0,
                    "reopen_requested": 0,
                    "counters": {"inference_handlers": 0, "count_token_handlers": 0},
                }

        async def settle_follow_ups() -> None:
            requeued: list[dict] = []
            for entry in bridge.follow_ups:
                frame = entry["frame"]
                if entry["state"] == "steered" and session is not None:
                    await bridge.withdraw_follow_up(session, entry)
                if entry["state"] in ("withdrawn", "failed") or frame.get("turn_id") in dropped:
                    requeued.append(frame)
                elif requeued:
                    requeued.append({**frame, "type": "_absorbed"})
                else:
                    bridge.emit({"type": "turn_merged"})
                    bridge.emit({"type": "done"})
            pending[0:0] = requeued
            bridge.follow_ups.clear()

        def finish_cancelled(frame: dict) -> None:
            target = frame.get("turn_id")
            dropped.discard(target)
            bridge.turn_timing = turn_timings.pop(target or "", None)
            bridge.begin(target, *_policy(frame, fast_conversation=fast_conversation), wire=_wire(frame))
            bridge.cancelled = True
            bridge.cause = "cancel_requested"
            bridge.finished.set()
            bridge.finish()

        async def accept(frame: dict) -> bool:
            nonlocal preparing
            kind = frame.get("type")
            if kind == "_eof":
                return False
            if kind == "steer":
                await bridge.steer(session, frame)
            elif control(frame):
                pass
            elif kind == "cancel":
                target = frame.get("turn_id")
                cancelled = [item for item in pending if not target or item.get("turn_id") == target]
                for item in cancelled:
                    dropped.add(item.get("turn_id"))
                if not cancelled and isinstance(target, str) and target:
                    dropped.add(target)
                while pending and pending[0].get("turn_id") in dropped:
                    finish_cancelled(pending.pop(0))
            elif kind == "_absorbed":
                bridge.emit({"type": "turn_merged"})
                bridge.emit({"type": "done"})
            elif kind == "copilot_prepare":
                if session is None and preparing is None:
                    _policy(frame, fast_conversation=fast_conversation)
                    preparing = asyncio.create_task(open_session(frame))
            elif kind == "user_msg":
                note_user_frame(frame)
                _policy(frame, fast_conversation=fast_conversation)
                pending.append(frame)
                if frame.get("turn_id") in dropped:
                    while pending and pending[0].get("turn_id") in dropped:
                        finish_cancelled(pending.pop(0))
                elif session is None and preparing is None:
                    bridge.turn_timing = turn_timings.get(frame.get("turn_id") or "")
                    preparing = asyncio.create_task(open_session(frame))
            return True

        try:
            while True:
                if preparing is not None:
                    event = next_frame()
                    await asyncio.wait({preparing, event}, return_when=asyncio.FIRST_COMPLETED)
                    if event.done():
                        incoming = None
                        if not await accept(event.result()):
                            return
                        continue
                    session, current_policy, prepared_fingerprint, current_background_fraction = preparing.result()
                    preparing = None
                    continue
                if incoming is not None and incoming.done():
                    frame = incoming.result()
                    incoming = None
                    if not await accept(frame):
                        return
                    continue
                if not pending:
                    frame = await next_frame()
                    incoming = None
                    if not await accept(frame):
                        return
                    continue
                frame = pending.pop(0)
                if frame.get("type") != "user_msg":
                    if not await accept(frame):
                        return
                    continue
                if frame.get("turn_id") in dropped:
                    finish_cancelled(frame)
                    continue
                policy = _policy(frame, fast_conversation=fast_conversation)
                bridge.turn_timing = turn_timings.get(frame.get("turn_id") or "")
                bridge.mark_turn_phase("options_begin")
                _, fingerprint = await _async_session_options(
                    bridge,
                    workdir,
                    policy,
                    include_restore=bool(include_restore),
                    context=str(frame.get("copilot_context", "")),
                    routing=frame.get("copilot_routing"),
                    background_fraction=current_background_fraction,
                    background_runs=frame.get("copilot_background_runs") is True,
                    wire=_wire(frame),
                )
                bridge.mark_turn_phase("options_complete")
                if bridge.turn_timing is not None:
                    bridge.turn_timing["fingerprint_changed"] = max(
                        bridge.turn_timing["fingerprint_changed"], int(fingerprint != prepared_fingerprint)
                    )
                    bridge.turn_timing["policy_changed"] = max(
                        bridge.turn_timing["policy_changed"], int(policy != current_policy)
                    )
                if fingerprint != prepared_fingerprint or policy != current_policy:
                    bridge.mark_turn_phase("revalidation_begin")
                    owned = session
                    session = None
                    pending.insert(0, frame)
                    preparing = asyncio.create_task(
                        revalidate_session(owned, frame, current_policy, prepared_fingerprint)
                    )
                    continue
                if incoming is not None and incoming.done():
                    pending.insert(0, frame)
                    continue
                resume = frame.get("approval_resume") if isinstance(frame.get("approval_resume"), dict) else None
                note = await bridge.supersede_parked(session) if resume is None and bridge.parked else ""
                bridge.begin(frame.get("turn_id"), *policy, routing=frame.get("copilot_routing"), wire=_wire(frame))
                bridge.mergeable = bool(frame.get("mergeable"))
                bridge.merge_group = frame.get(runner.MERGE_GROUP)
                if bridge.mergeable:
                    bridge.emit(runner._follow_up_taken([frame]))
                bridge.context_fingerprint = str(frame.get("copilot_context", ""))
                completed = asyncio.create_task(bridge.finished.wait())
                stopped = asyncio.create_task(stop_signal.stop_requested.wait())
                interrupted = asyncio.create_task(bridge.maintenance_interrupted.wait())
                shutdown_requested = False
                released_early = False
                try:
                    bridge.mark_turn_phase("sdk_send_begin")
                    if resume is None:
                        await session.send(harness_text(note + str(frame.get("text", ""))))
                    else:
                        await bridge.resume_approval(session, resume)
                    bridge.mark_turn_phase("sdk_send_returned")
                    while not bridge.finished.is_set() and not bridge.retired:
                        if not released_early and bridge.terminal and bridge.parked and pending:
                            released_early = True
                            if await bridge.settle_parked(session):
                                break
                        if bridge.terminal and (
                            shutdown_requested
                            or bridge.maintenance_interrupted.is_set()
                            or (
                                bridge.maintenance_deadline is not None
                                and time.monotonic() >= bridge.maintenance_deadline
                            )
                        ):
                            if not await bridge.settle_parked(session):
                                await bridge.settle_session(session)
                            break
                        event = next_frame()
                        waiters = {event, completed, stopped}
                        if bridge.terminal:
                            waiters.add(interrupted)
                        timeout = (
                            max(0, min(1, bridge.maintenance_deadline - time.monotonic()))
                            if bridge.maintenance_deadline is not None
                            else 1
                        )
                        await asyncio.wait(waiters, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
                        if stopped.done():
                            await bridge.stop(session, bridge.cause or "human_input_timeout")
                            break
                        if event.done():
                            incoming = None
                            mid = event.result()
                            if control(mid):
                                continue
                            if mid.get("type") == "_eof":
                                shutdown_requested = True
                                bridge.closing = True
                            elif mid.get("type") == "cancel":
                                target = mid.get("turn_id")
                                follow_up = bridge.steered_follow_up(target) if target else None
                                if not target or target == bridge.turn_id:
                                    await bridge.stop(session, "cancel_requested")
                                elif isinstance(target, str) and target:
                                    dropped.add(target)
                                    if follow_up is not None and (
                                        follow_up["state"] == "taken"
                                        or not await bridge.withdraw_follow_up(session, follow_up)
                                    ):
                                        await bridge.stop(session, "cancel_requested")
                            elif mid.get("type") == "steer":
                                await bridge.steer(session, mid)
                            elif mid.get("type") == "user_msg" and not shutdown_requested:
                                note_user_frame(mid)
                                if any(
                                    item.get("type") == "user_msg" for item in pending
                                ) or not await bridge.merge_follow_up(session, mid):
                                    pending.append(mid)
                        waiting = bool(
                            (gate is not None and gate.awaiting_approval())
                            or (question_gate is not None and question_gate.awaiting_answer())
                            or bridge.parked
                        )
                        idle = float(os.environ.get("AGNES_TURN_IDLE_SECONDS", "300"))
                        if waiting:
                            bridge.last_activity = time.monotonic()
                        elif idle > 0 and time.monotonic() - bridge.last_activity >= idle:
                            await bridge.stop(session, "idle_timeout")
                    await bridge.cleanup_processes()
                    await finalize_turn()
                    await settle_follow_ups()
                    if shutdown_requested:
                        return
                    if bridge.retired:
                        session = None
                        current_policy = None
                        prepared_fingerprint = None
                        current_background_fraction = _DEFAULT_BACKGROUND_FRACTION
                        bridge.retired = False
                        bridge.retirement_ready = False
                        client = new_client()
                        client_retired = False
                        await enter_client(client)
                        if pending:
                            preparing = asyncio.create_task(open_session(pending[0]))
                except BaseException:
                    if bridge.terminal:
                        await bridge.settle_session(session)
                    else:
                        bridge.failed = True
                        await bridge.stop(session, "turn_crashed")
                    await finalize_turn()
                    raise
                finally:
                    completed.cancel()
                    stopped.cancel()
                    interrupted.cancel()
                    await asyncio.gather(completed, stopped, interrupted, return_exceptions=True)
        finally:
            bridge.closing = True
            if incoming is not None:
                incoming.cancel()
                await asyncio.gather(incoming, return_exceptions=True)
            if preparing is not None:
                preparing.cancel()
                result = (await asyncio.gather(preparing, return_exceptions=True))[0]
                if isinstance(result, tuple):
                    async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                        await result[0].disconnect()
            if bridge.active and not bridge.finalized and session is not None:
                await bridge.settle_session(session)
                await finalize_turn()
            await bridge.cleanup_processes()
            if session is not None and not client_retired:
                try:
                    async with asyncio.timeout(_MAINTENANCE_CLEANUP_SECONDS):
                        await session.disconnect()
                except Exception:
                    logging.getLogger(__name__).exception("Copilot session disconnect was unconfirmed")
