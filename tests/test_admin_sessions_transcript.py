"""Tests for the admin transcript renderer — ``app/api/admin_sessions``
``_render_transcript`` / ``_flatten_text_content``.

Session JSONL reaches these functions straight out of ``json.loads`` with no
schema validation: the files are written by whatever Claude Code version the
analyst runs and uploaded by ``agnes push``, and an uploaded transcript may
hold ``{"type": "text", "text": 42}``. A reader that assumes every ``text``
is a string turns one malformed block into a 500 for the whole transcript.
Same defect, same cause and same fix as
``services.session_pipeline.lib.flatten_text_content`` (#2720) — see that
docstring.
"""

from __future__ import annotations

import json

from app.api.admin_sessions import _render_transcript, _session_meta, _turn_costs


def _tool_result_turn(content):
    """A user-role turn carrying one tool_result block, the shape Claude Code
    writes when it echoes tool output back into the conversation."""
    return {
        "type": "user",
        "uuid": "u1",
        "timestamp": "2026-09-22T10:00:00.000Z",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "tu_1", "content": content}],
        },
    }


def _assistant_turn(content):
    return {
        "type": "assistant",
        "uuid": "a1",
        "timestamp": "2026-09-22T10:00:01.000Z",
        "message": {"role": "assistant", "content": content},
    }


class TestMalformedContentBlocks:
    def test_tool_result_keeps_real_text_and_skips_a_non_string_block(self):
        """The whole point: a mixed tool_result renders the text it does have.
        Before the fix ``"\\n".join(parts)`` raised ``TypeError: sequence item
        1: expected str instance, int found`` and the transcript 500'd."""
        events = _render_transcript(
            [
                _tool_result_turn(
                    [
                        {"type": "text", "text": "rows: 3"},
                        {"type": "text", "text": 42},
                        {"type": "text", "text": "elapsed: 0.2s"},
                    ]
                )
            ]
        )

        result = next(e for e in events if e["kind"] == "tool_result")
        assert result["text"] == "rows: 3\nelapsed: 0.2s"

    def test_tool_result_of_only_malformed_blocks_renders_empty(self):
        events = _render_transcript([_tool_result_turn([{"type": "text", "text": {"nested": "dict"}}])])

        result = next(e for e in events if e["kind"] == "tool_result")
        assert result["text"] == ""

    def test_assistant_text_block_with_a_non_string_text_is_dropped(self):
        """Sibling of the same defect one branch up: this one never raised,
        it just put a non-string into an event field the API documents as
        text (and the JS then renders by coercion)."""
        events = _render_transcript(
            [_assistant_turn([{"type": "text", "text": 42}, {"type": "text", "text": "real answer"}])]
        )

        assert [e["text"] for e in events] == ["real answer"]

    def test_a_malformed_block_does_not_hide_the_tool_calls_around_it(self):
        """A transcript is rendered as a whole — one bad block must cost that
        block, not the operator's view of the session."""
        events = _render_transcript(
            [
                _assistant_turn(
                    [
                        {"type": "text", "text": 42},
                        {"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {"command": "ls"}},
                    ]
                ),
                _tool_result_turn([{"type": "text", "text": 42}, {"type": "text", "text": "file.txt"}]),
            ]
        )

        assert [e["kind"] for e in events] == ["tool_use", "tool_result"]
        assert events[0]["tool_name"] == "Bash"
        assert events[1]["tool_name"] == "Bash"
        assert events[1]["text"] == "file.txt"


class TestTranscriptRouteSurvivesAMalformedBlock:
    """The unit tests above pin the renderer; this one pins the blast radius
    the renderer's raise actually had — ``GET …/transcript`` returning 500 for
    the whole session, with no way for an operator to see any of it."""

    def test_route_serves_a_session_holding_a_malformed_block(self, seeded_app, tmp_path, monkeypatch):
        session_dir = tmp_path / "user_sessions"
        monkeypatch.setenv("SESSION_DATA_DIR", str(session_dir))
        (session_dir / "analyst1").mkdir(parents=True)
        (session_dir / "analyst1" / "legacy-session.jsonl").write_text(
            "\n".join(
                json.dumps(t)
                for t in [
                    {
                        "type": "assistant",
                        "uuid": "a1",
                        "message": {
                            "role": "assistant",
                            "content": [
                                {"type": "text", "text": "running it now"},
                                {"type": "tool_use", "id": "tu_1", "name": "Bash", "input": {"command": "ls"}},
                            ],
                        },
                    },
                    {
                        "type": "user",
                        "uuid": "u1",
                        "message": {
                            "role": "user",
                            "content": [
                                {
                                    "type": "tool_result",
                                    "tool_use_id": "tu_1",
                                    "content": [{"type": "text", "text": 42}, {"type": "text", "text": "file.txt"}],
                                }
                            ],
                        },
                    },
                ]
            )
            + "\n"
        )

        resp = seeded_app["client"].get(
            "/api/admin/sessions/analyst1/legacy-session.jsonl/transcript",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        )

        assert resp.status_code == 200, resp.text
        events = resp.json()["events"]
        assert [e["kind"] for e in events] == ["text", "tool_use", "tool_result"]
        assert events[0]["text"] == "running it now"
        assert events[2]["text"] == "file.txt"


def _line(ltype, uuid, content, **extra):
    msg = {"role": "assistant" if ltype == "assistant" else "user", "content": content}
    for k in ("model", "id", "stop_reason", "usage"):
        if k in extra:
            msg[k] = extra.pop(k)
    return {"type": ltype, "uuid": uuid, "timestamp": "2026-09-22T10:00:00.000Z", "message": msg, **extra}


USAGE = {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 7}


class TestMetadataPassthrough:
    def test_assistant_event_carries_model_stop_reason_and_ids(self):
        events = _render_transcript(
            [
                _line(
                    "assistant",
                    "a1",
                    [{"type": "text", "text": "hi"}],
                    model="claude-opus-4-8",
                    id="msg_1",
                    stop_reason="end_turn",
                    usage=USAGE,
                    parentUuid="u0",
                    isSidechain=False,
                )
            ]
        )
        ev = events[0]
        assert ev["model"] == "claude-opus-4-8"
        assert ev["message_id"] == "msg_1"
        assert ev["stop_reason"] == "end_turn"
        assert ev["parent_uuid"] == "u0"
        assert ev["is_sidechain"] is False
        assert ev["usage"] == {"input": 10, "output": 5, "cache_read": 100, "cache_creation": 7}

    def test_usage_attached_once_per_message_id(self):
        """Claude Code splits one message over several lines with the SAME id
        and the SAME usage; attaching it per line would double-count."""
        events = _render_transcript(
            [
                _line("assistant", "a1", [{"type": "text", "text": "x"}], id="msg_1", usage=USAGE),
                _line(
                    "assistant",
                    "a2",
                    [{"type": "tool_use", "id": "tu", "name": "Bash", "input": {}}],
                    id="msg_1",
                    usage=USAGE,
                ),
            ]
        )
        assert [("usage" in e) for e in events] == [True, False]

    def test_usage_once_per_line_when_no_message_id(self):
        events = _render_transcript(
            [
                _line(
                    "assistant",
                    "a1",
                    [{"type": "text", "text": "x"}, {"type": "text", "text": "y"}],
                    usage=USAGE,
                ),
                _line("assistant", "a2", [{"type": "text", "text": "z"}], usage=USAGE),
            ]
        )
        assert [("usage" in e) for e in events] == [True, False, True]

    def test_tool_result_duration_ms_only_when_numeric(self):
        good = _line(
            "user",
            "u1",
            [{"type": "tool_result", "tool_use_id": "t", "content": "ok"}],
            toolUseResult={"durationMs": 1234},
        )
        bad = _line(
            "user",
            "u2",
            [{"type": "tool_result", "tool_use_id": "t2", "content": "ok"}],
            toolUseResult={"durationMs": "slow"},
        )
        not_dict = _line(
            "user",
            "u3",
            [{"type": "tool_result", "tool_use_id": "t3", "content": "ok"}],
            toolUseResult="Error: boom",
        )
        events = _render_transcript([good, bad, not_dict])
        assert events[0]["duration_ms"] == 1234
        assert "duration_ms" not in events[1]
        assert "duration_ms" not in events[2]

    def test_is_meta_only_present_when_true(self):
        events = _render_transcript(
            [
                _line("user", "u1", "<command-name>/clear</command-name>", isMeta=True),
                _line("user", "u2", "real question"),
            ]
        )
        assert events[0]["is_meta"] is True
        assert "is_meta" not in events[1]

    def test_malformed_metadata_is_dropped_not_passed(self):
        events = _render_transcript(
            [
                _line(
                    "assistant",
                    "a1",
                    [{"type": "text", "text": "x"}],
                    model=42,
                    stop_reason=["x"],
                    usage="lots",
                    parentUuid={"a": 1},
                )
            ]
        )
        ev = events[0]
        for k in ("model", "stop_reason", "usage", "parent_uuid"):
            assert k not in ev


class TestSessionMeta:
    def test_first_value_wins_and_models_in_first_use_order(self):
        turns = [
            {"type": "summary", "summary": "x"},
            {"type": "user", "sessionId": "s-1", "cwd": "/w", "gitBranch": "main", "version": "2.1.0", "message": {}},
            {"type": "assistant", "cwd": "/other", "message": {"model": "claude-sonnet-5"}},
            {"type": "assistant", "message": {"model": "claude-opus-4-8"}},
            {"type": "assistant", "message": {"model": "claude-sonnet-5"}},
        ]
        assert _session_meta(turns) == {
            "session_id": "s-1",
            "cwd": "/w",
            "git_branch": "main",
            "cli_version": "2.1.0",
            "models": ["claude-sonnet-5", "claude-opus-4-8"],
        }

    def test_non_string_values_ignored(self):
        assert _session_meta([{"type": "user", "cwd": 5, "gitBranch": None}]) == {}


class TestTurnCosts:
    def _asst(self, uuid, mid, model="claude-opus-4-8", usage=None):
        return _line(
            "assistant",
            uuid,
            [{"type": "text", "text": "r"}],
            id=mid,
            model=model,
            usage=usage or {"input_tokens": 1_000_000, "output_tokens": 0},
        )

    def test_two_turns_priced_separately_and_message_id_counted_once(self):
        from src.llm_pricing import call_cost_usd

        turns = [
            _line("user", "u1", "first"),
            self._asst("a1", "m1"),
            self._asst("a1b", "m1"),  # same message split over two lines
            _line("user", "tr", [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]),
            _line("user", "u2", [{"type": "text", "text": "second"}]),
            self._asst("a2", "m2"),
        ]
        one = call_cost_usd(model="claude-opus-4-8", input_tokens=1_000_000)
        out = _turn_costs(turns, per_call=True)
        assert [t["turn_key"] for t in out] == ["u1", "u2"]
        assert out[0]["cost_usd"] == round(one, 6)
        assert out[1]["cost_usd"] == round(one, 6)

    def test_lines_before_first_user_form_start_turn(self):
        out = _turn_costs([self._asst("a0", "m0"), _line("user", "u1", "q")], per_call=True)
        assert [t["turn_key"] for t in out] == ["_start", "u1"]

    def test_meta_user_line_does_not_start_a_turn(self):
        out = _turn_costs(
            [
                _line("user", "u1", "q"),
                _line("user", "m", "<command-name>/x</command-name>", isMeta=True),
                self._asst("a1", "m1"),
            ],
            per_call=True,
        )
        assert [t["turn_key"] for t in out] == ["u1"]

    def test_unpriceable_model_gives_null_cost(self):
        out = _turn_costs([_line("user", "u1", "q"), self._asst("a1", "m1", model="gpt-something")], per_call=True)
        assert out == [{"turn_key": "u1", "cost_usd": None}]

    def test_the_long_prompt_tier_lands_on_the_call_that_crossed_it(self):
        from src.llm_pricing import aggregate_cost_usd

        def haiku(uuid, mid, prompt):
            return self._asst(uuid, mid, model="claude-haiku-5-5", usage={"input_tokens": prompt, "output_tokens": 0})

        two_small = [_line("user", "u1", "q"), haiku("a1", "m1", 60_000), haiku("a2", "m2", 60_000)]
        one_large = [_line("user", "u1", "q"), haiku("a1", "m1", 150_000)]
        normal = aggregate_cost_usd(model="claude-haiku-5-5", input_tokens=120_000)
        long_tier = aggregate_cost_usd(model="claude-haiku-5-5", input_tokens=150_000, long_prompt_input_tokens=150_000)

        assert _turn_costs(two_small, per_call=True)[0]["cost_usd"] == round(normal, 6)
        assert _turn_costs(one_large, per_call=True)[0]["cost_usd"] == round(long_tier, 6)
        assert _turn_costs(one_large, per_call=False)[0]["cost_usd"] == round(
            aggregate_cost_usd(model="claude-haiku-5-5", input_tokens=150_000), 6
        )

    def test_turn_without_usage_gives_null_cost(self):
        out = _turn_costs([_line("user", "u1", "q")], per_call=True)
        assert out == [{"turn_key": "u1", "cost_usd": None}]


class TestSessionTokenTotalCountsEachMessageOnce:
    def test_split_message_is_not_double_counted(self):
        """The header total must agree with the per-turn chips: one assistant
        message written over two lines carries its usage on both."""
        from app.api.admin_sessions import _sum_usage_from_turns

        turns = [
            _line("assistant", "a1", [{"type": "text", "text": "x"}], id="msg_1", usage=USAGE),
            _line("assistant", "a2", [{"type": "text", "text": "y"}], id="msg_1", usage=USAGE),
            _line("assistant", "a3", [{"type": "text", "text": "z"}], usage=USAGE),
        ]
        assert _sum_usage_from_turns(turns)["input"] == 20


class TestReviewFixes:
    def test_usage_survives_a_thinking_first_line(self):
        """Extended thinking: the message's first line holds only a thinking
        block (no rendered event); its usage must ride on the next line."""
        events = _render_transcript(
            [
                _line("assistant", "a1", [{"type": "thinking", "thinking": "hmm"}], id="msg_1", usage=USAGE),
                _line("assistant", "a2", [{"type": "text", "text": "answer"}], id="msg_1", usage=USAGE),
            ]
        )
        assert [e.get("usage") for e in events] == [{"input": 10, "output": 5, "cache_read": 100, "cache_creation": 7}]

    def test_synthetic_zero_usage_line_does_not_void_turn_cost(self):
        from src.llm_pricing import call_cost_usd

        turns = [
            _line("user", "u1", "q"),
            _line(
                "assistant",
                "a1",
                [{"type": "text", "text": "r"}],
                id="m1",
                model="claude-opus-4-8",
                usage={"input_tokens": 1_000_000, "output_tokens": 0},
            ),
            _line(
                "assistant",
                "a2",
                [{"type": "text", "text": "API Error"}],
                id="m2",
                model="<synthetic>",
                usage={"input_tokens": 0, "output_tokens": 0},
            ),
        ]
        assert _turn_costs(turns, per_call=True) == [
            {"turn_key": "u1", "cost_usd": round(call_cost_usd(model="claude-opus-4-8", input_tokens=1_000_000), 6)}
        ]
