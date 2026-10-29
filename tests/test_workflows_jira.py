from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.workflows import contracts
from src.workflows.canonical import parse_definition_text
from src.workflows.dsl import BINDING_KINDS
from src.workflows.validator import SUPPORTED_DISCLOSURE_PAIRS, supported_disclosure_pairs, validate_definition

FIXTURE = Path(__file__).parent / "fixtures" / "workflows" / "linear_watch.yaml"
SITE = "11111111-2222-3333-4444-555555555555"
PROJECT = f"{SITE}/SUP/Task"


@pytest.fixture
def jira_on(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_workflow_jira_actions_enabled", lambda: True)


def _definition(project: str = PROJECT) -> dict:
    raw = parse_definition_text(FIXTURE.read_text(encoding="utf-8"))
    raw["bindings"]["jira"] = {"connection": "jira"}
    raw["bindings"]["ticket"] = {"jira_project": project}
    raw["do"][3]["route"]["switch"][0]["do"].append(
        {
            "file": {
                "action": "jira.create_issue",
                "input": {"project": "$bindings.ticket", "summary": "Quotes: $assess.output.quotes"},
                "approval": "none",
            }
        }
    )
    return raw


def test_the_jira_contract_does_not_exist_while_the_switch_is_off(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_workflow_jira_actions_enabled", lambda: False)
    assert contracts.get_contract("jira.create_issue") is None
    assert "jira.create_issue" not in [c.name for c in contracts.list_contracts()]
    assert "jira_project" in BINDING_KINDS
    assert not validate_definition(_definition()).valid
    drift = contracts.detect_drift({"jira.create_issue": "sha256:" + "0" * 64})
    assert [d.code for d in drift] == ["removed"]


def test_the_jira_contract_is_a_once_write_to_a_bound_project(jira_on):
    contract = contracts.get_contract("jira.create_issue")
    assert contract is not None
    assert (contract.effect, contract.retry, contract.provider) == ("write", "once", "jira")
    assert contract.mcp_tool == "createJiraIssue"
    assert contract.audience_kind == "jira_project"
    destination = contract.destinations[0]
    assert destination.binding_kinds == ("jira_project",) and destination.allow_literal is False
    assert ("linear_project", "jira_project") in supported_disclosure_pairs()


def test_a_definition_files_an_issue_only_into_a_fixed_project(jira_on):
    result = validate_definition(_definition())
    assert result.valid, [i.public() for i in result.errors]
    assert "jira.create_issue" in result.contracts
    pairs = [(p["source"]["kind"], p["destination"]["kind"]) for p in result.disclosure["acknowledgements_required"]]
    assert ("linear_project", "jira_project") in pairs

    for bad in ("SUP", f"{SITE}/SUP", f"{SITE}/SUP/", f"{SITE}/sup/Task", f"{SITE}/SUP/Task/extra", "$run.id"):
        assert any(i.code == "invalid_binding" for i in validate_definition(_definition(bad)).errors), bad

    literal = _definition()
    literal["do"][3]["route"]["switch"][0]["do"][-1]["file"]["input"]["project"] = PROJECT
    assert any(i.code == "destination_not_bound" for i in validate_definition(literal).errors)


def test_a_disclosure_pair_into_jira_is_unsupported_while_the_switch_is_off(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_workflow_jira_actions_enabled", lambda: False)
    assert supported_disclosure_pairs() == SUPPORTED_DISCLOSURE_PAIRS
    assert ("linear_project", "jira_project") not in SUPPORTED_DISCLOSURE_PAIRS


def test_the_project_binding_splits_into_site_project_and_issue_type():
    from src.workflows.actions import jira

    assert jira.parse_project(PROJECT) == (SITE, "SUP", "Task")
    assert jira.parse_project("a/BC/Sub-task") == ("a", "BC", "Sub-task")
    for bad in ("x", "a/b", "a/B/", "/B/T", "a/B/T/x"):
        with pytest.raises(ValueError):
            jira.parse_project(bad)


def test_an_issue_type_with_more_required_fields_is_refused():
    from src.workflows.actions import jira

    plain = {
        "fields": [
            {"fieldId": "summary", "required": True},
            {"fieldId": "description", "required": False},
            {"fieldId": "project", "required": True},
            {"fieldId": "issuetype", "required": True},
            {"fieldId": "reporter", "required": True},
            {"fieldId": "labels", "required": False},
        ]
    }
    assert jira.extra_required_fields(plain) == []
    demanding = {
        "fields": [
            {"fieldId": "summary", "required": True},
            {"fieldId": "customfield_10042", "name": "Customer", "required": True},
            {"fieldId": "priority", "name": "Priority", "required": True, "hasDefaultValue": True},
            {"fieldId": "components", "name": "Components", "required": True},
        ]
    }
    assert jira.extra_required_fields(demanding) == ["Customer", "Components"]
    assert jira.extra_required_fields({"values": plain["fields"]}) == []
    assert jira.extra_required_fields(None) is None
    assert jira.extra_required_fields({"unrelated": 1}) is None


def test_a_reply_is_accepted_only_with_an_issue_key():
    from src.workflows.actions import jira

    assert jira.jira_envelope({"key": "SUP-12", "id": "10001"}) == ("accepted", "SUP-12", None)
    assert jira.jira_envelope({"issue": {"key": "SUP-13"}})[1] == "SUP-13"
    assert jira.jira_envelope({"errors": {"summary": "required"}})[0] == "rejected"
    assert jira.jira_envelope({"errorMessages": ["No permission"]})[0] == "rejected"
    for data in (None, "created", {"id": "10001"}, {"key": "not a key"}, {"key": ""}, []):
        assert jira.jira_envelope(data)[0] == "unknown", data


def _plan(project: str = PROJECT):
    from src.workflows.engine.executors import EffectPlan

    return EffectPlan(
        contract_name="jira.create_issue",
        effect="write",
        retry="once",
        payload={
            "contract": "jira.create_issue",
            "input": {"project": project, "summary": "Broken login", "description": "Steps"},
        },
        destination={"project": project, "connection": "jira", "tool": "createJiraIssue"},
    )


def _send(monkeypatch, behaviour, plan=None):
    from src.workflows.actions import connected, jira
    from src.workflows.engine.executors import AttemptRef

    seen: dict = {}

    def call(source, tool, arguments, *, subject_user_id, recheck=None):
        seen.update(tool=tool, arguments=arguments, subject=subject_user_id)
        if isinstance(behaviour, BaseException):
            raise behaviour
        return behaviour

    monkeypatch.setattr(connected._Base, "_prepare", lambda self, c, p: ({"id": "jira"}, "subject"))
    monkeypatch.setattr(jira, "call_connected_tool", call)
    result = jira.JiraCreateIssue().send(SimpleNamespace(), plan or _plan(), AttemptRef("inv", "att", 1, False))
    return result, seen


def _reply(data):
    return SimpleNamespace(data=data, text="", is_error=False, error_text=None, digest="sha256:x")


def test_a_created_issue_is_a_receipt_with_its_key_and_the_pinned_arguments(monkeypatch):
    result, seen = _send(monkeypatch, _reply({"key": "SUP-7"}))
    assert result.outcome == "accepted" and result.provider_ref == "SUP-7" and result.output["ref"] == "SUP-7"
    assert seen["tool"] == "createJiraIssue" and seen["subject"] == "subject"
    assert seen["arguments"] == {
        "cloudId": SITE,
        "projectKey": "SUP",
        "issueTypeName": "Task",
        "summary": "Broken login",
        "description": "Steps",
    }


def test_a_lost_reply_is_never_accepted_and_a_missing_credential_is_not_sent(monkeypatch):
    from src.workflows.actions.mcp import NotSent

    with pytest.raises(TimeoutError):
        _send(monkeypatch, TimeoutError("no reply"))
    assert _send(monkeypatch, NotSent("no usable credential"))[0].outcome == "rejected"
    assert _send(monkeypatch, _reply({"note": "created"}))[0].outcome == "unknown"
    assert _send(monkeypatch, _reply({"errors": {"issuetype": "bad"}}))[0].outcome == "rejected"


def test_an_unparseable_project_is_rejected_before_any_call(monkeypatch):
    result, seen = _send(monkeypatch, _reply({"key": "SUP-1"}), plan=_plan("garbage"))
    assert result.outcome == "rejected" and not seen


def test_a_test_run_simulates_without_calling_jira():
    from src.workflows.actions import jira

    out = jira.JiraCreateIssue().simulate(SimpleNamespace(), _plan())
    assert out["ref"] == out["key"] and out["key"].startswith("SIM-")
    assert out == jira.JiraCreateIssue().simulate(SimpleNamespace(), _plan())


fetch_subjects: list = []


def _readiness_run(monkeypatch, outcome, definition=None):
    from datetime import UTC, datetime

    from src.workflows import readiness, rights
    from src.workflows.actions import jira

    monkeypatch.setattr(rights, "find_connection", lambda name: {"id": "jira", "name": "jira"})

    fetch_subjects.clear()

    def fetch(source, subject, site, project, issue_type):
        fetch_subjects.append(subject)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(jira, "fetch_required_fields", fetch)
    run = readiness._Run("wf", datetime.now(UTC))
    readiness._jira_checks(run, definition or _definition(), "owner", True)
    assert run.asked == len(fetch_subjects) > 0
    return [(c.code, c.status) for c in run.checks]


def test_readiness_refuses_an_issue_type_with_extra_required_fields(jira_on, monkeypatch):
    assert _readiness_run(monkeypatch, (["Customer"], False)) == [("jira_required_fields", "red")]
    assert _readiness_run(monkeypatch, ([], False)) == [("jira_issue_type_simple", "ok")]
    assert _readiness_run(monkeypatch, None) == [("jira_issue_type_unchecked", "unknown")]
    assert _readiness_run(monkeypatch, LookupError("no such type")) == [("jira_issue_type_unchecked", "unknown")]


def test_readiness_requires_the_step_to_give_a_description_when_the_issue_type_needs_one(jira_on, monkeypatch):
    assert _readiness_run(monkeypatch, ([], True)) == [("jira_description_required", "red")]
    given = _definition()
    given["do"][3]["route"]["switch"][0]["do"][-1]["file"]["input"]["description"] = "$assess.output.quotes"
    assert _readiness_run(monkeypatch, ([], True), given) == [("jira_issue_type_simple", "ok")]
    blank = _definition()
    blank["do"][3]["route"]["switch"][0]["do"][-1]["file"]["input"]["description"] = " "
    assert _readiness_run(monkeypatch, ([], True), blank) == [("jira_description_required", "red")]


def test_readiness_asks_jira_as_the_lender_when_the_connection_is_lent(jira_on, monkeypatch):
    from src.workflows import consents

    lent = SimpleNamespace(connection="jira", person_user_id="lender", operations=("jira.create_issue",))
    monkeypatch.setattr(consents, "required_consents", lambda definition: [lent])
    assert _readiness_run(monkeypatch, ([], False)) == [("jira_issue_type_simple", "ok")]
    assert fetch_subjects == ["lender"]
    monkeypatch.setattr(consents, "required_consents", lambda definition: [])
    _readiness_run(monkeypatch, ([], False))
    assert fetch_subjects == ["owner"]


def test_dispatch_rejects_a_missing_description_when_the_issue_type_requires_one(monkeypatch):
    from src.workflows.actions import jira

    plan = _plan()
    del plan.payload["input"]["description"]
    monkeypatch.setattr(jira, "fetch_required_fields", lambda *a: ([], True))
    result, seen_call = _send(monkeypatch, _reply({"key": "SUP-1"}), plan=plan)
    assert result.outcome == "rejected" and not seen_call
    monkeypatch.setattr(jira, "fetch_required_fields", lambda *a: ([], False))
    assert _send(monkeypatch, _reply({"key": "SUP-1"}), plan=plan)[0].outcome == "accepted"
    monkeypatch.setattr(jira, "fetch_required_fields", lambda *a: None)
    assert _send(monkeypatch, _reply({"key": "SUP-1"}), plan=plan)[0].outcome == "rejected"


ISSUE_TYPES_REPLY = {
    "startAt": 0,
    "maxResults": 3,
    "total": 5,
    "issueTypes": [
        {"self": "https://example.invalid/issuetype/10130", "id": "10130", "name": "Task", "subtask": False},
        {"self": "https://example.invalid/issuetype/10131", "id": "10131", "name": "Bug", "subtask": False},
    ],
}


def _fields_reply(*extra):
    required = [
        {"required": True, "name": "Issue Type", "key": "issuetype", "hasDefaultValue": False, "fieldId": "issuetype"},
        {"required": True, "name": "Project", "key": "project", "hasDefaultValue": False, "fieldId": "project"},
        {"required": True, "name": "Summary", "key": "summary", "hasDefaultValue": False, "fieldId": "summary"},
    ]
    return {"startAt": 0, "maxResults": 50, "total": 13, "fields": [*required, *extra]}


def _fetch(monkeypatch, fields_reply):
    from src.workflows.actions import jira

    calls = []

    def call(source, tool, arguments, *, subject_user_id):
        calls.append((tool, arguments))
        data = ISSUE_TYPES_REPLY if tool == jira.JIRA_ISSUE_TYPES else fields_reply
        return _reply(data)

    monkeypatch.setattr(jira, "call_connected_tool", call)
    return jira.fetch_required_fields({"id": "jira"}, "owner", SITE, "SUP", "Bug"), calls


def test_the_real_issue_type_reply_resolves_a_name_to_its_id(monkeypatch):
    result, calls = _fetch(monkeypatch, _fields_reply())
    assert result == ([], False)
    assert calls[0][1]["cloudId"] == SITE and calls[0][1]["projectIdOrKey"] == "SUP"
    assert calls[1][1]["cloudId"] == SITE and calls[1][1]["issueTypeId"] == "10131"


def test_the_real_field_reply_with_only_the_basics_is_ready_even_when_total_is_larger(jira_on, monkeypatch):
    result, _calls = _fetch(monkeypatch, _fields_reply())
    assert result == ([], False)
    assert _readiness_run(monkeypatch, result) == [("jira_issue_type_simple", "ok")]


def test_the_real_field_reply_with_a_required_custom_field_is_red(jira_on, monkeypatch):
    custom = {
        "required": True,
        "name": "Customer",
        "key": "customfield_10042",
        "hasDefaultValue": False,
        "fieldId": "customfield_10042",
    }
    result, _calls = _fetch(monkeypatch, _fields_reply(custom))
    assert result == (["Customer"], False)
    assert _readiness_run(monkeypatch, result) == [("jira_required_fields", "red")]


def _paged(monkeypatch, types_pages, fields_pages):
    from src.workflows.actions import jira

    calls = []

    def call(source, tool, arguments, *, subject_user_id):
        calls.append((tool, arguments))
        pages = types_pages if tool == jira.JIRA_ISSUE_TYPES else fields_pages
        index = min(arguments["startAt"] // arguments["maxResults"], len(pages) - 1)
        return _reply(pages[index])

    monkeypatch.setattr(jira, "call_connected_tool", call)
    return jira.fetch_required_fields({"id": "jira"}, "owner", SITE, "SUP", "Bug"), calls


def _types_page(count, names=()):
    items = [{"id": str(i), "name": f"Type {i}"} for i in range(count - len(names))]
    items += [{"id": "900", "name": name} for name in names]
    return {"issueTypes": items}


def test_an_issue_type_on_the_second_page_is_found(monkeypatch):
    result, calls = _paged(monkeypatch, [_types_page(200), _types_page(3, ["Bug"])], [_fields_reply()])
    assert result == ([], False)
    assert [c[1]["startAt"] for c in calls if c[0].endswith("Metadata")] == [0, 200]
    assert calls[-1][1]["issueTypeId"] == "900"


def test_a_required_field_on_the_second_page_is_red(jira_on, monkeypatch):
    full = {"fields": [{"fieldId": f"f{i}", "required": False} for i in range(50)]}
    custom = {"fields": [{"fieldId": "customfield_1", "name": "Customer", "required": True}]}
    result, _calls = _paged(monkeypatch, [ISSUE_TYPES_REPLY], [full, custom])
    assert result == (["Customer"], False)


def test_hitting_the_page_bound_is_unknown_never_green(jira_on, monkeypatch):
    full = {"fields": [{"fieldId": f"f{i}", "required": False} for i in range(50)]}
    result, calls = _paged(monkeypatch, [ISSUE_TYPES_REPLY], [full])
    assert result is None
    assert len(calls) == 1 + 10
    endless = _types_page(200)
    types_result, types_calls = _paged(monkeypatch, [endless], [_fields_reply()])
    assert types_result is None and len(types_calls) == 10
    assert _readiness_run(monkeypatch, result) == [("jira_issue_type_unchecked", "unknown")]


def test_a_server_that_caps_the_page_size_is_followed_to_the_next_page(monkeypatch):
    from src.workflows.actions import jira

    items = [{"id": str(i), "name": f"Type {i}"} for i in range(59)] + [{"id": "900", "name": "Bug"}]
    calls = []

    def call(source, tool, arguments, *, subject_user_id):
        calls.append((tool, dict(arguments)))
        if tool == jira.JIRA_ISSUE_TYPES:
            start = arguments["startAt"]
            return _reply({"startAt": start, "maxResults": 50, "total": 60, "issueTypes": items[start : start + 50]})
        return _reply(_fields_reply())

    monkeypatch.setattr(jira, "call_connected_tool", call)
    result = jira.fetch_required_fields({"id": "jira"}, "owner", SITE, "SUP", "Bug")
    assert result == ([], False)
    listing = [c[1] for c in calls if c[0] == jira.JIRA_ISSUE_TYPES]
    assert [c["startAt"] for c in listing] == [0, 50] and listing[0]["maxResults"] == 200
    assert calls[-1][1]["issueTypeId"] == "900"
