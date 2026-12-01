from __future__ import annotations

import pytest
import sqlalchemy as sa

from src import session_purge
from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import batches
from tests.db_pg.test_session_file_merge_pg import (  # noqa: F401
    SUBAGENT,
    _all,
    _ingest,
    _process,
    _upload,
    pg_factories,
)

pytestmark = pytest.mark.integration

KEY = f"u-anna/{SUBAGENT}.jsonl"


def _merged_session(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    telemetry = {e["event_key"]: e for e in client_sessions_repo().events(sid)}
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    return sid, path, telemetry


def _file_text(sid: str, telemetry: dict | None = None) -> str:
    from src.repositories import client_sessions_repo

    return next(
        e["content"]
        for e in client_sessions_repo().events(sid)
        if e["source"] == "file" and e["content"] and not (telemetry or {}).get(e["event_key"], {}).get("content")
    )


def test_purging_a_merged_file_restores_the_telemetry_rows(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo

    sid, path, telemetry = _merged_session(pg_factories, tmp_path)
    needle = _file_text(sid, telemetry)[:20]
    report = session_purge.purge_session_files([KEY])
    assert not report.failed and not path.exists() and report.client_sessions == 1
    session = client_sessions_repo().get(sid)
    assert session["has_file"] is False and session["has_telemetry"] is True
    events = client_sessions_repo().events(sid)
    assert {e["event_key"]: e for e in events} == telemetry
    assert client_sessions_repo().search_content([session["legacy_key"]], needle) == {}
    assert session["legacy_key"].startswith("telemetry/")
    assert _all(pg_factories, "select session_file, origin from usage_session_summary") == [
        (session["legacy_key"], "telemetry")
    ]
    assert _all(pg_factories, "select count(*) from usage_turns where session_file = :k", k=KEY) == [(0,)]
    assert _all(pg_factories, "select count(*) from usage_turn_days where session_file = :k", k=KEY) == [(0,)]


def test_purging_a_file_only_store_session_deletes_it(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    with pg_factories.begin() as conn:
        conn.execute(sa.text("delete from client_session_events where source = 'telemetry'"))
        conn.execute(sa.text("update client_session_events set telemetry_row = null"))
    session_purge.purge_session_files([KEY])
    assert client_sessions_repo().get(sid) is None
    assert _all(pg_factories, "select count(*) from client_session_events") == [(0,)]
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(0,)]


def test_telemetry_arriving_after_the_purge_does_not_bring_the_file_back(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid, _, _ = _merged_session(pg_factories, tmp_path)
    session_purge.purge_session_files([KEY])
    for signal, body in batches("claude_subagent_tool"):
        ingest(signal, body, token_user={"id": "u-anna", "email": "anna@example.com", "kind": "human"}, token_id="tok")
    project_session(sid)
    session = client_sessions_repo().get(sid)
    assert session["has_file"] is False and session["legacy_key"].startswith("telemetry/")
    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"telemetry"}
    assert _all(pg_factories, "select count(*) from usage_session_summary where session_file = :k", k=KEY) == [(0,)]


def test_telemetry_retention_of_a_merged_session_keeps_the_uploads_annotations(pg_factories, tmp_path):
    from datetime import UTC, datetime, timedelta

    from src.repositories import client_sessions_repo, session_annotations_repo

    sid, path, _ = _merged_session(pg_factories, tmp_path)
    session_annotations_repo().upsert(KEY, note="review me", actor_email="admin@example.com")
    removed = client_sessions_repo().prune_sessions(1, now=datetime.now(UTC) + timedelta(days=3))
    assert removed == 1 and client_sessions_repo().get(sid) is None
    assert path.exists()
    assert session_annotations_repo().get(KEY)["note"] == "review me"
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(0,)]
    assert _all(pg_factories, "select count(*) from session_processor_state") == [(0,)]
    assert _all(pg_factories, "select count(*) from client_session_events") == [(0,)]
