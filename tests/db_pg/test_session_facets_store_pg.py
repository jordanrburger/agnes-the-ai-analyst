from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from src.session_telemetry.ingest import ingest
from tests.session_telemetry_fixtures import batches, claude_prompt_batch, transcript_lines

pytestmark = pytest.mark.integration

PERSON = {"id": "u-anna", "email": "anna@example.com", "kind": "human"}

_REPLY = {
    "task_summary": "The user ran a short scripted check.",
    "task_label": "Run a scripted check",
    "task_category": "troubleshooting",
    "outcome_type": "explanation",
    "task_succeeded": True,
    "failure_type": "",
    "failure_detail": "",
    "improvement_suggestion": "",
    "conversation_completed": True,
    "user_acknowledgment": False,
    "follow_up_question": False,
    "task_completed": True,
    "estimated_satisfaction": 4,
    "user_sentiment": "neutral",
    "task_success_confidence": 0.8,
    "explicit_feedback": "",
}


class _Extractor:
    _model = "scripted-test-model"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.prompts.append(prompt)
        return dict(_REPLY)


@pytest.fixture
def store(pg_engine_with_schema, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SESSION_DATA_DIR", str(tmp_path / "user_sessions"))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", pg_engine_with_schema.url.render_as_string(hide_password=False))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import users_repo

    users_repo().create("u-anna", "anna@example.com", "Anna")
    yield pg_engine_with_schema
    db_pg.dispose()


def _store_session(engine, payloads) -> str:
    from src.session_telemetry.projection import project_session

    with engine.connect() as conn:
        before = set(conn.execute(sa.text("select id from client_sessions")).scalars())
    for signal, body in payloads:
        ingest(signal, body, token_user=PERSON, token_id="tok")
    with engine.connect() as conn:
        (sid,) = set(conn.execute(sa.text("select id from client_sessions")).scalars()) - before
    project_session(sid)
    return sid


def _settle(engine) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text("update client_sessions set last_received_at = now() - interval '2 hours'"))


def _processor(extractor):
    from services.session_processors.facets import FacetsProcessor
    from src.repositories import session_facets_repo

    return FacetsProcessor(extractor=extractor, model="scripted-test-model", repo_factory=session_facets_repo)


def _write_file(tmp_path, name: str, turns: list[dict]) -> None:
    directory = tmp_path / "user_sessions" / "u-anna"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text("\n".join(json.dumps(t) for t in turns), encoding="utf-8")


def _analyst_rows():
    from src.repositories import session_facets_repo

    return session_facets_repo().list_facets(source="analyst", category=None, succeeded=None, limit=50, offset=0)


def test_a_telemetry_session_is_analysed_from_the_store_and_its_uploaded_file_is_not(store, tmp_path):
    from services.session_processors.facets_store import run_facets_tick
    from services.session_processors.telemetry_merge import hand_off_to_store
    from src.repositories import client_sessions_repo

    sid = _store_session(store, batches("claude_rich"))
    _settle(store)
    client_session_id = client_sessions_repo().get(sid)["client_session_id"]
    extractor = _Extractor()
    processor = _processor(extractor)

    first = run_facets_tick(None, processor, max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")

    [row] = _analyst_rows()
    assert row["thread_id"] == client_session_id
    assert first["store"]["processed"] == 1 and len(extractor.prompts) == 1
    assert "PINEAPPLE" in extractor.prompts[0] or "note.txt" in extractor.prompts[0]

    name = f"{client_session_id}.jsonl"
    turns = transcript_lines("claude_rich")
    _write_file(tmp_path, name, turns)
    assert hand_off_to_store(f"u-anna/{name}", name, "u-anna", turns) > 0
    _settle(store)
    second = run_facets_tick(None, processor, max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")

    assert second["store"]["processed"] == 1
    assert second["processed"] - second["store"]["processed"] == 0
    assert len(extractor.prompts) == 2
    assert len(_analyst_rows()) == 1

    third = run_facets_tick(None, processor, max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")
    assert third["processed"] == 0 and len(extractor.prompts) == 2


def test_an_active_telemetry_session_waits_until_it_goes_quiet(store, tmp_path):
    from services.session_processors.facets_store import run_facets_tick

    _store_session(store, [("logs", claude_prompt_batch("active-1", "count the orders placed yesterday"))])
    extractor = _Extractor()
    processor = _processor(extractor)

    assert (
        run_facets_tick(None, processor, max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")["store"][
            "scanned"
        ]
        == 0
    )
    assert extractor.prompts == []

    _settle(store)
    assert (
        run_facets_tick(None, processor, max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")["store"][
            "processed"
        ]
        == 1
    )


def test_a_new_revision_that_renders_the_same_text_makes_no_call(store, tmp_path):
    from services.session_processors.facets_store import run_facets_tick
    from src.session_telemetry.projection import project_session

    sid = _store_session(store, [("logs", claude_prompt_batch("same-1", "count the orders placed yesterday"))])
    _settle(store)
    extractor = _Extractor()
    processor = _processor(extractor)

    def tick():
        return run_facets_tick(None, processor, max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")

    assert tick()["store"]["processed"] == 1

    with store.begin() as conn:
        conn.execute(sa.text("update client_sessions set revision = revision + 1 where id = :i"), {"i": sid})
    unchanged = tick()["store"]

    assert (unchanged["scanned"], unchanged["processed"], unchanged["skipped"]) == (1, 0, 1)
    assert len(extractor.prompts) == 1
    assert tick()["store"]["scanned"] == 0

    [before] = _analyst_rows()
    with store.begin() as conn:
        conn.execute(
            sa.text(
                "update client_session_events set occurred_at = occurred_at + interval '1 minute' where session_id = :i"
            ),
            {"i": sid},
        )
        conn.execute(sa.text("update client_sessions set revision = revision + 1 where id = :i"), {"i": sid})

    assert tick()["store"]["processed"] == 0
    [after] = _analyst_rows()
    assert len(extractor.prompts) == 1
    assert after["conversation_end"] > before["conversation_end"]

    later = {"prompt.id": "same-1-p2", "event.timestamp": "2026-10-04T08:05:00Z"}
    ingest(
        "logs", claude_prompt_batch("same-1", "now count the refunds", attrs=later), token_user=PERSON, token_id="tok"
    )
    project_session(sid)
    _settle(store)

    assert tick()["store"]["processed"] == 1
    assert len(extractor.prompts) == 2 and "now count the refunds" in extractor.prompts[1]

    with store.begin() as conn:
        conn.execute(
            sa.text("update client_sessions set owner_source = 'client', revision = revision + 1 where id = :i"),
            {"i": sid},
        )

    assert tick()["store"]["processed"] == 1
    assert len(extractor.prompts) == 3

    extractor._model = "another-scripted-model"
    with store.begin() as conn:
        conn.execute(sa.text("update client_sessions set revision = revision + 1 where id = :i"), {"i": sid})

    assert tick()["store"]["processed"] == 1
    assert len(extractor.prompts) == 4


def test_the_backlog_counts_what_the_next_pass_would_analyse_and_empties_after_it(store, tmp_path):
    from services.session_processors.facets_store import run_facets_tick, store_backlog

    for n in range(3):
        _store_session(store, [("logs", claude_prompt_batch(f"wait-{n}", f"total the refunds for week {n}"))])
    ages = {0: "3 hours", 1: "2 hours"}
    with store.begin() as conn:
        ids = list(conn.execute(sa.text("select id from client_sessions order by id")).scalars())
        for index, age in ages.items():
            conn.execute(
                sa.text("update client_sessions set last_received_at = now() - cast(:age as interval) where id = :i"),
                {"age": age, "i": ids[index]},
            )
        oldest = conn.execute(
            sa.text("select last_received_at from client_sessions where id = :i"), {"i": ids[0]}
        ).scalar()

    assert store_backlog(knowledge_signals=False) == {"count": 2, "oldest": oldest}

    run_facets_tick(
        None, _processor(_Extractor()), max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions"
    )

    assert store_backlog(knowledge_signals=False) == {"count": 0, "oldest": None}


@pytest.mark.parametrize(("store_sessions", "files"), [(3, 1), (1, 3)])
def test_a_backlog_in_one_source_leaves_the_other_its_share_of_the_cap(store, tmp_path, store_sessions, files):
    from services.session_processors.facets_store import run_facets_tick

    for n in range(store_sessions):
        _store_session(store, [("logs", claude_prompt_batch(f"tel-{n}", f"summarise revenue for region {n}"))])
    _settle(store)
    for n in range(files):
        turns = [
            {
                "type": "user",
                "sessionId": f"file-{n}",
                "timestamp": "2026-10-04T08:00:00Z",
                "message": {"role": "user", "content": f"list the open invoices for customer {n}"},
            }
        ]
        _write_file(tmp_path, f"file-{n}.jsonl", turns)

    stats = run_facets_tick(
        None, _processor(_Extractor()), max_sessions_per_run=2, session_data_dir=tmp_path / "user_sessions"
    )

    assert stats["store"]["processed"] == 1
    assert stats["processed"] - stats["store"]["processed"] == 1
    assert stats["capped"] == store_sessions + files - 2


def test_a_forged_upload_cannot_purge_the_facets_of_someone_elses_telemetry_session(store, tmp_path):
    from services.session_processors.facets_store import run_facets_tick
    from src.repositories import client_sessions_repo, users_repo
    from src.session_purge import purge_session_files

    sid = _store_session(store, [("logs", claude_prompt_batch("anna-1", "explain how churn is calculated here"))])
    _settle(store)
    run_facets_tick(
        None, _processor(_Extractor()), max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions"
    )
    thread_id = client_sessions_repo().get(sid)["client_session_id"]
    assert [row["thread_id"] for row in _analyst_rows()] == [thread_id]
    with store.begin() as conn:
        conn.execute(sa.text("delete from usage_session_summary"))

    users_repo().create("u-mallory", "mallory@example.com", "Mallory")
    forged = tmp_path / "user_sessions" / "u-mallory"
    forged.mkdir(parents=True)
    line = {
        "type": "user",
        "sessionId": thread_id,
        "timestamp": "2026-10-04T08:00:00Z",
        "message": {"role": "user", "content": "x"},
    }
    (forged / "forged.jsonl").write_text(json.dumps(line), encoding="utf-8")

    purge_session_files(["u-mallory/forged.jsonl"])

    assert [row["thread_id"] for row in _analyst_rows()] == [thread_id]


_FACETS_WITH_A_SIGNAL = {
    **_REPLY,
    "knowledge_signals": [{"kind": "user_corrected", "subject": "definition of bench", "turn_ids": [1]}],
}
_SIGNAL = {
    "statement": "Bench means the is_bench flag in the staffing assignments table.",
    "evidence_quote": "bench is the is_bench flag",
    "audience_hint": "org-wide",
    "entities": ["is_bench"],
}


class _SignalExtractor:
    _model = "scripted-test-model"

    def __init__(self) -> None:
        self.calls = 0

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        self.calls += 1
        return dict(_FACETS_WITH_A_SIGNAL if schema_name == "conversation_facets" else _SIGNAL)


def _analyse_with_signals(tmp_path, monkeypatch) -> _SignalExtractor:
    from services.session_processors.facets import FacetsProcessor
    from services.session_processors.facets_store import run_facets_tick
    from src.repositories import session_facets_repo

    monkeypatch.setattr(
        "src.corporate_memory.capture.get_memory_config", lambda: {"enabled": True, "approval_policy": "review"}
    )
    extractor = _SignalExtractor()
    processor = FacetsProcessor(
        extractor=extractor, model="scripted-test-model", repo_factory=session_facets_repo, knowledge_signals=True
    )
    run_facets_tick(None, processor, max_sessions_per_run=20, session_data_dir=tmp_path / "user_sessions")
    return extractor


def _session_id_of(fixture: str) -> str:
    return next(
        line.get("sessionId") or line["payload"]["id"]
        for line in transcript_lines(fixture)
        if "sessionId" in line or line.get("type") == "session_meta"
    )


def _mark_private(session_id: str):
    from src.repositories import client_sessions_repo
    from src.session_purge import purge_session_analysis

    mark = client_sessions_repo().mark_private(session_id, "u-anna")
    purge_session_analysis([session_id, *mark.legacy_keys])


def _what_the_server_holds(engine, session_id: str) -> dict:
    with engine.connect() as conn:
        return {
            "content": conn.execute(
                sa.text(
                    "select count(*) from client_session_events e join client_sessions s on s.id = e.session_id "
                    "where s.client_session_id = :s and coalesce(e.content, '') <> '' "
                    "and coalesce(e.tool_name, '') not in ('Skill', 'Agent')"
                ),
                {"s": session_id},
            ).scalar(),
            "raw_batches": conn.execute(sa.text("select count(*) from telemetry_batches")).scalar(),
            "facets": conn.execute(sa.text("select count(*) from session_facets")).scalar(),
            "signals": conn.execute(sa.text("select count(*) from memory_signals")).scalar(),
            "usage_tokens": conn.execute(
                sa.text("select coalesce(sum(input_tokens + output_tokens), 0) from usage_session_summary")
            ).scalar(),
        }


@pytest.mark.parametrize("fixture", ["claude_rich", "codex_basic"])
def test_a_session_marked_as_it_starts_keeps_its_usage_and_nothing_else(store, tmp_path, monkeypatch, fixture):
    session_id = _session_id_of(fixture)
    _mark_private(session_id)
    _store_session(store, batches(fixture))
    _settle(store)

    extractor = _analyse_with_signals(tmp_path, monkeypatch)

    held = _what_the_server_holds(store, session_id)
    assert extractor.calls == 0
    assert held["content"] == 0 and held["raw_batches"] == 0 and held["facets"] == 0 and held["signals"] == 0
    assert held["usage_tokens"] > 0


def test_content_sent_before_the_mark_is_erased_by_it(store, tmp_path, monkeypatch):
    sid = _store_session(store, batches("claude_rich"))
    from src.repositories import client_sessions_repo

    session_id = client_sessions_repo().get(sid)["client_session_id"]
    assert _what_the_server_holds(store, session_id)["content"] > 0

    _mark_private(session_id)
    _settle(store)
    extractor = _analyse_with_signals(tmp_path, monkeypatch)

    held = _what_the_server_holds(store, session_id)
    assert extractor.calls == 0
    assert held["content"] == 0 and held["facets"] == 0 and held["signals"] == 0
    assert held["usage_tokens"] > 0


def test_a_slash_command_in_a_marked_session_costs_no_analysis_call(store, tmp_path, monkeypatch):
    session_id = _session_id_of("claude_slash")
    _mark_private(session_id)
    _store_session(store, batches("claude_slash"))
    _settle(store)

    extractor = _analyse_with_signals(tmp_path, monkeypatch)

    held = _what_the_server_holds(store, session_id)
    assert extractor.calls == 0
    assert held["facets"] == 0 and held["signals"] == 0


def _correction(session_id: str) -> list[tuple[str, bytes]]:
    return [
        ("logs", claude_prompt_batch(session_id, "how many on bench?", attrs={"prompt.id": f"{session_id}-1"})),
        (
            "logs",
            claude_prompt_batch(
                session_id,
                "No - bench is the is_bench flag.",
                attrs={"prompt.id": f"{session_id}-2", "event.timestamp": "2026-10-04T08:05:00Z"},
            ),
        ),
    ]


def test_the_same_correction_becomes_a_memory_signal_only_outside_a_marked_session(store, tmp_path, monkeypatch):
    _mark_private("sess-export-off")
    _store_session(store, _correction("sess-export-off"))
    _store_session(store, _correction("sess-export-on"))
    _settle(store)

    _analyse_with_signals(tmp_path, monkeypatch)

    with store.connect() as conn:
        threads = conn.execute(sa.text("select thread_id from memory_signals")).scalars().all()
    assert threads == ["sess-export-on"]


def test_switched_off_telemetry_sessions_cost_nothing_and_a_private_file_stays_unread(store, tmp_path):
    from app.instance_config import reset_cache
    from services.session_processors.facets_store import run_facets_tick, store_backlog
    from services.session_processors.telemetry_merge import hand_off_to_store
    from src.repositories import client_sessions_repo

    def merged(session_id: str, text: str) -> None:
        _store_session(store, [("logs", claude_prompt_batch(session_id, text, attrs={"prompt.id": session_id}))])
        turn = {
            "type": "user",
            "promptId": session_id,
            "sessionId": session_id,
            "timestamp": "2026-10-04T08:00:00Z",
            "message": {"role": "user", "content": text},
        }
        _write_file(tmp_path, f"{session_id}.jsonl", [turn])
        assert hand_off_to_store(f"u-anna/{session_id}.jsonl", f"{session_id}.jsonl", "u-anna", [turn]) > 0

    def switch(on: bool) -> None:
        (tmp_path / "state").mkdir(exist_ok=True)
        (tmp_path / "state" / "instance.yaml").write_text(
            f"session_analysis:\n  telemetry_sessions_enabled: {str(on).lower()}\n", encoding="utf-8"
        )

    _store_session(store, [("logs", claude_prompt_batch("telemetry-only", "TELEMETRY-ONLY count the orders"))])
    merged("merged", "MERGED list the invoices")
    merged("marked", "PRIVATE-WORDS show the salaries")
    assert client_sessions_repo().mark_private("marked", "u-anna") is not None
    _write_file(
        tmp_path,
        "uploaded.jsonl",
        [
            {
                "type": "user",
                "sessionId": "uploaded",
                "timestamp": "2026-10-04T08:00:00Z",
                "message": {"role": "user", "content": "UPLOADED list the customers"},
            }
        ],
    )
    _settle(store)
    extractor = _Extractor()
    processor = _processor(extractor)

    def tick() -> None:
        run_facets_tick(None, processor, max_sessions_per_run=20, session_data_dir=tmp_path / "user_sessions")

    reset_cache()
    try:
        switch(False)
        assert store_backlog(knowledge_signals=False)["count"] == 1
        tick()
        tick()
        assert store_backlog(knowledge_signals=False)["count"] == 0
        assert len(extractor.prompts) == 2
        assert {"MERGED", "UPLOADED"} == {
            word for word in ("MERGED", "UPLOADED") for p in extractor.prompts if word in p
        }
        assert sorted(row["thread_id"] for row in _analyst_rows()) == ["merged", "uploaded"]

        switch(True)
        assert store_backlog(knowledge_signals=False)["count"] == 1
        tick()
        tick()
        assert store_backlog(knowledge_signals=False)["count"] == 0
    finally:
        reset_cache()

    assert len(extractor.prompts) == 3
    assert "TELEMETRY-ONLY" in extractor.prompts[2]
    assert not any("PRIVATE-WORDS" in prompt for prompt in extractor.prompts)
    assert "telemetry-only" in {row["thread_id"] for row in _analyst_rows()}


def test_switched_off_a_merged_file_with_an_earlier_turn_is_read_though_the_end_did_not_move(store, tmp_path):
    from app.instance_config import reset_cache
    from services.session_processors.facets_store import run_facets_tick
    from services.session_processors.telemetry_merge import hand_off_to_store

    def turn(timestamp: str, text: str) -> dict:
        return {
            "type": "user",
            "sessionId": "resumed",
            "timestamp": timestamp,
            "message": {"role": "user", "content": text},
        }

    extractor = _Extractor()
    processor = _processor(extractor)

    def tick() -> None:
        run_facets_tick(None, processor, max_sessions_per_run=20, session_data_dir=tmp_path / "user_sessions")

    attrs = {"prompt.id": "last", "event.timestamp": "2026-10-04T09:00:00Z"}
    _store_session(store, [("logs", claude_prompt_batch("resumed", "LAST-TURN", attrs=attrs))])
    _settle(store)
    tick()
    turns = [turn("2026-10-04T08:00:00Z", "EARLIER-TURN"), turn("2026-10-04T09:00:00Z", "LAST-TURN")]
    _write_file(tmp_path, "resumed.jsonl", turns)
    assert hand_off_to_store("u-anna/resumed.jsonl", "resumed.jsonl", "u-anna", turns) > 0
    _settle(store)

    reset_cache()
    try:
        (tmp_path / "state").mkdir()
        (tmp_path / "state" / "instance.yaml").write_text(
            "session_analysis:\n  telemetry_sessions_enabled: false\n", encoding="utf-8"
        )
        tick()
        tick()
    finally:
        reset_cache()

    assert len(extractor.prompts) == 2
    assert "EARLIER-TURN" in extractor.prompts[1]


_INVENTED_JWT = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJpbnZlbnRlZCJ9.c2lnbmF0dXJlLWludmVudGVk"


def test_a_token_in_telemetry_content_is_scrubbed_before_it_is_stored_or_analysed(store, tmp_path):
    from services.session_processors.facets_store import run_facets_tick
    from src.session_telemetry.claude_code import events_from_spans
    from src.session_telemetry.otlp import Span

    _store_session(store, [("logs", claude_prompt_batch("sess-secret", f"please use token {_INVENTED_JWT} now"))])
    _settle(store)
    extractor = _Extractor()
    run_facets_tick(None, _processor(extractor), max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")
    with store.connect() as conn:
        stored = (
            conn.execute(sa.text("select coalesce(content, '') || attrs::text from client_session_events"))
            .scalars()
            .all()
        )
    call, _ = events_from_spans(
        [
            Span(
                service="claude-code",
                resource={},
                name="claude_code.tool",
                attrs={"session.id": "s1", "tool_use_id": "t1", "full_command": f"curl -H 'Bearer {_INVENTED_JWT}'"},
                start_ns=1_000_000_000,
                end_ns=2_000_000_000,
                events=(),
            )
        ]
    )

    assert len(extractor.prompts) == 1 and _INVENTED_JWT not in extractor.prompts[0]
    assert "[REDACTED-JWT]" in extractor.prompts[0]
    assert stored and not any(_INVENTED_JWT in row for row in stored)
    assert call.attrs["command"] == "curl -H 'Bearer [REDACTED-JWT]'"


def _analysis_of(engine, session_id: str) -> dict:
    tables = ("session_facets", "memory_signals", "memory_signal_captures")
    with engine.connect() as conn:
        return {
            table: conn.execute(
                sa.text(f"select count(*) from {table} where thread_id = :s"), {"s": session_id}
            ).scalar()
            for table in tables
        }


_NONE = {"session_facets": 0, "memory_signals": 0, "memory_signal_captures": 0}


def test_retention_takes_a_telemetry_sessions_analysis_with_it(store, tmp_path, monkeypatch):
    from src.audit_retention import prune_trail

    _store_session(store, _correction("sess-old"))
    _store_session(store, _correction("sess-recent"))
    _settle(store)
    _analyse_with_signals(tmp_path, monkeypatch)
    assert _analysis_of(store, "sess-old")["memory_signals"] == 1
    with store.begin() as conn:
        conn.execute(
            sa.text(
                "update client_sessions set last_received_at = now() - interval '400 days' "
                "where client_session_id = 'sess-old'"
            )
        )

    result = prune_trail("client_sessions", retention_days=90)

    assert result["pruned"] == 1 and "failed" not in result
    assert _analysis_of(store, "sess-old") == _NONE
    assert _analysis_of(store, "sess-recent") == {
        **_NONE,
        "session_facets": 1,
        "memory_signals": 1,
        "memory_signal_captures": 1,
    }


def test_account_purge_takes_only_the_purged_persons_telemetry_analysis(store, tmp_path, monkeypatch):
    from src.repositories import users_repo
    from src.session_purge import purge_user

    users_repo().create("u-mal", "mal@example.com", "Mal")
    _store_session(store, _correction("sess-anna"))
    _store_session(store, _correction("sess-anna-held"))
    for signal, body in _correction("sess-mal"):
        ingest(signal, body, token_user={"id": "u-mal", "email": "mal@example.com", "kind": "human"}, token_id="t")
    with store.connect() as conn:
        mal = conn.execute(sa.text("select id from client_sessions where client_session_id = 'sess-mal'")).scalar()
    from src.session_telemetry.projection import project_session

    project_session(mal)
    _settle(store)
    _analyse_with_signals(tmp_path, monkeypatch)
    held = tmp_path / "user_sessions" / "u-mal"
    held.mkdir(parents=True)
    (held / "sess-anna-held.jsonl").write_text("{}", encoding="utf-8")

    report = purge_user("u-anna", "anna@example.com", [])

    assert not report.failed
    assert _analysis_of(store, "sess-anna") == _NONE
    assert _analysis_of(store, "sess-anna-held")["session_facets"] == 1
    assert _analysis_of(store, "sess-mal") == {
        **_NONE,
        "session_facets": 1,
        "memory_signals": 1,
        "memory_signal_captures": 1,
    }
    assert report.facets == 1


def test_the_retention_tick_sweeps_analysis_whose_source_is_already_gone(store, tmp_path, monkeypatch):
    from src.audit_retention import prune_trail

    for session_id in ("sess-orphan", "sess-fresh-orphan", "sess-file", "sess-named-apart", "sess-live"):
        _store_session(store, _correction(session_id))
    _settle(store)
    _analyse_with_signals(tmp_path, monkeypatch)
    _write_file(tmp_path, "sess-file.jsonl", [{"type": "user", "sessionId": "sess-file"}])
    _write_file(tmp_path, "uploaded.jsonl", [{"type": "user", "sessionId": "sess-named-apart"}])
    with store.begin() as conn:
        gone = ["sess-orphan", "sess-fresh-orphan", "sess-file", "sess-named-apart"]
        conn.execute(
            sa.text(
                "delete from usage_session_summary where session_file in "
                "(select legacy_key from client_sessions where client_session_id = any(:g))"
            ),
            {"g": gone},
        )
        conn.execute(sa.text("delete from client_sessions where client_session_id = any(:g)"), {"g": gone})
        aged = ["sess-orphan", "sess-file", "sess-named-apart", "sess-live"]
        conn.execute(
            sa.text("update session_facets set extracted_at = now() - interval '30 days' where thread_id = any(:a)"),
            {"a": aged},
        )
        conn.execute(
            sa.text("update memory_signals set created_at = now() - interval '30 days' where thread_id = any(:a)"),
            {"a": aged},
        )
        conn.execute(
            sa.text(
                "update memory_signal_captures set updated_at = now() - interval '30 days' where thread_id = any(:a)"
            ),
            {"a": aged},
        )

    first = prune_trail("session_analysis_orphans", retention_days=7)
    again = prune_trail("session_analysis_orphans", retention_days=7)

    assert first == {"pruned": 1, "skipped": False} and again == {"pruned": 0, "skipped": False}
    assert _analysis_of(store, "sess-orphan") == _NONE
    for kept in ("sess-fresh-orphan", "sess-file", "sess-named-apart", "sess-live"):
        assert _analysis_of(store, kept)["session_facets"] == 1


def test_the_sweep_deletes_nothing_while_recorded_transcripts_cannot_be_read(store, tmp_path, monkeypatch):
    from src.audit_retention import prune_trail

    def orphan(session_id: str) -> None:
        _store_session(store, _correction(session_id))
        _settle(store)
        _analyse_with_signals(tmp_path, monkeypatch)
        with store.begin() as conn:
            conn.execute(sa.text("delete from usage_session_summary where session_file like 'telemetry/%'"))
            conn.execute(sa.text("delete from client_sessions"))
            conn.execute(sa.text("update session_facets set extracted_at = now() - interval '30 days'"))
            conn.execute(sa.text("update memory_signals set created_at = now() - interval '30 days'"))
            conn.execute(sa.text("update memory_signal_captures set updated_at = now() - interval '30 days'"))

    orphan("sess-telemetry-only")
    with store.begin() as conn:
        conn.execute(
            sa.text(
                "insert into session_processor_state (processor_name, session_file, username, processed_at) "
                "values ('usage_rollup', '__rollup__', 'system', now())"
            )
        )
    assert not (tmp_path / "user_sessions").exists()
    telemetry_only = prune_trail("session_analysis_orphans", retention_days=7)

    orphan("sess-unseen")
    with store.begin() as conn:
        conn.execute(
            sa.text(
                "insert into session_processor_state (processor_name, session_file, username, processed_at) "
                "values ('facets', 'uploaded.jsonl', 'anna@example.com', now())"
            )
        )
    blind = prune_trail("session_analysis_orphans", retention_days=7)
    kept = _analysis_of(store, "sess-unseen")
    _write_file(tmp_path, "uploaded.jsonl", [{"type": "user", "sessionId": "sess-uploaded"}])
    seeing = prune_trail("session_analysis_orphans", retention_days=7)

    assert telemetry_only == {"pruned": 1, "skipped": False}
    assert blind == {"pruned": 0, "failed": ["transcript_files"], "skipped": False}
    assert kept["session_facets"] == 1 and kept["memory_signals"] == 1
    assert seeing == {"pruned": 1, "skipped": False}
    assert _analysis_of(store, "sess-unseen") == _NONE


def test_a_session_sent_with_prompt_logging_off_costs_no_analysis_call(store, tmp_path):
    from services.session_processors.facets_store import run_facets_tick

    _store_session(store, [("logs", claude_prompt_batch("sess-claude-off", "<REDACTED>"))])
    _store_session(store, [("logs", claude_prompt_batch("sess-codex-off", "[REDACTED]"))])
    _store_session(
        store, [("logs", claude_prompt_batch("sess-command-off", "<REDACTED>", attrs={"command_name": "review"}))]
    )
    _settle(store)
    extractor = _Extractor()

    run_facets_tick(None, _processor(extractor), max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")

    assert extractor.prompts == []
    assert _analyst_rows() == []


def test_a_session_claimed_by_the_clients_email_gets_facets_but_feeds_no_memory(store, tmp_path, monkeypatch):
    _store_session(store, _correction("sess-claimed"))
    _store_session(store, _correction("sess-verified"))
    with store.begin() as conn:
        conn.execute(
            sa.text("update client_sessions set owner_source = 'client' where client_session_id = 'sess-claimed'")
        )
    _settle(store)

    _analyse_with_signals(tmp_path, monkeypatch)

    with store.connect() as conn:
        signals = conn.execute(sa.text("select thread_id from memory_signals")).scalars().all()
        captured = conn.execute(sa.text("select thread_id from memory_signal_captures")).scalars().all()
    assert sorted(row["thread_id"] for row in _analyst_rows()) == ["sess-claimed", "sess-verified"]
    assert signals == ["sess-verified"] and captured == ["sess-verified"]
    from app.api.admin_session_analysis import _feeds_memory

    assert not _feeds_memory("sess-claimed") and _feeds_memory("sess-verified")

    with store.begin() as conn:
        conn.execute(
            sa.text(
                "update client_sessions set owner_source = 'token', revision = revision + 1 "
                "where client_session_id = 'sess-claimed'"
            )
        )
    _analyse_with_signals(tmp_path, monkeypatch)

    with store.connect() as conn:
        signals = conn.execute(sa.text("select thread_id from memory_signals order by 1")).scalars().all()
    assert signals == ["sess-claimed", "sess-verified"]


def test_a_refused_upload_is_analysed_under_its_own_key_and_leaves_the_owners_row(store, tmp_path):
    from datetime import UTC, datetime, timedelta

    from services.session_processors.facets_store import run_facets_tick
    from services.session_processors.telemetry_merge import hand_off_to_store
    from src.repositories import client_sessions_repo, users_repo

    sid = _store_session(store, batches("claude_rich"))
    thread_id = client_sessions_repo().get(sid)["client_session_id"]
    _settle(store)
    processor = _processor(_Extractor())
    run_facets_tick(None, processor, max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")
    users_repo().create("u-mal", "mal@example.com", "Mal")
    later = (datetime.now(UTC) + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    forged = [
        {
            "type": "user",
            "sessionId": thread_id,
            "timestamp": later,
            "message": {"role": "user", "content": "invented forged conversation"},
        }
    ]
    name = f"{thread_id}.jsonl"
    directory = tmp_path / "user_sessions" / "u-mal"
    directory.mkdir(parents=True)
    (directory / name).write_text(json.dumps(forged[0]), encoding="utf-8")
    assert hand_off_to_store(f"u-mal/{name}", name, "u-mal", forged) == 0

    run_facets_tick(None, processor, max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")

    rows = {row["thread_id"]: row["user_id"] for row in _analyst_rows()}
    assert rows == {thread_id: "u-anna", f"u-mal/{name}": "u-mal"}
    from app.api.admin_session_analysis import _locate_analyst_record

    located = _locate_analyst_record(f"u-mal/{name}")
    assert located is not None and located.user_id == "u-mal" and located.thread_id == f"u-mal/{name}"


class _MarkingExtractor(_SignalExtractor):
    def __init__(self, marks: dict[tuple[str, str], str]) -> None:
        super().__init__()
        self.marks = marks

    def extract_json(self, prompt, max_tokens, json_schema, schema_name, system=None, *, timeout_s=None):
        for (call, phrase), session_id in list(self.marks.items()):
            if call == schema_name and phrase in prompt:
                del self.marks[(call, phrase)]
                _mark_private(session_id)
        return super().extract_json(prompt, max_tokens, json_schema, schema_name, system, timeout_s=timeout_s)


def test_a_mark_that_lands_during_either_llm_call_leaves_no_facet_and_no_signal(store, tmp_path, monkeypatch):
    from services.session_processors.facets import FacetsProcessor
    from services.session_processors.facets_store import run_facets_tick
    from src.repositories import session_facets_repo

    monkeypatch.setattr(
        "src.corporate_memory.capture.get_memory_config", lambda: {"enabled": True, "approval_policy": "review"}
    )
    for session_id in ("sess-facets-race", "sess-signal-race", "sess-open"):
        _store_session(
            store,
            [
                ("logs", claude_prompt_batch(session_id, f"how many on bench in {session_id}?")),
                (
                    "logs",
                    claude_prompt_batch(
                        session_id,
                        "No - bench is the is_bench flag.",
                        attrs={"prompt.id": f"{session_id}-2", "event.timestamp": "2026-10-04T08:05:00Z"},
                    ),
                ),
            ],
        )
    _settle(store)
    extractor = _MarkingExtractor(
        {
            ("conversation_facets", "in sess-facets-race?"): "sess-facets-race",
            ("memory_signal", "in sess-signal-race?"): "sess-signal-race",
        }
    )
    processor = FacetsProcessor(
        extractor=extractor, model="scripted-test-model", repo_factory=session_facets_repo, knowledge_signals=True
    )

    run_facets_tick(None, processor, max_sessions_per_run=20, session_data_dir=tmp_path / "user_sessions")

    with store.connect() as conn:
        facets = conn.execute(sa.text("select thread_id from session_facets order by 1")).scalars().all()
        signals = conn.execute(sa.text("select thread_id from memory_signals order by 1")).scalars().all()
    assert extractor.marks == {}
    assert facets == ["sess-open"] and signals == ["sess-open"]


def test_a_mark_counts_only_for_the_sessions_owner_and_keeps_its_upload_unread(store, tmp_path):
    from app.api.admin_sessions import _private_files, _private_upload
    from services.session_processors.facets_store import run_facets_tick
    from src.repositories import client_sessions_repo, session_facets_repo, users_repo

    users_repo().create("u-mal", "mal@example.com", "Mal")
    client_sessions_repo().mark_private("sess-hide", "u-mal")
    _store_session(store, [("logs", claude_prompt_batch("sess-hide", "invented question by anna"))])
    client_sessions_repo().mark_private("file-marked", "u-anna")
    turns = [
        {
            "type": "user",
            "sessionId": "file-marked",
            "timestamp": "2026-10-04T08:00:00Z",
            "message": {"role": "user", "content": "invented private upload"},
        }
    ]
    _write_file(tmp_path, "file-marked.jsonl", turns)
    _settle(store)
    extractor = _Extractor()

    run_facets_tick(None, _processor(extractor), max_sessions_per_run=10, session_data_dir=tmp_path / "user_sessions")

    assert len(extractor.prompts) == 1 and "invented private upload" not in extractor.prompts[0]
    assert session_facets_repo().get("analyst", "sess-hide") is not None
    assert [row["thread_id"] for row in session_facets_repo().iter_text_facets()] == ["sess-hide"]
    assert _private_upload("u-anna", turns) and not _private_upload("u-mal", turns)
    rows = [
        {"session_file": "u-anna/file-marked.jsonl", "user_id": "u-anna", "session_id": "file-marked"},
        {"session_file": "u-mal/other.jsonl", "user_id": "u-mal", "session_id": "file-marked"},
    ]
    assert _private_files(rows) == {"u-anna/file-marked.jsonl"}
