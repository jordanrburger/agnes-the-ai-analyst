from __future__ import annotations

from src.workflows.field_origins import approval_origins, console_origins, declared_origins

DEFINITION = {
    "bindings": {"channel": {"slack_channel": "#alerts"}, "sender": {"person": "a@example.com"}},
    "do": [
        {"read": {"agent": "$bindings.x", "input": {}}},
        {"ask": {"human": "$bindings.sender"}},
        {
            "each": {
                "for": {
                    "in": "$read.output.rows",
                    "as": "item",
                    "max_iterations": 3,
                    "do": [
                        {
                            "inner": {
                                "for": {
                                    "while": "$item.go",
                                    "as": "item",
                                    "max_iterations": 2,
                                    "do": [
                                        {
                                            "post": {
                                                "call": "slack.post_message",
                                                "input": {"channel": "$bindings.channel", "text": "n $item"},
                                            }
                                        }
                                    ],
                                }
                            }
                        },
                        {"outer": {"call": "slack.post_message", "input": {"channel": "#c", "text": "$item.name"}}},
                    ],
                }
            }
        },
        {
            "mixed": {
                "call": "slack.post_message",
                "input": {
                    "channel": "$bindings.channel",
                    "text": [
                        "see $read.state",
                        "$ask.output.reply",
                        "$run.input.topic",
                        "$run.id",
                        "$nope.x",
                        {"$read.output": "key"},
                    ],
                },
            }
        },
        {
            "fix": {
                "rework": {
                    "max_repeats": 2,
                    "do": [
                        {
                            "redo": {
                                "call": "slack.post_message",
                                "input": {
                                    "channel": "$bindings.channel",
                                    "text": [
                                        "$rework.feedback.reason",
                                        "$rework.feedback.payload",
                                        "$rework.iteration",
                                    ],
                                },
                            }
                        }
                    ],
                }
            }
        },
    ],
}


def _by_field(entries):
    return {e["field"]: [s for s in e["sources"]] for e in entries}


def test_every_source_kind_is_read_with_the_evaluator_semantics():
    fields = _by_field(declared_origins(DEFINITION, "mixed"))
    assert fields["channel"] == [{"kind": "binding", "binding": "channel", "binding_kind": "slack_channel"}]
    assert {"kind": "fixed"} in fields["text"]
    assert {"kind": "step", "step": "read", "path": ["state"], "producer": "agent"} in fields["text"]
    assert {"kind": "step", "step": "ask", "path": ["output", "reply"], "producer": "person"} in fields["text"]
    assert {"kind": "run_input", "path": ["topic"]} in fields["text"]
    assert {"kind": "run", "path": ["id"]} in fields["text"]
    assert {"kind": "unknown", "root": "nope"} in fields["text"]
    assert {"kind": "step", "step": "read", "path": ["output"], "producer": "agent"} not in fields["text"]
    assert [e["field"] for e in declared_origins(DEFINITION, "mixed")][:2] == ["channel", "text"]


def test_a_loop_alias_resolves_to_the_nearest_enclosing_loop():
    assert _by_field(declared_origins(DEFINITION, "post"))["text"] == [
        {"kind": "fixed"},
        {"kind": "loop", "alias": "item", "loop": "iteration", "path": []},
    ]
    assert _by_field(declared_origins(DEFINITION, "outer"))["text"] == [
        {"kind": "loop", "alias": "item", "loop": "item", "path": ["name"]}
    ]


def test_rework_paths_stay_distinct():
    assert _by_field(declared_origins(DEFINITION, "redo"))["text"] == [
        {"kind": "rework", "path": ["feedback", "reason"]},
        {"kind": "rework", "path": ["feedback", "payload"]},
        {"kind": "rework", "path": ["iteration"]},
    ]


def test_a_missing_or_non_call_step_has_no_origins_and_the_console_lists_every_call_step():
    assert declared_origins(DEFINITION, "read") is None
    assert declared_origins(DEFINITION, "gone") is None
    assert set(console_origins(DEFINITION)) == {"post", "outer", "mixed", "redo"}


def test_an_email_approval_separates_the_sender_person_from_the_smtp_from_address():
    definition = {
        "bindings": {"me": {"person": "a@example.com"}},
        "do": [{"mail": {"call": "email.send", "input": {"to": ["x@example.com"], "subject": "s", "body": "b"}}}],
    }
    content = {
        "destination": {"to": ["x@example.com"], "cc": []},
        "payload": {
            "contract": "email.send",
            "input": {"to": ["x@example.com"], "cc": [], "subject": "s", "body": "b", "sender": "a@example.com"}
            | {"from_address": "no-reply@example.com"},
        },
    }
    entries = {e["field"]: e for e in approval_origins(definition, "mail", "email.send", content) or []}
    assert entries["sender"]["sources"] == [{"kind": "added", "by": "email_sender_binding"}]
    assert entries["from_address"]["sources"] == [{"kind": "added", "by": "agnes"}]
    assert entries["cc"]["declared"] is False
    assert entries["subject"]["declared"] is True
    assert approval_origins(definition, "mail", "slack.post_message", content) is None
