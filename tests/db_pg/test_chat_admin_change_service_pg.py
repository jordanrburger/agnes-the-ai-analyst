from __future__ import annotations

import json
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
    from src import repositories
    from app import notifications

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
    monkeypatch.setattr(notifications, "record_in_inbox", lambda user, payload, **kw: True)
    monkeypatch.setattr(admin_changes, "_open_turn_id", lambda session_id: "turn1")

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
                sa.text("INSERT INTO chat_messages (id, session_id, role, content) VALUES (:id, :s, 'user', :c)"),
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
    )


def test_allow_turns_into_ask_while_tainted(service_world):
    assert evaluate(**service_world.args("knowledge")).policy == "allow"
    service_world.taint("web", "example.com")
    decision = evaluate(**service_world.args("knowledge"))
    assert decision.policy == "ask" and decision.ask_reason["taint"]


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
    assert len(service_world.published) == 1 and len(service_world.sent) == 1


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


def test_a_body_that_is_not_json_is_not_held(service_world):
    args = service_world.hold_args()
    args["held"] = HeldRequest("POST", "/x", "", "text/plain", b"abc", {})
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
    assert verify_replay(change_id=row["id"], jti="j1", held=other, now=now) is None
    assert verify_replay(change_id=row["id"], jti="wrong", held=args["held"], now=now) is None
    assert verify_replay(change_id=row["id"], jti="j1", held=args["held"], now=now) is not None
    assert verify_replay(change_id=row["id"], jti="j1", held=args["held"], now=now) is None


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
    assert timedelta(minutes=1) < admin_changes.STALE_APPROVED
