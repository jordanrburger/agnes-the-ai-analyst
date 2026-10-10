"""Tests for the AG-UI SSE event vocabulary mapper (app/api/agent_sse.py).

Pure module: no I/O, no manager. Maps internal chat frame dicts (as emitted
by app/chat/manager.py's runner/broadcast pipeline) to AG-UI event dicts,
and serializes SSE records.
"""

import ast
import pathlib

from app.api.agent_sse import frame_to_agui


class TestFrameToAgui:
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

    def test_tool_call_end_carries_the_tool_name_when_the_frame_has_it(self):
        # A client that joined mid-turn never saw TOOL_CALL_START, so the end
        # event has to name its tool itself (same value as START's `name`).
        end = frame_to_agui({"type": "tool_result", "result": "ok", "tool": "Bash", "tool_use_id": "toolu_1"})
        assert end == {"type": "TOOL_CALL_END", "result": "ok", "name": "Bash", "tool_use_id": "toolu_1"}

    def test_unknown_frame_dropped(self):
        assert frame_to_agui({"type": "some_future_frame_type"}) is None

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


class TestCardScopedErrors:
    """Devin review round 7: an error ABOUT one card carries that card's id and
    `card_state`, so a client can mark it undelivered instead of guessing which
    card a bare stream error belonged to."""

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
