from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

SECRET = "analyst-secret-31c9"


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("personal memory is Postgres-only")
    from app.chat.user_memory import set_personal_mode
    from src.repositories import agents_repo, memory_item_usage_repo, memory_signals_repo
    from tests._notebook import add_note

    agents_repo().create(id="admins-agent", owner_user_id="admin1", name="Helper", slug="helper")
    default = agents_repo().get_or_create_default("analyst1")
    add_note(default, "p1", f"First {SECRET}.", status="active", source_session_id="s1")
    add_note(default, "p2", f"Second {SECRET}.", status="pending")
    add_note("admins-agent", "c1", f"Caller {SECRET}.", status="active", written_by="analyst1")
    add_note("admins-agent", "shared1", "Shared by the owner.", status="active", written_by="analyst1", shared=True)
    memory_item_usage_repo().record(
        source="chat", thread_id="s1", kind="delivered", refs=[("p1", 1)], user_id="analyst1"
    )
    signal = {
        "signal_ordinal": 0,
        "user_id": "analyst1",
        "owner_user_id": "analyst1",
        "signal_kind": "user_stated_self",
        "subject": SECRET,
        "statement": f"Second {SECRET}.",
        "evidence_quote": SECRET,
        "evidence_turn_ids": [0],
        "audience_hint": "personal",
        "entities": [],
        "pii_findings": [],
        "model": "m",
        "content_hash": "h1",
    }
    signals = memory_signals_repo()
    signals.record_personal_signals(
        source="chat", thread_id="s1", conversation_end=datetime.now(UTC), prompt_version=5, rows=[signal]
    )
    set_personal_mode("analyst1", "propose")
    env = seeded_app_both
    return {
        "client": env["client"],
        "admin": {"Authorization": f"Bearer {env['admin_token']}"},
        "analyst": {"Authorization": f"Bearer {env['analyst_token']}"},
    }


def _leftovers() -> dict[str, int]:
    from src.db_pg import get_engine

    queries = {
        "memory_items": "SELECT count(*) FROM memory_items WHERE id IN ('p1', 'p2', 'c1')",
        "memory_item_revisions": f"SELECT count(*) FROM memory_item_revisions WHERE statement LIKE '%{SECRET}%'",
        "memory_item_usage": "SELECT count(*) FROM memory_item_usage WHERE item_id = 'p1'",
        "memory_signals": f"SELECT count(*) FROM memory_signals WHERE statement LIKE '%{SECRET}%'",
        "user_memory_settings": "SELECT count(*) FROM user_memory_settings WHERE user_id = 'analyst1'",
    }
    with get_engine().connect() as conn:
        return {name: conn.execute(sa.text(sql)).scalar_one() for name, sql in queries.items()}


def test_an_admin_sees_counts_and_erases_one_users_personal_memory_completely(world):
    client = world["client"]
    summary = client.get("/api/admin/users/analyst1/memory/summary", headers=world["admin"])
    assert summary.status_code == 200, summary.text
    assert {k: summary.json()[k] for k in ("active", "waiting", "retired")} == {"active": 2, "waiting": 1, "retired": 0}
    assert SECRET not in summary.text

    assert client.get("/api/admin/users/analyst1/memory/summary", headers=world["analyst"]).status_code == 403
    assert client.delete("/api/admin/users/analyst1/memory", headers=world["analyst"]).status_code == 403
    assert client.get("/api/admin/users/nobody/memory/summary", headers=world["admin"]).status_code == 404

    assert client.delete("/api/admin/users/analyst1/memory", headers=world["admin"]).status_code == 204
    assert _leftovers() == {**dict.fromkeys(_leftovers(), 0), "user_memory_settings": 1}
    from app.chat.user_memory import personal_mode

    assert personal_mode("analyst1") == "propose"
    from tests._notebook import note

    assert note("admins-agent", "shared1")["content"] == "Shared by the owner."
    after = client.get("/api/admin/users/analyst1/memory/summary", headers=world["admin"]).json()
    assert (after["active"], after["waiting"], after["last_write"]) == (0, 0, None)
