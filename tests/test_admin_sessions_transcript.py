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

from app.api.admin_sessions import _render_transcript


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
