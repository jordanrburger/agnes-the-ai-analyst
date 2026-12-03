from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa


@pytest.fixture
def usage(pg_engine_with_schema):
    from src.repositories.usage_pg import UsagePgRepository

    return UsagePgRepository(pg_engine_with_schema)


def _summary(**over) -> dict:
    row = {
        "session_file": "telemetry/s1.jsonl",
        "session_id": "s1",
        "username": "a@x",
        "user_id": "u1",
        "started_at": datetime(2026, 10, 5, tzinfo=UTC),
        "input_tokens": 3,
    }
    row.update(over)
    return row


def _event(event_id: str, session_file: str) -> dict:
    return {
        "id": event_id,
        "session_id": "s1",
        "session_file": session_file,
        "username": "a@x",
        "user_id": "u1",
        "event_type": "tool_use",
        "tool_name": "Bash",
        "source": "builtin",
        "occurred_at": datetime(2026, 10, 5, tzinfo=UTC),
    }


def _one(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.execute(sa.text(sql), params).scalar()


def test_a_summary_keeps_its_origin_when_a_later_write_sends_none(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(origin="telemetry"), processor_version=13)
    usage.upsert_summary(_summary(input_tokens=9), processor_version=13)
    assert _one(pg_engine_with_schema, "select origin from usage_session_summary") == "telemetry"
    assert _one(pg_engine_with_schema, "select input_tokens from usage_session_summary") == 9


def test_sessions_are_counted_per_claude_account_for_one_person(usage, pg_engine_with_schema):
    usage.upsert_summary(
        _summary(session_file="telemetry/a.jsonl", claude_account="enterprise_org"), processor_version=13
    )
    usage.upsert_summary(
        _summary(session_file="telemetry/b.jsonl", claude_account="enterprise_org"), processor_version=13
    )
    usage.upsert_summary(_summary(session_file="telemetry/c.jsonl", claude_account="no_account"), processor_version=13)
    usage.upsert_summary(_summary(session_file="u1/d.jsonl"), processor_version=13)
    usage.upsert_summary(
        _summary(session_file="telemetry/e.jsonl", user_id="u2", claude_account="no_account"), processor_version=13
    )
    _client_session(pg_engine_with_schema, "a", "telemetry/a.jsonl", "org-ent")
    _client_session(pg_engine_with_schema, "b", "telemetry/b.jsonl", "org-ent")
    _client_session(pg_engine_with_schema, "c", "telemetry/c.jsonl", "")
    since = datetime(2026, 10, 1, tzinfo=UTC)
    assert usage.claude_account_split("u1", since) == ({"enterprise_org": 2, "no_account": 1, "unknown": 1}, 1)
    assert usage.claude_account_split("u3", since) == ({}, None)


def _client_session(engine, session_id: str, session_file: str, organization_id: str | None) -> None:
    now = datetime(2026, 10, 5, tzinfo=UTC)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "insert into client_sessions (id, client, client_session_id, part, legacy_key, organization_id, "
                "first_received_at, last_received_at) values (:id, 'claude_code', :id, :part, :file, :org, :now, :now)"
            ),
            {"id": session_id, "part": now.date(), "file": session_file, "org": organization_id, "now": now},
        )


def test_claude_organizations_are_counted_once_per_person(usage, pg_engine_with_schema):
    sessions = [
        ("u1", "a", "Org-One"),
        ("u1", "b", "org-one"),
        ("u1", "c", "org-two"),
        ("u1", "d", "org-three"),
        ("u1", "e", ""),
        ("u1", "f", None),
        ("u2", "g", "org-one"),
        ("u2", "h", ""),
        ("u3", "i", None),
    ]
    for user_id, name, organization_id in sessions:
        usage.upsert_summary(_summary(session_file=f"telemetry/{name}.jsonl", user_id=user_id), processor_version=13)
        _client_session(pg_engine_with_schema, name, f"telemetry/{name}.jsonl", organization_id)
    since = datetime(2026, 10, 1, tzinfo=UTC)
    assert usage.shared_claude_organization_counts(since, ["u1", "u2", "u3"]) == {"u1": 3, "u2": 1}
    assert usage.shared_claude_organization_counts(since, []) == {}


def test_a_held_back_session_adds_no_organization_others_see(usage, pg_engine_with_schema, monkeypatch):
    from src.repositories import session_taxonomy_pg

    monkeypatch.setattr(session_taxonomy_pg, "_sensitivity_gate_active", lambda: True)
    for name, organization_id in (("a", "org-1"), ("b", "org-2"), ("c", "org-3")):
        usage.upsert_summary(_summary(session_file=f"telemetry/{name}.jsonl"), processor_version=13)
        _client_session(pg_engine_with_schema, name, f"telemetry/{name}.jsonl", organization_id)
    with pg_engine_with_schema.begin() as conn:
        for name, restricted in (("a", False), ("b", True)):
            conn.execute(
                sa.text(
                    "insert into session_classification (source, thread_id, decision, thresholds_version, "
                    "owner_restricted, rated_at, content_seen_at) values ('analyst', :t, 'normal', 1, :r, now(), now())"
                ),
                {"t": name, "r": restricted},
            )
    since = datetime(2026, 10, 1, tzinfo=UTC)
    assert usage.shared_claude_organization_counts(since, ["u1"]) == {"u1": 1}
    assert usage.claude_account_split("u1", since)[1] == 3


def test_a_file_summary_has_no_origin(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(session_file="u1/f.jsonl"), processor_version=13)
    assert _one(pg_engine_with_schema, "select origin from usage_session_summary") is None


def test_a_summary_may_have_no_user(usage, pg_engine_with_schema):
    usage.upsert_summary(_summary(username=None, user_id=None), processor_version=13)
    assert _one(pg_engine_with_schema, "select count(*) from usage_session_summary where username is null") == 1


def test_upsert_summary_in_writes_inside_the_callers_transaction(usage, pg_engine_with_schema):
    with pytest.raises(RuntimeError):
        with pg_engine_with_schema.begin() as conn:
            usage.upsert_summary_in(conn, _summary(origin="telemetry"), processor_version=13)
            raise RuntimeError("abort")
    assert _one(pg_engine_with_schema, "select count(*) from usage_session_summary") == 0


def test_replace_events_in_drops_the_files_stale_rows_and_leaves_others(usage, pg_engine_with_schema):
    usage.upsert_events([_event("stale", "telemetry/s1.jsonl"), _event("other", "u1/f.jsonl")], processor_version=13)
    with pg_engine_with_schema.begin() as conn:
        assert (
            usage.replace_events_in(
                conn, "telemetry/s1.jsonl", [_event("fresh", "telemetry/s1.jsonl")], processor_version=13
            )
            == 1
        )
    with pg_engine_with_schema.connect() as conn:
        ids = sorted(r[0] for r in conn.execute(sa.text("select id from usage_events")))
    assert ids == ["fresh", "other"]


def _upload(usage, key: str, session_id: str, *, user_id: str | None = "u1", origin: str | None = None) -> None:
    usage.upsert_summary(
        {"session_file": key, "session_id": session_id, "username": "a@x", "user_id": user_id, "origin": origin},
        processor_version=13,
    )


def test_own_file_summaries_pick_the_sessions_own_upload_rows(usage):
    sid = "7e57ed00-0000-4000-8000-000000000001"
    _upload(usage, f"u1/{sid}.jsonl", sid)
    _upload(usage, f"u2/{sid}.jsonl", sid, user_id="u2")
    _upload(usage, "u1/subagent-1.jsonl", sid)
    _upload(usage, "u1/resumed.jsonl", sid)
    _upload(usage, f"telemetry/{sid}.jsonl", sid, origin="telemetry")
    _upload(usage, f"u3/{sid}.jsonl", sid, user_id=None)
    rows = usage.own_file_summaries("claude_code", sid)
    assert [(r["session_file"], r["user_id"]) for r in rows] == [(f"u1/{sid}.jsonl", "u1"), (f"u2/{sid}.jsonl", "u2")]
    assert all(r["uploaded_at"] is not None for r in rows)
    assert usage.own_file_summaries("codex", sid) == []


def test_a_codex_own_file_is_the_rollout_ending_in_the_session_id(usage):
    sid = "01a102ce-f1b0-7c61-ac9f-134cd38b388c"
    rollout = f"u1/rollout-2026-10-03T17-28-00-{sid}.jsonl"
    _upload(usage, rollout, sid)
    _upload(usage, f"u1/{sid}.jsonl", sid)
    assert [r["session_file"] for r in usage.own_file_summaries("codex", sid)] == [rollout]
