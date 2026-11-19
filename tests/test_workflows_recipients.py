from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from src.workflows import definition_view as view
from src.workflows.actions import common
from src.workflows.actions.errors import ActionRefused
from src.workflows.actions.recipients import normalise
from src.workflows.validator import validate_definition

ON = {"agent_workflows", "workflow_data_reads", "workflow_email_send"}


@pytest.fixture(autouse=True)
def _switches(monkeypatch):
    monkeypatch.setattr("app.switches.switch_value", lambda name: name in ON)


def _definition():
    return {
        "workflow": "collections",
        "goal": "g",
        "trigger": "manual",
        "bindings": {
            "sender_person": {"person": "fin@example.com"},
            "reviewer": {"agent": "rev"},
            "writer": {"agent": "w"},
        },
        "budget": {"usd": 2},
        "do": [
            {
                "debtors": {
                    "call": "agnes.recipients",
                    "input": {
                        "sql": "SELECT id, name, email, amount FROM invoices",
                        "key": "id",
                        "email": "email",
                        "name": "name",
                        "max": 50,
                    },
                    "approval": "person($bindings.sender_person)",
                }
            },
            {
                "each": {
                    "for": {
                        "in": "$debtors.output.recipients",
                        "as": "debtor",
                        "max_iterations": 50,
                        "do": [
                            {
                                "draft": {
                                    "agent": "$bindings.writer",
                                    "task": "Remind $debtor.name",
                                    "output_schema": {"subject": "string", "body": "string"},
                                }
                            },
                            {
                                "send": {
                                    "call": "email.send",
                                    "input": {
                                        "to": ["$debtor.email"],
                                        "subject": "$draft.output.subject",
                                        "body": "$draft.output.body",
                                    },
                                    "approval": "agent($bindings.reviewer)",
                                    "dedupe_by": "$debtor.key",
                                }
                            },
                        ],
                    }
                }
            },
        ],
    }


def _send(definition):
    return definition["do"][1]["each"]["for"]["do"][1]["send"]


def test_a_send_to_people_from_an_approved_list_validates_and_names_the_list_in_disclosure():
    result = validate_definition(_definition())
    assert result.valid, [i.public() for i in result.errors]
    pairs = result.disclosure["acknowledgements_required"] + result.disclosure["blocked"]
    assert {p["destination"]["value"] for p in pairs} == {"data:debtors"}


def _codes(change):
    definition = _definition()
    change(definition)
    return {i.code for i in validate_definition(definition).errors}


@pytest.mark.parametrize(
    ("change", "code"),
    [
        (lambda d: _send(d).__setitem__("approval", "none"), "approval_required"),
        (lambda d: d["do"][0]["debtors"].pop("approval"), "approval_person_required"),
        (
            lambda d: d["do"][0]["debtors"].__setitem__("approval", "agent($bindings.reviewer)"),
            "approval_person_required",
        ),
        (lambda d: _send(d)["input"].__setitem__("to", ["$draft.output.subject"]), "destination_from_data"),
        (lambda d: _send(d)["input"].__setitem__("to", ["$debtor.phone"]), "destination_from_data"),
        (lambda d: d["do"][0]["debtors"]["input"].__setitem__("max", 501), "recipients_max"),
        (lambda d: d["do"][0]["debtors"]["input"].pop("email"), "recipients_column"),
        (lambda d: d["do"][1]["each"]["for"].__setitem__("max_iterations", 10), "loop_shorter_than_list"),
        (
            lambda d: d["do"][0]["debtors"]["input"].__setitem__("sql", "SELECT * FROM t WHERE id = '$run.id'"),
            "sql_not_literal",
        ),
    ],
)
def test_what_may_not_come_from_data_is_refused(change, code):
    assert code in _codes(change)


def test_a_list_approved_by_someone_else_keeps_the_sender_approving_each_email():
    definition = copy.deepcopy(_definition())
    definition["bindings"]["boss"] = {"person": "boss@example.com"}
    definition["do"][0]["debtors"]["approval"] = "person($bindings.boss)"
    assert "approval_person_required" in {i.code for i in validate_definition(definition).errors}


def test_the_list_is_normalised_deduplicated_and_skips_what_cannot_be_contacted():
    columns = ["id", "name", "email", "amount"]
    rows = [
        [1, "Ann", " Ann@Example.com ", 10],
        [2, "Bob", "not-an-address", 20],
        [1, "Ann again", "other@example.com", 30],
        [3, "Cid", "ann@example.com", 40],
        [None, "Nobody", "nobody@example.com", 50],
        [4, "Dee", "dee@example.com", 60],
    ]
    recipients, skipped = normalise(columns, rows, {"key": "id", "email": "email", "name": "name"})
    assert [(r["key"], r["email"], r["name"], r["amount"]) for r in recipients] == [
        ("1", "ann@example.com", "Ann", 10),
        ("4", "dee@example.com", "Dee", 60),
    ]
    assert [s["reason"] for s in skipped] == [
        "no valid email address",
        "the same key twice",
        "the same address twice",
        "no key",
    ]
    with pytest.raises(ActionRefused):
        normalise(columns, rows, {"key": "id", "email": "mail"})


def test_a_send_may_only_address_someone_on_the_approved_list(monkeypatch):
    monkeypatch.setattr(
        "src.workflows.actions.recipients.approved_addresses",
        lambda ctx, raw, field: ("debtors", {"ann@example.com"}),
    )
    assert common.data_recipient(None, "$debtor.email", "email", "Ann@Example.com") == "debtors"
    with pytest.raises(ActionRefused) as refused:
        common.data_recipient(None, "$debtor.email", "email", "mallory@example.com")
    assert refused.value.code == "recipient_not_approved"
    monkeypatch.setattr("src.workflows.actions.recipients.approved_addresses", lambda ctx, raw, field: None)
    assert common.data_recipient(None, "$debtor.email", "email", "ann@example.com") is None


def _recipients(sql):
    return {
        "call": "agnes.recipients",
        "input": {"sql": sql, "key": "id", "email": "email", "name": "name", "max": 50},
        "approval": "person($bindings.sender_person)",
    }


def _loop(name, source, send):
    return {
        name: {
            "for": {
                "in": f"${source}.output.recipients",
                "as": "item",
                "max_iterations": 50,
                "do": [
                    {
                        send: {
                            "call": "email.send",
                            "input": {"to": ["$item.email"], "subject": "Hello", "body": "Hello $item.name"},
                            "approval": "agent($bindings.reviewer)",
                            "dedupe_by": "$item.key",
                        }
                    }
                ],
            }
        }
    }


def test_sequential_loops_reusing_item_each_send_to_their_own_approved_list(monkeypatch):
    definition = _definition()
    definition["do"] = [
        {"prospects": _recipients("SELECT id, name, email FROM prospects")},
        {"customers": _recipients("SELECT id, name, email FROM customers")},
        _loop("each_prospect", "prospects", "send_prospect"),
        _loop("each_customer", "customers", "send_customer"),
    ]
    result = validate_definition(definition)
    assert result.valid, [i.public() for i in result.errors]
    assert view.step_destinations(definition, "send_prospect", "email.send") == {"data:prospects"}
    assert view.step_destinations(definition, "send_customer", "email.send") == {"data:customers"}

    rows = [
        {
            "run_id": "r1",
            "step_path": "prospects",
            "state": "succeeded",
            "output": {"recipients": [{"email": "ann@example.com"}]},
        },
        {
            "run_id": "r1",
            "step_path": "customers",
            "state": "succeeded",
            "output": {"recipients": [{"email": "bob@example.com"}]},
        },
    ]

    class _Repo:
        def steps_for_root(self, root_run_id):
            return rows

    monkeypatch.setattr("src.workflows.actions.disclosure.pinned_definition", lambda ctx: (definition, []))
    monkeypatch.setattr("src.repositories.workflow_engine_repo", lambda: _Repo())

    def ctx(step):
        return SimpleNamespace(step_name=step, run_id="r1", root_run_id="r1")

    assert common.data_recipient(ctx("send_prospect"), "$item.email", "email", "ann@example.com") == "prospects"
    assert common.data_recipient(ctx("send_customer"), "$item.email", "email", "bob@example.com") == "customers"
    with pytest.raises(ActionRefused) as refused:
        common.data_recipient(ctx("send_prospect"), "$item.email", "email", "bob@example.com")
    assert refused.value.code == "recipient_not_approved"
