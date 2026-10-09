"""Tests for the AG-UI SSE event vocabulary mapper (app/api/agent_sse.py).

Pure module: no I/O, no manager. Maps internal chat frame dicts (as emitted
by app/chat/manager.py's runner/broadcast pipeline) to AG-UI event dicts,
and serializes SSE records.
"""

import ast
import json
import pathlib

from app.api.agent_sse import SSE_TERMINAL_TYPES, frame_to_agui, sse_bytes


class TestFrameToAgui:
    def test_ready_maps_to_run_started(self):
        assert frame_to_agui({"type": "ready"}) == {"type": "RUN_STARTED"}

    def test_token_maps_to_text_message_content(self):
        # CRITICAL: the real runner token frame carries `text`, NOT
        # `content` (app/chat/runner.py: `_emit({"type": "token",
        # "text": piece})`) — same class of field-name trap the tool_call
        # case below calls out. Reading `content` here yielded
        # `delta: None` on every streamed token, which is why
        # `agnes chat <slug> --once` printed "(no answer)" while the
        # answer itself arrived intact in the trailing TEXT_MESSAGE_END.
        assert frame_to_agui({"type": "token", "text": "he"}) == {
            "type": "TEXT_MESSAGE_CONTENT",
            "delta": "he",
        }

    def test_token_without_text_maps_to_none_delta(self):
        assert frame_to_agui({"type": "token"}) == {
            "type": "TEXT_MESSAGE_CONTENT",
            "delta": None,
        }

    def test_assistant_message_maps_to_text_message_end(self):
        assert frame_to_agui({"type": "assistant_message", "content": "hello world"}) == {
            "type": "TEXT_MESSAGE_END",
            "content": "hello world",
        }

    def test_tool_call_maps_to_tool_call_start_with_tool_and_args_fields(self):
        # CRITICAL: the real runner tool-call frame carries `tool`/`args`,
        # NOT `name`/`input` (verified against app/chat/manager.py's
        # _pump_subprocess_to_ws audit block, ~line 1735-1736).
        frame = {"type": "tool_call", "tool": "bash", "args": {"command": "ls"}}
        assert frame_to_agui(frame) == {
            "type": "TOOL_CALL_START",
            "name": "bash",
            "args": {"command": "ls"},
        }

    def test_tool_call_missing_fields_maps_to_none_values(self):
        assert frame_to_agui({"type": "tool_call"}) == {
            "type": "TOOL_CALL_START",
            "name": None,
            "args": None,
        }

    def test_tool_events_carry_the_id_the_approval_events_carry(self):
        # APPROVAL_REQUEST/RESOLVED name the gated call by `tool_use_id`; a
        # client can only put the decision on the right row if the tool
        # events carry the same key — several calls often share a name.
        start = frame_to_agui({"type": "tool_call", "tool": "Bash", "args": {}, "tool_use_id": "toolu_1"})
        end = frame_to_agui({"type": "tool_result", "result": "ok", "tool_use_id": "toolu_1"})
        resolved = frame_to_agui(
            {"type": "approval_resolved", "request_id": "appr-1", "decision": "allow", "tool_use_id": "toolu_1"}
        )
        assert start["tool_use_id"] == end["tool_use_id"] == resolved["tool_use_id"] == "toolu_1"

    def test_tool_result_maps_to_tool_call_end(self):
        frame = {"type": "tool_result", "result": "ok"}
        assert frame_to_agui(frame) == {"type": "TOOL_CALL_END", "result": "ok"}

    def test_tool_call_end_carries_the_tool_name_when_the_frame_has_it(self):
        # A client that joined mid-turn never saw TOOL_CALL_START, so the end
        # event has to name its tool itself (same value as START's `name`).
        end = frame_to_agui({"type": "tool_result", "result": "ok", "tool": "Bash", "tool_use_id": "toolu_1"})
        assert end == {"type": "TOOL_CALL_END", "result": "ok", "name": "Bash", "tool_use_id": "toolu_1"}

    def test_done_maps_to_run_finished(self):
        assert frame_to_agui({"type": "done"}) == {"type": "RUN_FINISHED"}

    def test_error_maps_to_run_error_with_message(self):
        frame = {"type": "error", "message": "boom"}
        assert frame_to_agui(frame) == {"type": "RUN_ERROR", "message": "boom"}

    def test_cancelled_maps_to_run_error_with_cancelled_code(self):
        assert frame_to_agui({"type": "cancelled"}) == {
            "type": "RUN_ERROR",
            "message": "cancelled",
            "code": "cancelled",
        }

    def test_session_renamed_dropped(self):
        assert frame_to_agui({"type": "session_renamed", "title": "x"}) is None

    def test_activity_frame_dropped(self):
        assert frame_to_agui({"type": "activity", "kind": "starting"}) is None
        assert frame_to_agui({"type": "activity", "kind": "thinking"}) is None
        assert frame_to_agui({"type": "activity", "kind": "tool_input", "tool": "query", "tool_use_id": "c1"}) is None

    def test_unknown_frame_dropped(self):
        assert frame_to_agui({"type": "some_future_frame_type"}) is None

    def test_missing_type_dropped(self):
        assert frame_to_agui({}) is None

    def test_approval_request_maps_to_approval_request(self):
        # Field names are the runner frame's own (app/chat/runner.py's
        # ApprovalGate.__call__ emits exactly these five).
        frame = {
            "type": "approval_request",
            "request_id": "appr-1-abc",
            "tool": "Bash",
            "command": "rm -rf /tmp/x",
            "reason": "destructive",
            "timeout_seconds": 300,
            "attended": True,
        }
        assert frame_to_agui(frame) == {
            "type": "APPROVAL_REQUEST",
            "request_id": "appr-1-abc",
            "tool": "Bash",
            "command": "rm -rf /tmp/x",
            "reason": "destructive",
            "timeout_seconds": 300,
        }

    def test_approval_request_forwards_a_plan_when_there_is_one(self):
        # A plan exit's card is told apart from a command's by this FIELD,
        # so it has to survive the mapping — the one-line `command` preview
        # is not the plan and cannot stand in for it.
        plan = "# Rename the widget\n\n1. Rename it\n2. Update the callers"
        out = frame_to_agui(
            {
                "type": "approval_request",
                "request_id": "appr-1-abc",
                "tool": "ExitPlanMode",
                "command": "Rename the widget",
                "reason": "the agent has finished planning",
                "timeout_seconds": 300,
                "plan": plan,
            }
        )
        assert out["plan"] == plan
        assert out["tool"] == "ExitPlanMode"

    def test_approval_request_omits_plan_when_there_is_none(self):
        # Optional on the wire, not null-filled: a client checks presence.
        out = frame_to_agui({"type": "approval_request", "request_id": "a1", "tool": "Bash", "command": "ls"})
        assert "plan" not in out

    def test_approval_frames_forward_the_tool_use_id(self):
        # What lets a client stamp the decision onto the tool row it gated.
        req = frame_to_agui({"type": "approval_request", "request_id": "a1", "tool": "Bash", "tool_use_id": "toolu_1"})
        assert req["tool_use_id"] == "toolu_1"
        res = frame_to_agui(
            {"type": "approval_resolved", "request_id": "a1", "decision": "allow", "tool_use_id": "toolu_1"}
        )
        assert res["tool_use_id"] == "toolu_1"
        # Optional on the wire, like every other optional here.
        assert "tool_use_id" not in frame_to_agui({"type": "approval_request", "request_id": "a1"})
        assert "tool_use_id" not in frame_to_agui({"type": "approval_resolved", "request_id": "a1", "decision": "deny"})

    def test_approval_request_never_forwards_attended(self):
        # `attended` is server-internal bookkeeping (ChatManager._approval_attended);
        # a client must never read it as a claim about itself.
        assert "attended" not in frame_to_agui({"type": "approval_request", "attended": False})

    def test_approval_resolved_minimal(self):
        assert frame_to_agui({"type": "approval_resolved", "request_id": "a1", "decision": "allow"}) == {
            "type": "APPROVAL_RESOLVED",
            "request_id": "a1",
            "decision": "allow",
        }

    def test_approval_resolved_with_reason_and_remembered(self):
        frame = {
            "type": "approval_resolved",
            "request_id": "a1",
            "decision": "allow_session",
            "reason": "the sandbox restarted before this was answered",
            "remembered": True,
        }
        assert frame_to_agui(frame) == {
            "type": "APPROVAL_RESOLVED",
            "request_id": "a1",
            "decision": "allow_session",
            "reason": "the sandbox restarted before this was answered",
            "remembered": True,
        }

    def test_approval_resolved_omits_absent_optionals(self):
        out = frame_to_agui({"type": "approval_resolved", "request_id": "a1", "decision": "deny"})
        assert "reason" not in out and "remembered" not in out

    def test_question_request_forwards_questions_verbatim(self):
        questions = [
            {
                "question": "Which environment?",
                "header": "Target",
                "options": [{"label": "staging", "description": "safe"}, {"label": "prod"}],
                "multiSelect": False,
            }
        ]
        assert frame_to_agui(
            {"type": "question_request", "request_id": "q1", "questions": questions, "timeout_seconds": 300}
        ) == {
            "type": "QUESTION_REQUEST",
            "request_id": "q1",
            "questions": questions,
            "timeout_seconds": 300,
        }

    def test_question_resolved_answered_carries_answers(self):
        assert frame_to_agui(
            {
                "type": "question_resolved",
                "request_id": "q1",
                "decision": "answered",
                "answers": {"Which environment?": "staging"},
            }
        ) == {
            "type": "QUESTION_RESOLVED",
            "request_id": "q1",
            "decision": "answered",
            "answers": {"Which environment?": "staging"},
        }

    def test_question_resolved_dismissed_omits_answers(self):
        out = frame_to_agui({"type": "question_resolved", "request_id": "q1", "decision": "dismissed"})
        assert out == {"type": "QUESTION_RESOLVED", "request_id": "q1", "decision": "dismissed"}

    def test_confirmation_required_maps_with_int_budget(self):
        # `budget` is the integer tool_calls_per_turn, not a string label.
        assert frame_to_agui({"type": "confirmation_required", "reason": "tool_call_budget", "budget": 25}) == {
            "type": "CONFIRMATION_REQUIRED",
            "reason": "tool_call_budget",
            "budget": 25,
        }

    def test_confirmation_required_is_not_terminal(self):
        assert "CONFIRMATION_REQUIRED" not in SSE_TERMINAL_TYPES

    def test_run_error_code_prefers_code_over_kind(self):
        assert frame_to_agui({"type": "error", "message": "m", "code": "stream_overflow", "kind": "k"}) == {
            "type": "RUN_ERROR",
            "message": "m",
            "code": "stream_overflow",
        }

    def test_run_error_code_falls_back_to_kind(self):
        assert frame_to_agui({"type": "error", "message": "m", "kind": "engine_approval_failed"}) == {
            "type": "RUN_ERROR",
            "message": "m",
            "code": "engine_approval_failed",
        }

    def test_run_error_omits_code_when_neither_is_a_non_empty_string(self):
        assert frame_to_agui({"type": "error", "message": "m"}) == {"type": "RUN_ERROR", "message": "m"}
        assert frame_to_agui({"type": "error", "message": "m", "code": "", "kind": ""}) == {
            "type": "RUN_ERROR",
            "message": "m",
        }
        assert frame_to_agui({"type": "error", "message": "m", "code": 7, "kind": None}) == {
            "type": "RUN_ERROR",
            "message": "m",
        }


class TestCardScopedErrors:
    """Devin review round 7: an error ABOUT one card carries that card's id and
    `card_state`, so a client can mark it undelivered instead of guessing which
    card a bare stream error belonged to."""

    def test_a_rate_limit_error_carries_the_wait(self):
        assert frame_to_agui(
            {"type": "error", "kind": "rate_limited", "message": "Wait 18 seconds", "retry_after_seconds": 18}
        ) == {"type": "RUN_ERROR", "message": "Wait 18 seconds", "code": "rate_limited", "retry_after_seconds": 18}

    def test_a_wait_that_is_not_a_positive_integer_is_dropped(self):
        for bad in (0, -5, "18", 18.0, True, None):
            event = frame_to_agui({"type": "error", "kind": "rate_limited", "message": "m", "retry_after_seconds": bad})
            assert "retry_after_seconds" not in event, bad

    def test_an_approval_delivery_failure_names_its_card(self):
        assert frame_to_agui(
            {
                "type": "error",
                "kind": "engine_approval_failed",
                "message": "The approval decision could not be delivered to the engine.",
                "request_id": "call-a",
                "card_state": "delivery_failed",
            }
        ) == {
            "type": "RUN_ERROR",
            "message": "The approval decision could not be delivered to the engine.",
            "code": "engine_approval_failed",
            "request_id": "call-a",
            "card_state": "delivery_failed",
        }

    def test_an_ordinary_error_carries_neither_field(self):
        assert frame_to_agui({"type": "error", "message": "boom", "kind": "engine_failed"}) == {
            "type": "RUN_ERROR",
            "message": "boom",
            "code": "engine_failed",
        }

    def test_a_half_specified_card_error_carries_neither(self):
        """Both halves or neither — a `request_id` with no state says nothing a
        client can act on."""
        assert frame_to_agui({"type": "error", "message": "boom", "request_id": "call-a"}) == {
            "type": "RUN_ERROR",
            "message": "boom",
        }


class TestNoArtifactEventExists:
    """Devin review, "Artifact streaming claim is stale": the mapper's summary
    must not promise an artifact event the vocabulary does not have. Spec
    Decision 10 rules there is none — the harvest runs after `done`, so
    clients fetch `GET /sessions/{id}/artifacts` after the terminal event.
    This pins the decision on the code side so doc and behavior cannot drift
    apart again."""

    def test_no_frame_maps_to_an_artifact_event(self):
        frames = [
            {"type": "ready"},
            {"type": "token", "text": "x"},
            {"type": "assistant_message", "content": "x"},
            {"type": "tool_call", "tool": "Bash", "args": {}},
            {"type": "tool_result", "result": "x"},
            {"type": "approval_request", "request_id": "appr-1"},
            {"type": "approval_resolved", "request_id": "appr-1", "decision": "allow"},
            {"type": "question_request", "request_id": "ques-1", "questions": []},
            {"type": "question_resolved", "request_id": "ques-1", "decision": "answered"},
            {"type": "confirmation_required", "reason": "tool_call_budget", "budget": 1},
            {"type": "done"},
            {"type": "error", "message": "x"},
            {"type": "cancelled"},
            {"type": "artifact"},
            {"type": "artifacts_updated"},
        ]
        produced = {e["type"] for e in (frame_to_agui(f) for f in frames) if e is not None}
        assert not any(t.startswith("ARTIFACT") for t in produced), (
            "an artifact event exists on the stream — update the mapper docstring, "
            "docs/api-reference.md and the changelog, which all say clients fetch "
            "artifacts after the terminal event instead"
        )

    def test_the_mapper_docstring_says_artifacts_are_fetched_after_the_terminal_event(self):
        import app.api.agent_sse as mod

        doc = (mod.__doc__ or "").lower()
        assert "no artifact event" in doc
        assert "/artifacts" in doc


class TestSseBytes:
    def test_sse_bytes_with_id(self):
        out = sse_bytes({"type": "RUN_FINISHED"}, "c1:5").decode()
        assert out.startswith("id: c1:5\n")
        assert "event: RUN_FINISHED\n" in out
        assert out.endswith("\n\n")
        data_line = [line for line in out.splitlines() if line.startswith("data: ")][0]
        assert json.loads(data_line[len("data: ") :])["type"] == "RUN_FINISHED"

    def test_sse_bytes_without_id_omits_id_line(self):
        out = sse_bytes({"type": "RUN_STARTED"}, None).decode()
        assert "id:" not in out
        assert out.startswith("event: RUN_STARTED\n")
        assert out.endswith("\n\n")

    def test_sse_bytes_data_round_trips_full_event(self):
        event = {"type": "TEXT_MESSAGE_CONTENT", "delta": "hi"}
        out = sse_bytes(event, "c1:1").decode()
        data_line = [line for line in out.splitlines() if line.startswith("data: ")][0]
        assert json.loads(data_line[len("data: ") :]) == event

    def test_sse_bytes_returns_bytes_utf8(self):
        out = sse_bytes({"type": "TEXT_MESSAGE_CONTENT", "delta": "héllo"}, None)
        assert isinstance(out, bytes)
        assert "héllo" in out.decode("utf-8")


class TestSseTerminalTypes:
    def test_terminal_types_contents(self):
        assert SSE_TERMINAL_TYPES == {"RUN_FINISHED", "RUN_ERROR"}

    def test_run_started_not_terminal(self):
        assert "RUN_STARTED" not in SSE_TERMINAL_TYPES

    def test_tool_call_start_not_terminal(self):
        assert "TOOL_CALL_START" not in SSE_TERMINAL_TYPES


# ---------------------------------------------------------------------------
# Static guard: the field names the mapper READS must be field names some
# real emitter WRITES.
#
# Every test above this line feeds `frame_to_agui` a hand-written frame, so
# the suite stayed green while the mapper read `token["content"]` and the
# runner emitted `token["text"]` — the fixtures encoded the bug. A unit test
# cannot catch a field-name drift when the same author writes both sides, so
# this reads the ACTUAL emitters out of `app/chat/` and diffs the two.
# ---------------------------------------------------------------------------

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
_CHAT_PKG = _REPO_ROOT / "app" / "chat"
_MAPPER_SRC = _REPO_ROOT / "app" / "api" / "agent_sse.py"


def _frame_get_keys(node: ast.AST) -> set[str]:
    """Every ``frame.get("<literal>")`` key read anywhere under ``node``."""
    keys: set[str] = set()
    for sub in ast.walk(node):
        if (
            isinstance(sub, ast.Call)
            and isinstance(sub.func, ast.Attribute)
            and sub.func.attr == "get"
            and isinstance(sub.func.value, ast.Name)
            and sub.func.value.id == "frame"
            and sub.args
            and isinstance(sub.args[0], ast.Constant)
            and isinstance(sub.args[0].value, str)
        ):
            keys.add(sub.args[0].value)
    return keys


def _mapper_reads() -> dict[str, set[str]]:
    """Derive ``{frame_type: {fields read}}`` from `frame_to_agui`'s own AST.

    Reads the branch structure (``if ftype == "<type>": ...``) rather than a
    hand-kept table, so the check cannot be satisfied by updating a fixture:
    changing which field the mapper reads changes what this returns.
    """
    tree = ast.parse(_MAPPER_SRC.read_text(encoding="utf-8"), filename=str(_MAPPER_SRC))
    fn = next(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "frame_to_agui")
    reads: dict[str, set[str]] = {}
    for stmt in ast.walk(fn):
        if not isinstance(stmt, ast.If) or not isinstance(stmt.test, ast.Compare):
            continue
        test = stmt.test
        if not (len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)):
            continue
        right = test.comparators[0]
        if not (isinstance(right, ast.Constant) and isinstance(right.value, str)):
            continue
        for branch_stmt in stmt.body:
            reads.setdefault(right.value, set()).update(_frame_get_keys(branch_stmt))
    return reads


def _emitted_frame_fields() -> dict[str, set[str]]:
    """Collect ``{frame_type: {field names}}`` from `app/chat/` source.

    Walks every dict literal carrying a constant ``"type"`` key and unions
    its literal string keys. Frames assembled dynamically (``d["type"] =
    ...``) are invisible here — acceptable, since every frame the mapper
    handles is written as a literal today, and a type that stops appearing
    fails the ``frame_type in emitted`` assertion rather than passing
    silently.
    """
    emitted: dict[str, set[str]] = {}
    for path in sorted(_CHAT_PKG.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            literal_keys = {
                key.value: value
                for key, value in zip(node.keys, node.values)
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
            frame_type = literal_keys.get("type")
            if isinstance(frame_type, ast.Constant) and isinstance(frame_type.value, str):
                emitted.setdefault(frame_type.value, set()).update(literal_keys)
    return emitted


class TestMapperFieldsMatchRealEmitters:
    def test_the_guard_actually_sees_both_sides(self):
        # A drift check that reads nothing asserts nothing. Pin that both
        # AST extractors found the frame types this mapper is built around,
        # so a parser that silently stops matching (a refactor to a dispatch
        # dict, a renamed parameter) fails loudly instead of passing empty.
        reads = _mapper_reads()
        emitted = _emitted_frame_fields()
        human_input = {
            "approval_request",
            "approval_resolved",
            "question_request",
            "question_resolved",
            "confirmation_required",
        }
        assert {"token", "assistant_message", "tool_call", "tool_result", "error"} | human_input <= set(reads)
        assert reads["token"], "extractor found no field read for the token branch"
        assert {"token", "assistant_message", "tool_call", "tool_result"} | human_input <= set(emitted)

    def test_remembered_is_emitted_as_a_dict_literal(self):
        # The engine provider used to set this key dynamically
        # (`resolved["remembered"] = True`), which `_emitted_frame_fields`
        # cannot see — so the mapper could read a field no emitter appeared
        # to write. Pinned here because the guard above is only as honest as
        # the literal it can parse (spec Decision 8).
        assert "remembered" in _emitted_frame_fields()["approval_resolved"]

    def test_every_field_the_mapper_reads_is_written_by_an_emitter(self):
        reads = _mapper_reads()
        emitted = _emitted_frame_fields()
        problems = []
        for frame_type, fields in sorted(reads.items()):
            if not fields:
                continue  # data-free branch (`ready`, `done`, `cancelled`)
            if frame_type not in emitted:
                problems.append(
                    f"{frame_type!r}: mapper reads {sorted(fields)} but no such frame is emitted anywhere in app/chat/"
                )
                continue
            missing = fields - emitted[frame_type]
            if missing:
                problems.append(
                    f"{frame_type!r}: mapper reads {sorted(missing)}, emitters write "
                    f"{sorted(emitted[frame_type])} — the mapped value is None on the wire"
                )
        assert not problems, "frame field-name drift between emitter and mapper:\n" + "\n".join(problems)

    def test_token_branch_reads_the_field_the_runner_writes(self):
        # The specific regression: mapper read `content`, runner writes
        # `text`. Pinned on both sides so neither can drift back alone.
        assert _mapper_reads()["token"] == {"text"}
        emitted_token = _emitted_frame_fields()["token"]
        assert "text" in emitted_token
        assert "content" not in emitted_token
