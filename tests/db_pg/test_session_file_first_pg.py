from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_session_file_merge_pg import (  # noqa: F401
    CLAUDE_RICH,
    CODEX,
    CODEX_FILE,
    PERSON,
    SUBAGENT,
    _all,
    _duplicates,
    _file_usage,
    _ingest,
    _process,
    _store_usage,
    _upload,
    pg_factories,
)

pytestmark = pytest.mark.integration


def test_file_first_then_telemetry_adopts_the_upload_row(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    key = f"u-anna/{SUBAGENT}.jsonl"
    assert _all(pg_factories, "select session_file, origin, input_tokens from usage_session_summary") == [
        (key, None, _file_usage("claude_subagent_tool"))
    ]
    sid = _ingest(pg_factories, "claude_subagent_tool")
    result = project_session(sid)
    assert result["session_file"] == key and result["skipped"] is None
    merged = _store_usage(sid)
    assert merged > _file_usage("claude_subagent_tool")
    assert _all(pg_factories, "select session_file, origin, username, input_tokens from usage_session_summary") == [
        (key, "telemetry+upload", "anna@example.com", merged)
    ]
    session = client_sessions_repo().get(sid)
    assert (session["legacy_key"], session["has_file"], session["owner_source"]) == (key, True, "token")
    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"file", "telemetry"}
    assert (
        _all(pg_factories, "select count(*) from usage_turns where session_file = :k and agent is not null", k=key)[0][
            0
        ]
        > 0
    )
    assert _all(pg_factories, "select count(*) from usage_session_summary where session_file like 'telemetry/%'") == [
        (0,)
    ]
    assert _duplicates() == 0


def test_file_first_with_a_different_verified_owner_is_not_adopted(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    path = _upload(tmp_path, "u-bob", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    _process(path, "u-bob", "bob@example.com")
    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    session = client_sessions_repo().get(sid)
    assert (session["legacy_key"], session["has_file"], session["owner_user_id"]) == (
        f"telemetry/{CLAUDE_RICH}.jsonl",
        False,
        "u-anna",
    )
    assert _all(
        pg_factories, "select session_file, origin, username from usage_session_summary order by session_file"
    ) == [
        (f"telemetry/{CLAUDE_RICH}.jsonl", "telemetry", "anna@example.com"),
        (f"u-bob/{CLAUDE_RICH}.jsonl", None, "bob@example.com"),
    ]
    assert _duplicates() == 1


def test_file_first_whose_file_is_gone_is_projected_under_its_own_key(pg_factories, tmp_path):
    from src.session_telemetry.projection import project_session

    path = _upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    _process(path, "u-anna")
    path.unlink()
    sid = _ingest(pg_factories, "claude_rich")
    assert project_session(sid)["session_file"] == f"telemetry/{CLAUDE_RICH}.jsonl"
    assert _all(pg_factories, "select session_file, origin from usage_session_summary order by session_file") == [
        (f"telemetry/{CLAUDE_RICH}.jsonl", "telemetry"),
        (f"u-anna/{CLAUDE_RICH}.jsonl", None),
    ]
    assert _duplicates() == 1


def test_a_telemetry_only_session_keeps_its_telemetry_key_and_origin(pg_factories):
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    assert _all(pg_factories, "select session_file, origin from usage_session_summary") == [
        (f"telemetry/{CLAUDE_RICH}.jsonl", "telemetry")
    ]


@pytest.mark.parametrize(
    ("fixture", "name", "session"),
    [("claude_subagent_tool", f"{SUBAGENT}.jsonl", SUBAGENT), ("codex_basic", CODEX_FILE, CODEX)],
)
def test_a_handed_off_file_is_not_pending(pg_factories, tmp_path, fixture, name, session):
    from app.services.usage_stats import pending_session_files
    from src.repositories import usage_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, fixture)
    project_session(sid)
    path = _upload(tmp_path, "u-anna", name, fixture)
    assert [p["session_file"] for p in pending_session_files("u-anna", "anna", set())] == [name]
    _process(path, "u-anna")
    rows = usage_repo().list_sessions_for_user_admin(user_id="u-anna", username="anna@example.com")
    processed = {row["session_file"].rsplit("/", 1)[-1] for row in rows}
    assert processed == {name}
    assert pending_session_files("u-anna", "anna", processed) == []


def test_purging_the_owner_removes_a_merged_session_everywhere(pg_factories, tmp_path):
    from src import session_purge
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(1,)]
    session_purge.purge_user("u-anna", "anna@example.com", [])
    for table in (
        "client_sessions",
        "client_session_events",
        "usage_session_summary",
        "usage_events",
        "usage_turns",
        "session_annotations",
    ):
        assert _all(pg_factories, f"select count(*) from {table}") == [(0,)], table
    assert not path.exists()


def test_a_reprocess_after_a_merge_rebuilds_the_same_single_row(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo, usage_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    key = f"u-anna/{SUBAGENT}.jsonl"
    expected = _all(pg_factories, "select session_file, origin, input_tokens from usage_session_summary")
    usage_repo().reset_all(clear_processors=["usage"])
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(0,)]
    assert client_sessions_repo().forget_projections() == [sid]
    project_session(sid)
    _process(path, "u-anna")
    assert _all(pg_factories, "select session_file, origin, input_tokens from usage_session_summary") == expected
    assert expected[0][0] == key
    assert _duplicates() == 0


def test_a_merge_leaves_no_processor_state_under_the_telemetry_key(pg_factories, tmp_path):
    sid = _ingest(pg_factories, "claude_subagent_tool")
    from src.session_telemetry.projection import project_session

    project_session(sid)
    telemetry_key = f"telemetry/{SUBAGENT}.jsonl"
    with pg_factories.begin() as conn:
        conn.execute(
            sa.text(
                "insert into session_processor_state (processor_name, session_file, username, processed_at, "
                "items_extracted, file_hash) values ('usage', :k, 'anna@example.com', now(), 1, 'h')"
            ),
            {"k": telemetry_key},
        )
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    assert _all(
        pg_factories, "select count(*) from session_processor_state where session_file = :k", k=telemetry_key
    ) == [(0,)]


@pytest.mark.parametrize(
    ("fixture", "name"), [("claude_rich", f"{CLAUDE_RICH}.jsonl"), ("claude_subagent_tool", f"{SUBAGENT}.jsonl")]
)
def test_a_merged_session_holds_no_prompt_or_response_twice(pg_factories, tmp_path, fixture, name):
    from src.repositories import client_sessions_repo

    sid = _ingest(pg_factories, fixture)
    _process(_upload(tmp_path, "u-anna", name, fixture), "u-anna")
    rows = [r for r in client_sessions_repo().events(sid) if r["kind"] in ("prompt", "response")]
    signatures = [(r["kind"], r["content"]) for r in rows]
    assert len(signatures) == len(set(signatures))
    assert not [r for r in rows if ":h:" in r["event_key"]]


SERVICE = {"id": "svc1", "email": "svc@test.com", "kind": "service"}


def _unassigned_session(engine, fixture):
    from src.repositories import users_repo

    if users_repo().get_by_id("svc1") is None:
        users_repo().create_service_account("svc1", "svc@test.com", "Svc")
    return _ingest(engine, fixture, SERVICE)


def test_an_unassigned_session_adopts_a_single_upload(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    _process(_upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich"), "u-anna")
    sid = _unassigned_session(pg_factories, "claude_rich")
    project_session(sid)
    assert client_sessions_repo().get(sid)["legacy_key"] == f"u-anna/{CLAUDE_RICH}.jsonl"
    assert _duplicates() == 0


def test_an_unassigned_session_with_two_uploads_adopts_neither(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    _process(_upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich"), "u-anna")
    _process(_upload(tmp_path, "u-bob", f"{CLAUDE_RICH}.jsonl", "claude_rich"), "u-bob", "bob@example.com")
    sid = _unassigned_session(pg_factories, "claude_rich")
    project_session(sid)
    session = client_sessions_repo().get(sid)
    assert (session["legacy_key"], session["has_file"]) == (f"telemetry/{CLAUDE_RICH}.jsonl", False)
    assert _all(pg_factories, "select count(*) from usage_session_summary") == [(3,)]


def test_a_verified_owner_adopts_only_their_own_upload(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    _process(_upload(tmp_path, "u-bob", f"{CLAUDE_RICH}.jsonl", "claude_rich"), "u-bob", "bob@example.com")
    _process(_upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich"), "u-anna")
    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    assert client_sessions_repo().get(sid)["legacy_key"] == f"u-anna/{CLAUDE_RICH}.jsonl"
