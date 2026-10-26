from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import batches

pytestmark = [pytest.mark.integration, pytest.mark.pg_only]

PHRASE = "Do these five steps in order"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def stored(seeded_app_both):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("telemetry sessions are Postgres-only")
    from src import db_pg
    from src.session_telemetry.projection import project_session

    engine = db_pg.get_engine()
    with engine.connect() as conn:
        before = set(conn.execute(sa.text("select id from client_sessions")).scalars())
    for signal, body in batches("claude_rich"):
        ingest(signal, body, token_user={"id": "analyst1", "email": "analyst@test.com", "kind": "human"}, token_id="t")
    with engine.connect() as conn:
        (sid,) = set(conn.execute(sa.text("select id from client_sessions")).scalars()) - before
    session_file = project_session(sid)["session_file"]
    return {**seeded_app_both, "session_file": session_file}


def _get(ctx, path: str, **params):
    return ctx["client"].get(f"/api/admin/sessions/{path}", headers=_h(ctx["admin_token"]), params=params)


def _audit_rows(action: str, resource: str) -> int:
    from src import db_pg

    with db_pg.get_engine().connect() as conn:
        return conn.execute(
            sa.text("select count(*) from audit_log where action = :a and resource = :r"),
            {"a": action, "r": resource},
        ).scalar()


def test_the_viewer_renders_a_session_that_has_no_file(stored):
    key = stored["session_file"]
    r = _get(stored, f"telemetry/{key.split('/', 1)[1]}/transcript")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["events"]
    assert body["tokens"]["input"] > 0
    assert body["summary"]["input_tokens"] > 0
    assert _audit_rows("session.transcript_view", key) == 1


def test_a_session_without_a_file_downloads_as_ndjson(stored):
    key = stored["session_file"]
    r = _get(stored, f"telemetry/{key.split('/', 1)[1]}/download")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/x-ndjson")
    lines = [json.loads(line) for line in r.text.splitlines() if line]
    assert lines[0]["type"] == "user"
    assert {line["client"] for line in lines} == {"claude_code"}
    assert _audit_rows("session_download", key) == 1


def test_search_reaches_the_text_of_a_session_without_a_file(stored):
    r = _get(stored, "search", q=PHRASE, since_minutes=525600)
    assert r.status_code == 200, r.text
    body = r.json()
    [row] = [x for x in body["rows"] if x["session_file"] == stored["session_file"]]
    assert row["match"] == "transcript"
    assert PHRASE.lower() in row["snippet"].lower()
    assert row["match_role"] == "user"
    assert body["search"]["unreadable"] == 0
    assert body["search"]["complete"] is True


def test_an_unknown_telemetry_session_is_still_not_found(stored):
    assert _get(stored, "telemetry/nope.jsonl/transcript").status_code == 404
    assert _get(stored, "telemetry/nope.jsonl/download").status_code == 404


def test_a_merged_sessions_viewer_counts_the_telemetry_only_calls(seeded_app_both, tmp_path, monkeypatch):
    if seeded_app_both["backend"] != "pg":
        pytest.skip("telemetry sessions are Postgres-only")
    from src import db_pg
    from tests.session_telemetry_fixtures import fixture_dir

    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path))
    sid = "1ebb6a15-81a1-4d05-91af-2f48c14ed36d"
    user_dir = tmp_path / "analyst1"
    user_dir.mkdir()
    (user_dir / f"{sid}.jsonl").write_text((fixture_dir("claude_subagent_tool") / "transcript.jsonl").read_text())
    engine = db_pg.get_engine()
    with engine.connect() as conn:
        before = set(conn.execute(sa.text("select id from client_sessions")).scalars())
    for signal, body in batches("claude_subagent_tool"):
        ingest(signal, body, token_user={"id": "analyst1", "email": "analyst@test.com", "kind": "human"}, token_id="t")
    with engine.connect() as conn:
        (store_id,) = set(conn.execute(sa.text("select id from client_sessions")).scalars()) - before

    def viewer():
        r = _get(seeded_app_both, f"analyst1/{sid}.jsonl/transcript")
        assert r.status_code == 200, r.text
        return r.json()

    before = viewer()
    with engine.begin() as conn:
        conn.execute(
            sa.text("update client_sessions set legacy_key = :k, has_file = true where id = :id"),
            {"k": f"analyst1/{sid}.jsonl", "id": store_id},
        )
    from src.session_telemetry.projection import project_session

    project_session(store_id)
    after = viewer()
    assert after["tokens"]["total"] > before["tokens"]["total"]
    assert after["tokens"]["total"] == sum(
        after["summary"][k] for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
    )
    assert len(after["events"]) == len(before["events"])
