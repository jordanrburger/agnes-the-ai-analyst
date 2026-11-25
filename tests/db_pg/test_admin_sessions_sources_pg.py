from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import batches

pytestmark = [pytest.mark.integration, pytest.mark.pg_only]

WINDOW = {"since_minutes": 525600}


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _ingest_and_project(engine, name: str, user: dict) -> str:
    from src.session_telemetry.projection import project_session

    with engine.connect() as conn:
        before = set(conn.execute(sa.text("select id from client_sessions")).scalars())
    for signal, body in batches(name):
        ingest(signal, body, token_user=user, token_id="tok")
    with engine.connect() as conn:
        (sid,) = set(conn.execute(sa.text("select id from client_sessions")).scalars()) - before
    return project_session(sid)["session_file"]


@pytest.fixture
def populated(seeded_app_both):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("telemetry sessions are Postgres-only")
    from src import db_pg
    from src.repositories import usage_repo, usage_turns_repo, users_repo

    engine = db_pg.get_engine()
    users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    claude = _ingest_and_project(engine, "claude_rich", {"id": "analyst1", "email": "analyst@test.com", "kind": "human"})
    codex = _ingest_and_project(engine, "codex_basic", {"id": "svc1", "email": "svc@test.com", "kind": "service"})
    now = datetime.now(UTC)
    for session_file, session_id in (("analyst1/up-1.jsonl", "up-1"), ("analyst1/chat-c1.jsonl", "c1")):
        usage_repo().upsert_summary(
            {
                "session_file": session_file,
                "session_id": session_id,
                "username": "analyst@test.com",
                "user_id": "analyst1",
                "started_at": now,
                "ended_at": now,
                "uploaded_at": now,
                "active_seconds": 10,
                "tool_calls": 1,
                "primary_model": "claude-x",
            },
            processor_version=1,
        )
    usage_turns_repo().insert_batch(
        [{"session_file": "analyst1/up-1.jsonl", "turn_uuid": "t1", "surface": "codex", "user_id": "analyst1"}]
    )
    with engine.connect() as conn:
        subagent = conn.execute(
            sa.text(
                "select coalesce(sum(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens), 0) "
                "from usage_turns where session_file = :sf and agent is not null"
            ),
            {"sf": claude},
        ).scalar()
    return {**seeded_app_both, "claude": claude, "codex": codex, "subagent": int(subagent)}


def _get(ctx, path: str, **params):
    r = ctx["client"].get(f"/api/admin/sessions/{path}", headers=_h(ctx["admin_token"]), params={**WINDOW, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_every_row_says_where_it_came_from_and_who_owns_it(populated):
    rows = {r["session_file"]: r for r in _get(populated, "list", limit=200)["rows"]}
    claude = rows[populated["claude"]]
    assert (claude["source"], claude["identity"], claude["username"]) == ("telemetry", "verified", "analyst@test.com")
    assert claude["subagent_tokens"] == populated["subagent"]
    codex = rows[populated["codex"]]
    assert (codex["source"], codex["identity"], codex["username"], codex["subagent_tokens"]) == (
        "telemetry",
        "unassigned",
        None,
        0,
    )
    assert codex["identity_kind"] == "account" and codex["identity_id"]
    assert (claude["identity_id"], claude["identity_kind"]) == (None, None)
    upload = rows["analyst1/up-1.jsonl"]
    assert (upload["source"], upload["client"], upload["identity"], upload["subagent_tokens"]) == (
        "upload",
        "codex",
        "verified",
        None,
    )
    chat = rows["analyst1/chat-c1.jsonl"]
    assert (chat["source"], chat["client"], chat["identity"]) == ("chat", "chat", "verified")


def test_the_identity_filter_and_the_transcript_name_the_identity(populated):
    codex = {r["session_file"]: r for r in _get(populated, "list", limit=200)["rows"]}[populated["codex"]]
    listing = _get(populated, "list", identity_id=codex["identity_id"])
    assert [r["session_file"] for r in listing["rows"]] == [populated["codex"]] and listing["total"] == 1
    assert _get(populated, "list", identity_id="nope")["total"] == 0
    session_dir, session_file = populated["codex"].split("/", 1)
    detail = _get(populated, f"{session_dir}/{session_file}/transcript")
    assert (detail["identity_id"], detail["identity_kind"]) == (codex["identity_id"], "account")


def test_the_source_filter_and_the_overview_counts(populated):
    totals = {s: _get(populated, "list", source=s)["total"] for s in ("telemetry", "upload", "chat", "cli")}
    assert totals == {"telemetry": 2, "upload": 1, "chat": 1, "cli": 3}
    kpis = _get(populated, "kpis")
    assert (kpis["sessions_total"], kpis["distinct_users"]) == (4, 1)
    facets = _get(populated, "facets")
    assert {s["value"]: s["count"] for s in facets["sources"]} == {"chat": 1, "cli": 3, "upload": 1, "telemetry": 2}
    assert [u["value"] for u in facets["users"]] == ["analyst@test.com"]


def test_a_saved_view_may_filter_on_telemetry(populated):
    r = populated["client"].post(
        "/api/admin/sessions/views",
        headers=_h(populated["admin_token"]),
        json={"name": "telemetry only", "filters": {"source": "telemetry"}},
    )
    assert r.status_code in (200, 201), r.text


def test_a_merged_session_is_one_row_labelled_telemetry_plus_upload(populated):
    from src import db_pg
    from services.session_processors.telemetry_merge import merge_file_into_store
    from src.session_telemetry.projection import project_session
    from tests.session_telemetry_fixtures import transcript_lines

    engine = db_pg.get_engine()
    analyst = {"id": "analyst1", "email": "analyst@test.com", "kind": "human"}
    _ingest_and_project(engine, "claude_subagent_tool", analyst)
    sid = "1ebb6a15-81a1-4d05-91af-2f48c14ed36d"
    key = f"analyst1/{sid}.jsonl"
    with engine.connect() as conn:
        store_id = conn.execute(sa.text("select id from client_sessions where client_session_id = :s"), {"s": sid}).scalar_one()
    before = _get(populated, "list", limit=200)["total"]
    assert merge_file_into_store(key, f"{sid}.jsonl", "analyst1", transcript_lines("claude_subagent_tool")) is not None
    project_session(store_id)
    listing = _get(populated, "list", limit=200)
    row = {r["session_file"]: r for r in listing["rows"]}[key]
    assert listing["total"] == before
    assert (row["source"], row["client"], row["identity"]) == ("telemetry+upload", "claude_code", "verified")
    assert row["subagent_tokens"] > 0
    assert key in {r["session_file"] for r in _get(populated, "list", source="telemetry", limit=200)["rows"]}
    assert key not in {r["session_file"] for r in _get(populated, "list", source="upload", limit=200)["rows"]}
