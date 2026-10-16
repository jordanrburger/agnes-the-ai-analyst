from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import stat
import sys
import time
from contextlib import AsyncExitStack, ExitStack
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from agents import (
    AgentOutputSchemaBase,
    CustomTool,
    FunctionTool,
    ItemHelpers,
    ModelBehaviorError,
    ModelSettings,
    RunConfig,
    Runner,
    SQLiteSession,
)
from agents.exceptions import AgentsException, MaxTurnsExceeded
from agents.mcp import MCPServerStdio, MCPServerStreamableHttp
from agents.models.openai_chatcompletions import OpenAIChatCompletionsModel
from agents.models.openai_responses import OpenAIResponsesModel
from agents.sandbox import Manifest, SandboxAgent, SandboxPathGrant, SandboxRunConfig
from agents.sandbox.capabilities import Compaction, Filesystem, Shell, Skills
from agents.sandbox.entries import Dir, LocalDir
from openai import AsyncOpenAI, RateLimitError

from app.chat import runner
from app.chat.native_processes import NativeSandboxClient


class _ToolBudgetExceeded(AgentsException):
    pass


class _JsonOutput(AgentOutputSchemaBase):
    def __init__(self, response_format: dict) -> None:
        from app.chat.structured_output import response_format_error

        if not isinstance(response_format, dict):
            raise TypeError("response_format must be a JSON object")
        if error := response_format_error(response_format):
            raise ValueError(error)
        self.schema = response_format["schema"]

    def is_plain_text(self) -> bool:
        return False

    def name(self) -> str:
        return "agnes_response"

    def json_schema(self) -> dict:
        return self.schema

    def is_strict_json_schema(self) -> bool:
        return False

    def validate_json(self, json_str: str):
        try:
            return json.loads(json_str)
        except (ValueError, RecursionError) as exc:
            raise ModelBehaviorError("The response is not valid JSON") from exc


class _BrokerModel(OpenAIResponsesModel):
    async def close(self) -> None:
        await super().close()
        await self._client.close()


class _BrokerChatModel(OpenAIChatCompletionsModel):
    async def close(self) -> None:
        await super().close()
        await self._client.close()


def _api_for_frame(frame: dict) -> str:
    api = frame.get("llm_api", "responses")
    if api not in ("responses", "chat_completions"):
        raise ValueError("OpenAI chat requires llm_api responses or chat_completions")
    return api


def _model_for_frame(frame: dict):
    model = frame.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ValueError("OpenAI chat requires a server-resolved model in chat.llm.model or the agent profile")
    base_url = os.environ.get("OPENAI_BASE_URL", "")
    parsed = urlsplit(base_url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or parsed.path.rstrip("/") != "/openai/v1":
        raise ValueError("OpenAI chat requires the session's loopback broker relay")
    client = AsyncOpenAI(api_key="agnes-broker", base_url=base_url, max_retries=0)
    if _api_for_frame(frame) == "chat_completions":
        return _BrokerChatModel(model=model, openai_client=client, strict_feature_validation=True)
    return _BrokerModel(model=model, openai_client=client)


def _chat_filesystem_tools(tools) -> None:
    native = tools.apply_patch

    async def invoke(context, raw):
        try:
            return await native.on_invoke_tool(context, json.loads(raw)["patch"])
        except ValueError as exc:
            return {"error": f"Patch rejected; correct the patch and retry: {exc}"}

    tools.apply_patch = FunctionTool(
        name=native.name,
        description=native.description,
        params_json_schema={
            "type": "object",
            "properties": {"patch": {"type": "string"}},
            "required": ["patch"],
            "additionalProperties": False,
        },
        on_invoke_tool=invoke,
    )


async def _validate_history_api(session: SQLiteSession, api: str) -> None:
    if api != "chat_completions":
        return
    incompatible = {
        "compaction",
        "custom_tool_call",
        "custom_tool_call_output",
        "shell_call",
        "shell_call_output",
        "apply_patch_call",
        "apply_patch_call_output",
    }
    for item in await session.get_items():
        if item.get("type") in incompatible or item.get("encrypted_content"):
            raise ValueError(
                "This session history contains Responses-only items. Continue with the Responses API or start a new session for Chat Completions."
            )


#: Shells the approval policy knows how to read a `cmd` for. Anything else
#: (another interpreter, an arbitrary binary) would make the policy judge a
#: command string that is not what runs.
_PERMITTED_SHELLS = frozenset({"", "bash", "sh", "/bin/bash", "/bin/sh", "/usr/bin/bash", "/usr/bin/sh"})
#: exec_command arguments that change how `cmd` runs and therefore travel
#: to the policy with it (the hook sees the whole call, not `cmd` alone).
_EXEC_POLICY_ARGS = ("workdir", "login", "shell", "tty", "yield_time_ms", "max_output_tokens")


def _exec_command_refusal(args: dict, workdir: Path | None) -> str | None:
    """Why an `exec_command` call must not reach the gate at all, or ``None``.

    The approval policy reads ``cmd`` as a Bash command line. A ``shell``
    that is not a POSIX shell, or a ``workdir`` outside the session
    workspace, changes what that line does without changing the line — the
    classic parser differential — so both are refused here, before the gate
    sees a plausible-looking Bash call. (The SDK refuses an outside workdir
    too; this keeps the refusal independent of its wording.)
    """
    shell = str(args.get("shell") or "").strip()
    if shell not in _PERMITTED_SHELLS:
        return f"Denied: exec_command may only run under a POSIX shell, not {shell!r}."
    raw = args.get("workdir")
    if raw and workdir is not None:
        try:
            target = (workdir / str(raw)).resolve() if not os.path.isabs(str(raw)) else Path(str(raw)).resolve()
            if not target.is_relative_to(workdir.resolve()):
                return "Denied: exec_command workdir must stay inside the session workspace."
        except (OSError, RuntimeError, ValueError):
            return "Denied: exec_command workdir could not be resolved."
    return None


class _ToolControls:
    def __init__(self, gate, question_gate, budget: int, timeout: float, workdir: Path | None = None) -> None:
        self.gate = gate
        self.question_gate = question_gate
        self.budget = budget
        self.timeout = timeout
        self.workdir = workdir
        self.calls = 0
        self.cancelled = False

    async def invoke(self, tool, invoke, context, raw: str):
        if self.cancelled:
            raise asyncio.CancelledError
        if self.calls >= self.budget:
            runner._emit({"type": "confirmation_required", "reason": "tool_call_budget", "budget": self.budget})
            raise _ToolBudgetExceeded("The per-turn tool-call limit was reached")
        self.calls += 1
        binding = getattr(tool, "_mcp_tool_binding", None)
        name = f"mcp__{binding[0]}__{binding[1]}" if binding else tool.name
        try:
            args = json.loads(raw) if not isinstance(tool, CustomTool) else {"patch": raw}
        except ValueError:
            args = {"input": raw}
        call_id = context.tool_call_id
        runner._emit(
            {
                "type": "tool_call",
                "id": call_id,
                "tool_use_id": call_id,
                "tool": name,
                "args": args,
                "emitted_at": time.monotonic(),
            }
        )
        denied = None
        if runner._action_mode_active() and not runner._action_mode_tool_allowed(name):
            denied = "This tool is unavailable in action mode."
        elif name == "exec_command" and (refusal := _exec_command_refusal(args, self.workdir)) is not None:
            denied = refusal
        elif self.gate is not None:
            policy_name, policy_args = name, args
            if name == "exec_command":
                policy_name = "Bash"
                policy_args = {"command": args.get("cmd", ""), **{k: args[k] for k in _EXEC_POLICY_ARGS if k in args}}
            elif name == "write_stdin":
                policy_name = "WriteStdin" if args.get("chars") else "Read"
            elif name == "apply_patch":
                policy_name = "Edit"
            elif name == "view_image":
                policy_name = "Read"
            verdict = await self.gate.check({"tool_name": policy_name, "tool_input": policy_args}, call_id, None)
            policy = verdict.get("hookSpecificOutput", {})
            if policy.get("permissionDecision") == "deny":
                denied = policy.get("permissionDecisionReason") or "This action was denied."
        if self.cancelled:
            raise asyncio.CancelledError
        if denied is not None:
            result = denied
        elif name == "AskUserQuestion":
            if self.question_gate is None:
                result = runner.QUESTION_UNATTENDED_MESSAGE
            else:
                outcome, answers = await self.question_gate.ask(args)
                result = json.dumps({"outcome": outcome, "answers": answers})
        else:
            try:
                async with asyncio.timeout(self.timeout):
                    result = await invoke(context, raw)
            except TimeoutError:
                if name in ("exec_command", "write_stdin"):
                    await tool.session.pty_terminate_all()
                denied = "The tool timed out."
                result = "The tool timed out. Its external effects may be uncertain; verify before retrying."
        if self.cancelled:
            raise asyncio.CancelledError
        content = result if isinstance(result, str) else json.dumps(result, default=str)
        exit_code = re.search(r"^Process exited with code (-?\d+)$", content, re.MULTILINE)
        failed = bool(denied) or bool(exit_code and int(exit_code.group(1)))
        if isinstance(result, dict):
            failed = failed or bool(result.get("isError") or result.get("error"))
        runner._emit(
            {
                "type": "tool_result",
                "id": call_id,
                "tool_use_id": call_id,
                "tool": name,
                "result": content,
                "is_error": failed,
                "emitted_at": time.monotonic(),
            }
        )
        return result


class _GovernedAgent(SandboxAgent):
    async def get_all_tools(self, run_context):
        tools = await super().get_all_tools(run_context)
        for tool in tools:
            if not isinstance(tool, (FunctionTool, CustomTool)) or getattr(tool, "_agnes_governed", False):
                continue
            invoke = tool.on_invoke_tool

            async def guarded(context, raw, _tool=tool, _invoke=invoke):
                return await context.context.invoke(_tool, _invoke, context, raw)

            tool.on_invoke_tool = guarded
            tool._agnes_governed = True
        return tools


def _function(name: str, description: str, schema: dict, handler) -> FunctionTool:
    async def invoke(context, raw):
        return await handler(json.loads(raw))

    return FunctionTool(
        name=name, description=description, params_json_schema=schema, on_invoke_tool=invoke, strict_json_schema=False
    )


def _application_tools() -> list:
    if runner._action_mode_active():
        return []

    async def ask(args):
        return args

    async def delegate(args):
        return await runner._call_delegation_endpoint(str(args.get("agent_slug", "")), str(args.get("message", "")))

    tools = [
        _function(
            "AskUserQuestion",
            "Ask the user a structured question and wait for their answer.",
            {
                "type": "object",
                "properties": {
                    "questions": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 4,
                        "items": {
                            "type": "object",
                            "properties": {
                                "question": {"type": "string"},
                                "header": {"type": "string"},
                                "multiSelect": {"type": "boolean"},
                                "options": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {"label": {"type": "string"}, "description": {"type": "string"}},
                                        "required": ["label", "description"],
                                    },
                                },
                            },
                            "required": ["question", "header", "options"],
                        },
                    }
                },
                "required": ["questions"],
            },
            ask,
        )
    ]
    tools.append(
        _function(
            "mcp__agnes-delegation__delegate_to_agent",
            "Delegate to an Agnes agent under the caller's permissions.",
            {
                "type": "object",
                "properties": {"agent_slug": {"type": "string"}, "message": {"type": "string"}},
                "required": ["agent_slug", "message"],
            },
            delegate,
        )
    )
    specs = [
        ("paid_fetch", runner._PAID_FETCH_DESCRIPTION, runner._PAID_FETCH_SCHEMA, runner._paid_fetch_tool_result),
        (
            "wallet_status",
            runner._WALLET_STATUS_DESCRIPTION,
            {"type": "object", "properties": {}},
            lambda args: runner._wallet_status_tool_result(),
        ),
        (
            "wallet_discover",
            runner._WALLET_DISCOVER_DESCRIPTION,
            runner._WALLET_DISCOVER_SCHEMA,
            runner._wallet_discover_tool_result,
        ),
        *runner._access_tool_specs(),
    ]
    for name, description, schema, handler in specs:
        tools.append(_function(f"mcp__{runner._WALLET_MCP_SERVER_NAME}__{name}", description, schema, handler))
    return tools


def _skills(workdir: Path):
    from app.chat.marketplace_payload import MARKETPLACE_TREE_SUBDIR

    try:
        private = os.open(workdir / ".agnes", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        private = None
    if private is not None:
        try:
            try:
                generated = os.stat("skills", dir_fd=private, follow_symlinks=False)
            except FileNotFoundError:
                generated = None
            if generated is not None:
                if not stat.S_ISDIR(generated.st_mode):
                    raise ValueError("Generated skills must remain inside the session directory")
                shutil.rmtree("skills", dir_fd=private)
        finally:
            os.close(private)
    roots = [workdir / ".claude" / "skills", workdir / MARKETPLACE_TREE_SUBDIR / "plugins"]
    entries = {}
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("SKILL.md")):
            if not path.resolve().is_relative_to(workdir):
                continue
            name = "-".join(path.parent.relative_to(workdir).parts).replace(".", "")
            entries[name] = LocalDir(src=path.parent)
    return Skills(from_=Dir(children=entries), skills_path=".agnes/skills") if entries else None


def _read_instruction(path: Path, root: Path, remaining: int) -> bytes | None:
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise ValueError("Workspace instruction path resolves outside its allowed directory")
    parts = resolved.relative_to(root).parts
    if not parts:
        raise ValueError("Workspace instructions must be regular files")
    try:
        with ExitStack() as stack:
            directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            stack.callback(os.close, directory)
            for part in parts[:-1]:
                directory = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
                stack.callback(os.close, directory)
            descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(descriptor, "rb") as source:
                if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                    raise ValueError("Workspace instructions must be regular files")
                limit = min(128 * 1024, remaining)
                content = source.read(limit + 1)
                if len(content) > limit:
                    raise ValueError("Workspace instruction size limit exceeded")
                return content
    except FileNotFoundError:
        return None


def _instructions(workdir: Path, structured: bool) -> str:
    workdir = workdir.resolve()
    parts = [
        "You are Agnes, the organization's data analyst. Use the available governed Agnes tools for organizational data. Follow the workspace instructions below."
    ]
    paths = [(workdir / "CLAUDE.md", workdir), (workdir / "CLAUDE.local.md", workdir)]
    rules = workdir / ".claude" / "rules"
    if not rules.resolve().is_relative_to(workdir):
        raise ValueError("Workspace instruction rules resolve outside the session directory")
    for path in rules.glob("*.md"):
        if len(paths) >= 128:
            raise ValueError("Workspace instruction file-count limit exceeded")
        paths.append((path, workdir))
    restore = Path(runner._CONTEXT_RESTORE_PATH)
    paths = paths[:2] + sorted(paths[2:]) + [(restore, restore.parent.resolve())]
    remaining = 512 * 1024
    for path, root in paths:
        content = _read_instruction(path, root, remaining)
        if content is not None:
            remaining -= len(content)
            parts.append(content.decode("utf-8", errors="replace"))
    if not structured:
        parts.append(runner._NEXT_ACTIONS_CONTRACT)
    else:
        parts.append("Return only the requested JSON result. Do not append prose, sources or next_actions trailers.")
    return "\n\n".join(parts)


async def _mcp_servers(stack: AsyncExitStack) -> list:
    servers = []
    for name, config in runner._agnes_mcp_servers().items():
        if config["type"] == "stdio":
            server = MCPServerStdio(
                name=name,
                params={k: v for k, v in config.items() if k != "type"},
                client_session_timeout_seconds=90,
                cache_tools_list=False,
            )
        elif config["type"] == "http":
            server = MCPServerStreamableHttp(
                name=name, params={"url": config["url"]}, client_session_timeout_seconds=90, cache_tools_list=False
            )
        else:
            raise ValueError(f"Unsupported scoped MCP transport: {config['type']}")
        await stack.enter_async_context(server)
        servers.append(server)
    return servers


def _local_session(workdir: Path) -> SQLiteSession:
    session_id = os.environ.get("AGNES_SESSION_ID", "").strip()
    if not session_id:
        raise ValueError("OpenAI chat requires an Agnes session identity")
    state_dir = workdir / ".agnes"
    if state_dir.is_symlink():
        raise ValueError("The session state directory cannot be a symbolic link")
    state_dir.mkdir(mode=0o700, exist_ok=True)
    state_dir.chmod(0o700)
    database = state_dir / "openai-session.sqlite3"
    if database.is_symlink():
        raise ValueError("The session history cannot be a symbolic link")
    database.touch(mode=0o600, exist_ok=True)
    database.chmod(0o600)
    return SQLiteSession(session_id, database)


async def _settle_interrupted_history(session: SQLiteSession) -> None:
    items = await session.get_items()
    outputs = {i.get("call_id") for i in items if i.get("type") in ("function_call_output", "custom_tool_call_output")}
    pending = [
        {
            "type": f"{i['type']}_output",
            "call_id": i["call_id"],
            "output": "The run was interrupted. Execution may be incomplete; verify effects before retrying.",
        }
        for i in items
        if i.get("type") in ("function_call", "custom_tool_call") and i.get("call_id") not in outputs
    ]
    if pending:
        await session.add_items(pending)


async def _consume(stream, controls: _ToolControls, model_name: str, response_format: dict | None) -> bool:
    pieces = []
    messages = []
    async for event in stream.stream_events():
        if event.type == "raw_response_event" and event.data.type == "response.output_text.delta":
            pieces.append(event.data.delta)
            runner._emit({"type": "token", "text": event.data.delta})
        elif event.type == "run_item_stream_event" and event.name == "message_output_created":
            text = ItemHelpers.text_message_output(event.item)
            if text:
                messages.append(text)
    if controls.cancelled:
        return False
    content = "\n\n".join(messages) or "".join(pieces)
    if response_format is not None:
        from app.chat.structured_output import validate_async

        content = json.dumps(stream.final_output, ensure_ascii=False, separators=(",", ":"))
        valid, _, problem = await validate_async(content, response_format)
        if not valid:
            raise ModelBehaviorError(f"The response does not satisfy the requested schema: {problem}")
    elif not content and isinstance(stream.final_output, str):
        content = stream.final_output
    if not pieces and content:
        runner._emit({"type": "token", "text": content})
    usage = stream.context_wrapper.usage
    runner._emit(
        {
            "type": "assistant_message",
            "content": content,
            "tokens_in": max(0, usage.input_tokens - usage.input_tokens_details.cached_tokens),
            "tokens_out": usage.output_tokens,
            "cache_read_tokens": usage.input_tokens_details.cached_tokens,
            "cache_creation_tokens": getattr(usage.input_tokens_details, "cache_write_tokens", 0),
            "model": model_name,
        }
    )
    return True


async def openai_agent_loop(
    queue: asyncio.Queue[dict],
    workdir: Path,
    *,
    tool_calls_per_turn: int = 50,
    gate=None,
    question_gate=None,
    stop_signal=None,
) -> None:
    workdir = workdir.resolve()
    runner._guard_reserved_mcp_servers(workdir)
    session = _local_session(workdir)
    allowed_env = {
        "PATH",
        "HOME",
        "LANG",
        "LC_ALL",
        "TMPDIR",
        "AGNES_SERVER",
        "AGNES_SERVER_BASE",
        "AGNES_SESSION_ID",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "http_proxy",
        "https_proxy",
        "NO_PROXY",
        "no_proxy",
    }
    allowed_env.update(k for k in os.environ if k.startswith("GIT_CONFIG_"))
    client = NativeSandboxClient(inherit_host_environment=False, host_environment_allowlist=allowed_env)
    sandbox = await client.create(
        manifest=Manifest(root=str(workdir), extra_path_grants=(SandboxPathGrant(path=str(workdir)),))
    )
    pending = []
    dropped = set()
    next_frame = None
    noticed_chat = False
    timeout = float(os.environ.get("AGNES_PER_TOOL_CALL_SECONDS", "90"))
    try:
        async with AsyncExitStack() as stack:
            servers = await _mcp_servers(stack)
            while True:
                if pending:
                    frame = pending.pop(0)
                else:
                    if next_frame is None:
                        next_frame = asyncio.create_task(queue.get())
                    frame = await next_frame
                    next_frame = None
                kind = frame.get("type")
                if kind == "_eof":
                    return
                if kind != "user_msg":
                    continue
                turn_id = frame.get("turn_id")
                if turn_id in dropped:
                    dropped.discard(turn_id)
                    runner._emit({"type": "done"})
                    continue
                if stop_signal is not None:
                    stop_signal.reset()
                controls = _ToolControls(gate, question_gate, tool_calls_per_turn, timeout, workdir)
                facts = runner.RunFacts(engine="openai-agents")
                facts.begin_turn(turn_id)
                api = _api_for_frame(frame)
                await _validate_history_api(session, api)
                await _settle_interrupted_history(session)
                if api == "chat_completions" and not noticed_chat:
                    print(
                        "Experimental Chat Completions mode: native patch uses a JSON adapter; automatic compaction is unavailable; image support depends on the configured model.",
                        file=sys.stderr,
                        flush=True,
                    )
                    noticed_chat = True
                structured = frame.get("response_format") is not None
                output_type = _JsonOutput(frame["response_format"]) if structured else None
                instructions = _instructions(workdir, structured)
                model = _model_for_frame(frame)
                capabilities = [Compaction()] if api == "responses" else []
                if not runner._action_mode_active():
                    capabilities.extend(
                        [
                            Filesystem(configure_tools=_chat_filesystem_tools if api == "chat_completions" else None),
                            Shell(),
                        ]
                    )
                    if skills := _skills(workdir):
                        capabilities.append(skills)
                agent = _GovernedAgent(
                    name="Agnes",
                    model=model,
                    instructions=instructions,
                    tools=_application_tools(),
                    mcp_servers=servers,
                    mcp_config={"include_server_in_tool_names": True},
                    capabilities=capabilities,
                    model_settings=ModelSettings(store=False, parallel_tool_calls=False),
                    output_type=output_type,
                )
                stream = Runner.run_streamed(
                    agent,
                    frame.get("text", ""),
                    session=session,
                    context=controls,
                    max_turns=runner._max_turns_from_env() or tool_calls_per_turn + 1,
                    run_config=RunConfig(
                        tracing_disabled=True,
                        trace_include_sensitive_data=False,
                        sandbox=SandboxRunConfig(session=sandbox),
                    ),
                )
                turn = asyncio.create_task(
                    _consume(stream, controls, str(frame.get("model", "")), frame.get("response_format"))
                )
                stop = asyncio.create_task(stop_signal.stop_requested.wait()) if stop_signal is not None else None
                try:
                    while not turn.done():
                        if next_frame is None:
                            next_frame = asyncio.create_task(queue.get())
                        watched = {turn, next_frame}
                        if stop is not None:
                            watched.add(stop)
                        await asyncio.wait(watched, return_when=asyncio.FIRST_COMPLETED)
                        cancel = False
                        if stop is not None and stop.done():
                            stop = None
                            cancel = True
                            facts.note_cause("human_input_timeout")
                        if next_frame.done():
                            mid = next_frame.result()
                            next_frame = None
                            if mid.get("type") == "cancel":
                                target = mid.get("turn_id")
                                if not target or not turn_id or target == turn_id:
                                    cancel = True
                                    facts.note_cause("cancel_requested")
                                elif any(f.get("turn_id") == target for f in pending):
                                    dropped.add(target)
                            elif mid.get("type") == "approval_decision" and gate is not None:
                                gate.resolve(str(mid.get("request_id", "")), str(mid.get("decision", "")))
                            elif mid.get("type") == "question_answer" and question_gate is not None:
                                question_gate.resolve(str(mid.get("request_id", "")), runner._question_outcome(mid))
                            else:
                                pending.append(mid)
                        if cancel:
                            controls.cancelled = True
                            stream.cancel()
                            if gate is not None:
                                gate.cancel_all()
                            if question_gate is not None:
                                question_gate.cancel_all()
                            await sandbox.pty_terminate_all()
                    completed = await turn
                    if completed:
                        facts.observe_result(
                            SimpleNamespace(
                                subtype="success", stop_reason="end_turn", is_error=False, num_turns=stream.current_turn
                            )
                        )
                    else:
                        await _settle_interrupted_history(session)
                    facts.emit_end(stream_broken=not completed)
                except _ToolBudgetExceeded:
                    facts.note_cause("tool_call_budget")
                    await _settle_interrupted_history(session)
                    facts.emit_end(stream_broken=True)
                except MaxTurnsExceeded:
                    facts.note_cause("tool_call_budget")
                    runner._emit(
                        {
                            "type": "confirmation_required",
                            "reason": "tool_call_budget",
                            "budget": runner._max_turns_from_env() or tool_calls_per_turn + 1,
                        }
                    )
                    await _settle_interrupted_history(session)
                    facts.emit_end(stream_broken=True)
                except RateLimitError as exc:
                    detail = exc.body.get("detail") if isinstance(exc.body, dict) else None
                    code = detail.get("code") if isinstance(detail, dict) else None
                    messages = {
                        "run_budget_exhausted": "This agent has reached its run budget.",
                        "budget_exhausted": "This agent has reached its monthly token budget.",
                    }
                    if not isinstance(code, str) or code not in messages:
                        facts.emit_end(crashed=True)
                        raise
                    runner._emit({"type": "error", "kind": code, "message": messages[code]})
                    await _settle_interrupted_history(session)
                    facts.observe_result(
                        SimpleNamespace(
                            subtype="error_during_execution",
                            is_error=True,
                            api_error_status=429,
                            num_turns=stream.current_turn,
                        )
                    )
                    facts.emit_end()
                except Exception:
                    facts.emit_end(crashed=True)
                    raise
                finally:
                    if stop is not None:
                        stop.cancel()
                        await asyncio.gather(stop, return_exceptions=True)
                    if not turn.done():
                        controls.cancelled = True
                        stream.cancel()
                        turn.cancel()
                        await asyncio.gather(turn, return_exceptions=True)
                    if gate is not None:
                        gate.cancel_all()
                    if question_gate is not None:
                        question_gate.cancel_all()
                    await model.close()
                runner._emit({"type": "done"})
    finally:
        if next_frame is not None:
            next_frame.cancel()
            await asyncio.gather(next_frame, return_exceptions=True)
        await sandbox.shutdown()
        session.close()
