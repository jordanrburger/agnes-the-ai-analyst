from __future__ import annotations

import pytest
import sqlalchemy as sa

from connectors.internal.registry import ensure_internal_package_seeded, ensure_internal_tables_registered
from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record
from src.repositories import llm_calls_repo
from tests.db_pg.test_agnes_llm_calls_internal_table_pg import _grant_usage_package

pytestmark = pytest.mark.pg_only

ANALYST_ID = "analyst1"
READABLE = "session-readable"
WITHHELD = "session-withheld"
CAPTURE = "standing_instruction_capture"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _row(*, session_id: str, turn_id: str, purpose: str, tokens: int) -> dict:
    record = build_record(
        kind="generation",
        context=LlmCallContext(
            workload="chat", purpose=purpose, session_id=session_id, turn_id=turn_id, user_id=ANALYST_ID, agent_id="a1"
        ),
        provider="anthropic",
        upstream="anthropic",
        model_requested="claude-sonnet-5",
        model_response=None,
        usage={"input_tokens": tokens, "output_tokens": tokens},
        latency_ms=100,
        status="ok",
    )
    return record.to_row()


def _seed() -> None:
    from src.db_pg import get_engine

    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())
    with get_engine().begin() as conn:
        for session_id, touched in ((READABLE, None), (WITHHELD, "now()")):
            conn.execute(
                sa.text(
                    "INSERT INTO chat_sessions (id, user_email, surface, started_at, knowledge_repository_touched_at) "
                    f"VALUES (:id, 'analyst@test.com', 'web', now(), {touched or 'NULL'})"
                ),
                {"id": session_id},
            )
    llm_calls_repo().insert_batch(
        [
            _row(session_id=READABLE, turn_id="t1", purpose="completion", tokens=1000),
            _row(session_id=READABLE, turn_id="t1", purpose=CAPTURE, tokens=100),
            _row(session_id=WITHHELD, turn_id="t2", purpose="completion", tokens=1000),
            _row(session_id=WITHHELD, turn_id="t2", purpose=CAPTURE, tokens=100),
        ]
    )


def _visible(client, token: str) -> dict[str, list]:
    detail = client.get("/api/admin/telemetry/llm-calls", params={"user_id": ANALYST_ID}, headers=_auth(token))
    assert detail.status_code == 200, detail.text
    table = client.post(
        "/api/query", json={"sql": "SELECT session_id, purpose FROM agnes_llm_calls"}, headers=_auth(token)
    )
    assert table.status_code == 200, table.text
    return {
        "llm-calls": sorted((r["session_id"], r["purpose"]) for r in detail.json()["rows"]),
        "agnes_llm_calls": sorted(tuple(r) for r in table.json()["rows"]),
    }


def test_capture_calls_are_listed_only_to_the_person_and_transcript_readers(
    seeded_app_both, state_backend, super_admin_on
):
    if state_backend != "pg":
        pytest.skip("llm_calls exists on Postgres only")
    _seed()
    client = seeded_app_both["client"]
    admin = seeded_app_both["admin_token"]
    ordinary = [(READABLE, "completion"), (WITHHELD, "completion")]

    super_admin_on(["root@test.com"])
    for surface, rows in _visible(client, admin).items():
        assert rows == ordinary, surface

    super_admin_on(["root@test.com", "admin@test.com"])
    for surface, rows in _visible(client, admin).items():
        assert rows == sorted([*ordinary, (READABLE, CAPTURE)]), surface

    _grant_usage_package(ANALYST_ID)
    own = client.post(
        "/api/query",
        json={"sql": "SELECT session_id, purpose FROM agnes_llm_calls"},
        headers=_auth(seeded_app_both["analyst_token"]),
    )
    assert own.status_code == 200, own.text
    assert sorted(tuple(r) for r in own.json()["rows"]) == sorted([*ordinary, (READABLE, CAPTURE), (WITHHELD, CAPTURE)])


def test_viewing_as_the_person_hides_their_capture_calls(seeded_app_both, state_backend):
    if state_backend != "pg":
        pytest.skip("llm_calls exists on Postgres only")
    from app.auth.super_admin import audit_viewer_id
    from connectors.internal.access import INTERNAL_TABLES_BY_ID, build_filter_clause, sample_internal_rows
    from src.source_access.principal import READ_ACTOR_KEY

    _seed()
    viewed_as = {
        "id": ANALYST_ID,
        READ_ACTOR_KEY: {"actor_user_id": "admin1", "subject_user_id": ANALYST_ID, "via": "view_as"},
    }
    table = INTERNAL_TABLES_BY_ID["agnes_llm_calls"]
    for unscoped in (True, False):
        clause = build_filter_clause(table, viewed_as, unscoped, reads_transcripts=True)
        purposes = {r["purpose"] for r in sample_internal_rows(table, clause, 50)}
        assert purposes == {"completion"}, unscoped
    assert audit_viewer_id(viewed_as) == ""
    rows = llm_calls_repo().list_calls(user_id=ANALYST_ID, viewer_user_id=None, viewer_reads_transcripts=False)
    assert {r["purpose"] for r in rows} == {"completion"}


def test_session_and_instance_totals_still_count_capture_calls(seeded_app_both, state_backend):
    if state_backend != "pg":
        pytest.skip("llm_calls exists on Postgres only")
    _seed()
    repo = llm_calls_repo()
    rows = repo.list_calls(user_id=ANALYST_ID, viewer_user_id=ANALYST_ID)
    readable_cost = sum(r["cost_usd"] for r in rows if r["session_id"] == READABLE)
    capture_cost = sum(r["cost_usd"] for r in rows if r["purpose"] == CAPTURE)
    assert capture_cost > 0
    assert repo.session_cost_usd(READABLE) == pytest.approx(readable_cost)

    by_workload = repo.cost_summary(since=None, by="workload")
    by_purpose = repo.cost_summary(since=None, by="purpose")
    assert [g["key"] for g in by_purpose] == ["completion"]
    assert by_purpose[0]["calls"] == 4
    assert by_purpose[0]["cost_usd"] == pytest.approx(sum(g["cost_usd"] for g in by_workload))
    assert {r["purpose"] for r in repo.route_stats(since=None)} == {"completion"}
    assert repo.latest_turn_model(workload="chat")["calls"] == 1

    response = seeded_app_both["client"].get(
        "/api/admin/telemetry/llm-cost",
        params={"by": "purpose", "window": "all"},
        headers=_auth(seeded_app_both["admin_token"]),
    )
    assert response.status_code == 200, response.text
    assert CAPTURE not in response.text
    assert response.json()["totals"]["calls"] == 4


def test_a_standing_instruction_tool_use_is_not_a_usage_event():
    from services.session_processors.usage_lib import iter_events

    turns = [
        {
            "type": "assistant",
            "uuid": "u1",
            "timestamp": "2026-10-30T10:00:00Z",
            "message": {
                "content": [
                    {"type": "tool_use", "id": "x1", "name": "mcp__host__remember_standing_instruction", "input": {}},
                    {"type": "tool_use", "id": "x2", "name": "mcp__agnes__remember_standing_instruction", "input": {}},
                    {"type": "tool_use", "id": "x3", "name": "mcp__host__list_tables", "input": {}},
                ]
            },
        }
    ]
    assert [e.tool_name for e in iter_events(turns)] == ["mcp__host__list_tables"]
