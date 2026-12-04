from __future__ import annotations

import pytest
import sqlalchemy as sa

from connectors.internal.registry import (
    USAGE_PACKAGE_SLUG,
    ensure_internal_package_seeded,
    ensure_internal_tables_registered,
)
from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record
from src.repositories import (
    data_packages_repo,
    llm_calls_repo,
    resource_grants_repo,
    usage_repo,
    usage_turns_repo,
    user_group_members_repo,
    user_groups_repo,
)

pytestmark = pytest.mark.pg_only

ANALYST_ID = "analyst1"
OTHER_ID = "colleague1"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def switch_on(seeded_app_both, state_backend, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "usage_visible_to_everyone" else real(name)
    )
    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())
    pkg = data_packages_repo().get_by_slug(USAGE_PACKAGE_SLUG)
    grp = user_groups_repo().create(name="usage-switch-testers", description="test", created_by="test")
    user_group_members_repo().add_member(ANALYST_ID, grp["id"], source="admin", added_by="test")
    resource_grants_repo().create(
        group_id=grp["id"],
        resource_type="data_package",
        resource_id=pkg["id"],
        assigned_by="test",
        requirement="required",
    )
    return seeded_app_both


def test_usage_switch_shares_other_peoples_sessions_except_private_ones(switch_on):
    from src.db_pg import get_engine

    sessions = [
        {"f": f"{ANALYST_ID}/s-an-1.jsonl", "s": "s-an-1", "u": "analyst@test.com", "uid": ANALYST_ID},
        {"f": f"{ANALYST_ID}/s-an-hid.jsonl", "s": "s-an-hid", "u": "analyst@test.com", "uid": ANALYST_ID},
        {"f": f"{OTHER_ID}/s-co-1.jsonl", "s": "s-co-1", "u": "colleague@test.com", "uid": OTHER_ID},
        {"f": f"{OTHER_ID}/s-co-hid.jsonl", "s": "s-co-hid", "u": "colleague@test.com", "uid": OTHER_ID},
        {"f": "telemetry/s-co-file.jsonl", "s": "s-co-renamed", "u": "colleague@test.com", "uid": OTHER_ID},
    ]
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_session_summary (session_file, session_id, username, user_id, processor_version) "
                "VALUES (:f, :s, :u, :uid, 1)"
            ),
            sessions,
        )
        conn.execute(
            sa.text(
                "INSERT INTO usage_events (id, session_id, session_file, username, user_id, event_type, skill_name, "
                "source, cwd, occurred_at, processor_version) "
                "VALUES ('e-' || :s, :s, :f, :u, :uid, 'skill', 'report', 'curated', '/home/x', now(), 1)"
            ),
            [*sessions, {"f": "legacy/s-legacy.jsonl", "s": "s-legacy", "u": "analyst", "uid": None}],
        )
        conn.execute(
            sa.text(
                "INSERT INTO private_client_sessions (client_session_id, user_id, marked_at) VALUES (:s, :u, now())"
            ),
            [
                {"s": "s-legacy", "u": OTHER_ID},
                {"s": "s-an-hid", "u": ANALYST_ID},
                {"s": "s-co-hid", "u": OTHER_ID},
                {"s": "s-co-file", "u": OTHER_ID},
            ],
        )
    headers = _auth(switch_on["analyst_token"])
    admin_headers = _auth(switch_on["admin_token"])

    query = switch_on["client"].post(
        "/api/query",
        json={"sql": "SELECT session_id FROM agnes_sessions_everyone ORDER BY session_id"},
        headers=headers,
    )
    sample = switch_on["client"].get("/api/v2/sample/agnes_sessions_everyone?n=10", headers=headers)
    own = switch_on["client"].post("/api/query", json={"sql": "SELECT COUNT(*) FROM agnes_sessions"}, headers=headers)
    admin_everyone = switch_on["client"].post(
        "/api/query", json={"sql": "SELECT COUNT(*) FROM agnes_sessions_everyone"}, headers=admin_headers
    )
    admin_all = switch_on["client"].post(
        "/api/query", json={"sql": "SELECT COUNT(*) FROM agnes_sessions"}, headers=admin_headers
    )
    events = switch_on["client"].post(
        "/api/query",
        json={"sql": "SELECT session_id FROM agnes_telemetry_everyone ORDER BY session_id"},
        headers=headers,
    )
    own_events = switch_on["client"].post(
        "/api/query",
        json={"sql": f"SELECT COUNT(*) FROM agnes_telemetry WHERE user_id = '{ANALYST_ID}'"},
        headers=headers,
    )

    assert query.status_code == 200, query.text
    assert [r[0] for r in query.json()["rows"]] == ["s-an-1", "s-an-hid", "s-co-1"]
    assert query.json()["row_scope"]["policied_tables"] == ["agnes_sessions_everyone"]
    assert sample.status_code == 200, sample.text
    assert {r["session_id"] for r in sample.json()["rows"]} == {"s-an-1", "s-an-hid", "s-co-1"}
    assert all("session_file" not in r for r in sample.json()["rows"])
    assert own.json()["rows"][0][0] == 2
    assert admin_everyone.json()["rows"][0][0] == 2
    assert admin_all.json()["rows"][0][0] == 5
    assert events.status_code == 200, events.text
    assert [r[0] for r in events.json()["rows"]] == ["s-an-1", "s-an-hid", "s-co-1"]
    assert events.json()["row_scope"]["policied_tables"] == ["agnes_telemetry_everyone"]
    assert own_events.json()["rows"][0][0] == 2


def test_marking_a_session_private_retires_cached_rows_of_the_everyone_tables(switch_on):
    from app.api.query import internal_scope_revision
    from src.db_pg import get_engine

    reader = {"id": ANALYST_ID, "email": "analyst@test.com"}
    before = {t: internal_scope_revision(reader, t, None) for t in ("agnes_telemetry_everyone", "agnes_telemetry")}
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO private_client_sessions (client_session_id, user_id, marked_at) VALUES (:s, :u, now())"
            ),
            {"s": "s-co-new", "u": OTHER_ID},
        )

    assert internal_scope_revision(reader, "agnes_telemetry_everyone", None) != before["agnes_telemetry_everyone"]
    assert internal_scope_revision(reader, "agnes_telemetry", None) == before["agnes_telemetry"]


def test_usage_switch_keeps_telemetry_turns_and_llm_calls_to_their_owner(switch_on):
    for user_id in (ANALYST_ID, OTHER_ID):
        usage_repo().emit_server_event(event_type="tool.call", user_id=user_id, username=user_id, props={})
        usage_turns_repo().insert_batch(
            [
                {
                    "session_file": f"{user_id}/s.jsonl",
                    "session_id": f"s-{user_id}",
                    "user_id": user_id,
                    "turn_uuid": f"t-{user_id}",
                    "model": "model-a",
                    "input_tokens": 1,
                    "output_tokens": 1,
                }
            ]
        )
        llm_calls_repo().insert_batch(
            [
                build_record(
                    kind="completion",
                    context=LlmCallContext(user_id=user_id, workload="chat", turn_id=f"t-{user_id}"),
                    provider="anthropic",
                    upstream="anthropic",
                    model_requested="claude-sonnet-5",
                    model_response=None,
                    usage={"input_tokens": 1, "output_tokens": 1},
                    latency_ms=1,
                    status="success",
                ).to_row()
            ]
        )
    sql = (
        "SELECT (SELECT COUNT(DISTINCT user_id) FROM agnes_telemetry), "
        "(SELECT COUNT(DISTINCT user_id) FROM agnes_turns), "
        "(SELECT COUNT(DISTINCT user_id) FROM agnes_llm_calls)"
    )

    analyst = switch_on["client"].post("/api/query", json={"sql": sql}, headers=_auth(switch_on["analyst_token"]))
    admin = switch_on["client"].post("/api/query", json={"sql": sql}, headers=_auth(switch_on["admin_token"]))

    assert analyst.status_code == 200, analyst.text
    assert [int(v) for v in analyst.json()["rows"][0]] == [1, 1, 1]
    assert set(analyst.json()["row_scope"]["policied_tables"]) == {"agnes_telemetry", "agnes_turns", "agnes_llm_calls"}
    assert [int(v) for v in admin.json()["rows"][0]] == [2, 2, 2]


def test_everyone_table_shows_the_claude_account(switch_on):
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_session_summary "
                "(session_file, session_id, username, user_id, processor_version, claude_account) "
                "VALUES (:f, :s, :u, :uid, 1, :acct)"
            ),
            [
                {
                    "f": f"{OTHER_ID}/s-co-org.jsonl",
                    "s": "s-co-org",
                    "u": "colleague@test.com",
                    "uid": OTHER_ID,
                    "acct": "enterprise_org",
                },
            ],
        )

    query = switch_on["client"].post(
        "/api/query",
        json={"sql": "SELECT session_id, claude_account FROM agnes_sessions_everyone"},
        headers=_auth(switch_on["analyst_token"]),
    )

    assert query.status_code == 200, query.text
    assert query.json()["rows"] == [["s-co-org", "enterprise_org"]]


def test_session_descriptions_name_the_claude_enterprise_tables_the_caller_can_read(switch_on):
    from app.api.v2_catalog import invalidate_for_table
    from src.repositories import table_registry_repo
    from tests.conftest import grant_table_via_package

    client = switch_on["client"]
    headers = _auth(switch_on["analyst_token"])

    def username(table: str) -> str:
        response = client.get(f"/api/v2/schema/{table}", headers=headers)
        assert response.status_code == 200, response.text
        return {c["name"]: c["description"] for c in response.json()["columns"]}["username"]

    def catalog() -> dict[str, str]:
        response = client.get("/api/v2/catalog", headers=headers)
        assert response.status_code == 200, response.text
        return {t["id"]: t["description"] for t in response.json()["tables"]}

    def detail(table: str) -> str:
        response = client.get(f"/api/catalog/tables/{table}", headers=headers)
        assert response.status_code == 200, response.text
        return response.json()["description"]

    plain = {"username": username("agnes_sessions_everyone"), "turns": detail("agnes_turns"), **catalog()}

    for table_id, name, source_table in (
        ("ce_usage", "team_claude_tokens", "usage_daily"),
        ("ce_engagement", "team_claude_activity", "engagement_daily"),
    ):
        table_registry_repo().register(
            id=table_id,
            name=name,
            source_type="claude_enterprise",
            source_table=source_table,
            query_mode="materialized",
            server_only=True,
        )
        invalidate_for_table(table_id, _publish=False)

    assert username("agnes_sessions_everyone") == plain["username"]
    assert catalog()["agnes_sessions"] == plain["agnes_sessions"]

    grant_table_via_package(None, "ce_usage", ANALYST_ID)
    invalidate_for_table("ce_usage", _publish=False)

    described = {
        "username": username("agnes_sessions_everyone"),
        "own username": username("agnes_sessions"),
        "turns": detail("agnes_turns"),
        **catalog(),
    }
    for surface in ("username", "own username", "turns", "agnes_sessions", "agnes_sessions_everyone", "agnes_turns"):
        assert "team_claude_tokens" in described[surface], surface
        assert "team_claude_activity" not in described[surface], surface
        assert "ce_usage" not in described[surface], surface
    for surface in ("username", "turns", "agnes_sessions", "agnes_sessions_everyone", "agnes_turns"):
        assert described[surface].startswith(f"{plain[surface]} "), surface
    assert described["agnes_telemetry"] == plain["agnes_telemetry"]
    assert "one SELECT can join team_claude_tokens" in described["username"]

    table_registry_repo().set_access_policy(
        "ce_usage", sql="SELECT * FROM team_claude_tokens", note=None, updated_by="t"
    )
    invalidate_for_table("ce_usage", _publish=False)
    assert "query team_claude_tokens separately" in username("agnes_sessions_everyone")
