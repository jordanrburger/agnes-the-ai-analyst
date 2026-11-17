from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.workflows import definition_view as view
from src.workflows import rights
from src.workflows.actions import common
from src.workflows.canonical import parse_definition_text

FIXTURE = Path(__file__).parent / "fixtures" / "workflows" / "linear_watch.yaml"


@pytest.fixture
def sources(monkeypatch):
    rows = {
        "s-broken": {"id": "s-broken", "name": "Slack", "enabled": True},
        "s-ok": {"id": "s-ok", "name": "slack", "enabled": True},
        "lin-1": {"id": "lin-1", "name": "Linear", "enabled": True},
    }
    repo = SimpleNamespace(
        get=lambda v: rows.get(v),
        get_by_name=lambda v: next((s for s in rows.values() if s["name"] == v), None),
        list_all=lambda: list(rows.values()),
    )
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: repo)
    return rows


def test_a_connection_value_is_an_id_first_then_an_exact_name(sources):
    assert rights.find_connection("s-broken")["id"] == "s-broken"
    assert rights.find_connection("slack")["id"] == "s-ok"
    assert rights.find_connection("Slack")["id"] == "s-broken"
    assert rights.find_connection("SLACK") is None
    assert rights.find_connection("LINEAR")["id"] == "lin-1"


def test_readiness_and_the_executor_resolve_a_binding_to_the_same_source(sources):
    ctx = SimpleNamespace(bindings={"slack": {"kind": "connection", "value": "slack"}})
    assert common.find_connection(ctx, "slack")["id"] == rights.find_connection("slack")["id"] == "s-ok"
    by_id = SimpleNamespace(bindings={"slack": {"kind": "connection", "value": "s-broken"}})
    assert common.find_connection(by_id, "slack")["id"] == rights.find_connection("s-broken")["id"] == "s-broken"


def test_a_provider_bound_by_source_id_is_checked_through_the_binding(sources):
    definition = parse_definition_text(FIXTURE.read_text(encoding="utf-8"))
    definition["bindings"]["linear"] = {"connection": "lin-1"}
    definition["bindings"]["slack"] = {"connection": "s-ok"}
    refs = view.owner_connections(definition)
    assert refs["linear"] == "lin-1"
    assert refs["slack"] == "s-ok"
    assert set(refs) == {"linear", "slack"}
    assert rights.find_connection(refs["slack"])["id"] == "s-ok"


def test_an_auxiliary_connection_binding_never_replaces_the_provider_pin(sources):
    definition = parse_definition_text(FIXTURE.read_text(encoding="utf-8"))
    definition["bindings"]["linear"] = {"connection": "lin-1"}
    definition["bindings"]["slack"] = {"connection": "s-ok"}
    definition["bindings"]["spare"] = {"connection": "Linear"}
    refs = view.owner_connections(definition)
    assert refs == {"linear": "lin-1", "slack": "s-ok"}


def test_a_consent_keeps_the_source_the_bound_connection_resolves_to(monkeypatch):
    from src.workflows.consents import required_consents

    rows = {
        "s-A": {"id": "s-A", "name": "Linear", "enabled": True},
        "s-B": {"id": "s-B", "name": "linear", "enabled": True},
    }
    repo = SimpleNamespace(
        get=lambda v: rows.get(v),
        get_by_name=lambda v: next((r for r in rows.values() if r["name"] == v), None),
        list_all=lambda: list(rows.values()),
    )
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: repo)
    definition = {
        "bindings": {"linear": {"connection": "Linear"}},
        "consents": [{"person": "someone", "connection": "Linear", "operations": ["linear.read_comments"]}],
    }
    [req] = required_consents(definition)
    assert req.connection == "linear"
    assert rights.find_connection(req.connection_ref)["id"] == "s-A"
    assert rights.find_connection(req.connection)["id"] == "s-B"


def test_an_explicit_binding_equal_to_the_lowercased_provider_still_wins_over_the_consent_name(monkeypatch):
    from src.workflows.consents import required_consents

    rows = {
        "s-A": {"id": "s-A", "name": "Linear", "enabled": True},
        "s-B": {"id": "s-B", "name": "linear", "enabled": True},
    }
    repo = SimpleNamespace(
        get=lambda v: rows.get(v),
        get_by_name=lambda v: next((r for r in rows.values() if r["name"] == v), None),
        list_all=lambda: list(rows.values()),
    )
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: repo)
    definition = {
        "bindings": {"linear": {"connection": "linear"}},
        "consents": [{"person": "someone", "connection": "Linear", "operations": ["linear.read_comments"]}],
    }
    [req] = required_consents(definition)
    assert rights.find_connection(req.connection_ref)["id"] == "s-B"


def test_a_probe_failure_names_only_the_error_class_never_the_message():
    from src.workflows.readiness import probe_failure_reason

    class Illegal(Exception):
        pass

    inner = Illegal("Illegal header value b'Bearer SECRET123\\n' at https://user:hunter2@example.test/mcp")
    group = BaseExceptionGroup("unhandled errors in a TaskGroup", [ExceptionGroup("nested", [inner])])
    reason = probe_failure_reason(group)
    assert "SECRET123" not in reason
    assert "hunter2" not in reason
    assert "ExceptionGroup" not in reason
    assert reason == "Other" or reason == "Illegal"


def test_a_provider_without_a_binding_resolves_to_the_connection_of_that_name_in_readiness_and_at_runtime(sources):
    from src.workflows.actions.errors import ActionBlocked

    definition = {"bindings": {}, "do": [{"note": {"call": "linear.create_comment", "input": {"issue": "x"}}}]}
    ref = view.connection_ref(definition, "linear")
    assert ref == "linear"
    runtime = common.find_connection(SimpleNamespace(bindings={}), "linear")
    assert runtime["id"] == rights.find_connection(ref)["id"] == "lin-1"
    del sources["lin-1"]
    assert rights.connection_rights("u", ref).code == "connection_unknown"
    with pytest.raises(ActionBlocked) as missing:
        common.find_connection(SimpleNamespace(bindings={}), "linear")
    assert missing.value.code == "connection_missing"


def test_an_action_uses_the_connection_the_activation_pinned_whatever_the_name_resolves_to_now(sources, monkeypatch):
    from src.workflows.actions.errors import ActionBlocked

    monkeypatch.setattr("src.workflows.agent_steps.pinned_connections", lambda activation_id: {"linear": "lin-1"})
    ctx = SimpleNamespace(bindings={}, activation_id="act-1")
    assert common.find_connection(ctx, "linear")["id"] == "lin-1"
    sources["lin-1"]["name"] = "Renamed"
    sources["lin-2"] = {"id": "lin-2", "name": "linear", "enabled": True}
    assert common.find_connection(ctx, "linear")["id"] == "lin-1"
    sources["lin-1"]["enabled"] = False
    with pytest.raises(ActionBlocked) as off:
        common.find_connection(ctx, "linear")
    assert off.value.code == "connection_disabled"
    del sources["lin-1"]
    with pytest.raises(ActionBlocked) as gone:
        common.find_connection(ctx, "linear")
    assert gone.value.code == "connection_missing"


def test_a_blocked_run_is_diagnosed_through_its_pinned_connections_lenders_and_missing_pins(sources, monkeypatch):
    from src.workflows import readiness

    def fake_rights(user_id, source_id, label=None):
        if source_id == "lin-1":
            return rights.RightsResult(False, "connection_unknown", "gone", source_id)
        if source_id == "s-ok":
            return rights.RightsResult(False, "connection_not_connected", "not connected", source_id)
        return rights.RightsResult(True, "ok", "")

    monkeypatch.setattr("app.instance_config.get_workflow_jira_actions_enabled", lambda: True)
    monkeypatch.setattr(rights, "source_rights", fake_rights)
    monkeypatch.setattr(readiness, "person_name", lambda user_id: {"lender-1": "Lena", "lender-2": "Karel"}[user_id])
    pins = {
        "connections": {"linear": "lin-1", "slack": "s-ok"},
        "consents": [
            {"person_user_id": "lender-1", "connection": "slack", "operations": ["slack.post_message"]},
            {"person_user_id": "lender-2", "connection": "slack", "operations": ["slack.post_message"]},
        ],
    }
    definition = {
        "bindings": {},
        "do": [
            {"a": {"call": "linear.create_comment", "input": {"issue": "x"}}},
            {"b": {"call": "slack.post_message", "input": {"channel": "#c", "text": "t"}}},
            {"c": {"call": "jira.create_issue", "input": {"project": "p"}}},
        ],
    }
    activation = {"version_number": 3, "pins": pins}
    checks = readiness.pinned_connection_problems("wf-1", definition, "owner-1", activation)
    by_code = {}
    for check in checks:
        by_code.setdefault(check.code, []).append(check)
    [gone] = by_code["connection_pin_gone"]
    public = gone.public(admin=False, owner=True)
    assert public["fix_link"] == "/workflows/wf-1?activate=3" and "activate" in public["fix_text"]
    assert sorted(c.subject for c in by_code["connection_not_connected"]) == ["Karel", "Lena"]
    assert {c.public(admin=False, owner=True)["fix_actor"] for c in by_code["connection_not_connected"]} == {
        "person:Lena",
        "person:Karel",
    }
    [unpinned] = by_code["connection_not_pinned"]
    assert unpinned.subject == "jira"
    assert unpinned.public(admin=False, owner=True)["fix_link"] == "/workflows/wf-1?activate=3"


def test_a_pin_whose_bound_connection_was_deleted_asks_to_change_the_binding(sources, monkeypatch):
    from src.workflows import readiness

    monkeypatch.setattr(
        rights,
        "source_rights",
        lambda user_id, source_id, label=None: rights.RightsResult(False, "connection_unknown", "gone"),
    )
    definition = {
        "bindings": {"linear": {"connection": "lin-deleted"}},
        "do": [{"a": {"call": "linear.create_comment", "input": {"issue": "x"}}}],
    }
    activation = {"version_number": 2, "pins": {"connections": {"linear": "lin-deleted"}}}
    [gone] = readiness.pinned_connection_problems("wf-1", definition, "owner-1", activation)
    owner = gone.public(admin=False, owner=True, manage=True)
    reader = gone.public(admin=False, owner=False, manage=False)
    assert owner["fix_link"] == "/workflows/wf-1?designer=1" and "binding" in owner["fix_text"]
    assert reader["fix_link"] is None and "binding" in reader["fix_text"]


@pytest.mark.parametrize(
    ("auth_method", "secret", "token", "code"),
    [
        ("bearer", "own-secret", None, "ok"),
        ("bearer", None, None, "connection_not_connected"),
        ("bearer", None, {"expires_at": None}, "connection_not_connected"),
        ("oauth", None, {"expires_at": None}, "ok"),
        ("oauth", "own-secret", None, "connection_not_connected"),
    ],
)
def test_a_per_person_connection_counts_as_connected_with_the_credential_the_call_would_use(
    sources, monkeypatch, auth_method, secret, token, code
):
    from app.api import mcp_policy

    sources["crm"] = {"id": "crm", "name": "crm", "enabled": True, "scope": "per_user", "auth_method": auth_method}
    monkeypatch.setattr(mcp_policy, "visible_mcp_source_ids", lambda user_id, ids: list(ids))
    monkeypatch.setattr("src.repositories.per_user_secrets_repo", lambda: SimpleNamespace(get=lambda s, u: secret))
    monkeypatch.setattr("src.repositories.mcp_user_oauth_tokens_repo", lambda: SimpleNamespace(get=lambda s, u: token))
    assert rights.source_rights("u", "crm").code == code
