from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import batches

pytestmark = pytest.mark.integration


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
    return {**seeded_app_both, "session_file": session_file, "basename": session_file.rsplit("/", 1)[-1]}


def test_the_owner_downloads_a_telemetry_session_that_has_no_file(stored):
    r = stored["client"].get(f"/profile/sessions/{stored['basename']}", headers=_h(stored["analyst_token"]))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/x-ndjson")
    assert r.headers["content-disposition"].endswith(f'filename="{stored["basename"]}"')
    lines = [json.loads(line) for line in r.text.splitlines() if line]
    assert lines[0]["type"] == "user"
    assert {line["client"] for line in lines} == {"claude_code"}


def test_the_owners_listing_links_the_telemetry_session(stored):
    r = stored["client"].get("/api/me/stats/sessions", headers=_h(stored["analyst_token"]))
    assert r.status_code == 200, r.text
    [row] = [x for x in r.json()["rows"] if x["session_file"] == stored["session_file"]]
    assert row["download_url"] == f"/profile/sessions/{stored['basename']}"


def test_someone_elses_telemetry_session_is_not_found_even_for_an_admin(stored):
    r = stored["client"].get(f"/profile/sessions/{stored['basename']}", headers=_h(stored["admin_token"]))
    assert r.status_code == 404
    listing = stored["client"].get("/api/me/stats/sessions", headers=_h(stored["admin_token"])).json()
    assert all(x["session_file"] != stored["session_file"] for x in listing["rows"])


def test_a_session_with_neither_a_file_nor_a_stored_copy_is_not_found(seeded_app_both):
    r = seeded_app_both["client"].get("/profile/sessions/nope.jsonl", headers=_h(seeded_app_both["analyst_token"]))
    assert r.status_code == 404
