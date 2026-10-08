from __future__ import annotations

import json

from src import transcript_parts as tp


def _tool(**over):
    part = {
        "type": "tool",
        "tool_use_id": "tu_1",
        "tool": "wallet_purchase",
        "args": {"url": "https://m.example/x"},
        "state": "output-available",
        "result": {"status": 200},
        "is_error": False,
    }
    part.update(over)
    return part


class TestSynthesis:
    def test_a_user_row_without_parts_is_one_text_part(self):
        assert tp.synthesize_parts(content="hello", parts=None, tool_calls=None) == [{"type": "text", "text": "hello"}]

    def test_a_legacy_assistant_row_is_text_then_args_only_tools(self):
        parts = tp.synthesize_parts(
            content="I looked it up.",
            parts=None,
            tool_calls=[{"tool": "Bash", "args": {"command": "ls"}}, {"cancelled": True}],
        )
        assert parts == [
            {"type": "text", "text": "I looked it up."},
            {
                "type": "tool",
                "tool_use_id": None,
                "tool": "Bash",
                "args": {"command": "ls"},
                "state": "input-available",
            },
        ]

    def test_stored_parts_win_and_keep_their_order(self):
        stored = [{"type": "text", "text": "a"}, _tool(), {"type": "text", "text": "b"}]
        assert tp.synthesize_parts(content="ab", parts=stored, tool_calls=[{"tool": "x"}]) == stored

    def test_an_empty_row_has_no_parts(self):
        assert tp.synthesize_parts(content="", parts=None, tool_calls=None) == []


class TestBounding:
    def test_a_short_tool_part_keeps_result_state_and_error(self):
        parts, omitted = tp.bound_parts([_tool(is_error=True, state="output-error", approval="allow")])
        assert omitted == 0
        assert parts == [
            {
                "type": "tool",
                "tool_use_id": "tu_1",
                "tool": "wallet_purchase",
                "state": "output-error",
                "is_error": True,
                "approval": "allow",
                "args": {"url": "https://m.example/x"},
                "result": {"status": 200},
            }
        ]

    def test_long_text_is_cut_with_a_marker(self):
        text = "x" * (tp.TEXT_PART_MAX_CHARS + 5)
        (part,), _ = tp.bound_parts([{"type": "text", "text": text}])
        assert part["text"] == "x" * tp.TEXT_PART_MAX_CHARS
        assert part["truncated"] is True
        assert part["original_chars"] == len(text)

    def test_long_args_and_result_are_cut_with_markers(self):
        args = {"blob": "a" * (tp.TOOL_ARGS_MAX_CHARS + 10)}
        result = "r" * (tp.TOOL_RESULT_MAX_CHARS + 10)
        (part,), _ = tp.bound_parts([_tool(args=args, result=result)])
        assert part["args_truncated"] is True
        assert part["args_original_chars"] == len(json.dumps(args, ensure_ascii=False))
        assert len(part["args"]) == tp.TOOL_ARGS_MAX_CHARS
        assert part["result_truncated"] is True
        assert part["original_chars"] == len(result)
        assert part["result"] == "r" * tp.TOOL_RESULT_MAX_CHARS

    def test_masking_runs_before_truncation(self):
        secret = "Bearer " + "s" * (tp.TOOL_ARGS_MAX_CHARS * 2)
        (part,), _ = tp.bound_parts([_tool(args={"headers": {"Authorization": secret}})])
        assert "sss" not in json.dumps(part)
        assert part["args"] == {"headers": {"Authorization": "•" * 8}}

    def test_header_values_in_a_json_string_result_are_masked(self):
        result = json.dumps({"headers": {"X-PAYMENT": "pay-secret"}, "token": "visible"})
        (part,), _ = tp.bound_parts([_tool(result=result)])
        assert "pay-secret" not in part["result"]
        assert "visible" in part["result"]

    def test_deep_nesting_is_replaced_with_a_marker(self):
        deep: object = "leaf"
        for _ in range(tp.MAX_JSON_DEPTH + 5):
            deep = {"k": deep}
        (part,), _ = tp.bound_parts([_tool(result=deep)])
        assert tp.DEPTH_MARKER in json.dumps(part["result"])
        assert "leaf" not in json.dumps(part["result"])

    def test_parts_past_the_cap_are_counted_not_returned(self):
        many = [{"type": "text", "text": str(i)} for i in range(tp.MAX_PARTS_PER_MESSAGE + 7)]
        parts, omitted = tp.bound_parts(many)
        assert len(parts) == tp.MAX_PARTS_PER_MESSAGE
        assert omitted == 7

    def test_the_source_parts_are_not_mutated(self):
        source = [_tool(args={"headers": {"Authorization": "Bearer a"}})]
        before = json.dumps(source)
        tp.bound_parts(source)
        assert json.dumps(source) == before


class TestMessage:
    def test_message_shape_and_omitted_count(self):
        msg = tp.transcript_message(
            {
                "id": "m1",
                "role": "assistant",
                "created_at": "2026-10-08T10:00:00+00:00",
                "content": "x",
                "parts": [{"type": "text", "text": str(i)} for i in range(tp.MAX_PARTS_PER_MESSAGE + 1)],
                "tool_calls": None,
            }
        )
        assert msg["id"] == "m1"
        assert msg["role"] == "assistant"
        assert msg["created_at"] == "2026-10-08T10:00:00+00:00"
        assert msg["parts_omitted"] == 1

    def test_a_message_without_overflow_has_no_omitted_field(self):
        msg = tp.transcript_message(
            {"id": "m1", "role": "user", "created_at": None, "content": "hi", "parts": None, "tool_calls": None}
        )
        assert msg == {"id": "m1", "role": "user", "created_at": None, "parts": [{"type": "text", "text": "hi"}]}

    def test_fit_to_budget_drops_trailing_parts_of_an_oversized_message(self):
        msg = {
            "id": "m1",
            "role": "assistant",
            "created_at": None,
            "parts": [{"type": "text", "text": "y" * 100} for _ in range(10)],
        }
        fitted = tp.fit_message(msg, 450)
        assert tp.serialized_size(fitted) <= 450
        assert fitted["parts_omitted"] == 10 - len(fitted["parts"])
        assert fitted["parts"]


class TestIdempotentAndInterrupted:
    def test_already_bounded_parts_keep_their_truncation_markers(self):
        tool = _tool(
            args="a" * 10,
            args_truncated=True,
            args_original_chars=9000,
            result="r" * tp.TOOL_RESULT_MAX_CHARS,
            result_truncated=True,
            original_chars=9500,
        )
        text = {"type": "text", "text": "t", "truncated": True, "original_chars": 40000}
        (bounded_tool, bounded_text), _ = tp.bound_parts([tool, text])
        assert (bounded_tool["args_truncated"], bounded_tool["args_original_chars"]) == (True, 9000)
        assert (bounded_tool["result_truncated"], bounded_tool["original_chars"]) == (True, 9500)
        assert (bounded_text["truncated"], bounded_text["original_chars"]) == (True, 40000)

    def test_an_interrupted_answer_keeps_its_notice_after_its_parts(self):
        parts = [{"type": "text", "text": "Working on it."}, _tool()]
        out = tp.synthesize_parts(
            content="Working on it.\n\nThis answer was interrupted: the question timed out.",
            parts=parts,
            tool_calls=[{"interrupted": True, "reason": "timeout"}],
        )
        assert out[:2] == parts
        assert out[2] == {
            "type": "text",
            "text": "This answer was interrupted: the question timed out.",
            "notice": True,
        }

    def test_a_normal_answer_does_not_repeat_its_content(self):
        parts = [{"type": "text", "text": "Done."}]
        assert tp.synthesize_parts(content="Done.", parts=parts, tool_calls=None) == parts

    def test_text_split_by_tool_calls_is_not_repeated_as_a_notice(self):
        parts = [{"type": "text", "text": "First part."}, _tool(), {"type": "text", "text": "Second part."}]
        out = tp.synthesize_parts(
            content="First part.\n\nSecond part.\n\nStopped: the turn timed out.",
            parts=parts,
            tool_calls=[{"interrupted": True}],
        )
        assert out[-1]["text"] == "Stopped: the turn timed out."

    def test_a_notice_alone_in_content_is_kept_whole(self):
        parts = [{"type": "text", "text": "Partial."}]
        out = tp.synthesize_parts(content="Interrupted.", parts=parts, tool_calls=[{"interrupted": True}])
        assert out[-1]["text"] == "Interrupted."

    def test_the_notice_survives_the_part_cap(self):
        many = [{"type": "text", "text": str(i)} for i in range(tp.MAX_PARTS_PER_MESSAGE + 5)]
        parts = tp.synthesize_parts(content="0 Interrupted now.", parts=many, tool_calls=[{"interrupted": True}])
        bounded, omitted = tp.bound_parts(parts)
        assert len(bounded) == tp.MAX_PARTS_PER_MESSAGE
        assert bounded[-1]["text"].endswith("Interrupted now.")
        assert omitted == len(many) - (tp.MAX_PARTS_PER_MESSAGE - 1)

    def test_fit_message_keeps_the_notice_when_it_trims(self):
        parts = tp.synthesize_parts(
            content="Interrupted: timed out.",
            parts=[{"type": "text", "text": "y" * 100} for _ in range(10)],
            tool_calls=[{"interrupted": True}],
        )
        message = {"id": "m1", "role": "assistant", "created_at": None, "parts": tp.bound_parts(parts)[0]}
        fitted = tp.fit_message(message, 450)
        assert fitted["parts"][-1]["text"] == "Interrupted: timed out."
        assert fitted["parts_omitted"] == 11 - len(fitted["parts"])

    def test_a_paused_turn_keeps_its_persisted_message(self):
        parts = [{"type": "text", "text": "Halfway."}]
        out = tp.synthesize_parts(
            content="Paused; background tasks were stopped.",
            parts=parts,
            tool_calls=[{"interrupted": True, "reason": "turn_paused"}],
        )
        assert out[-1] == {"type": "text", "text": "Paused; background tasks were stopped.", "notice": True}

    def test_a_paused_turn_without_a_message_gets_the_fixed_wording(self):
        parts = [{"type": "text", "text": "Halfway."}]
        out = tp.synthesize_parts(content="", parts=parts, tool_calls=[{"interrupted": True, "reason": "turn_paused"}])
        assert out[-1]["text"] == tp.INTERRUPTION_NOTICES["turn_paused"]

    def test_the_paused_wording_is_the_engines_own_message(self):
        from app.chat.kai_engine_provider import TURN_PAUSED_MESSAGE

        assert tp.INTERRUPTION_NOTICES["turn_paused"] == TURN_PAUSED_MESSAGE

    def test_a_paused_row_whose_content_is_the_answer_gets_exactly_one_notice(self):
        parts = [{"type": "text", "text": "Halfway through the analysis."}]
        out = tp.synthesize_parts(
            content="Halfway through the analysis.",
            parts=parts,
            tool_calls=[{"interrupted": True, "reason": "turn_paused"}],
        )
        notices = [p for p in out if p.get("notice")]
        assert notices == [{"type": "text", "text": tp.INTERRUPTION_NOTICES["turn_paused"], "notice": True}]

    def test_a_paused_row_without_parts_still_gets_the_notice_once(self):
        out = tp.synthesize_parts(
            content="Halfway.", parts=None, tool_calls=[{"interrupted": True, "reason": "turn_paused"}]
        )
        assert [p["text"] for p in out] == ["Halfway.", tp.INTERRUPTION_NOTICES["turn_paused"]]
