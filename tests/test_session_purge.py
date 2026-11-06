from __future__ import annotations

import importlib
import json
from datetime import UTC, datetime, timedelta

import pytest

from src import session_purge

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)


@pytest.fixture
def duckdb_store(tmp_path, monkeypatch):
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))

    import src.db as db_module

    db_module._system_db_conn = None
    db_module._system_db_path = None
    db_module.get_system_db()
    root = tmp_path / "user_sessions"
    root.mkdir()
    yield root
    db_module._system_db_conn = None
    db_module._system_db_path = None


def _write_transcript(root, dir_name: str, filename: str, session_id: str):
    target = root / dir_name / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"type": "user", "sessionId": session_id}) + "\n")
    return target


def _seed_usage(session_file: str, session_id: str, user_id: str) -> None:
    from src.repositories import session_processor_state_repo, usage_repo

    usage_repo().upsert_summary(
        {
            "session_file": session_file,
            "session_id": session_id,
            "username": "owner@example.com",
            "user_id": user_id,
            "started_at": NOW,
            "ended_at": NOW,
        },
        processor_version=1,
    )
    usage_repo().upsert_events(
        [
            {
                "id": f"ev-{session_file}",
                "session_id": session_id,
                "session_file": session_file,
                "username": "owner@example.com",
                "user_id": user_id,
                "event_type": "tool",
                "tool_name": "Read",
                "is_error": False,
                "source": "curated",
                "occurred_at": NOW,
            }
        ],
        processor_version=1,
    )
    session_processor_state_repo().mark_processed(
        processor_name="usage",
        session_file=session_file,
        username="owner@example.com",
        items_count=1,
        file_hash="h",
    )


def test_the_duckdb_backend_purges_what_it_stores_and_skips_what_it_does_not(duckdb_store):
    from src.repositories import llm_usage_repo, session_processor_state_repo, usage_repo

    transcript = _write_transcript(duckdb_store, "u-1", "chat-c1.jsonl", "c1")
    kept = _write_transcript(duckdb_store, "u-2", "sess.jsonl", "cc-2")
    _seed_usage("u-1/chat-c1.jsonl", "c1", "u-1")
    _seed_usage("u-2/sess.jsonl", "cc-2", "u-2")
    llm_usage_repo().insert_batch([{"id": "lu-1", "agent_id": "a1", "user_id": "u-1", "session_id": "c1"}])

    report = session_purge.purge_chat_sessions(["c1"], owner_user_id="u-1")

    assert report.failed == []
    assert not transcript.exists()
    assert kept.exists()
    assert usage_repo().get_session_summary("u-1/chat-c1.jsonl") is None
    assert usage_repo().get_session_summary("u-2/sess.jsonl") is not None
    assert usage_repo().count_events() == 1
    assert session_processor_state_repo().processed_session_files("usage") == {"u-2/sess.jsonl"}
    assert llm_usage_repo().list_for_session("c1") == []
    assert report.llm_usage == 1
    assert report.facets == 0


def test_purging_a_user_on_duckdb_removes_their_directory_and_rows(duckdb_store):
    from src.repositories import usage_repo

    _write_transcript(duckdb_store, "u-1", "sess.jsonl", "cc-1")
    others = _write_transcript(duckdb_store, "u-2", "sess.jsonl", "cc-2")
    _seed_usage("u-1/sess.jsonl", "cc-1", "u-1")
    _seed_usage("u-2/sess.jsonl", "cc-2", "u-2")

    report = session_purge.purge_user("u-1", "alice@example.com", [])

    assert report.failed == []
    assert not (duckdb_store / "u-1").exists()
    assert others.exists()
    assert usage_repo().session_keys_for_user("u-1", ["u-1"]) == []
    assert usage_repo().count_events() == 1


@pytest.mark.parametrize("session_file", ["../outside.jsonl", "u-1/../../outside.jsonl", "/etc/passwd", "u-1"])
def test_a_key_that_is_not_a_directory_and_a_file_never_reaches_the_filesystem(duckdb_store, tmp_path, session_file):
    outside = tmp_path / "outside.jsonl"
    outside.write_text("{}\n")

    report = session_purge.purge_session_files([session_file])

    assert outside.exists()
    assert report.transcript_files == 0


def test_a_symlink_out_of_the_session_store_is_not_followed(duckdb_store, tmp_path):
    outside = tmp_path / "outside.jsonl"
    outside.write_text("{}\n")
    (duckdb_store / "u-1").mkdir()
    (duckdb_store / "u-1" / "link.jsonl").symlink_to(outside)

    session_purge.purge_session_files(["u-1/link.jsonl"])

    assert outside.exists()


@pytest.mark.parametrize("chat_id", ["../c1", "a/b", "", ".."])
def test_a_chat_id_that_is_not_a_plain_name_is_ignored(duckdb_store, chat_id):
    report = session_purge.purge_chat_sessions([chat_id], owner_user_id="u-1")

    assert report.as_params()["transcript_files"] == 0
    assert report.failed == []


def test_one_unreachable_store_is_reported_and_does_not_stop_the_rest(duckdb_store, monkeypatch):
    from src import repositories

    transcript = _write_transcript(duckdb_store, "u-1", "sess.jsonl", "cc-1")
    _seed_usage("u-1/sess.jsonl", "cc-1", "u-1")

    def broken():
        raise RuntimeError("state store down")

    importlib.import_module("services.session_pipeline.runner")
    monkeypatch.setattr(repositories, "session_processor_state_repo", broken)

    report = session_purge.purge_session_files(["u-1/sess.jsonl"])

    assert report.failed == ["session_processor_state"]
    assert not transcript.exists()
    assert report.usage_events == 1


def test_transcript_expired_only_once_a_window_is_set_and_passed():
    assert session_purge.transcript_expired(NOW - timedelta(days=31), 30, now=NOW)
    assert not session_purge.transcript_expired(NOW - timedelta(days=29), 30, now=NOW)
    assert not session_purge.transcript_expired(NOW - timedelta(days=4000), 0, now=NOW)
    assert not session_purge.transcript_expired(None, 30, now=NOW)
    assert session_purge.transcript_expired((NOW - timedelta(days=31)).replace(tzinfo=None), 30, now=NOW)


def test_retention_keeps_a_transcript_whose_rows_could_not_be_purged(duckdb_store, monkeypatch):
    import os

    import src.repositories as repositories

    transcript = _write_transcript(duckdb_store, "u-1", "sess.jsonl", "cc-1")
    long_ago = (NOW - timedelta(days=90)).timestamp()
    os.utime(transcript, (long_ago, long_ago))

    def broken():
        raise RuntimeError("state store down")

    importlib.import_module("services.session_pipeline.runner")
    monkeypatch.setattr(repositories, "session_processor_state_repo", broken)

    report = session_purge.purge_expired_transcripts(30, now=NOW)

    assert report.failed == ["session_processor_state"]
    assert report.transcript_files == 0
    assert transcript.exists()


def test_retention_spares_a_key_that_has_a_fresh_copy_in_the_other_store_root(duckdb_store, tmp_path, monkeypatch):
    import os

    other_root = tmp_path / "pipeline_sessions"
    monkeypatch.setenv("SESSION_DATA_DIR", str(other_root))
    stale = _write_transcript(other_root, "u-1", "sess.jsonl", "cc-1")
    fresh = _write_transcript(duckdb_store, "u-1", "sess.jsonl", "cc-1")
    long_ago = (NOW - timedelta(days=90)).timestamp()
    os.utime(stale, (long_ago, long_ago))
    recent = (NOW - timedelta(days=1)).timestamp()
    os.utime(fresh, (recent, recent))

    report = session_purge.purge_expired_transcripts(30, now=NOW)

    assert report.transcript_files == 0
    assert stale.exists()
    assert fresh.exists()


def test_the_sweep_names_the_stores_it_could_not_purge(monkeypatch):
    from src import audit_retention

    monkeypatch.setattr(
        session_purge,
        "purge_expired_transcripts",
        lambda days: session_purge.PurgeReport(transcript_files=3, failed=["session_facets"]),
    )

    result = audit_retention.prune_trail("session_transcripts", retention_days=30)

    assert result == {"pruned": 3, "failed": ["session_facets"], "skipped": False}


def _write_watermark(transcript, last_message_at, *, digest=None) -> None:
    import hashlib

    transcript.with_name(transcript.name + ".watermark").write_text(
        json.dumps(
            {
                "last_message_at": last_message_at.isoformat(),
                "messages": 2,
                "content_sha256": digest or hashlib.sha256(transcript.read_bytes()).hexdigest(),
            }
        )
    )


def test_a_chat_export_ages_from_its_last_message_not_from_when_it_was_written(duckdb_store):
    import os

    exported_yesterday = _write_transcript(duckdb_store, "u-1", "chat-old.jsonl", "old")
    _write_watermark(exported_yesterday, NOW - timedelta(days=100))
    still_active = _write_transcript(duckdb_store, "u-1", "chat-live.jsonl", "live")
    _write_watermark(still_active, NOW - timedelta(days=3))
    yesterday = (NOW - timedelta(days=1)).timestamp()
    for path in (exported_yesterday, still_active):
        os.utime(path, (yesterday, yesterday))

    session_purge.purge_expired_transcripts(30, now=NOW)

    assert not exported_yesterday.exists()
    assert still_active.exists()


def test_a_sidecar_that_does_not_vouch_for_the_transcript_beside_it_cannot_expire_it(duckdb_store):
    import os

    rewritten_without_its_sidecar = _write_transcript(duckdb_store, "u-1", "chat-torn.jsonl", "torn")
    _write_watermark(rewritten_without_its_sidecar, NOW - timedelta(days=100), digest="0" * 64)
    bare_timestamp = _write_transcript(duckdb_store, "u-1", "chat-legacy.jsonl", "legacy")
    bare_timestamp.with_name("chat-legacy.jsonl.watermark").write_text((NOW - timedelta(days=100)).isoformat())
    no_digest = _write_transcript(duckdb_store, "u-1", "chat-nodigest.jsonl", "nodigest")
    no_digest.with_name("chat-nodigest.jsonl.watermark").write_text(
        json.dumps({"last_message_at": (NOW - timedelta(days=100)).isoformat(), "messages": 2})
    )
    yesterday = (NOW - timedelta(days=1)).timestamp()
    for path in (rewritten_without_its_sidecar, bare_timestamp, no_digest):
        os.utime(path, (yesterday, yesterday))

    report = session_purge.purge_expired_transcripts(30, now=NOW)

    assert report.transcript_files == 0
    assert rewritten_without_its_sidecar.exists()
    assert bare_timestamp.exists()
    assert no_digest.exists()


def test_one_undecodable_sidecar_does_not_stop_the_sweep(duckdb_store):
    import os

    undecodable = _write_transcript(duckdb_store, "u-1", "chat-odd.jsonl", "odd")
    undecodable.with_name("chat-odd.jsonl.watermark").write_bytes(b"\xff\xfe not text")
    expired = _write_transcript(duckdb_store, "u-1", "sess-old.jsonl", "cc-old")
    yesterday = (NOW - timedelta(days=1)).timestamp()
    os.utime(undecodable, (yesterday, yesterday))
    long_ago = (NOW - timedelta(days=90)).timestamp()
    os.utime(expired, (long_ago, long_ago))

    report = session_purge.purge_expired_transcripts(30, now=NOW)

    assert report.failed == []
    assert not expired.exists()
    assert undecodable.exists()
