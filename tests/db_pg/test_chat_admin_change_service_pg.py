from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from app.chat import admin_changes
from app.chat.admin_changes import (
    Decision,
    HeldRequest,
    HoldRefused,
    evaluate,
    hold,
    request_digest,
    trace_allow,
    verify_replay,
    widens_own_reach,
)
from app.chat.outside_values import Value, value_hash
from src.repositories.chat_admin_changes_pg import ChatAdminChangesPgRepository
from src.repositories.chat_outside_content_pg import ChatOutsideContentPgRepository

pytestmark = pytest.mark.pg_only

SESSION = "sess1"
USER = "admin1"


def _held(body=None, *, path="/api/admin/memory-domains", template_params=None, query=""):
    raw = json.dumps(body).encode() if body is not None else b""
    return HeldRequest(
        method="POST",
        path=path,
        raw_query=query,
        content_type="application/json" if raw else "",
        body=raw,
        path_params=template_params or {},
    )


@pytest.fixture
def service_world(pg_engine_at_head, monkeypatch):
    from app import notifications
    from src import repositories

    changes = ChatAdminChangesPgRepository(pg_engine_at_head)
    outside = ChatOutsideContentPgRepository(pg_engine_at_head)
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions (id, user_email, surface, started_at, message_count, archived) "
                "VALUES (:id, 'admin@example.com', 'web', now(), 0, false)"
            ),
            {"id": SESSION},
        )
    monkeypatch.setattr(repositories, "chat_admin_changes_repo", lambda: changes)
    monkeypatch.setattr(repositories, "chat_outside_content_repo", lambda: outside)
    monkeypatch.setattr(repositories, "audit_repo", lambda: SimpleNamespace(log=lambda **kw: audits.append(kw)))
    audits: list[dict] = []
    published: list[dict] = []
    sent: list[tuple] = []
    monkeypatch.setattr(admin_changes, "publish_change", lambda row: published.append(row))
    monkeypatch.setattr(admin_changes, "_approval_timeout", lambda: 300)
    monkeypatch.setattr("app.secrets_vault.encrypt_secret", lambda value: value.encode())
    monkeypatch.setattr("app.secrets_vault.decrypt_secret", lambda token: bytes(token).decode())
    monkeypatch.setattr(notifications, "publish_notification", lambda user, payload, **kw: sent.append((user, payload)))
    inboxed: list[tuple] = []
    monkeypatch.setattr(
        notifications, "record_in_inbox", lambda user, payload, **kw: inboxed.append((user, payload, kw)) or True
    )
    monkeypatch.setattr(admin_changes, "_open_turn_id", lambda session_id: "turn1")
    monkeypatch.setattr("app.chat.outside_observer.outside_content_checks_on", lambda: True)

    def args(category, body=None, **over):
        base = {
            "session_id": SESSION,
            "user_id": USER,
            "category": category,
            "route_template": "POST /api/admin/memory-domains",
            "held": _held(body if body is not None else {"name": "x"}),
        }
        base.update(over)
        return base

    def hold_args(body=None, category="other_admin"):
        held = _held(body if body is not None else {"name": "x"})
        return {
            "session_id": SESSION,
            "user_id": USER,
            "category": category,
            "decision": Decision("ask", {"policy": True, "taint": [], "outside_values": [], "own_reach": False}),
            "initiator": "tool",
            "tool_name": "admin_memory_domains_create",
            "route_template": "POST /api/admin/memory-domains",
            "held": held,
        }

    def taint(kind, label):
        outside.mark(session_id=SESSION, source_kind=kind, source_label=label, turn_id=None, now=datetime.now(UTC))

    def record_value(kind, normalized):
        outside.add_values(
            SESSION, [(value_hash(Value(kind, normalized)), kind, "web", "example.com")], datetime.now(UTC)
        )

    def person_says(text):
        with pg_engine_at_head.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO chat_messages (id, session_id, role, content, sender_email) "
                    "VALUES (:id, :s, 'user', :c, 'admin@example.com')"
                ),
                {"id": f"m{abs(hash(text))}", "s": SESSION, "c": text},
            )

    return SimpleNamespace(
        args=args,
        hold_args=hold_args,
        taint=taint,
        record_value=record_value,
        person_says=person_says,
        changes=changes,
        audits=audits,
        published=published,
        sent=sent,
        inboxed=inboxed,
    )


def test_allow_turns_into_ask_while_tainted(service_world):
    assert evaluate(**service_world.args("knowledge")).policy == "allow"
    service_world.taint("web", "example.com")
    decision = evaluate(**service_world.args("knowledge"))
    assert decision.policy == "ask" and decision.ask_reason["taint"]


def test_with_outside_content_checks_off_taint_and_outside_values_do_not_ask(service_world, monkeypatch):
    monkeypatch.setattr("app.chat.outside_observer.outside_content_checks_on", lambda: False)
    service_world.taint("web", "example.com")
    service_world.record_value("email", "dana@outside.example")
    assert evaluate(**service_world.args("knowledge", body={"owner_email": "dana@outside.example"})).policy == "allow"


def test_an_outside_value_asks_unless_the_person_wrote_it(service_world):
    service_world.record_value("email", "dana@outside.example")
    body = {"owner_email": "dana@outside.example"}
    assert evaluate(**service_world.args("knowledge", body=body)).policy == "ask"
    service_world.person_says("please use Dana@Outside.Example")
    assert evaluate(**service_world.args("knowledge", body=body)).policy == "allow"


def test_an_outside_value_in_a_credential_field_is_shown_hidden(service_world):
    service_world.record_value("identifier", "sk-live-abcdef123")
    decision = evaluate(**service_world.args("knowledge", body={"api_key": "sk-live-abcdef123"}))
    assert decision.policy == "ask"
    assert decision.ask_reason["outside_values"][0]["value"] == "(hidden)"


def test_a_deny_policy_and_an_unknown_category_never_allow(service_world, monkeypatch):
    assert evaluate(**service_world.args("not_a_category")).policy == "deny"
    assert evaluate(**service_world.args("fixed:self_escalation")).policy == "deny"
    monkeypatch.setattr(admin_changes, "policy_for", lambda category: "deny")
    assert evaluate(**service_world.args("knowledge")).policy == "deny"


def test_a_failing_check_asks_instead_of_allowing(service_world, monkeypatch):
    def broken(session_id):
        raise RuntimeError("db down")

    monkeypatch.setattr(admin_changes, "_taint_sources", broken)
    decision = evaluate(**service_world.args("knowledge"))
    assert decision.policy == "ask" and decision.ask_reason["check_failed"]


def test_a_failing_policy_read_asks(service_world, monkeypatch):
    def broken(category):
        raise RuntimeError("config unreadable")

    monkeypatch.setattr(admin_changes, "policy_for", broken)
    assert evaluate(**service_world.args("knowledge")).policy == "ask"


def test_a_fourth_pending_ask_is_refused(service_world):
    for n in range(3):
        hold(**service_world.hold_args(body={"n": n}))
    with pytest.raises(HoldRefused) as refused:
        hold(**service_world.hold_args(body={"n": 3}))
    assert refused.value.code == "admin_change_rate_limited"
    assert refused.value.status == 429


def test_an_identical_pending_ask_is_returned_without_a_second_card(service_world):
    first = hold(**service_world.hold_args())
    again = hold(**service_world.hold_args())
    assert again["id"] == first["id"]
    assert len(service_world.published) == 1 and len(service_world.inboxed) == 1


def test_a_parked_hold_waits_without_expiry_and_its_inbox_item_closes_when_decided(service_world, monkeypatch):
    from app import notifications

    resolved: list[tuple] = []
    monkeypatch.setattr(admin_changes, "parks_on_card", lambda session_id: True)
    monkeypatch.setattr(
        notifications, "resolve_notifications", lambda key, resolution=None, **kw: resolved.append((key, resolution))
    )
    row = hold(**service_world.hold_args())
    assert row["expires_at"] is None
    assert admin_changes.pending_body(row)["parks"] is True
    _user, payload, kw = service_world.inboxed[0]
    assert payload["event_key"] == f"admin_change:{row['id']}"
    assert kw["visible_after"] > datetime.now(UTC)
    later = service_world.changes.approve(
        row["id"], by_user_id="u1", execution_jti="j", now=datetime.now(UTC) + timedelta(days=40)
    )
    assert later is not None
    admin_changes._resolve_waiting(later, "pending")
    admin_changes._resolve_waiting({**later, "state": "declined"}, "declined")
    assert resolved == [(f"admin_change:{row['id']}", "Declined")]


def test_a_parked_hold_of_a_deleted_chat_stops_counting(service_world, monkeypatch):
    monkeypatch.setattr(admin_changes, "parks_on_card", lambda session_id: True)
    row = hold(**service_world.hold_args())
    with service_world.changes._engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM chat_sessions WHERE id = :id"), {"id": SESSION})
    orphaned = service_world.changes.expire_orphaned(now=datetime.now(UTC))
    assert [(r["id"], r["state"], r["state_reason"]) for r in orphaned] == [(row["id"], "expired", "context_closed")]


def test_a_recently_declined_digest_is_refused(service_world):
    row = hold(**service_world.hold_args())
    service_world.changes.decline(row["id"], by_user_id=USER, now=datetime.now(UTC))
    with pytest.raises(HoldRefused) as refused:
        hold(**service_world.hold_args())
    assert refused.value.code == "admin_change_recently_declined"


def test_three_declines_pause_new_asks(service_world):
    for n in range(3):
        row = hold(**service_world.hold_args(body={"n": n}))
        service_world.changes.decline(row["id"], by_user_id=USER, now=datetime.now(UTC))
    with pytest.raises(HoldRefused) as refused:
        hold(**service_world.hold_args(body={"n": 99}))
    assert refused.value.code == "admin_change_declined_repeatedly"


def test_an_oversized_body_is_not_held(service_world):
    args = service_world.hold_args()
    args["held"] = HeldRequest("POST", "/x", "", "application/json", b"{" + b" " * 70000 + b"}", {})
    with pytest.raises(HoldRefused) as refused:
        hold(**args)
    assert refused.value.code == "admin_change_body_not_holdable"
    assert any(a["action"] == "chat.admin_change.refuse" for a in service_world.audits)


def test_the_stored_preview_masks_credentials(service_world):
    args = service_world.hold_args(body={"name": "x", "api_key": "topsecret"})
    row = hold(**args)
    assert "topsecret" not in json.dumps(row["preview"])
    assert row["preview"]["hidden_fields"] == 1


def test_replay_is_bound_to_the_exact_bytes_and_single_use(service_world):
    args = service_world.hold_args()
    row = hold(**args)
    now = datetime.now(UTC)
    service_world.changes.approve(row["id"], by_user_id=USER, execution_jti="j1", now=now)
    other = _held({"name": "changed"})
    who = {"user_id": USER, "session_id": SESSION}
    assert verify_replay(change_id=row["id"], jti="j1", held=other, now=now, **who) is None
    assert verify_replay(change_id=row["id"], jti="wrong", held=args["held"], now=now, **who) is None
    assert (
        verify_replay(change_id=row["id"], jti="j1", held=args["held"], now=now, user_id="x", session_id=SESSION)
        is None
    )
    assert (
        verify_replay(change_id=row["id"], jti="j1", held=args["held"], now=now, user_id=USER, session_id="x") is None
    )
    assert verify_replay(change_id=row["id"], jti="j1", held=args["held"], now=now, **who) is not None
    assert verify_replay(change_id=row["id"], jti="j1", held=args["held"], now=now, **who) is None


def test_trace_allow_writes_the_row_audit_and_notification(service_world):
    held = _held({"name": "x"})
    row = trace_allow(
        change_id="c1",
        session_id=SESSION,
        user_id=USER,
        category="knowledge",
        initiator="tool",
        tool_name="t",
        route_template="POST /api/admin/memory-domains",
        held=held,
        status=201,
        failed=False,
    )
    assert row["state"] == "executed" and row["policy"] == "allow"
    run = [a for a in service_world.audits if a["action"] == "chat.admin_change.run"]
    assert run[0]["params"]["policy"] == "allow" and run[0]["params"]["category"] == "knowledge"
    assert service_world.sent[0][1]["kind"] == "admin_changes_made"


def test_own_reach_rules_fail_closed(service_world, monkeypatch):
    held = _held({"email": "someone@example.com"}, template_params={"group_id": "g"})
    monkeypatch.setattr(admin_changes, "_person_email", lambda user_id: "admin@example.com")
    assert widens_own_reach("POST /api/admin/groups/{group_id}/members", held, USER) is False
    mine = _held({"email": "Admin@Example.com"}, template_params={"group_id": "g"})
    assert widens_own_reach("POST /api/admin/groups/{group_id}/members", mine, USER) is True

    def broken(user_id):
        raise RuntimeError("down")

    monkeypatch.setattr(admin_changes, "_person_email", broken)
    assert widens_own_reach("POST /api/admin/groups/{group_id}/members", held, USER) is True


def test_a_grant_to_a_group_the_person_belongs_to_widens(service_world, monkeypatch):
    monkeypatch.setattr(admin_changes, "_person_group_ids", lambda user_id: {"g1"})
    mine = _held({"group_id": "g1", "resource_type": "t", "resource_id": "r"})
    other = _held({"group_id": "g2", "resource_type": "t", "resource_id": "r"})
    assert widens_own_reach("POST /api/admin/grants", mine, USER) is True
    assert widens_own_reach("POST /api/admin/grants", other, USER) is False
    everyone = _held({"group_id": "g2", "scope": "everyone"})
    assert widens_own_reach("POST /api/admin/grants", everyone, USER) is True


def test_digest_changes_with_any_byte():
    a = _held({"a": 1})
    b = _held({"a": 2})
    assert request_digest(a) != request_digest(b)
    assert request_digest(a) == request_digest(replace(a, idempotency_key="hr-june"))


def test_an_idempotency_key_is_sealed_with_the_held_request(service_world):
    args = service_world.hold_args()
    keyed = replace(args["held"], idempotency_key="hr-june")
    row = hold(**{**args, "held": keyed})
    assert admin_changes.unseal_request(row)[2] == "hr-june"
    now = datetime.now(UTC)
    service_world.changes.approve(row["id"], by_user_id=USER, execution_jti="j1", now=now)
    who = {"user_id": USER, "session_id": SESSION}
    assert verify_replay(change_id=row["id"], jti="j1", held=args["held"], now=now, **who) is None
    assert verify_replay(change_id=row["id"], jti="j1", held=keyed, now=now, **who) is not None
    assert not admin_changes.holdable(replace(keyed, idempotency_key="x" * 256))


def test_a_pending_change_under_another_key_is_refused_not_merged(service_world):
    args = service_world.hold_args()
    first = hold(**{**args, "held": replace(args["held"], idempotency_key="k1")})
    assert hold(**{**args, "held": replace(args["held"], idempotency_key="k1")})["id"] == first["id"]
    with pytest.raises(HoldRefused) as refused:
        hold(**{**args, "held": replace(args["held"], idempotency_key="k2")})
    assert refused.value.code == "admin_change_pending_other_key"
    assert timedelta(minutes=1) < admin_changes.STALE_APPROVED


@pytest.mark.parametrize("content_type", ["", "application/vnd.api+json", "application/json; charset=utf-8"])
def test_json_without_an_application_json_type_is_still_value_checked(service_world, content_type):
    service_world.record_value("email", "dana@outside.example")
    body = json.dumps({"owner_email": "dana@outside.example"}).encode()
    held = HeldRequest("POST", "/x", "", content_type, body, {})
    decision = evaluate(**service_world.args("knowledge", held=held))
    assert decision.policy == "ask" and decision.ask_reason["outside_values"]


@pytest.mark.parametrize(
    "content_type,body", [("application/json", b"{broken"), ("text/plain", b"abc"), ("", b"not json")]
)
def test_a_body_that_cannot_be_parsed_asks(service_world, content_type, body):
    held = HeldRequest("POST", "/x", "", content_type, body, {})
    decision = evaluate(**service_world.args("knowledge", held=held))
    assert decision.policy == "ask" and decision.ask_reason["body_unparsed"] is True


def test_every_authority_graph_route_widens_unless_a_rule_proves_otherwise():
    held = _held({"name": "x"})
    for route in (
        "PUT /api/admin/group-sources/okta/config",
        "PUT /api/admin/group-sources/google/config",
        "PUT /api/admin/group-sources/entra/config",
        "PATCH /api/admin/sharepoint/connections/{connection_id}/acl-site-group-map",
        "PUT /api/admin/mcp-sources/{source_id}/member-access",
        "POST /api/admin/data-packages/{pkg_id}/tables",
        "POST /api/admin/data-packages/{pkg_id}/tools",
    ):
        assert widens_own_reach(route, held, USER) is True


def test_a_tool_grant_to_the_persons_own_group_widens(service_world, monkeypatch):
    monkeypatch.setattr(admin_changes, "_person_group_ids", lambda user_id: {"g-mine"})
    route = "POST /api/admin/mcp-tools/{tool_id}/grants"
    assert widens_own_reach(route, _held({"group_id": "g-mine"}), USER) is True
    assert widens_own_reach(route, _held({"group_id": "g-other"}), USER) is False


def test_transferring_ownership_to_oneself_widens(service_world, monkeypatch):
    monkeypatch.setattr(admin_changes, "_person_email", lambda user_id: "admin@example.com")
    route = "POST /api/admin/agents/{agent_id}/transfer-ownership"
    assert widens_own_reach(route, _held({"new_owner_user_id": USER}), USER) is True
    assert widens_own_reach(route, _held({"new_owner": "Admin@Example.com"}), USER) is True
    assert widens_own_reach(route, _held({"new_owner_user_id": "someone-else"}), USER) is False


def test_an_identical_request_after_expiry_creates_a_new_pending_row(service_world, monkeypatch):
    monkeypatch.setattr(admin_changes, "_approval_timeout", lambda: -1)
    first = hold(**service_world.hold_args())
    monkeypatch.setattr(admin_changes, "_approval_timeout", lambda: 300)
    second = hold(**service_world.hold_args())
    assert second["id"] != first["id"]
    assert service_world.changes.get(first["id"])["state"] == "expired"
    assert any(a["action"] == "chat.admin_change.expire" for a in service_world.audits)


def test_expired_pending_rows_do_not_count_against_the_limits(service_world, monkeypatch):
    monkeypatch.setattr(admin_changes, "_approval_timeout", lambda: -1)
    for n in range(3):
        hold(**service_world.hold_args(body={"n": n}))
    monkeypatch.setattr(admin_changes, "_approval_timeout", lambda: 300)
    assert hold(**service_world.hold_args(body={"n": 99}))["state"] == "pending"


def test_concurrent_holds_cannot_exceed_the_pending_limit(service_world):
    from concurrent.futures import ThreadPoolExecutor

    def attempt(n):
        try:
            hold(**service_world.hold_args(body={"n": n}))
            return "held"
        except HoldRefused as error:
            return error.code

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(attempt, range(8)))
    assert outcomes.count("held") == 3
    assert set(outcomes) == {"held", "admin_change_rate_limited"}
    assert service_world.changes.count_pending(chat_session_id=SESSION) == 3


def test_an_allow_row_keeps_no_body_in_its_preview(service_world):
    row = trace_allow(
        change_id="c2",
        session_id=SESSION,
        user_id=USER,
        category="knowledge",
        initiator="tool",
        tool_name="t",
        route_template="POST /api/admin/memory-domains",
        held=_held({"name": "x", "note": "kept out"}),
        status=201,
        failed=False,
    )
    assert row["preview"]["body"] is None and "kept out" not in json.dumps(row["preview"])


def test_a_call_still_being_classified_counts_as_taint(service_world):
    from app.chat import outside_observer

    assert evaluate(**service_world.args("knowledge")).policy == "allow"
    outside_observer.begin_pending_call(SESSION)
    try:
        decision = evaluate(**service_world.args("knowledge"))
    finally:
        outside_observer.end_pending_call(SESSION)
    assert decision.policy == "ask" and decision.ask_reason["taint"]
    assert evaluate(**service_world.args("knowledge")).policy == "allow"


def test_orphan_purge_removes_only_rows_of_missing_sessions(service_world, pg_engine_at_head):
    outside = ChatOutsideContentPgRepository(pg_engine_at_head)
    now = datetime.now(UTC)
    for sid in (SESSION, "gone"):
        outside.mark(session_id=sid, source_kind="web", source_label="example.com", turn_id=None, now=now)
        outside.add_values(sid, [(value_hash(Value("host", sid)), "host", "web", "example.com")], now)
    assert outside.purge_orphans(batch=1) == 2
    assert outside.is_tainted(SESSION) and not outside.is_tainted("gone")


def test_an_unknown_outcome_counts_as_an_identical_change_that_ran(service_world):
    args = service_world.hold_args()
    row = hold(**args)
    now = datetime.now(UTC)
    service_world.changes.approve(row["id"], by_user_id=USER, execution_jti="j1", now=now)
    service_world.changes.reap_stale_approved(now=now + timedelta(minutes=30))
    assert service_world.changes.get(row["id"])["state_reason"] == "outcome_unknown"
    again = hold(**service_world.hold_args())
    assert again["preview"]["identical_ran_at"] is not None
