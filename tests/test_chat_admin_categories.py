from __future__ import annotations

import pytest
from fastapi.routing import APIRoute

from app.auth import admin_routes
from app.auth.admin_routes import (
    WRITE_METHODS,
    RouteClass,
    classify,
    classify_body,
    route_fixed_reason,
    route_is_admin,
)
from src.chat_admin_categories import (
    ADMIN_ON_REFUSAL,
    ADMIN_WRITE_TOOL_CATEGORIES,
    BODY_CLASSIFIERS,
    FIXED_DENY_ROUTES,
    JOB_KIND_CATEGORIES,
    ROUTE_CATEGORIES,
    category_for,
)
from src.chat_admin_policy import CATEGORIES


def _write_routes(app):
    for route in app.routes:
        if isinstance(route, APIRoute):
            for method in sorted((route.methods or set()) & WRITE_METHODS):
                yield f"{method} {route.path}", route


def _all_write_routes(app):
    return [(k, r) for k, r in _write_routes(app)]


def _admin_write_routes(app):
    return [
        (k, route_fixed_reason(r) is not None or k in FIXED_DENY_ROUTES)
        for k, r in _write_routes(app)
        if route_is_admin(r)
    ]


def _category_or_body(key):
    return ROUTE_CATEGORIES.get(key) or (key in BODY_CLASSIFIERS and "body") or None


def _registered_job_kinds():
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS

    saved = dict(JOB_KINDS)
    JOB_KINDS.clear()
    try:
        register_all_kinds()
        return set(JOB_KINDS) - {"agent_response"}
    finally:
        JOB_KINDS.clear()
        JOB_KINDS.update(saved)


def _json_body_route(app, key):
    method, template = key.split(" ", 1)
    route = next(r for k, r in _write_routes(app) if k == key)
    return route.body_field is not None and route.body_field.field_info.annotation is not bytes


def _admin_write_tool_names():
    from app.api import mcp_http
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

    read_only = {
        t.name for t in mcp_http.mcp._tool_manager.list_tools() if t.annotations and t.annotations.read_only_hint
    }
    return set(ADMIN_TOOL_NAMES) - read_only


def _mode(monkeypatch, on):
    monkeypatch.setattr(admin_routes, "super_admin_mode", lambda: on)
    admin_routes._match.cache_clear()


def test_every_admin_write_route_is_fixed_or_categorised(shared_app):
    missing = [k for k, fixed in _admin_write_routes(shared_app) if not fixed and _category_or_body(k) is None]
    assert not missing, f"categorise these in src/chat_admin_categories.py: {missing}"


def test_no_fixed_route_is_also_categorised(shared_app):
    assert not [k for k, fixed in _admin_write_routes(shared_app) if fixed and _category_or_body(k) is not None]


def test_every_registered_job_kind_has_a_category():
    registered = _registered_job_kinds()
    assert registered == set(JOB_KIND_CATEGORIES), registered ^ set(JOB_KIND_CATEGORIES)


def test_every_rule_names_a_live_route(shared_app):
    live = {k for k, _ in _all_write_routes(shared_app)}
    assert set(ROUTE_CATEGORIES) | set(BODY_CLASSIFIERS) | set(ADMIN_ON_REFUSAL) | set(FIXED_DENY_ROUTES) <= live


def test_opt_in_routes_take_a_json_body(shared_app):
    assert all(_json_body_route(shared_app, k) for k in ADMIN_ON_REFUSAL)


def test_categories_and_tools_are_valid():
    used = set(ROUTE_CATEGORIES.values()) | set(JOB_KIND_CATEGORIES.values()) | set(ADMIN_ON_REFUSAL.values())
    assert used <= set(CATEGORIES)
    assert all(cats <= set(CATEGORIES) for cats in ADMIN_WRITE_TOOL_CATEGORIES.values())
    assert set(ADMIN_WRITE_TOOL_CATEGORIES) <= _admin_write_tool_names()


def test_every_listed_admin_write_tool_has_categories():
    assert all(ADMIN_WRITE_TOOL_CATEGORIES[name] for name in ADMIN_WRITE_TOOL_CATEGORIES)


def test_super_admin_routes_follow_the_live_mode(shared_app, monkeypatch):
    _mode(monkeypatch, True)
    assert classify(shared_app, "POST", "/api/admin/server-config").kind == "fixed_deny"
    _mode(monkeypatch, False)
    rc = classify(shared_app, "POST", "/api/admin/server-config")
    assert (rc.kind, rc.needs_body) == ("admin", True)


def test_fixed_gates_classify_as_fixed_deny(shared_app, monkeypatch):
    _mode(monkeypatch, False)
    assert classify(shared_app, "POST", "/auth/tokens").reason == "durable_credential"
    assert classify(shared_app, "POST", "/api/admin/session-analysis/run").reason == "super_admin"
    assert classify(shared_app, "POST", "/api/admin/graph/merges/apply").reason == "data_surface"


def test_ordinary_and_opt_in_routes(shared_app, monkeypatch):
    _mode(monkeypatch, False)
    assert classify(shared_app, "GET", "/api/me/home-stats").kind == "pass"
    rc = classify(shared_app, "POST", "/api/data-apps")
    assert (rc.kind, rc.category) == ("admin_on_refusal", "data_apps")
    assert classify(shared_app, "POST", "/api/admin/register-table").category == "other_admin"
    assert classify(shared_app, "POST", "/api/admin/metadata/t1").category == "tables"


def test_body_classifiers(shared_app, monkeypatch):
    _mode(monkeypatch, False)
    jobs = classify(shared_app, "POST", "/api/jobs")
    assert classify_body(jobs, {"kind": "jobs-prune"}).category == "deletes_and_purges"
    assert classify_body(jobs, {"kind": "no-such-kind"}).category == "deletes_and_purges"
    assert classify_body(jobs, {"kind": "marketplaces-sync"}).category == "jobs_routine"
    assert classify_body(jobs, {"kind": "session-sensitivity-rate"}).reason == "break_glass"
    assert classify_body(jobs, {"kind": "brain-fast-path"}).reason == "internal_job"
    cfg = classify(shared_app, "POST", "/api/admin/server-config")
    assert classify_body(cfg, {"sections": {"chat_admin_policy": {"tables": "allow"}}}) == RouteClass(
        "fixed_deny", "/api/admin/server-config", None, "self_escalation", False
    )
    assert classify_body(cfg, {"sections": {"chat": {"broker_admin_reads": True}}}).kind == "fixed_deny"
    assert classify_body(cfg, {"sections": {"features": {"other": True}}}).category == "instance_config"
    conf = classify(shared_app, "POST", "/api/admin/configure")
    assert classify_body(conf, {"allowed_domain": "x.example"}).reason == "self_escalation"
    assert classify_body(conf, {"data_source": "keboola"}).category == "instance_config"
    question = classify(shared_app, "PATCH", "/api/admin/brain-score/questions/bsq_1")
    assert classify_body(question, {"remove_persona_ids": ["bsp_1"]}, "PATCH").category == "deletes_and_purges"
    assert classify_body(question, {"question": "Revenue?"}, "PATCH").category == "knowledge"
    monkeypatch.setattr("src.chat_admin_categories.policy_for", lambda c: {"knowledge": "deny"}.get(c, "allow"))
    mixed = {"question": "Revenue?", "remove_persona_ids": ["bsp_1"]}
    assert classify_body(question, mixed, "PATCH").category == "knowledge"


@pytest.mark.parametrize("method,template", [("POST", "/api/admin/register-table"), ("POST", "/api/data-apps")])
def test_category_for(method, template):
    assert category_for(method, template) in CATEGORIES


def test_break_glass_routes_are_fixed_deny(shared_app, monkeypatch):
    _mode(monkeypatch, False)
    for method, path in [
        ("POST", "/api/admin/super-admins"),
        ("DELETE", "/api/admin/super-admins/u1"),
        ("POST", "/api/admin/graph/records/reconcile"),
    ]:
        rc = classify(shared_app, method, path)
        assert (rc.kind, rc.reason) == ("fixed_deny", "break_glass")


def test_credential_returning_user_routes_are_fixed_deny_while_a_plain_create_is_not():
    assert FIXED_DENY_ROUTES["POST /api/users/{user_id}/reset-password"] == "durable_credential"
    assert FIXED_DENY_ROUTES["POST /api/users/{user_id}/set-password"] == "durable_credential"
    create = BODY_CLASSIFIERS["POST /api/users"]
    assert create({"email": "a@example.com", "name": "A"}) == "accounts"
    assert create({"email": "a@example.com", "name": "A", "send_invite": False}) == "accounts"
    assert create({"email": "a@example.com", "name": "A", "send_invite": True}) == "fixed:durable_credential"
    assert create({"email": "a@example.com", "name": "A", "send_invite": "yes"}) == "fixed:durable_credential"
    assert create(None) == "fixed:durable_credential"


def test_a_brain_pages_reset_is_a_delete_while_a_plain_sync_is_routine():
    jobs = BODY_CLASSIFIERS["POST /api/jobs"]
    assert jobs({"kind": "brain-pages-sync"}) == "jobs_routine"
    assert jobs({"kind": "brain-pages-sync", "payload": {}}) == "jobs_routine"
    assert jobs({"kind": "brain-pages-sync", "payload": {"full": True}}) == "jobs_routine"
    assert jobs({"kind": "brain-pages-sync", "payload": {"revert_restructure": "r1"}}) == "jobs_routine"
    assert jobs({"kind": "brain-pages-sync", "payload": {"reset": True}}) == "deletes_and_purges"
    assert jobs({"kind": "brain-pages-sync", "payload": {"reset": "yes"}}) == "jobs_routine"
    assert jobs({"kind": "brain-pages-sync", "payload": {"reset": 1}}) == "jobs_routine"


@pytest.mark.parametrize(
    ("payload", "resets"),
    [({"reset": True}, True), ({"reset": "yes"}, False), ({"reset": 1}, False), ({"reset": False}, False), ({}, False)],
)
def test_a_brain_pages_sync_is_filed_by_the_reset_check_the_job_runs(payload, resets):
    from src.brain_pages.sync import is_reset_payload

    assert is_reset_payload(payload) is resets
    category = BODY_CLASSIFIERS["POST /api/jobs"]({"kind": "brain-pages-sync", "payload": payload})
    assert category == ("deletes_and_purges" if resets else "jobs_routine")


@pytest.mark.parametrize("raw", [False, "off", "denied", 0, ["deny"]])
def test_an_invalid_policy_value_never_resolves_past_ask(monkeypatch, raw):
    from src import chat_admin_policy
    from src.chat_admin_policy import policy_for

    monkeypatch.setattr(chat_admin_policy, "_configured_policy", lambda category: raw)
    assert policy_for("tables") == "ask"
    assert policy_for("deletes_and_purges") == "ask"
    from app.api.admin import _feature_flags_inventory

    rows = {row["name"]: row for row in _feature_flags_inventory()}
    assert rows["chat_admin_policy_tables"]["value_label"] == "ask"
