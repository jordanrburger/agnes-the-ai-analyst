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
        return dict(_FACETS_WITH_A_SIGNAL if self.calls == 1 else _SIGNAL)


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
    from services.session_processors.facets_store import run_facets_tick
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
        tick()
        tick()
        assert len(extractor.prompts) == 2
        assert {"MERGED", "UPLOADED"} == {
            word for word in ("MERGED", "UPLOADED") for p in extractor.prompts if word in p
        }
        assert sorted(row["thread_id"] for row in _analyst_rows()) == ["merged", "uploaded"]

        switch(True)
        tick()
        tick()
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
