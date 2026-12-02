from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import json
import os
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from src import session_purge
from src.observability.llm_context import LlmCallContext
from src.observability.llm_record import build_record
from src.repositories import (
    agent_run_shadows_repo,
    agent_runs_repo,
    agents_repo,
    chat_card_facts_repo,
    client_sessions_repo,
    improvement_proposals_repo,
    llm_calls_repo,
    llm_usage_repo,
    memory_signals_repo,
    session_annotations_repo,
    session_facet_embeddings_repo,
    session_facets_repo,
    session_processor_state_repo,
    usage_repo,
    usage_turns_repo,
    users_repo,
)

pytestmark = pytest.mark.pg

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
OWNER = "u-owner"
OTHER = "u-other"


@pytest.fixture
def store(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    root = tmp_path / "user_sessions"
    root.mkdir()
    return root


def _count(engine, table: str, where: str = "TRUE", **params) -> int:
    with engine.connect() as conn:
        return int(conn.execute(sa.text(f"SELECT COUNT(*) FROM {table} WHERE {where}"), params).scalar() or 0)


def _write_transcript(root, dir_name: str, filename: str, session_id: str, *, watermark: bool = False):
    target_dir = root / dir_name
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / filename
    target.write_text(
        json.dumps({"type": "user", "sessionId": session_id, "message": {"role": "user", "content": "hi"}}) + "\n"
    )
    if watermark:
        (target_dir / f"{filename}.watermark").write_text("{}")
    return target


def _seed_file_rows(session_file: str, session_id: str, *, user_id: str | None = OWNER) -> None:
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
    session_annotations_repo().upsert(session_file, note="looked wrong", actor_email="admin@example.com")


def _seed_turn(session_file: str, turn_uuid: str, *, user_id: str = OWNER, surface: str = "claude_code") -> None:
    usage_turns_repo().insert_batch(
        [
            {
                "session_file": session_file,
                "turn_uuid": turn_uuid,
                "user_id": user_id,
                "surface": surface,
                "input_tokens": 10,
                "output_tokens": 5,
                "occurred_at": NOW,
            }
        ]
    )


def _seed_facet(source: str, thread_id: str) -> None:
    session_facets_repo().upsert(
        {
            "source": source,
            "thread_id": thread_id,
            "extracted_at": NOW,
            "model": "test",
            "prompt_version": 1,
            "task_label": "Break down revenue by region",
            "conversation_end": NOW,
        }
    )


def _seed_run(run_id: str, *, session_id: str | None, owner: str = OWNER, triggered_by: str | None = None) -> None:
    runs = agent_runs_repo()
    runs.open_run(
        id=run_id,
        agent_id="ag_1",
        owner_user_id=owner,
        trigger_kind="schedule",
        prompt="Summarise the pipeline for ACME",
        started_at=NOW,
        session_id=session_id,
        triggered_by_user_id=triggered_by,
    )
    runs.close_run(
        run_id,
        "succeeded",
        summary="ACME pipeline is healthy",
        finished_at=NOW,
        cost_usd=0.25,
        tokens_input=100,
    )


def _seed_shadow(chat_id: str) -> None:
    if agents_repo().get_by_id("ag_shadow") is None:
        agents_repo().create(id="ag_shadow", owner_user_id=OWNER, name="Shadowed", slug="shadowed")
    counters = (
        "real_llm_calls",
        "real_tool_calls",
        "real_input_tokens",
        "real_output_tokens",
        "real_cache_read_tokens",
        "real_cache_creation_tokens",
        "real_duration_ms",
        "llm_calls",
        "tool_calls",
        "write_attempts",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
        "executor_cost_usd",
        "review_cost_usd",
        "judge_cost_usd",
        "duration_ms",
        "review_duration_ms",
        "reviews",
    )
    agent_run_shadows_repo().insert(
        {
            **dict.fromkeys(counters, 0),
            "id": f"shadow-{chat_id}",
            "comparison_id": f"cmp-{chat_id}",
            "agent_id": "ag_shadow",
            "session_id": chat_id,
            "turn_id": f"turn-{chat_id}",
            "real_model": "claude-opus-5-5",
            "arm": "claude-haiku-5-5+review",
            "executor_model": "claude-haiku-5-5",
            "status": "completed",
            "revised": False,
            "answer": "ACME pipeline is healthy",
        }
    )


def _seed_llm_usage(row_id: str, *, session_id: str | None, user_id: str = OWNER, caller: str | None = None) -> None:
    llm_usage_repo().insert_batch(
        [
            {
                "id": row_id,
                "agent_id": "ag_1",
                "user_id": user_id,
                "caller_user_id": caller,
                "session_id": session_id,
                "model": "claude-sonnet-5",
                "input_tokens": 100,
                "output_tokens": 50,
            }
        ]
    )


def test_usage_turns_delete_by_session_file_and_by_user(store):
    _seed_turn("u-owner/a.jsonl", "t1")
    _seed_turn("chat-c1.jsonl", "t2", surface="web")
    _seed_turn("u-other/b.jsonl", "t3", user_id=OTHER)

    assert usage_turns_repo().delete_for_session_files(["u-owner/a.jsonl", "u-owner/a.jsonl"]) == 1
    assert usage_turns_repo().delete_for_session_files([]) == 0
    assert usage_turns_repo().delete_for_user(OWNER) == 1

    assert [r["turn_uuid"] for r in usage_turns_repo().list_for_session_file("u-other/b.jsonl")] == ["t3"]


def test_delete_threads_takes_the_embedding_the_assignment_and_the_medoid(store, pg_engine_with_schema):
    _seed_facet("chat", "c1")
    _seed_facet("chat", "c2")
    session_facet_embeddings_repo().upsert_many(
        [
            {
                "source": "chat",
                "thread_id": thread_id,
                "text_sha256": "s",
                "embedding_version": 1,
                "embedding_model": "bge-small-test",
                "embedding": [0.1] * 384,
                "embedded_at": NOW,
            }
            for thread_id in ("c1", "c2")
        ]
    )
    with pg_engine_with_schema.begin() as conn:
        conn.execute(sa.text("INSERT INTO session_topic_runs (id, created_at) VALUES ('run1', :now)"), {"now": NOW})
        conn.execute(
            sa.text(
                "INSERT INTO session_topics (run_id, topic_id, size, centroid, medoid_source, medoid_thread_id, "
                "provisional_name) VALUES ('run1', 1, 2, :centroid, 'chat', 'c1', 'Break down revenue by region')"
            ),
            {"centroid": [0.1] * 384},
        )
        for thread_id in ("c1", "c2"):
            conn.execute(
                sa.text(
                    "INSERT INTO session_topic_assignments (run_id, source, thread_id, topic_id, assigned_at) "
                    "VALUES ('run1', 'chat', :t, 1, :now)"
                ),
                {"t": thread_id, "now": NOW},
            )

    assert session_facets_repo().delete_threads([("chat", "c1"), ("analyst", "never-existed")]) == 1

    assert session_facets_repo().get("chat", "c1") is None
    assert session_facets_repo().get("chat", "c2") is not None
    assert _count(pg_engine_with_schema, "session_facet_embeddings") == 1
    assert _count(pg_engine_with_schema, "session_topic_assignments") == 1
    assert _count(pg_engine_with_schema, "session_topics", "medoid_thread_id IS NULL AND provisional_name IS NULL") == 1


def test_scrubbing_a_run_keeps_what_it_cost_and_drops_what_was_said(store):
    _seed_run("run-gone", session_id="c1")
    _seed_run("run-kept", session_id="c2")

    assert agent_runs_repo().scrub_sessions(["c1"]) == 1

    gone = agent_runs_repo().get("run-gone")
    assert gone["prompt"] == ""
    assert gone["summary"] is None
    assert gone["session_id"] is None
    assert gone["status"] == "succeeded"
    assert gone["agent_id"] == "ag_1"
    assert float(gone["cost_usd"]) == 0.25
    assert gone["tokens_input"] == 100
    kept = agent_runs_repo().get("run-kept")
    assert kept["prompt"] == "Summarise the pipeline for ACME"
    assert kept["session_id"] == "c2"


def test_scrubbing_a_flagged_run_forgets_the_tool_it_could_not_use(store):
    from src.agent_runs import attention_text, denied_tool

    runs = agent_runs_repo()
    runs.open_run(
        id="run-flagged",
        agent_id="ag_1",
        owner_user_id=OWNER,
        trigger_kind="schedule",
        prompt="p",
        started_at=NOW,
        session_id="c1",
    )
    runs.close_run(
        "run-flagged",
        "needs_attention",
        finished_at=NOW,
        attention_reason="Couldn't use it.",
        attention_tool="mcp__agnes__Linear.Linear_whoami",
    )

    assert runs.scrub_sessions(["c1"]) == 1

    gone = runs.get("run-flagged")
    assert gone["attention_tool"] is None
    assert attention_text(gone) is None
    assert denied_tool(gone) is None


def test_purging_a_user_deletes_their_runs_and_scrubs_the_ones_they_triggered(store):
    _seed_run("own", session_id="c1", owner=OWNER)
    _seed_run("on-shared-agent", session_id="c2", owner=OTHER, triggered_by=OWNER)
    _seed_run("unrelated", session_id="c3", owner=OTHER)

    assert agent_runs_repo().purge_user(OWNER) == 2

    assert agent_runs_repo().get("own") is None
    shared = agent_runs_repo().get("on-shared-agent")
    assert shared["prompt"] == ""
    assert shared["triggered_by_user_id"] is None
    assert shared["owner_user_id"] == OTHER
    assert agent_runs_repo().get("unrelated")["prompt"] == "Summarise the pipeline for ACME"


def test_purging_a_chat_removes_every_copy_and_keeps_the_spend(store, pg_engine_with_schema):
    transcript = _write_transcript(store, OWNER, "chat-c1.jsonl", "c1", watermark=True)
    kept_transcript = _write_transcript(store, OWNER, "chat-c2.jsonl", "c2", watermark=True)
    for chat_id in ("c1", "c2"):
        _seed_file_rows(f"{OWNER}/chat-{chat_id}.jsonl", chat_id)
        _seed_turn(f"chat-{chat_id}.jsonl", f"turn-{chat_id}", surface="web")
        _seed_facet("chat", chat_id)
        _seed_facet("analyst", chat_id)
        _seed_run(f"run-{chat_id}", session_id=chat_id)
        _seed_llm_usage(f"lu-{chat_id}", session_id=chat_id)
        _seed_shadow(chat_id)
        chat_card_facts_repo().record_parked(
            session_id=chat_id, request_id=f"req-{chat_id}", frame={"command": "agnes admin user list"}
        )
        agents_repo().record_scope_snapshot(
            id=f"snap-{chat_id}",
            session_id=chat_id,
            agent_id="a1",
            effective_scope=json.dumps({"caller_user_id": OWNER, "tables": "all"}),
        )

    report = session_purge.purge_chat_sessions(["c1"], owner_user_id=OWNER)

    assert report.failed == []
    assert not transcript.exists()
    assert not transcript.with_name("chat-c1.jsonl.watermark").exists()
    assert kept_transcript.exists()
    assert usage_repo().get_session_summary(f"{OWNER}/chat-c1.jsonl") is None
    assert usage_repo().get_session_summary(f"{OWNER}/chat-c2.jsonl") is not None
    assert usage_repo().count_events() == 1
    assert usage_turns_repo().list_for_session_file("chat-c1.jsonl") == []
    assert len(usage_turns_repo().list_for_session_file("chat-c2.jsonl")) == 1
    assert session_facets_repo().get("chat", "c1") is None
    assert session_facets_repo().get("analyst", "c1") is None
    assert session_facets_repo().get("chat", "c2") is not None
    assert session_processor_state_repo().processed_session_files("usage") == {f"{OWNER}/chat-c2.jsonl"}
    assert session_annotations_repo().get(f"{OWNER}/chat-c1.jsonl") is None
    assert session_annotations_repo().get(f"{OWNER}/chat-c2.jsonl") is not None
    assert agent_runs_repo().get("run-c1")["prompt"] == ""
    assert agent_runs_repo().get("run-c2")["prompt"] != ""
    assert llm_usage_repo().list_for_session("c1") == []
    assert _count(pg_engine_with_schema, "llm_usage", "id = 'lu-c1' AND input_tokens = 100 AND user_id IS NULL") == 1
    assert json.loads(agents_repo().list_scope_snapshots("c1")[0]["effective_scope"]) == {"tables": "all"}
    assert json.loads(agents_repo().list_scope_snapshots("c2")[0]["effective_scope"])["caller_user_id"] == OWNER
    assert agent_run_shadows_repo().list_for_turn("turn-c1") == []
    assert len(agent_run_shadows_repo().list_for_turn("turn-c2")) == 1
    assert report.agent_run_shadows == 1
    assert chat_card_facts_repo().parked_cards("c1") == []
    assert chat_card_facts_repo().parked_cards("c2") == [{"command": "agnes admin user list"}]
    assert report.card_frames == 1
    assert report.transcript_files == 2
    assert report.usage_events == 1


def _seed_signal(source: str, thread_id: str) -> None:
    memory_signals_repo().replace_for_conversation(
        source=source,
        thread_id=thread_id,
        conversation_end=NOW,
        prompt_version=2,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": OWNER,
                "signal_kind": "user_taught",
                "subject": "bench",
                "statement": "Bench is the is_bench flag.",
                "evidence_quote": "bench is the is_bench flag",
                "evidence_turn_ids": [1],
                "audience_hint": "team",
                "entities": [],
                "pii_findings": [],
                "model": "m",
            }
        ],
    )


def _signal_threads() -> set[tuple[str, str]]:
    return {
        (row["source"], row["thread_id"])
        for row in memory_signals_repo().list_signals(limit=50, reader=MemoryReader.organisation())
    }


def test_purging_a_chat_takes_its_memory_signals(store):
    for chat_id in ("c1", "c2"):
        _seed_signal("chat", chat_id)
    _seed_signal("analyst", "c1")

    report = session_purge.purge_chat_sessions(["c1"])

    assert report.failed == []
    assert report.memory_signals == 2
    assert _signal_threads() == {("chat", "c2")}


def test_purging_a_transcript_takes_its_analyst_memory_signals(store):
    _write_transcript(store, OWNER, "sess-1.jsonl", "cc-session-1")
    _seed_file_rows(f"{OWNER}/sess-1.jsonl", "cc-session-1")
    _seed_signal("analyst", "cc-session-1")
    _seed_signal("chat", "cc-session-1")

    report = session_purge.purge_session_files([f"{OWNER}/sess-1.jsonl"])

    assert report.failed == []
    assert _signal_threads() == {("chat", "cc-session-1")}


def _evidence(source: str, thread_id: str, user_id: str) -> dict:
    return {
        "evidence_kind": "signal",
        "source": source,
        "thread_id": thread_id,
        "user_id": user_id,
        "signal_kind": "user_taught",
        "statement": "Bench is the is_bench flag.",
        "evidence_quote": f"quoted from {thread_id}",
        "conversation_end": NOW,
    }


def _proposal_quoting(*evidence: dict) -> str:
    return improvement_proposals_repo().create(
        action="create",
        subject="bench",
        payload={"title": "bench", "statement": "Bench is the is_bench flag.", "domain_ids": []},
        created_by="improvement-agent",
        evidence=list(evidence),
    )["id"]


def _quoted(proposal_id: str) -> tuple[set[tuple[str, str]], int]:
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    return {(e["source"], e["thread_id"]) for e in proposal["evidence"]}, proposal["support_distinct_users"]


def test_purging_a_chat_takes_the_proposal_evidence_quoting_it(store):
    proposal_id = _proposal_quoting(
        _evidence("chat", "c1", OWNER), _evidence("analyst", "c1", OWNER), _evidence("chat", "c2", OTHER)
    )
    assert _quoted(proposal_id) == ({("chat", "c1"), ("analyst", "c1"), ("chat", "c2")}, 2)

    report = session_purge.purge_chat_sessions(["c1"])

    assert report.failed == []
    assert report.proposal_evidence == 2
    assert _quoted(proposal_id) == ({("chat", "c2")}, 1)


def test_purging_a_transcript_takes_the_analyst_proposal_evidence_quoting_it(store):
    _write_transcript(store, OWNER, "sess-1.jsonl", "cc-session-1")
    _seed_file_rows(f"{OWNER}/sess-1.jsonl", "cc-session-1")
    proposal_id = _proposal_quoting(
        _evidence("analyst", "cc-session-1", OWNER), _evidence("chat", "cc-session-1", OTHER)
    )

    report = session_purge.purge_session_files([f"{OWNER}/sess-1.jsonl"])

    assert report.failed == []
    assert report.proposal_evidence == 1
    assert _quoted(proposal_id) == ({("chat", "cc-session-1")}, 1)


def test_without_an_owner_only_what_is_keyed_by_the_chat_id_is_purged(store):
    transcript = _write_transcript(store, OWNER, "chat-c1.jsonl", "c1")
    _seed_facet("chat", "c1")
    _seed_turn("chat-c1.jsonl", "t1", surface="web")

    session_purge.purge_chat_sessions(["c1"])

    assert transcript.exists()
    assert session_facets_repo().get("chat", "c1") is None
    assert usage_turns_repo().list_for_session_file("chat-c1.jsonl") == []


def test_purging_a_transcript_takes_its_derived_rows_and_leaves_the_chat_side(store):
    transcript = _write_transcript(store, OWNER, "sess-1.jsonl", "cc-session-1")
    _seed_file_rows(f"{OWNER}/sess-1.jsonl", "cc-session-1")
    _seed_turn(f"{OWNER}/sess-1.jsonl", "t1")
    _seed_facet("analyst", "cc-session-1")
    _seed_facet("chat", "cc-session-1")

    report = session_purge.purge_session_files([f"{OWNER}/sess-1.jsonl"])

    assert report.failed == []
    assert not transcript.exists()
    assert usage_repo().get_session_summary(f"{OWNER}/sess-1.jsonl") is None
    assert usage_turns_repo().list_for_session_file(f"{OWNER}/sess-1.jsonl") == []
    assert session_facets_repo().get("analyst", "cc-session-1") is None
    assert session_facets_repo().get("chat", "cc-session-1") is not None
    assert session_annotations_repo().get(f"{OWNER}/sess-1.jsonl") is None


def test_purging_a_user_leaves_nothing_of_theirs_and_everything_of_others(store, pg_engine_with_schema):
    users_repo().create(id=OTHER, email="bob@example.com", name="Bob")
    _write_transcript(store, OWNER, "chat-c1.jsonl", "c1", watermark=True)
    _write_transcript(store, OWNER, "sess-1.jsonl", "cc-1")
    (store / OWNER / "stray.tmp").write_text("partial upload")
    legacy = _write_transcript(store, "alice", "old.jsonl", "cc-old")
    others = _write_transcript(store, OTHER, "sess-9.jsonl", "cc-9")
    _seed_file_rows(f"{OWNER}/chat-c1.jsonl", "c1")
    _seed_file_rows(f"{OWNER}/sess-1.jsonl", "cc-1")
    _seed_file_rows("alice/old.jsonl", "cc-old", user_id=None)
    _seed_file_rows(f"{OTHER}/sess-9.jsonl", "cc-9", user_id=OTHER)
    _seed_file_rows(f"{OWNER}/vanished.jsonl", "cc-vanished")
    _seed_facet("analyst", "cc-1")
    _seed_facet("analyst", "cc-old")
    _seed_facet("analyst", "cc-vanished")
    _seed_facet("analyst", "cc-9")
    _seed_turn("chat-c1.jsonl", "t1", surface="web")
    _seed_turn(f"{OTHER}/sess-9.jsonl", "t9", user_id=OTHER)
    usage_repo().emit_server_event(event_type="stack.subscribe", user_id=OWNER, username="alice@example.com")
    _seed_run("own", session_id="c1")
    _seed_llm_usage("lu-builder", session_id=None)
    llm_calls_repo().insert_batch(
        [
            build_record(
                kind="completion",
                context=LlmCallContext(user_id=OWNER, workload="chat", turn_id="t1"),
                provider="anthropic",
                upstream="anthropic",
                model_requested="claude-sonnet-5",
                model_response=None,
                usage={"input_tokens": 7, "output_tokens": 1},
                latency_ms=100,
                status="success",
            ).to_row()
        ]
    )

    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_cap_refusals (id, user_id, cap_usd, spent_usd) "
                "VALUES ('r-owner', :owner, 5, 5.2), ('r-other', :other, 5, 5.2)"
            ),
            {"owner": OWNER, "other": OTHER},
        )

    from src.repositories.client_sessions_pg import Owner
    from src.session_telemetry.events import make_event

    for sid, owner in (("cc-tel-1", OWNER), ("cc-tel-9", OTHER)):
        client_sessions_repo().append(
            [make_event("claude_code", sid, "p:1", "prompt", NOW, content="hi")],
            source="telemetry",
            owner=Owner(owner, "token"),
            received_at=NOW,
        )

    from src.session_telemetry.ownership import ClientIdentity
    from src.repositories.client_sessions_pg import IdentityHint

    with client_sessions_repo().engine.begin() as conn:
        alice_identity, _ = client_sessions_repo().upsert_identity_in(
            conn, ClientIdentity("email", "alice@example.com"), NOW
        )
        hinted_identity, _ = client_sessions_repo().upsert_identity_in(
            conn,
            ClientIdentity("account", "acct-a"),
            NOW,
            hint=IdentityHint("alice@example.com", "alice@example.com", NOW),
        )

    agents_repo().record_scope_snapshot(
        id="snap-own", session_id="c1", agent_id="a1", effective_scope=json.dumps({"caller_user_id": OWNER})
    )
    agents_repo().record_scope_snapshot(
        id="snap-other", session_id="c9", agent_id="a1", effective_scope=json.dumps({"caller_user_id": OTHER})
    )

    from src.repositories import improvement_proposals_repo, memory_items_repo, memory_signals_repo

    promoted = (("mil_own", OWNER), ("mil_other", OTHER))
    with memory_items_repo().transaction() as conn:
        for link_id, user_id in promoted:
            memory_signals_repo().record_promotion(
                link_id=link_id,
                user_id=user_id,
                subject="report",
                statement=f"The report is sent on Mondays, says {user_id}.",
                pii_findings=[],
                agent_id=None,
                conn=conn,
            )
    improvement_proposals_repo().create(
        action="create",
        subject="report",
        payload={"title": "report", "statement": "The report is sent on Mondays.", "entities": [], "domain_ids": []},
        evidence=[
            {
                "evidence_kind": "promotion",
                "source": "promotion",
                "thread_id": f"promotion:{link_id}",
                "user_id": user_id,
                "statement": "The report is sent on Mondays.",
                "confirmed_by_user": True,
            }
            for link_id, user_id in promoted
        ],
    )

    report = session_purge.purge_user(OWNER, "alice@example.com", ["c1"])

    assert report.failed == []
    for user_id, left in ((OWNER, 0), (OTHER, 1)):
        assert (
            _count(pg_engine_with_schema, "memory_signals", "source = 'promotion' AND user_id = :u", u=user_id) == left
        )
        assert (
            _count(
                pg_engine_with_schema,
                "improvement_proposal_evidence",
                "evidence_kind = 'promotion' AND user_id = :u",
                u=user_id,
            )
            == left
        )
    assert report.client_sessions == 1
    assert report.agent_scope_snapshots == 1
    assert json.loads(agents_repo().list_scope_snapshots("c1")[0]["effective_scope"]) == {}
    assert json.loads(agents_repo().list_scope_snapshots("c9")[0]["effective_scope"]) == {"caller_user_id": OTHER}
    assert client_sessions_repo().find("claude_code", "cc-tel-1") is None
    assert client_sessions_repo().find("claude_code", "cc-tel-9") is not None
    assert client_sessions_repo().get_identity(alice_identity) is None
    hinted = client_sessions_repo().get_identity(hinted_identity)
    assert (hinted["hint_user_email"], hinted["hint_agnes_user"], hinted["hint_seen_at"]) == (None, None, None)
    assert not (store / OWNER).exists()
    assert not legacy.exists()
    assert others.exists()
    assert usage_repo().session_keys_for_user(OWNER, [OWNER, "alice"]) == []
    assert usage_repo().get_session_summary(f"{OTHER}/sess-9.jsonl") is not None
    assert _count(pg_engine_with_schema, "usage_events", "user_id = :u", u=OWNER) == 0
    assert _count(pg_engine_with_schema, "usage_events") == 1
    assert _count(pg_engine_with_schema, "usage_turns") == 1
    assert _count(pg_engine_with_schema, "session_facets") == 1
    assert _count(pg_engine_with_schema, "session_processor_state") == 1
    assert _count(pg_engine_with_schema, "session_annotations") == 1
    assert agent_runs_repo().get("own") is None
    assert _count(pg_engine_with_schema, "llm_usage", "user_id IS NULL AND input_tokens = 100") == 1
    assert _count(pg_engine_with_schema, "llm_calls", "user_id IS NULL AND input_tokens = 7") == 1
    assert report.cap_refusals == 1
    assert _count(pg_engine_with_schema, "chat_cap_refusals", "user_id = :u", u=OTHER) == 1
    assert _count(pg_engine_with_schema, "chat_cap_refusals") == 1


def test_a_legacy_directory_another_account_still_resolves_to_is_left_alone(store):
    users_repo().create(id="u-namesake", email="alice@other.example.com", name="Other Alice")
    unattributed = _write_transcript(store, "alice", "old.jsonl", "cc-old")
    attributed_to_the_purged_account = _write_transcript(store, "alice", "recent.jsonl", "cc-recent")
    _seed_file_rows("alice/old.jsonl", "cc-old", user_id=None)
    _seed_file_rows("alice/recent.jsonl", "cc-recent", user_id=OWNER)

    report = session_purge.purge_user(OWNER, "alice@example.com", [])

    assert unattributed.exists()
    assert attributed_to_the_purged_account.exists()
    assert report.transcript_files == 0
    assert report.skipped_shared_dirs == ["alice"]
    assert usage_repo().get_session_summary("alice/old.jsonl") is not None
    assert usage_repo().get_session_summary("alice/recent.jsonl") is None


def test_a_legacy_directory_is_left_alone_while_the_account_itself_still_resolves_to_it(store):
    users_repo().create(id=OWNER, email="alice@example.com", name="Alice")
    legacy = _write_transcript(store, "alice", "old.jsonl", "cc-old")

    report = session_purge.purge_user(OWNER, "alice@example.com", [])

    assert legacy.exists()
    assert report.skipped_shared_dirs == ["alice"]


def test_a_session_id_another_transcript_still_uses_keeps_its_analysis(store):
    first = _write_transcript(store, OWNER, "part-1.jsonl", "cc-resumed")
    _write_transcript(store, OWNER, "part-2.jsonl", "cc-resumed")
    _seed_file_rows(f"{OWNER}/part-1.jsonl", "cc-resumed")
    _seed_file_rows(f"{OWNER}/part-2.jsonl", "cc-resumed")
    _seed_facet("analyst", "cc-resumed")

    session_purge.purge_session_files([f"{OWNER}/part-1.jsonl"])

    assert not first.exists()
    assert session_facets_repo().get("analyst", "cc-resumed") is not None

    session_purge.purge_session_files([f"{OWNER}/part-2.jsonl"])

    assert session_facets_repo().get("analyst", "cc-resumed") is None


def test_a_transcript_naming_someone_elses_session_id_cannot_delete_their_analysis(store):
    _write_transcript(store, OTHER, "victim.jsonl", "cc-victim")
    _seed_file_rows(f"{OTHER}/victim.jsonl", "cc-victim", user_id=OTHER)
    _seed_facet("analyst", "cc-victim")
    planted = _write_transcript(store, OWNER, "chat-c1.jsonl", "cc-victim")

    session_purge.purge_chat_sessions(["c1"], owner_user_id=OWNER)

    assert not planted.exists()
    assert session_facets_repo().get("analyst", "cc-victim") is not None


def test_an_uploaded_transcript_named_like_a_chat_takes_its_analysis_with_it(store):
    upload = _write_transcript(store, OWNER, "chat-quarterly-review.jsonl", "cc-review")
    _seed_file_rows(f"{OWNER}/chat-quarterly-review.jsonl", "cc-review")
    _seed_facet("analyst", "cc-review")

    session_purge.purge_session_files([f"{OWNER}/chat-quarterly-review.jsonl"])

    assert not upload.exists()
    assert session_facets_repo().get("analyst", "cc-review") is None


def test_deleting_a_chat_never_selects_analysis_by_what_its_transcript_says_inside(store):
    _seed_facet("analyst", "cc-victim-without-summary")
    planted = _write_transcript(store, OWNER, "chat-c1.jsonl", "cc-victim-without-summary")

    session_purge.purge_chat_sessions(["c1"], owner_user_id=OWNER)

    assert not planted.exists()
    assert session_facets_repo().get("analyst", "cc-victim-without-summary") is not None


def test_deleting_more_threads_than_one_statement_can_bind(store):
    _seed_facet("analyst", "t-7")
    keys = [("analyst", f"t-{n}") for n in range(40_000)]

    assert session_facets_repo().delete_threads(keys) == 1


def test_a_purged_account_is_not_left_as_the_acknowledger_of_someone_elses_run(store, pg_engine_with_schema):
    _seed_run("others-run", session_id="c9", owner=OTHER)
    with pg_engine_with_schema.begin() as conn:
        conn.execute(
            sa.text("UPDATE agent_runs SET acknowledged_at = :now, acknowledged_by = :u WHERE id = 'others-run'"),
            {"now": NOW, "u": OWNER},
        )

    agent_runs_repo().purge_user(OWNER)

    run = agent_runs_repo().get("others-run")
    assert run["acknowledged_by"] is None
    assert run["prompt"] == "Summarise the pipeline for ACME"


def test_expired_transcripts_go_with_their_rows_and_fresh_ones_stay(store):
    expired = _write_transcript(store, OWNER, "sess-old.jsonl", "cc-old")
    expired_chat = _write_transcript(store, OWNER, "chat-c1.jsonl", "c1", watermark=True)
    fresh = _write_transcript(store, OWNER, "sess-new.jsonl", "cc-new")
    long_ago = (NOW - timedelta(days=40)).timestamp()
    for path in (expired, expired_chat):
        os.utime(path, (long_ago, long_ago))
    recent = (NOW - timedelta(days=2)).timestamp()
    os.utime(fresh, (recent, recent))
    _seed_file_rows(f"{OWNER}/sess-old.jsonl", "cc-old")
    _seed_file_rows(f"{OWNER}/chat-c1.jsonl", "c1")
    _seed_file_rows(f"{OWNER}/sess-new.jsonl", "cc-new")
    _seed_facet("analyst", "cc-old")
    _seed_facet("chat", "c1")
    _seed_turn("chat-c1.jsonl", "t-chat", surface="web")

    report = session_purge.purge_expired_transcripts(30, now=NOW)

    assert report.transcript_files == 3
    assert not expired.exists()
    assert not expired_chat.exists()
    assert not expired_chat.with_name("chat-c1.jsonl.watermark").exists()
    assert fresh.exists()
    assert usage_repo().get_session_summary(f"{OWNER}/sess-old.jsonl") is None
    assert usage_repo().get_session_summary(f"{OWNER}/sess-new.jsonl") is not None
    assert session_facets_repo().get("analyst", "cc-old") is None
    assert session_facets_repo().get("chat", "c1") is not None
    assert len(usage_turns_repo().list_for_session_file("chat-c1.jsonl")) == 1


def test_retention_off_touches_nothing(store):
    old = _write_transcript(store, OWNER, "sess-old.jsonl", "cc-old")
    long_ago = (NOW - timedelta(days=4000)).timestamp()
    os.utime(old, (long_ago, long_ago))

    report = session_purge.purge_expired_transcripts(0, now=NOW)

    assert report.transcript_files == 0
    assert old.exists()
