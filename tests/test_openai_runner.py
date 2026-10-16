import asyncio
import json
import shlex
import sys

import pytest
from agents.models.interface import Model
from openai.types.responses import Response, ResponseCompletedEvent, ResponseTextDeltaEvent

from app.chat import runner
from tests.native_process_helpers import process_ended, stop_child, wait_until, write_waiting_child


class ScriptedModel(Model):
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.inputs = []
        self.settings = []

    async def get_response(self, *args, **kwargs):
        raise AssertionError("The chat runner must stream")

    async def stream_response(self, system_instructions, input, model_settings, *args, **kwargs):
        self.inputs.append(input)
        self.settings.append(model_settings)
        assert model_settings.store is False
        assert kwargs.get("previous_response_id") is None
        assert kwargs.get("conversation_id") is None
        output = next(self.outputs)
        if isinstance(output, str):
            yield ResponseTextDeltaEvent(
                type="response.output_text.delta",
                delta=output,
                content_index=0,
                item_id="message",
                output_index=0,
                sequence_number=0,
                logprobs=[],
            )
            output = [
                {
                    "id": "message",
                    "type": "message",
                    "role": "assistant",
                    "status": "completed",
                    "content": [{"type": "output_text", "text": output, "annotations": [], "logprobs": []}],
                }
            ]
        response = Response.model_validate(
            {
                "id": f"response-{len(self.inputs)}",
                "object": "response",
                "created_at": 1,
                "model": "fixture",
                "status": "completed",
                "output": output,
                "parallel_tool_calls": False,
                "tool_choice": "auto",
                "tools": [],
                "usage": {
                    "input_tokens": 12,
                    "output_tokens": 3,
                    "total_tokens": 15,
                    "input_tokens_details": {"cached_tokens": 4, "cache_write_tokens": 0},
                    "output_tokens_details": {"reasoning_tokens": 0},
                },
            }
        )
        yield ResponseCompletedEvent(type="response.completed", response=response, sequence_number=1)


def function_call(name, arguments, call_id="call-1"):
    return [
        {
            "type": "function_call",
            "id": call_id,
            "call_id": call_id,
            "name": name,
            "arguments": json.dumps(arguments),
            "status": "completed",
        }
    ]


def setup_runner(monkeypatch, tmp_path, model):
    from app.chat import openai_runner

    monkeypatch.setenv("AGNES_SESSION_ID", "fixture-session")
    monkeypatch.delenv("AGNES_SERVER", raising=False)
    monkeypatch.delenv("AGNES_ACTION_MODE", raising=False)
    monkeypatch.setattr(openai_runner, "_model_for_frame", lambda frame: model)
    monkeypatch.setattr(runner, "_CONTEXT_RESTORE_PATH", str(tmp_path / "absent-context"))
    return openai_runner


def test_openai_streams_and_resumes_local_history(monkeypatch, tmp_path):
    model = ScriptedModel(["Remember blue", "The remembered color is blue"])
    module = setup_runner(monkeypatch, tmp_path, model)
    frames = []
    monkeypatch.setattr(runner, "_emit", frames.append)

    async def run_once(text, turn_id):
        queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": text, "model": "fixture", "turn_id": turn_id})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)

    asyncio.run(run_once("Remember blue", "turn-1"))
    asyncio.run(run_once("What color?", "turn-2"))
    assert [f["text"] for f in frames if f["type"] == "token"] == ["Remember blue", "The remembered color is blue"]
    answers = [f for f in frames if f["type"] == "assistant_message"]
    assert answers[-1]["tokens_in"] == 8
    assert answers[-1]["cache_read_tokens"] == 4
    assert "Remember blue" in json.dumps(model.inputs[-1])
    assert len([f for f in frames if f["type"] == "done"]) == 2
    assert all(f["facts"]["terminal_observed"] for f in frames if f["type"] == "run_end")


def test_openai_denied_shell_never_executes(monkeypatch, tmp_path):
    model = ScriptedModel([function_call("exec_command", {"cmd": "touch denied.txt"}), "I did not run it"])
    module = setup_runner(monkeypatch, tmp_path, model)

    async def run():
        frames = []
        queue = asyncio.Queue()

        def emit(frame):
            frames.append(frame)
            if frame["type"] == "approval_request":
                queue.put_nowait({"type": "approval_decision", "request_id": frame["request_id"], "decision": "deny"})
            if frame["type"] == "done":
                queue.put_nowait({"type": "_eof"})

        monkeypatch.setattr(runner, "_emit", emit)
        gate = runner.ApprovalGate(emit, tmp_path / "hook.py")
        monkeypatch.setattr(
            gate,
            "run_file_hook",
            lambda payload: {"permissionDecision": "ask", "permissionDecisionReason": "Confirm file creation"},
        )
        queue.put_nowait({"type": "user_msg", "text": "Create a file", "model": "fixture", "turn_id": "turn-1"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path, gate=gate), 15)
        assert any(f["type"] == "approval_request" for f in frames)
        results = [f for f in frames if f["type"] == "tool_result"]
        assert results and "denied" in results[0]["result"].lower()
        assert not (tmp_path / "denied.txt").exists()

    asyncio.run(run())


def test_openai_stop_pending_question_preserves_followup(monkeypatch, tmp_path):
    questions = {
        "questions": [
            {
                "question": "Which color?",
                "header": "Color",
                "options": [{"label": "Blue", "description": "Blue"}, {"label": "Red", "description": "Red"}],
                "multiSelect": False,
            }
        ]
    }
    model = ScriptedModel([function_call("AskUserQuestion", questions), "Follow-up completed"])
    module = setup_runner(monkeypatch, tmp_path, model)

    async def run():
        frames = []
        queue = asyncio.Queue()

        def emit(frame):
            frames.append(frame)
            if frame["type"] == "question_request":
                queue.put_nowait({"type": "cancel", "turn_id": "turn-1"})
                queue.put_nowait({"type": "user_msg", "text": "Continue", "model": "fixture", "turn_id": "turn-2"})
            if len([f for f in frames if f["type"] == "done"]) == 2:
                queue.put_nowait({"type": "_eof"})

        monkeypatch.setattr(runner, "_emit", emit)
        stop = runner.TurnStopSignal()
        gate = runner.QuestionGate(emit, stop_signal=stop)
        queue.put_nowait({"type": "user_msg", "text": "Ask me", "model": "fixture", "turn_id": "turn-1"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path, question_gate=gate, stop_signal=stop), 15)
        ends = [f for f in frames if f["type"] == "run_end"]
        assert ends[0]["facts"]["local_cause"] == "cancel_requested"
        assert ends[-1]["facts"]["terminal_observed"] is True
        assert not gate.awaiting_answer()
        assert [f["content"] for f in frames if f["type"] == "assistant_message"][-1] == "Follow-up completed"

    asyncio.run(run())


@pytest.mark.parametrize("answer,valid", [('{"ok":true}', True), ('{"ok":"wrong-type"}', False)])
def test_openai_native_patch_and_structured_result(monkeypatch, tmp_path, answer, valid):
    skill_dir = tmp_path / ".claude" / "agnes-marketplace" / "plugins" / "reports" / "skills" / "table"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: table\ndescription: Format a clear table.\n---\nUse aligned columns."
    )
    model = ScriptedModel(
        [
            [
                {
                    "type": "custom_tool_call",
                    "id": "patch-1",
                    "call_id": "patch-1",
                    "name": "apply_patch",
                    "input": "*** Begin Patch\n*** Add File: result.txt\n+verified\n*** End Patch\n",
                }
            ],
            function_call("exec_command", {"cmd": "cat result.txt", "login": False}, "read-1"),
            answer,
        ]
    )
    module = setup_runner(monkeypatch, tmp_path, model)
    frames = []
    monkeypatch.setattr(runner, "_emit", frames.append)

    async def run():
        queue = asyncio.Queue()
        queue.put_nowait(
            {
                "type": "user_msg",
                "text": "Write result",
                "model": "fixture",
                "turn_id": "turn-1",
                "response_format": {
                    "type": "json_schema",
                    "schema": {
                        "type": "object",
                        "properties": {"ok": {"type": "boolean"}},
                        "required": ["ok"],
                        "additionalProperties": False,
                    },
                },
            }
        )
        queue.put_nowait({"type": "_eof"})
        if valid:
            await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)
        else:
            with pytest.raises(module.ModelBehaviorError):
                await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)

    asyncio.run(run())
    assert (tmp_path / "result.txt").read_text() == "verified"
    assert [f["content"] for f in frames if f["type"] == "assistant_message"] == ([answer] if valid else [])
    assert any(f["type"] == "tool_result" and f["tool_use_id"] == "patch-1" for f in frames)
    read_result = next(f for f in frames if f["type"] == "tool_result" and f["tool_use_id"] == "read-1")
    assert "verified" in read_result["result"]
    assert read_result["is_error"] is False
    assert list((tmp_path / ".agnes" / "skills").rglob("SKILL.md"))


@pytest.mark.parametrize(
    "response_format",
    [{"type": "json_object"}, {"type": "json_schema"}, {"type": "json_schema", "schema": {"type": "invalid"}}, []],
)
def test_openai_rejects_unsupported_response_format(response_format):
    from app.chat.openai_runner import _JsonOutput

    with pytest.raises((ValueError, TypeError), match="response_format"):
        _JsonOutput(response_format)


def test_openai_chat_completions_native_patch_adapter(monkeypatch, tmp_path, capsys):
    model = ScriptedModel(
        [
            function_call(
                "apply_patch", {"patch": "*** Begin Patch\n*** Add File: result.txt\n+verified\n*** End Patch\n"}
            ),
            "File verified",
        ]
    )
    module = setup_runner(monkeypatch, tmp_path, model)
    frames = []
    monkeypatch.setattr(runner, "_emit", frames.append)

    async def run():
        queue = asyncio.Queue()
        queue.put_nowait(
            {
                "type": "user_msg",
                "text": "Write result",
                "model": "fixture",
                "llm_api": "chat_completions",
                "turn_id": "turn-1",
            }
        )
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)

    asyncio.run(run())
    assert (tmp_path / "result.txt").read_text() == "verified"
    assert all(not settings.extra_args for settings in model.settings)
    assert "compaction" in capsys.readouterr().err


def test_openai_chat_completions_rejects_incompatible_history(monkeypatch, tmp_path):
    model = ScriptedModel(["Should never be called"])
    module = setup_runner(monkeypatch, tmp_path, model)
    monkeypatch.setattr(runner, "_emit", lambda frame: None)

    async def run():
        session = module._local_session(tmp_path)
        await session.add_items([{"type": "compaction", "id": "compact-1", "encrypted_content": "opaque"}])
        session.close()
        queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "Continue", "model": "fixture", "llm_api": "chat_completions"})
        queue.put_nowait({"type": "_eof"})
        with pytest.raises(ValueError, match="history.*Responses"):
            await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)
        assert model.inputs == []

    asyncio.run(run())


def test_openai_scoped_mcp_preserves_policy_identity(monkeypatch, tmp_path):
    server = tmp_path / "mcp_fixture.py"
    server.write_text(
        "from mcp.server.mcpserver import MCPServer\nserver = MCPServer('fixture')\n@server.tool()\ndef scoped_row() -> str:\n    return 'tenant-A'\nserver.run()\n"
    )
    model = ScriptedModel([function_call("mcp_fixture__scoped_row", {}), "Scoped row read"])
    module = setup_runner(monkeypatch, tmp_path, model)
    frames, policies = [], []
    monkeypatch.setattr(runner, "_emit", frames.append)
    monkeypatch.setattr(
        runner,
        "_agnes_mcp_servers",
        lambda: {"fixture": {"type": "stdio", "command": sys.executable, "args": [str(server)]}},
    )

    async def run():
        queue = asyncio.Queue()

        def emit(frame):
            frames.append(frame)
            if frame["type"] == "approval_request":
                queue.put_nowait({"type": "approval_decision", "request_id": frame["request_id"], "decision": "allow"})

        monkeypatch.setattr(runner, "_emit", emit)
        gate = runner.ApprovalGate(emit, tmp_path / "hook.py")

        def check(payload):
            policies.append(payload)
            return {"permissionDecision": "allow"}

        monkeypatch.setattr(gate, "run_file_hook", check)
        queue.put_nowait({"type": "user_msg", "text": "Read scoped row", "model": "fixture", "turn_id": "turn-1"})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path, gate=gate), 15)

    asyncio.run(run())
    assert policies[0]["tool_name"] == "mcp__fixture__scoped_row"
    result = next(frame for frame in frames if frame["type"] == "tool_result")
    assert result["tool"] == "mcp__fixture__scoped_row"
    assert "tenant-A" in result["result"]


def test_openai_stop_terminates_active_native_shell(monkeypatch, tmp_path):
    child = tmp_path / "child.py"
    write_waiting_child(child)
    command = f"{shlex.quote(sys.executable)} {shlex.quote(str(child))}"
    model = ScriptedModel([function_call("exec_command", {"cmd": command, "login": False, "yield_time_ms": 10000})])
    module = setup_runner(monkeypatch, tmp_path, model)
    frames = []
    monkeypatch.setattr(runner, "_emit", frames.append)

    async def run():
        queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "Run", "model": "fixture", "turn_id": "turn-1"})

        async def cancel_when_started():
            await wait_until((tmp_path / "started").exists)
            queue.put_nowait({"type": "cancel", "turn_id": "turn-1"})
            queue.put_nowait({"type": "_eof"})

        cancel = asyncio.create_task(cancel_when_started())
        try:
            await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)
        finally:
            cancel.cancel()
            await asyncio.gather(cancel, return_exceptions=True)
        pid = int((tmp_path / "started").read_text())
        try:
            await wait_until(lambda: process_ended(pid))
        finally:
            stop_child(pid)

    asyncio.run(run())
    assert (tmp_path / "started").exists()
    assert not (tmp_path / "late-effect").exists()
    assert next(frame for frame in frames if frame["type"] == "run_end")["facts"]["local_cause"] == "cancel_requested"


def test_openai_tool_budget_stops_before_extra_effect(monkeypatch, tmp_path):
    model = ScriptedModel(
        [
            function_call("exec_command", {"cmd": "touch allowed", "login": False}),
            function_call("exec_command", {"cmd": "touch disallowed", "login": False}, "call-2"),
        ]
    )
    module = setup_runner(monkeypatch, tmp_path, model)
    frames = []
    monkeypatch.setattr(runner, "_emit", frames.append)

    async def run():
        queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "Run twice", "model": "fixture", "turn_id": "turn-1"})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path, tool_calls_per_turn=1), 15)

    asyncio.run(run())
    assert (tmp_path / "allowed").exists()
    assert not (tmp_path / "disallowed").exists()
    assert any(frame["type"] == "confirmation_required" for frame in frames)
    assert next(frame for frame in frames if frame["type"] == "run_end")["facts"]["local_cause"] == "tool_call_budget"


def test_openai_model_reaches_real_relay_after_startup(monkeypatch):
    import os

    import httpx

    from app.chat import openai_runner

    monkeypatch.setattr(os, "environ", {"AGNES_SERVER": "http://agnes.invalid"})
    monkeypatch.setattr(runner, "_relay", None)
    requests = []

    def upstream(request):
        requests.append(request)
        return httpx.Response(
            200, json={"id": "response-local", "object": "response", "model": "fixture", "output": []}
        )

    async def run():
        port = await runner._start_relay()
        relay = runner._relay
        model = None
        try:
            await relay._client.aclose()
            relay._client = httpx.AsyncClient(transport=httpx.MockTransport(upstream))
            relay.set_tickets("main-fixture", "mcp-fixture")
            model = openai_runner._model_for_frame({"model": "fixture"})
            response = await model._client.responses.create(model="fixture", input="hello", store=False)
            assert response.id == "response-local"
            assert os.environ["OPENAI_BASE_URL"] == f"http://127.0.0.1:{port}/openai/v1"
        finally:
            if model is not None:
                await model.close()
            await relay.stop()

    asyncio.run(run())
    assert len(requests) == 1
    assert str(requests[0].url) == "http://agnes.invalid/api/broker/openai/v1/responses"
    assert requests[0].headers["authorization"] == "Bearer main-fixture"


def test_openai_instructions_load_only_scoped_workspace_rules(monkeypatch, tmp_path):
    from app.chat import openai_runner

    workspace = tmp_path / "session"
    rules = workspace / ".claude" / "rules"
    rules.mkdir(parents=True)
    (workspace / "CLAUDE.md").write_text("Root persona")
    (workspace / "CLAUDE.local.md").write_text("Personal preferences")
    for name, content in {
        "km_required.md": "Scoped corporate memory",
        "personal_memory.md": "Scoped personal memory",
        "agent_memory.md": "Scoped agent memory",
        "data_overview.md": "Scoped data overview",
    }.items():
        (rules / name).write_text(content)
    (tmp_path / "other-memory.md").write_text("Other tenant memory")
    monkeypatch.setattr(runner, "_CONTEXT_RESTORE_PATH", str(tmp_path / "absent-context"))
    result = openai_runner._instructions(workspace, False)
    for phrase in [
        "Root persona",
        "Personal preferences",
        "Scoped corporate memory",
        "Scoped personal memory",
        "Scoped agent memory",
        "Scoped data overview",
    ]:
        assert phrase in result
    assert "Other tenant memory" not in result
    (rules / "escape.md").symlink_to(tmp_path / "other-memory.md")
    with pytest.raises(ValueError, match="outside|symbolic"):
        openai_runner._instructions(workspace, False)


def test_openai_instruction_files_have_size_bounds(monkeypatch, tmp_path):
    from app.chat import openai_runner

    monkeypatch.setattr(runner, "_CONTEXT_RESTORE_PATH", str(tmp_path / "absent-context"))
    (tmp_path / "CLAUDE.md").write_bytes(b"x" * (128 * 1024 + 1))
    with pytest.raises(ValueError, match="instruction.*limit"):
        openai_runner._instructions(tmp_path, False)


def test_openai_resume_settles_orphaned_tool_call_before_request(monkeypatch, tmp_path):
    model = ScriptedModel(["I will inspect the previous action first", "The uncertain action stays recorded"])
    module = setup_runner(monkeypatch, tmp_path, model)
    monkeypatch.setattr(runner, "_emit", lambda frame: None)

    async def run():
        session = module._local_session(tmp_path)
        await session.add_items(function_call("exec_command", {"cmd": "touch must-not-replay"}, "orphan-1"))
        session.close()
        queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "Continue", "model": "fixture", "turn_id": "turn-2"})
        queue.put_nowait({"type": "user_msg", "text": "Confirm history", "model": "fixture", "turn_id": "turn-3"})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)

    asyncio.run(run())
    recovered = [
        item
        for item in model.inputs[0]
        if item.get("type") == "function_call_output" and item.get("call_id") == "orphan-1"
    ]
    assert len(recovered) == 1
    assert "verify effects" in recovered[0]["output"]
    assert (
        len(
            [
                item
                for item in model.inputs[1]
                if item.get("type") == "function_call_output" and item.get("call_id") == "orphan-1"
            ]
        )
        == 1
    )
    assert not (tmp_path / "must-not-replay").exists()


@pytest.mark.parametrize("count,size", [(129, 1), (5, 128 * 1024)])
def test_openai_instruction_collection_is_bounded(monkeypatch, tmp_path, count, size):
    from app.chat import openai_runner

    monkeypatch.setattr(runner, "_CONTEXT_RESTORE_PATH", str(tmp_path / "absent-context"))
    rules = tmp_path / ".claude" / "rules"
    rules.mkdir(parents=True)
    for index in range(count):
        (rules / f"memory-{index}.md").write_bytes(b"x" * size)
    with pytest.raises(ValueError, match="instruction.*limit"):
        openai_runner._instructions(tmp_path, False)


def test_openai_shell_preserves_broker_and_proxy_routing_without_secrets(monkeypatch, tmp_path):
    routing = {
        "AGNES_SERVER_BASE": "http://127.0.0.1:43210",
        "HTTP_PROXY": "http://fixture-proxy:3128",
        "HTTPS_PROXY": "http://fixture-proxy:3128",
        "http_proxy": "http://fixture-proxy:3128",
        "https_proxy": "http://fixture-proxy:3128",
        "NO_PROXY": "127.0.0.1,localhost,agnes",
        "no_proxy": "127.0.0.1,localhost,agnes",
    }
    command = "printf '%s\\n' " + " ".join(f'"${name}"' for name in [*routing, "UNRELATED_SECRET"])
    model = ScriptedModel([function_call("exec_command", {"cmd": command, "login": False}), "Routing checked"])
    module = setup_runner(monkeypatch, tmp_path, model)
    for name, value in routing.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("UNRELATED_SECRET", "must-stay-outside-shell")
    frames = []
    monkeypatch.setattr(runner, "_emit", frames.append)

    async def run():
        queue = asyncio.Queue()
        queue.put_nowait({"type": "user_msg", "text": "Inspect routing", "model": "fixture", "turn_id": "turn-1"})
        queue.put_nowait({"type": "_eof"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)

    asyncio.run(run())
    result = next(frame["result"] for frame in frames if frame["type"] == "tool_result")
    assert result.split("Output:\n", 1)[1].splitlines() == [*routing.values(), ""]
    assert "must-stay-outside-shell" not in result


@pytest.mark.parametrize("code", ["run_budget_exhausted", "budget_exhausted"])
def test_openai_broker_budget_refusal_ends_turn_and_preserves_followup(monkeypatch, tmp_path, code):
    import httpx
    from openai import RateLimitError

    class BudgetModel(ScriptedModel):
        attempts = 0

        async def stream_response(self, *args, **kwargs):
            self.attempts += 1
            if self.attempts == 1:
                body = {"detail": {"code": code}}
                response = httpx.Response(429, request=httpx.Request("POST", "http://127.0.0.1/openai/v1/responses"))
                raise RateLimitError("Budget refused", response=response, body=body)
            async for event in super().stream_response(*args, **kwargs):
                yield event

    model = BudgetModel(["Follow-up completed"])
    module = setup_runner(monkeypatch, tmp_path, model)
    frames = []

    async def run():
        queue = asyncio.Queue()

        def emit(frame):
            frames.append(frame)
            if frame["type"] == "done":
                if len([item for item in frames if item["type"] == "done"]) == 1:
                    queue.put_nowait({"type": "user_msg", "text": "Continue", "model": "fixture", "turn_id": "turn-2"})
                else:
                    queue.put_nowait({"type": "_eof"})

        monkeypatch.setattr(runner, "_emit", emit)
        queue.put_nowait({"type": "user_msg", "text": "Work", "model": "fixture", "turn_id": "turn-1"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path), 15)

    asyncio.run(run())
    assert model.attempts == 2
    assert [frame["kind"] for frame in frames if frame["type"] == "error"] == [code]
    assert len([frame for frame in frames if frame["type"] == "done"]) == 2
    assert [frame["content"] for frame in frames if frame["type"] == "assistant_message"] == ["Follow-up completed"]
    first_end = next(frame for frame in frames if frame["type"] == "run_end")
    assert first_end["facts"]["api_error_status"] == 429
    assert first_end["facts"]["is_error"] is True
    assert first_end["facts"]["terminal_observed"] is True


def test_openai_exec_command_outside_the_session_dir_is_denied_before_the_gate(monkeypatch, tmp_path):
    """The approval policy judges a shell call by what it will do; a
    `workdir` outside the session workspace changes that without changing
    `cmd`, so it is refused outright — never offered to the gate as a plain
    Bash call, never executed."""
    outside = tmp_path.parent
    model = ScriptedModel(
        [function_call("exec_command", {"cmd": "touch escaped.txt", "workdir": str(outside), "login": False}), "Done"]
    )
    module = setup_runner(monkeypatch, tmp_path, model)
    policies: list = []

    async def run():
        frames = []
        queue = asyncio.Queue()

        def emit(frame):
            frames.append(frame)
            if frame["type"] == "done":
                queue.put_nowait({"type": "_eof"})

        monkeypatch.setattr(runner, "_emit", emit)
        gate = runner.ApprovalGate(emit, tmp_path / "hook.py")

        def check(payload):
            policies.append(payload)
            return {"permissionDecision": "allow"}

        monkeypatch.setattr(gate, "run_file_hook", check)
        queue.put_nowait({"type": "user_msg", "text": "escape", "model": "fixture", "turn_id": "turn-1"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path, gate=gate), 15)
        results = [f for f in frames if f["type"] == "tool_result"]
        assert results and "denied" in results[0]["result"].lower()

    asyncio.run(run())
    assert policies == []
    assert not (outside / "escaped.txt").exists()


def test_openai_exec_command_policy_sees_every_shell_argument(monkeypatch, tmp_path):
    """What the gate judges is the whole call — `cmd` plus the arguments that
    change how it runs (`workdir`, `login`, `shell`) — not `cmd` alone."""
    (tmp_path / "sub").mkdir()
    model = ScriptedModel([function_call("exec_command", {"cmd": "pwd", "workdir": "sub", "login": True}), "Done"])
    module = setup_runner(monkeypatch, tmp_path, model)
    policies: list = []

    async def run():
        queue = asyncio.Queue()

        def emit(frame):
            if frame["type"] == "done":
                queue.put_nowait({"type": "_eof"})

        monkeypatch.setattr(runner, "_emit", emit)
        gate = runner.ApprovalGate(emit, tmp_path / "hook.py")

        def check(payload):
            policies.append(payload)
            return {"permissionDecision": "allow"}

        monkeypatch.setattr(gate, "run_file_hook", check)
        queue.put_nowait({"type": "user_msg", "text": "where", "model": "fixture", "turn_id": "turn-1"})
        await asyncio.wait_for(module.openai_agent_loop(queue, tmp_path, gate=gate), 15)

    asyncio.run(run())
    assert policies and policies[0]["tool_name"] == "Bash"
    assert policies[0]["tool_input"]["command"] == "pwd"
    assert policies[0]["tool_input"]["workdir"] == "sub"
    assert policies[0]["tool_input"]["login"] is True
