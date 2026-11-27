from __future__ import annotations

import pytest

from src.workflows import contracts, presets
from src.workflows.actions import connected
from src.workflows.actions.errors import ActionRefused

FINGERPRINTS_BEFORE_THE_MOVE = {
    "linear.read_issues": "sha256:c7cce7f712a31f496daa123eb42b25b5a61f7fb74acc0cc081198cd1a44ccdf2",
}

_LINEAR_REPLIES = [
    {
        "issues": [
            {
                "id": 7,
                "identifier": "SUP-7",
                "title": "Login fails",
                "state": {"name": "Todo", "type": "unstarted"},
                "updatedAt": "2026-11-20T10:00:00Z",
            },
            {"id": "i2", "title": "No state", "state": ""},
            {"title": "No id"},
            "not an issue",
        ]
    },
    [{"id": "i3", "title": "Flat", "status": "Done", "updated_at": "2026-11-21"}],
    {"data": {"nodes": [{"id": "i4", "title": "Wrapped", "state": "Backlog", "revision": "r1"}]}},
    {"data": {"issues": {"nodes": [{"id": "i5", "title": "Connection", "status": {"title": "In review"}}]}}},
    {"issues": []},
]

_SLACK_REPLY = {
    "messages": "Channel: #support (C0123)\n\n=== Message from Ana (U01) at 2026-11-18 16:07:47 CET ===\n"
    "Message TS: 1795014467.220049\n> The export failed again",
    "pagination_info": "There are no more messages available.\n",
}

_PRESET = {
    "name": "demo.read_rows",
    "title": "Read rows",
    "description": "Reads rows.",
    "service": "connections",
    "provider": "demo",
    "tool": "list_rows",
    "effect": "read",
    "retry": "safe",
    "inputs": {"table": {"destination": "connection", "argument": "table", "label": "Table", "help": "The table."}},
    "output": {"rows": {"each": "rows", "fields": {"id": "id"}}},
    "source": "connection",
}


def test_an_action_moved_to_a_preset_still_matches_the_pins_made_before_the_move():
    for name, pinned in FINGERPRINTS_BEFORE_THE_MOVE.items():
        assert name in contracts.PRESETS
        assert contracts.REGISTRY[name].pin_matches(pinned), name
        assert contracts.detect_drift({name: pinned}) == []


def test_the_linear_issue_preset_reads_linear_replies_as_the_hand_written_parser_did():
    preset = contracts.PRESETS["linear.read_issues"]
    for reply in _LINEAR_REPLIES:
        assert presets.map_reply(preset, reply, "Linear") == {"issues": connected.normalize_issues(reply)}


def test_a_slack_channel_read_sends_the_time_as_slack_reads_it_and_returns_the_messages_text():
    preset = contracts.PRESETS["slack.read_messages"]
    sent = presets.arguments(preset, {"channel": "#support", "since": "2026-11-10T00:00:00+00:00"})
    assert sent == {"channel_id": "#support", "oldest": "1794268800", "limit": 100, "response_format": "detailed"}
    assert (
        presets.arguments(preset, {"channel": "C0123", "since": "1795014467.220049"})["oldest"] == "1795014467.220049"
    )
    with pytest.raises(ActionRefused):
        presets.arguments(preset, {"channel": "#support", "since": "last week"})
    assert presets.map_reply(preset, _SLACK_REPLY, "Slack") == {
        "text": _SLACK_REPLY["messages"],
        "pagination": _SLACK_REPLY["pagination_info"],
    }
    with pytest.raises(presets.UnreadableReply, match="channel_not_found"):
        presets.map_reply(preset, {"ok": False, "error": "channel_not_found"}, "Slack")


@pytest.mark.parametrize(
    "change, problem",
    [
        ({"output": {"rows": {"each": "$.rows[*]", "fields": {"id": "id"}}}}, "dotted path"),
        (
            {
                "output": {
                    "rows": {"each": "rows", "fields": {"id": "id"}},
                    "more": {"each": "more", "fields": {"id": "id"}},
                }
            },
            "one each",
        ),
        ({"fixed_arguments": {"owner": "x"}, "forbidden_arguments": ["owner"]}, "both set and forbidden"),
        ({"effect": "write"}, "effect"),
        ({"provider": "agnes"}, "not a connection"),
        ({"run": "code"}, "unknown key"),
    ],
)
def test_a_preset_that_asks_for_more_than_paths_one_each_renames_and_defaults_is_refused(change, problem):
    presets.parse(_PRESET)
    with pytest.raises(presets.PresetError, match=problem):
        presets.parse({**_PRESET, **change})
