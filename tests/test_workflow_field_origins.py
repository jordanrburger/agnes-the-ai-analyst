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


def test_a_loop_alias_wins_over_the_rework_root_and_rework_outside_a_block_is_unknown():
    definition = {
        "do": [
            {
                "each": {
                    "for": {
                        "in": "$run.input.rows",
                        "as": "rework",
                        "max_iterations": 2,
                        "do": [
                            {
                                "post": {
                                    "call": "slack.post_message",
                                    "input": {"channel": "#c", "text": "$rework.feedback.reason"},
                                }
                            }
                        ],
                    }
                }
            },
            {"plain": {"call": "slack.post_message", "input": {"channel": "#c", "text": "$rework.iteration"}}},
        ]
    }
    assert _by_field(declared_origins(definition, "post"))["text"] == [
        {"kind": "loop", "alias": "rework", "loop": "item", "path": ["feedback", "reason"]}
    ]
    assert _by_field(declared_origins(definition, "plain"))["text"] == [{"kind": "unknown", "root": "rework"}]


def test_a_destination_connection_is_the_connection_binding_only_for_a_connected_action_with_that_binding():
    content = {
        "destination": {"to": ["x@example.com"], "connection": "c1"},
        "payload": {"contract": "email.send", "input": {"to": ["x@example.com"], "subject": "s", "body": "b"}},
    }
    mail = {"do": [{"mail": {"call": "email.send", "input": {"to": ["x@example.com"], "subject": "s", "body": "b"}}}]}
    entries = {e["field"]: e for e in approval_origins(mail, "mail", "email.send", content) or []}
    assert entries["connection"]["sources"] == [{"kind": "added", "by": "agnes"}]

    slack = {
        "bindings": {"slack": {"connection": "main"}, "channel": {"slack_channel": "#c"}},
        "do": [{"post": {"call": "slack.post_message", "input": {"channel": "$bindings.channel", "text": "t"}}}],
    }
    posted = {
        "destination": {"channel": "#c", "connection": "c1", "tool": "t"},
        "payload": {"contract": "slack.post_message", "input": {"channel": "#c", "text": "t"}},
    }
    got = {e["field"]: e for e in approval_origins(slack, "post", "slack.post_message", posted) or []}
    assert got["connection"]["sources"] == [{"kind": "added", "by": "connection_binding"}]
    assert got["tool"]["sources"] == [{"kind": "added", "by": "agnes"}]
    unbound = {**slack, "bindings": {"channel": {"slack_channel": "#c"}}}
    again = {e["field"]: e for e in approval_origins(unbound, "post", "slack.post_message", posted) or []}
    assert again["connection"]["sources"] == [{"kind": "added", "by": "agnes"}]


def test_cutting_the_field_list_is_signalled_with_a_marker():
    inputs = {f"f{i:02d}": "x" for i in range(51)}
    definition = {"do": [{"many": {"call": "slack.post_message", "input": inputs}}]}
    entries = declared_origins(definition, "many") or []
    assert len(entries) == 51
    assert entries[-1] == {"field": "", "declared": False, "sources": [{"kind": "more_fields"}]}
    assert entries[-2]["field"] == "f49"


def test_the_run_console_lists_origins_only_while_workflows_are_on(monkeypatch):
    from src.workflows.engine import console

    definition = {"do": [{"post": {"call": "slack.post_message", "input": {"channel": "#c", "text": "t"}}}]}
    monkeypatch.setattr("app.instance_config.get_agent_workflows_enabled", lambda: False)
    assert console._field_origins(definition) == {}
    monkeypatch.setattr("app.instance_config.get_agent_workflows_enabled", lambda: True)
    assert list(console._field_origins(definition)) == ["post"]


def test_a_declared_field_missing_from_the_verified_content_is_marked_not_sent():
    definition = {
        "do": [{"post": {"call": "slack.post_message", "input": {"channel": "#c", "text": "$run.input.note"}}}]
    }
    content = {
        "destination": {"channel": "#c"},
        "payload": {"contract": "slack.post_message", "input": {"channel": "#c"}},
    }
    entries = {e["field"]: e for e in approval_origins(definition, "post", "slack.post_message", content) or []}
    assert entries["channel"]["sent"] is True
    assert entries["text"]["sent"] is False
