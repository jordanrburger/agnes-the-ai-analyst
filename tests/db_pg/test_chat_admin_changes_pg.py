from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from src.repositories.chat_admin_changes_pg import ChatAdminChangesPgRepository
from src.repositories.chat_outside_content_pg import ChatOutsideContentPgRepository

pytestmark = pytest.mark.pg_only

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=UTC)


def _h(value: str) -> bytes:
    return hashlib.sha256(value.encode()).digest()[:8]


def _ask(**over):
    base = {
        "id": "a",
        "chat_session_id": "s",
        "user_id": "u1",
        "turn_id": "t",
        "category": "ownership_transfers",
        "ask_reason": [{"reason": "policy"}],
        "initiator": "tool",
        "tool_name": "admin_agents_transfer",
        "method": "POST",
        "path": "/api/admin/agents/x/transfer-ownership",
        "route_template": "POST /api/admin/agents/{agent_id}/transfer-ownership",
        "content_type": "application/json",
        "request_digest": "sha256:abc",
        "request": {"body": {"name": "x"}},
        "preview": {"summary": "x"},
        "expires_at": NOW + timedelta(minutes=5),
        "now": NOW,
    }
    base.update(over)
    return base


def _in_threads(n, fn):
    with ThreadPoolExecutor(max_workers=n) as pool:
        return list(pool.map(fn, range(n)))


@pytest.fixture
def changes(pg_engine_at_head, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    return ChatAdminChangesPgRepository(pg_engine_at_head)


@pytest.fixture
def outside(pg_engine_at_head):
    return ChatOutsideContentPgRepository(pg_engine_at_head)


def test_an_identical_pending_ask_returns_the_existing_row(changes):
    first, created = changes.create_ask(**_ask(id="a"))
    again, created_again = changes.create_ask(**_ask(id="b"))
    assert (created, created_again, again["id"]) == (True, False, "a")


def test_run_starts_once_under_concurrency(changes):
    changes.create_ask(**_ask(id="a"))
    winners = [
        r for r in _in_threads(8, lambda i: changes.approve("a", by_user_id="u1", execution_jti=f"j{i}", now=NOW)) if r
    ]
    assert len(winners) == 1
    claims = _in_threads(8, lambda i: changes.claim_execution("a", execution_jti=winners[0]["execution_jti"], now=NOW))
    assert sum(1 for r in claims if r) == 1


def test_a_terminal_transition_drops_the_stored_request(changes):
    changes.create_ask(**_ask(id="a"))
    assert changes.get_request("a") == {"body": {"name": "x"}}
    assert b"name" not in changes.get("a")["request_encrypted"]
    changes.approve("a", by_user_id="u1", execution_jti="j", now=NOW)
    assert changes.finish("a", state="executed", now=NOW) is None
    changes.claim_execution("a", execution_jti="j", now=NOW)
    done = changes.finish("a", state="executed", now=NOW, result_status=200, result=b"r")
    assert changes.get_result("a") == b"r"
    assert done["request_encrypted"] is None and done["finished_at"] == NOW
    assert changes.finish("a", state="failed", now=NOW) is None


def test_expiry_and_stale_approved_sweeps(changes):
    changes.create_ask(**_ask(id="a", request_digest="d1"))
    changes.create_ask(**_ask(id="b", request_digest="d2"))
    changes.approve("b", by_user_id="u1", execution_jti="jb", now=NOW)
    assert [r["id"] for r in changes.expire_due(now=NOW + timedelta(minutes=6))] == ["a"]
    assert [r["id"] for r in changes.reap_stale_approved(now=NOW + timedelta(minutes=6))] == ["b"]
    assert changes.get("b")["state_reason"] == "outcome_unknown"
    assert changes.approve("a", by_user_id="u1", execution_jti="ja", now=NOW) is None


def test_taint_clears_but_values_stay(outside):
    assert outside.mark(session_id="s", source_kind="web", source_label="example.com", turn_id="t", now=NOW) is True
    assert outside.mark(session_id="s", source_kind="web", source_label="example.com", turn_id="t", now=NOW) is False
    outside.add_values("s", [(_h("dana@outside.example"), "email", "web", "example.com")], NOW)
    outside.clear("s", by_user_id="u1", now=NOW)
    assert outside.is_tainted("s") is False and outside.value_hits("s", [_h("dana@outside.example")])


def test_clear_leaves_a_mark_first_seen_after_the_banner(outside):
    later = NOW + timedelta(seconds=5)
    outside.mark(session_id="s2", source_kind="web", source_label="seen.example", turn_id="t", now=NOW)
    outside.mark(session_id="s2", source_kind="web", source_label="unseen.example", turn_id="t", now=later)
    assert outside.clear("s2", by_user_id="u1", now=later, seen_up_to=NOW) == 1
    assert outside.is_tainted("s2") is True
    assert [m["source_label"] for m in outside.uncleared("s2")] == ["unseen.example"]


def test_a_repeat_read_after_the_banner_survives_an_older_acknowledgement(outside):
    later = NOW + timedelta(seconds=5)
    assert outside.mark(session_id="s3", source_kind="web", source_label="a.example", turn_id="t1", now=NOW) is True
    assert outside.mark(session_id="s3", source_kind="web", source_label="a.example", turn_id="t2", now=later) is False
    assert outside.clear("s3", by_user_id="u1", now=later, seen_up_to=NOW) == 0
    assert outside.is_tainted("s3") is True


def test_the_value_cap_fails_closed(outside, monkeypatch):
    monkeypatch.setattr("src.repositories.chat_outside_content_pg.VALUE_CAP", 2)
    outside.add_values("s", [(_h(str(n)), "identifier", "web", "x") for n in range(3)], NOW)
    assert outside.value_hits("s", [_h("never-seen")])


def test_person_wrote_matches_on_token_boundaries_only(pg_engine_at_head, outside):
    import sqlalchemy as sa

    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_sessions (id, user_email, surface, started_at, message_count, archived) "
                "VALUES ('ps', 'u@x.com', 'web', now(), 0, FALSE)"
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO chat_messages (id, session_id, role, content, sender_email, created_at) "
                "VALUES ('m1', 'ps', 'user', 'use abc123xyz and mail dana@x.example.', 'u@x.com', now())"
            )
        )
    assert outside.person_wrote("ps", ["abc123", "abc123xyz", "x.example", "dana@x.example"]) == {
        "abc123xyz",
        "x.example",
        "dana@x.example",
    }


def test_purge_clears_the_stored_preview_after_retention(changes):
    changes.create_ask(**_ask(id="a", preview={"summary": "x", "body": "{}"}))
    changes.approve("a", by_user_id="u1", execution_jti="j", now=NOW)
    changes.claim_execution("a", execution_jti="j", now=NOW)
    changes.finish("a", state="executed", now=NOW, result_status=200, result=b"r")
    assert changes.purge(now=NOW + timedelta(minutes=30)) == 0
    assert changes.get("a")["preview"] is not None
    assert changes.purge(now=NOW + timedelta(hours=2)) == 1
    done = changes.get("a")
    assert done["preview"] is None and done["result_encrypted"] is None


def test_the_observed_marker_is_not_a_value_and_survives_a_clear(outside):
    assert outside.is_observed("s") is False
    outside.mark_observed("s", NOW)
    outside.mark_observed("s", NOW)
    outside.add_values("s", [(_h("dana@outside.example"), "email", "web", "example.com")], NOW)
    outside.clear("s", by_user_id="u1", now=NOW)
    assert outside.is_observed("s") is True and outside.is_tainted("s") is False
    assert not outside.value_hits("s", [_h("never-seen")])
    outside.reset("s")
    assert outside.is_observed("s") is False
