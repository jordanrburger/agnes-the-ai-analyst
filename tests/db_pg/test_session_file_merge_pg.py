from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from src.session_telemetry.transcript import events_from_transcript
from tests.session_telemetry_fixtures import batches, fixture_dir, transcript_lines

pytestmark = pytest.mark.integration

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}
CLAUDE_RICH = "e0b1b5cf-3f52-45a2-afc8-28a82d5fd4d7"
SUBAGENT = "1ebb6a15-81a1-4d05-91af-2f48c14ed36d"
CODEX = "01a102ce-f1b0-7c61-ac9f-134cd38b388c"
CODEX_FILE = f"rollout-2026-10-03T17-28-00-{CODEX}.jsonl"


@pytest.fixture
def pg_factories(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import use_pg, users_repo

    assert use_pg()
    users_repo().create("u-anna", "anna@example.com", "Anna")
    users_repo().create("u-bob", "bob@example.com", "Bob")
    yield pg_engine_with_schema
    db_pg.dispose()


def _ids(engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.execute(sa.text("select id from client_sessions")).scalars())


def _ingest(engine, name: str, user: dict = PERSON) -> str:
    before = _ids(engine)
    for signal, body in batches(name):
        ingest(signal, body, token_user=user, token_id="tok")
    (sid,) = _ids(engine) - before
    return sid


def _all(engine, sql: str, **params) -> list:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql), params)]


def _upload(tmp_path: Path, user_id: str, name: str, fixture: str, file: str | None = None) -> Path:
    source = fixture_dir(fixture) / (file or ("rollout.jsonl" if fixture.startswith("codex") else "transcript.jsonl"))
    target = tmp_path / "user_sessions" / user_id / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source.read_text())
    return target


def _process(path: Path, user_id: str | None, email: str = "anna@example.com"):
    from services.session_processors.usage import UsageProcessor

    return UsageProcessor().process_session(path, email, f"{path.parent.name}/{path.name}", None, user_id=user_id)


def _store_usage(sid: str) -> int:
    from src.repositories import client_sessions_repo

    return sum(r["input_tokens"] or 0 for r in client_sessions_repo().events(sid) if r["kind"] == "usage")


def _file_usage(fixture: str) -> int:
    return sum(e.input_tokens or 0 for e in events_from_transcript(transcript_lines(fixture))[2] if e.kind == "usage")


def _duplicates() -> int:
    from src.repositories import client_sessions_repo

    return client_sessions_repo().ingest_status()["duplicate_summaries"]


def test_telemetry_first_then_a_claude_file_is_one_row_and_keeps_subagent_tokens(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    assert _all(pg_factories, "select session_file from usage_session_summary") == [(f"telemetry/{SUBAGENT}.jsonl",)]
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    result = _process(path, "u-anna")
    key = f"u-anna/{SUBAGENT}.jsonl"
    merged = _store_usage(sid)
    assert merged > _file_usage("claude_subagent_tool") and result.items_count > 0
    assert _all(
        pg_factories, "select session_file, origin, username, user_id, input_tokens from usage_session_summary"
    ) == [(key, "telemetry+upload", "anna@example.com", "u-anna", merged)]
    session = client_sessions_repo().get(sid)
    assert (session["legacy_key"], session["has_file"], session["owner_source"]) == (key, True, "token")
    assert (
        _all(pg_factories, "select count(*) from usage_turns where session_file = :k and agent is not null", k=key)[0][
            0
        ]
        > 0
    )
    assert _all(pg_factories, "select count(*) from usage_turns where session_file like 'telemetry/%'") == [(0,)]
    assert _all(pg_factories, "select count(*) from usage_events where session_file like 'telemetry/%'") == [(0,)]
    assert _all(pg_factories, "select distinct cwd from usage_events where session_file = :k", k=key) == [
        ("/workspace",)
    ]
    assert _duplicates() == 0


def test_telemetry_first_then_a_codex_file_replaces_the_telemetry_rows(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "codex_basic")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", CODEX_FILE, "codex_basic")
    _process(path, "u-anna")
    key = f"u-anna/{CODEX_FILE}"
    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"file"}
    assert _all(pg_factories, "select session_file, origin, input_tokens from usage_session_summary") == [
        (key, "telemetry+upload", _file_usage("codex_basic"))
    ]
    assert {r[0] for r in _all(pg_factories, "select surface from usage_turns where session_file = :k", k=key)} == {
        "codex"
    }
    assert _duplicates() == 0


def test_two_verified_owners_keep_two_rows_and_the_counter_shows_it(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    before = client_sessions_repo().get(sid)
    path = _upload(tmp_path, "u-bob", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    _process(path, "u-bob", "bob@example.com")
    after = client_sessions_repo().get(sid)
    assert (after["owner_user_id"], after["has_file"], after["revision"]) == ("u-anna", False, before["revision"])
    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"telemetry"}
    assert _all(
        pg_factories, "select session_file, origin, username from usage_session_summary order by session_file"
    ) == [
        (f"telemetry/{CLAUDE_RICH}.jsonl", "telemetry", "anna@example.com"),
        (f"u-bob/{CLAUDE_RICH}.jsonl", None, "bob@example.com"),
    ]
    assert _duplicates() == 1


@pytest.mark.parametrize("failing", ["find", "append_in", "adopt_legacy_key_in"])
def test_any_store_failure_leaves_todays_row(pg_factories, tmp_path, monkeypatch, failing):
    from src.repositories.client_sessions_pg import ClientSessionsPgRepository
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)

    def broken(self, *args, **kwargs):
        raise RuntimeError("store down")

    monkeypatch.setattr(ClientSessionsPgRepository, failing, broken)
    path = _upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    result = _process(path, "u-anna")
    assert result.items_count > 0
    key = f"u-anna/{CLAUDE_RICH}.jsonl"
    assert _all(
        pg_factories, "select origin, input_tokens from usage_session_summary where session_file = :k", k=key
    ) == [(None, _file_usage("claude_rich"))]
    assert _all(
        pg_factories,
        "select count(*) from usage_session_summary where session_file = :k2",
        k2=f"telemetry/{CLAUDE_RICH}.jsonl",
    ) == [(1,)]
    assert _duplicates() == 1
    from src.repositories import client_sessions_repo

    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"telemetry"}
    assert client_sessions_repo().get(sid)["has_file"] is False


def test_a_key_held_by_another_session_rolls_the_merge_back(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    key = f"u-anna/{CLAUDE_RICH}.jsonl"
    other = _ingest(pg_factories, "codex_basic")
    with pg_factories.begin() as conn:
        conn.execute(sa.text("update client_sessions set legacy_key = :k where id = :id"), {"k": key, "id": other})
    before = client_sessions_repo().get(sid)
    path = _upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    result = _process(path, "u-anna")
    after = client_sessions_repo().get(sid)
    assert result.items_count > 0
    assert (after["has_file"], after["revision"]) == (False, before["revision"])
    assert {e["source"] for e in client_sessions_repo().events(sid)} == {"telemetry"}


@pytest.mark.parametrize(
    ("telemetry", "fixture", "file", "name"),
    [
        ("claude_subagent_tool", "claude_subagent_tool", "subagent-1.jsonl", "subagent-1.jsonl"),
        ("claude_rich", "claude_rich", "transcript.jsonl", "resumed.jsonl"),
        ("claude_rich", "claude_rich", "transcript.jsonl", f"chat-{CLAUDE_RICH}.jsonl"),
        ("codex_basic", "codex_basic", "rollout.jsonl", "copied-rollout.jsonl"),
    ],
)
def test_only_the_sessions_own_file_is_handed_off(pg_factories, tmp_path, telemetry, fixture, file, name):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, telemetry)
    project_session(sid)
    before = client_sessions_repo().get(sid)
    path = _upload(tmp_path, "u-anna", name, fixture, file)
    _process(path, "u-anna")
    after = client_sessions_repo().get(sid)
    assert (after["has_file"], after["revision"], after["legacy_key"]) == (
        False,
        before["revision"],
        before["legacy_key"],
    )
    assert _all(
        pg_factories, "select origin from usage_session_summary where session_file = :k", k=f"u-anna/{name}"
    ) == [(None,)]


def test_a_file_without_a_resolved_user_is_not_handed_off(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_rich")
    project_session(sid)
    path = _upload(tmp_path, "orphan-dir", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    _process(path, None, "orphan-dir")
    assert client_sessions_repo().get(sid)["has_file"] is False
    assert _all(
        pg_factories,
        "select origin from usage_session_summary where session_file = :k",
        k=f"orphan-dir/{CLAUDE_RICH}.jsonl",
    ) == [(None,)]


def test_proxy_hashed_usage_is_replaced_by_the_files_usage(pg_factories, tmp_path):
    import json
    from datetime import UTC, datetime, timedelta

    from src.repositories import client_sessions_repo
    from src.repositories.client_sessions_pg import Owner
    from src.session_telemetry.events import make_event

    sid_text = "5e55ed00-0000-4000-8000-0000000000aa"
    at = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
    store = client_sessions_repo()
    store.append(
        [
            make_event("claude_code", sid_text, "p:telemetry-1", "prompt", at, content="hi"),
            make_event(
                "claude_code",
                sid_text,
                "u:h:" + "d" * 32,
                "usage",
                at + timedelta(seconds=5),
                model="claude-opus-5",
                input_tokens=3,
                output_tokens=4,
            ),
        ],
        source="telemetry",
        owner=Owner("u-anna", "token"),
    )
    lines = [
        {
            "type": "user",
            "sessionId": sid_text,
            "uuid": "u1",
            "timestamp": "2026-10-04T08:00:00.000Z",
            "message": {"content": "hi"},
        },
        {
            "type": "assistant",
            "sessionId": sid_text,
            "uuid": "a1",
            "requestId": "req1",
            "timestamp": "2026-10-04T08:00:06.000Z",
            "message": {
                "id": "msg1",
                "model": "claude-opus-5",
                "usage": {"input_tokens": 3, "output_tokens": 4},
                "content": [{"type": "text", "text": "fine"}],
            },
        },
    ]
    path = tmp_path / "user_sessions" / "u-anna" / f"{sid_text}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    _process(path, "u-anna")
    session = store.find("claude_code", sid_text)
    usage = [(e["event_key"], e["input_tokens"]) for e in store.events(session["id"]) if e["kind"] == "usage"]
    assert usage == [("u:req1", 3)]
    assert _all(pg_factories, "select input_tokens, output_tokens from usage_session_summary") == [(3, 4)]
    assert _duplicates() == 0


def test_a_failing_inline_projection_queues_a_job(pg_factories, tmp_path, monkeypatch):
    from src.repositories import client_sessions_repo
    from src.session_telemetry import projection

    sid = _ingest(pg_factories, "claude_rich")

    def broken(session_id):
        raise RuntimeError("projection failed")

    monkeypatch.setattr(projection, "project_session", broken)
    path = _upload(tmp_path, "u-anna", f"{CLAUDE_RICH}.jsonl", "claude_rich")
    result = _process(path, "u-anna")
    assert result.items_count > 0 and client_sessions_repo().get(sid)["has_file"] is True
    assert _all(pg_factories, "select status from jobs where kind = 'client-session-projection'") == [("queued",)]


def test_processing_the_merged_file_again_changes_nothing(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    path = _upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool")
    _process(path, "u-anna")
    first = (client_sessions_repo().get(sid)["revision"], _all(pg_factories, "select * from usage_session_summary"))
    _process(path, "u-anna")
    assert (
        client_sessions_repo().get(sid)["revision"],
        _all(pg_factories, "select * from usage_session_summary"),
    ) == first


def test_a_merged_session_marked_private_keeps_no_working_directory(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo
    from src.session_telemetry.projection import project_session

    sid = _ingest(pg_factories, "claude_subagent_tool")
    project_session(sid)
    _process(_upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool"), "u-anna")
    client_sessions_repo().mark_private(SUBAGENT, "u-anna")
    assert _all(pg_factories, "select count(*) from usage_events where cwd is not null") == [(0,)]


def _transcript(tmp_path: Path, directory: str, sid_text: str) -> Path:
    import json

    lines = [
        {
            "type": "user",
            "sessionId": sid_text,
            "uuid": "u1",
            "timestamp": "2026-10-04T08:00:00.000Z",
            "message": {"content": "hi"},
        },
        {
            "type": "assistant",
            "sessionId": sid_text,
            "uuid": "a1",
            "requestId": "req1",
            "timestamp": "2026-10-04T08:00:06.000Z",
            "message": {
                "id": "msg1",
                "model": "claude-opus-5",
                "usage": {"input_tokens": 3, "output_tokens": 4},
                "content": [{"type": "text", "text": "fine"}],
            },
        },
    ]
    path = tmp_path / "user_sessions" / directory / f"{sid_text}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n")
    return path


def _seed_store(sid_text: str, *, subagent: bool = False):
    from datetime import UTC, datetime, timedelta

    from src.repositories import client_sessions_repo
    from src.repositories.client_sessions_pg import Owner
    from src.session_telemetry.events import make_event

    at = datetime(2026, 10, 4, 8, 0, tzinfo=UTC)
    events = [
        make_event("claude_code", sid_text, "p:telemetry-1", "prompt", at, content="hi"),
        make_event(
            "claude_code",
            sid_text,
            "u:h:" + "d" * 32,
            "usage",
            at + timedelta(seconds=5),
            model="claude-opus-5",
            input_tokens=3,
            output_tokens=4,
        ),
    ]
    if subagent:
        events.append(
            make_event(
                "claude_code",
                sid_text,
                "u:h:" + "e" * 32,
                "usage",
                at + timedelta(seconds=7),
                model="claude-opus-5",
                input_tokens=50,
                output_tokens=60,
                agent="sub1",
            )
        )
    store = client_sessions_repo()
    store.append(events, source="telemetry", owner=Owner("u-anna", "token"))
    return store, store.find("claude_code", sid_text)


def test_a_hashed_subagent_call_survives_the_merge(pg_factories, tmp_path):
    sid_text = "5e55ed00-0000-4000-8000-0000000000bb"
    store, session = _seed_store(sid_text, subagent=True)
    _process(_transcript(tmp_path, "u-anna", sid_text), "u-anna")
    usage = {e["event_key"]: e["input_tokens"] for e in store.events(session["id"]) if e["kind"] == "usage"}
    assert usage == {"u:req1": 3, "u:h:" + "e" * 32: 50}
    assert _all(pg_factories, "select input_tokens, output_tokens from usage_session_summary") == [(53, 64)]


def test_a_second_own_file_for_the_session_stays_out_of_the_store(pg_factories, tmp_path):
    from src.repositories import client_sessions_repo

    sid_text = "5e55ed00-0000-4000-8000-0000000000cc"
    store, session = _seed_store(sid_text)
    _process(_transcript(tmp_path, "u-anna", sid_text), "u-anna")
    after_first = (store.get(session["id"])["revision"], len(store.events(session["id"])))
    second = _transcript(tmp_path, "u-anna-copy", sid_text)
    _process(second, "u-anna")
    key = f"u-anna-copy/{sid_text}.jsonl"
    assert store.get(session["id"])["legacy_key"] == f"u-anna/{sid_text}.jsonl"
    assert _all(pg_factories, "select origin from usage_session_summary where session_file = :k", k=key) == [(None,)]
    assert _duplicates() == 1
    revoked, _ = client_sessions_repo().retract_files([key])
    assert revoked == 0
    assert (store.get(session["id"])["revision"], len(store.events(session["id"]))) == after_first


def test_both_projection_paths_failing_falls_back_to_the_file_summary(pg_factories, tmp_path, monkeypatch):
    from app.worker import kinds_client_session_projection
    from src.session_telemetry import projection

    sid_text = "5e55ed00-0000-4000-8000-0000000000dd"
    _seed_store(sid_text)

    def broken(*args, **kwargs):
        raise RuntimeError("down")

    path = _transcript(tmp_path, "u-anna", sid_text)
    with monkeypatch.context() as patched:
        patched.setattr(projection, "project_session", broken)
        patched.setattr(kinds_client_session_projection, "enqueue_projection", broken)
        _process(path, "u-anna")
    key = f"u-anna/{sid_text}.jsonl"
    assert _all(pg_factories, "select input_tokens from usage_session_summary where session_file = :k", k=key) == [(3,)]
    assert _all(pg_factories, "select count(*) from usage_turns where session_file = :k", k=key) == [(1,)]
    from src.repositories import client_sessions_repo

    projection.project_session(client_sessions_repo().find("claude_code", sid_text)["id"])
    assert _all(pg_factories, "select count(*) from usage_turns where session_file = :k", k=key) == [(1,)]
    assert _all(pg_factories, "select count(*) from usage_session_summary where session_file = :k", k=key) == [(1,)]


def test_the_newest_upload_of_a_verified_owner_is_adopted(pg_factories, tmp_path):
    from datetime import UTC, datetime

    from src.repositories import client_sessions_repo, usage_repo

    sid_text = "5e55ed00-0000-4000-8000-0000000000ee"
    store = client_sessions_repo()
    for directory, day in (("u-anna", 1), ("u-anna-old", 2), ("u-anna-new", 3)):
        _transcript(tmp_path, directory, sid_text)
        usage_repo().upsert_summary(
            {
                "session_file": f"{directory}/{sid_text}.jsonl",
                "session_id": sid_text,
                "username": "anna@example.com",
                "user_id": "u-anna",
                "uploaded_at": datetime(2026, 10, day, tzinfo=UTC),
            },
            processor_version=1,
        )
    _, session = _seed_store(sid_text)
    from services.session_processors.telemetry_merge import adopt_uploaded_file

    assert adopt_uploaded_file(store.get(session["id"])) is True
    assert store.get(session["id"])["legacy_key"] == f"u-anna-new/{sid_text}.jsonl"


def test_a_vanished_newest_upload_falls_back_to_an_older_file(pg_factories, tmp_path):
    from datetime import UTC, datetime

    from src.repositories import client_sessions_repo, usage_repo

    sid_text = "5e55ed00-0000-4000-8000-0000000000ef"
    store = client_sessions_repo()
    for directory, day, on_disk in (("u-anna-old", 1, True), ("u-anna-new", 2, False)):
        if on_disk:
            _transcript(tmp_path, directory, sid_text)
        usage_repo().upsert_summary(
            {
                "session_file": f"{directory}/{sid_text}.jsonl",
                "session_id": sid_text,
                "username": "anna@example.com",
                "user_id": "u-anna",
                "uploaded_at": datetime(2026, 10, day, tzinfo=UTC),
            },
            processor_version=1,
        )
    _, session = _seed_store(sid_text)
    from services.session_processors.telemetry_merge import adopt_uploaded_file

    assert adopt_uploaded_file(store.get(session["id"])) is True
    assert store.get(session["id"])["legacy_key"] == f"u-anna-old/{sid_text}.jsonl"


def test_a_folder_sent_with_telemetry_counts_once_with_the_uploaded_cwd_and_goes_when_private(pg_factories, tmp_path):
    from datetime import UTC, datetime

    from src.repositories import client_sessions_repo, usage_repo
    from src.session_telemetry.folder import folder_fingerprint
    from src.session_telemetry.projection import project_session

    before = _ids(pg_factories)
    for signal, body in batches("claude_subagent_tool"):
        ingest(signal, body, token_user=PERSON, token_id="tok", folder=folder_fingerprint("/workspace/"))
    (sid,) = _ids(pg_factories) - before
    project_session(sid)
    since = datetime(2000, 1, 1, tzinfo=UTC)

    def projects() -> tuple[int, int]:
        stats = usage_repo().home_stats("u-anna", "anna", since)
        return stats["projects"], stats["projects_covered"]

    assert projects() == (1, 1)
    _process(_upload(tmp_path, "u-anna", f"{SUBAGENT}.jsonl", "claude_subagent_tool"), "u-anna")
    assert projects() == (1, 1)
    client_sessions_repo().mark_private(SUBAGENT, "u-anna")
    assert _all(pg_factories, "select folder from client_sessions") == [(None,)]
