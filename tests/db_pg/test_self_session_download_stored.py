from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import batches

pytestmark = pytest.mark.integration


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _download_switch(monkeypatch, on: bool) -> None:
    from app import switches
    from app.api import me_stats

    real = switches.switch_value

    def value(name):
        return on if name == "telemetry_session_download" else real(name)

    monkeypatch.setattr(switches, "switch_value", value)
    monkeypatch.setattr(me_stats, "switch_value", value)


@pytest.fixture
def stored_off(seeded_app_both, monkeypatch):
    return _stored(seeded_app_both, monkeypatch, on=False)


@pytest.fixture
def stored(seeded_app_both, monkeypatch):
    return _stored(seeded_app_both, monkeypatch, on=True)


def _stored(seeded_app_both, monkeypatch, *, on: bool):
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
    _download_switch(monkeypatch, on)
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


def test_a_telemetry_id_with_dots_is_still_downloadable(stored):
    from src import db_pg

    dotted = "telemetry/..dotted.jsonl"
    with db_pg.get_engine().begin() as conn:
        conn.execute(
            sa.text("update client_sessions set legacy_key = :new where legacy_key = :old"),
            {"new": dotted, "old": stored["session_file"]},
        )
        conn.execute(
            sa.text("update usage_session_summary set session_file = :new where session_file = :old"),
            {"new": dotted, "old": stored["session_file"]},
        )
    listing = stored["client"].get("/api/me/stats/sessions", headers=_h(stored["analyst_token"])).json()
    [row] = [x for x in listing["rows"] if x["session_file"] == dotted]
    assert row["download_url"] == "/profile/sessions/..dotted.jsonl"
    r = stored["client"].get(row["download_url"], headers=_h(stored["analyst_token"]))
    assert r.status_code == 200, r.text
    assert json.loads(r.text.splitlines()[0])["type"] == "user"


def test_ownership_is_looked_up_only_for_the_page_returned(stored, monkeypatch):
    from app.api import me_stats

    seen: list[list[str]] = []
    real = me_stats.owned_stored_keys

    def recording(keys, user_id):
        keys = list(keys)
        seen.append(keys)
        return real(keys, user_id)

    monkeypatch.setattr(me_stats, "owned_stored_keys", recording)
    r = stored["client"].get("/api/me/stats/sessions?offset=500", headers=_h(stored["analyst_token"]))
    assert r.status_code == 200
    assert r.json()["rows"] == []
    assert seen == [[]]


def test_with_the_switch_off_a_telemetry_session_has_no_download(stored_off):
    listing = stored_off["client"].get("/api/me/stats/sessions", headers=_h(stored_off["analyst_token"])).json()
    [row] = [x for x in listing["rows"] if x["session_file"] == stored_off["session_file"]]
    assert row["download_url"] is None
    r = stored_off["client"].get(f"/profile/sessions/{stored_off['basename']}", headers=_h(stored_off["analyst_token"]))
    assert r.status_code == 404
