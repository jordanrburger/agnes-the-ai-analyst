from __future__ import annotations

import pytest

from connectors.internal.registry import ensure_internal_package_seeded, ensure_internal_tables_registered
from src.repositories import audit_repo
from tests.db_pg.test_agnes_llm_calls_internal_table_pg import _grant_usage_package

pytestmark = pytest.mark.pg_only

ANALYST_ID = "analyst1"
TURN_ID = "turn-private-7f3a"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed() -> None:
    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())
    repo = audit_repo()
    repo.log(
        user_id=ANALYST_ID,
        action="memory.personal_capture",
        resource="note-1",
        params={"note_id": "note-1", "status": "active", "turn_ids": [TURN_ID]},
        result="success",
    )
    repo.log(
        user_id=ANALYST_ID,
        action="standing_instruction.capture",
        resource="agent:a1",
        params={"session_id": "session-private", "mode": "command", "changes": 1},
    )
    repo.log(user_id=ANALYST_ID, action="token.create", resource="token:t1", params={})


def test_admin_audit_reads_leave_out_another_persons_capture_rows(seeded_app_both, state_backend):
    if state_backend != "pg":
        pytest.skip("agnes_audit row scoping is exercised on Postgres")
    _seed()
    client = seeded_app_both["client"]
    admin = _auth(seeded_app_both["admin_token"])

    resp = client.post("/api/query", json={"sql": "SELECT user_id, action, params FROM agnes_audit"}, headers=admin)
    assert resp.status_code == 200, resp.text
    rows = resp.json()["rows"]
    assert any(r[1] == "token.create" and r[0] == ANALYST_ID for r in rows), rows
    assert not [r for r in rows if r[1] in ("memory.personal_capture", "standing_instruction.capture")], rows
    assert TURN_ID not in resp.text

    timeline = client.get("/api/admin/activity", params={"since_minutes": 60, "trail": "audit"}, headers=admin)
    assert timeline.status_code == 200, timeline.text
    actions = {r["action"] for r in timeline.json()["rows"] if r.get("user_id") == ANALYST_ID}
    assert "token.create" in actions
    assert not actions & {"memory.personal_capture", "standing_instruction.capture"}
    assert TURN_ID not in timeline.text

    page = client.get(f"/api/admin/users/{ANALYST_ID}/activity", headers=admin)
    assert page.status_code == 200, page.text
    assert {r["action"] for r in page.json()["rows"]} == {"token.create"}
    assert page.json()["pagination"]["total"] == 1

    _grant_usage_package(ANALYST_ID)
    own = client.post(
        "/api/query",
        json={"sql": "SELECT action FROM agnes_audit ORDER BY action"},
        headers=_auth(seeded_app_both["analyst_token"]),
    )
    assert own.status_code == 200, own.text
    own_actions = [r[0] for r in own.json()["rows"]]
    assert "memory.personal_capture" in own_actions
    assert "standing_instruction.capture" in own_actions


def test_viewing_as_the_owner_does_not_reveal_their_capture_rows(seeded_app_both, state_backend):
    if state_backend != "pg":
        pytest.skip("agnes_audit row scoping is exercised on Postgres")
    from connectors.internal.access import INTERNAL_TABLES_BY_ID, build_filter_clause, sample_internal_rows
    from src.source_access.principal import READ_ACTOR_KEY

    _seed()
    viewed_as = {
        "id": ANALYST_ID,
        READ_ACTOR_KEY: {"actor_user_id": "admin1", "subject_user_id": ANALYST_ID, "via": "view_as"},
    }
    table = INTERNAL_TABLES_BY_ID["agnes_audit"]
    for unscoped in (True, False):
        rows = sample_internal_rows(table, build_filter_clause(table, viewed_as, unscoped), 50)
        actions = {r["action"] for r in rows if r.get("user_id") == ANALYST_ID}
        assert "token.create" in actions
        assert not actions & {"memory.personal_capture", "standing_instruction.capture"}
    rows, _ = audit_repo().query(user_id=ANALYST_ID, viewer_id="")
    assert {r["action"] for r in rows} == {"token.create"}


def test_a_standing_instruction_tool_call_writes_no_named_tool_row(seeded_app_both, state_backend):
    if state_backend != "pg":
        pytest.skip("agnes_audit row scoping is exercised on Postgres")
    from app.chat.audit import write_audit

    for tool in (
        "mcp__host__remember_standing_instruction",
        "mcp__agnes__remember_standing_instruction",
        "mcp__other__remember_standing_instruction",
        "mcp__host__list_tables",
    ):
        write_audit(
            user_email="analyst@test.com",
            user_id=ANALYST_ID,
            action="chat.tool_call",
            details={"session_id": "session-private", "tool": tool, "args_hash": "x"},
            duration_ms=5,
        )
    rows, _ = audit_repo().query(user_id=ANALYST_ID, action="chat.tool_call")
    assert sorted(r["params"]["tool"] for r in rows) == [
        "mcp__host__list_tables",
        "mcp__other__remember_standing_instruction",
    ]
