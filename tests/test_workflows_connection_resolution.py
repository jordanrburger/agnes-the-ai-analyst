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


def test_a_blocked_run_is_diagnosed_through_its_pinned_connections_including_lent_ones(sources, monkeypatch):
    from src.workflows import readiness

    seen = []

    def fake_rights(user_id, source_id, label=None):
        seen.append((user_id, source_id))
        if source_id == "lin-1":
            return rights.RightsResult(False, "connection_disabled", "turned off", source_id)
        if source_id == "s-ok":
            return rights.RightsResult(False, "connection_not_connected", "not connected", source_id)
        return rights.RightsResult(True, "ok", "")

    monkeypatch.setattr(rights, "source_rights", fake_rights)
    monkeypatch.setattr(readiness, "person_name", lambda user_id: "Lena")
    sources["lin-2"] = {"id": "lin-2", "name": "linear", "enabled": True}
    pins = {
        "connections": {"linear": "lin-1", "slack": "s-ok", "jira": "lin-2"},
        "consents": [{"person_user_id": "lender-1", "connection": "slack", "operations": ["slack.post_message"]}],
    }
    definition = {"bindings": {}, "do": []}
    checks = {c.subject: c for c in readiness.pinned_connection_problems("wf-1", definition, "owner-1", pins)}
    assert set(seen) == {("owner-1", "lin-1"), ("lender-1", "s-ok"), ("owner-1", "lin-2")}
    assert set(checks) == {"linear", "slack"}
    assert checks["linear"].code == "connection_disabled"
    assert checks["linear"].public(admin=True, owner=False)["fix_link"]
    lent = checks["slack"].public(admin=False, owner=True)
    assert checks["slack"].code == "connection_not_connected"
    assert lent["fix_actor"] == "person:Lena"
