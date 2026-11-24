from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg

NOW = datetime(2026, 11, 18, 12, tzinfo=UTC)
CITED = "Revenue is 10.\n\n```sources\nmemory: m_vat Revenue excludes VAT\ntable: orders\n```\n"
LATER_BLOCK = "Headcount is 4.\n\n```sources\ntable: people\n```\n\n```text\nmemory: m_vat\n```\n"


@pytest.fixture
def engine(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    return pg_engine_with_schema


def _exec(engine, sql, **params):
    with engine.begin() as conn:
        conn.execute(sa.text(sql), params)


def _seed(engine):
    t = NOW - timedelta(days=2)
    _exec(engine, "INSERT INTO users (id, email) VALUES ('u1', 'u1@t')")
    _exec(
        engine,
        "INSERT INTO session_taxonomy_nodes (id, level, name, status, created_at, updated_at) "
        "VALUES ('finance', 'topic', 'finance', 'active', :t, :t)",
        t=t,
    )
    _exec(
        engine,
        "INSERT INTO session_topic_runs (id, created_at, completed_at, status) VALUES ('r1', :t, :t, 'active')",
        t=t,
    )
    _exec(
        engine,
        "INSERT INTO session_topics (run_id, topic_id, size, centroid, provisional_name, node_id, is_misc) "
        "VALUES ('r1', 1, 1, ARRAY[0.0]::real[], 'finance', 'finance', false)",
    )
    _exec(
        engine,
        "INSERT INTO memory_items (id, status, current_revision, provenance) VALUES ('m_vat', 'active', 1, 'proposal')",
    )
    _exec(
        engine,
        "INSERT INTO memory_item_revisions (id, item_id, revision, title, statement, entities) "
        "VALUES ('r_vat', 'm_vat', 1, 'Revenue excludes VAT', 'Report revenue net of VAT.', '[\"VAT\"]')",
    )
    conversations = {
        "c_cited": ("finance", True, ["delivered", "retrieved"], CITED, "revenue by month"),
        "c_loaded": ("finance", False, ["delivered"], "No sources.", "pipeline review"),
        "c_searched": (None, True, ["retrieved"], LATER_BLOCK, "headcount"),
        "c_topic": ("finance", True, [], "No sources.", "margin by project"),
        "c_terms": (None, False, [], "No sources.", "invoice totals with VAT"),
        "c_none": (None, True, [], "No sources.", "office move"),
    }
    for thread, (topic, ok, kinds, content, summary) in conversations.items():
        _exec(
            engine,
            "INSERT INTO session_facets (source, thread_id, user_id, conversation_start, conversation_end, extracted_at, "
            "model, prompt_version, task_succeeded, task_summary) VALUES ('chat', :th, 'u1', :t, :t, :t, 'm', 3, :ok, :s)",
            th=thread,
            t=t,
            ok=ok,
            s=summary,
        )
        if topic:
            _exec(
                engine,
                "INSERT INTO session_topic_assignments (run_id, source, thread_id, topic_id, assigned_at) "
                "VALUES ('r1', 'chat', :th, 1, :t)",
                th=thread,
                t=t,
            )
        _exec(engine, "INSERT INTO chat_sessions (id, user_email, surface) VALUES (:th, 'u1@t', 'web')", th=thread)
        _exec(
            engine,
            "INSERT INTO chat_messages (id, session_id, role, content, created_at) VALUES (:id, :th, 'assistant', :c, :t)",
            id=f"msg_{thread}",
            th=thread,
            c=content,
            t=t,
        )
        for kind in kinds:
            _exec(
                engine,
                "INSERT INTO memory_item_usage (source, thread_id, item_id, revision, kind, first_seen_at) "
                "VALUES ('chat', :th, 'm_vat', 1, :kind, :t)",
                th=thread,
                kind=kind,
                t=t,
            )


def test_use_report_splits_loaded_searched_and_cited_and_counts_candidate_misses(engine):
    from src.corporate_memory.use_report import compute_use_report

    _seed(engine)
    body = compute_use_report(30, NOW, transcripts=True)
    item = body["items"][0]
    assert (item["loaded"], item["searched"], item["cited"], item["retrieved"]) == (2, 1, 1, 2)
    assert (item["loaded_and_cited"], item["loaded_not_cited"], item["cited_without_load"]) == (1, 1, 0)
    assert item["context_tokens"] == item["token_estimate"] * 2
    assert item["candidate_misses"] == {"same_topic": 1, "entity_terms": 1, "either": 2}
    assert body["totals"]["loaded_never_cited_share"] == 0.5
    assert body["corpora"][0] == {
        "source": "chat",
        "conversations_with_facets": 6,
        "conversations_reached": 3,
        "kind_separable": True,
    }


def test_use_report_without_transcript_access_withholds_transcript_derived_counts(engine):
    from src.corporate_memory.use_report import compute_use_report

    _seed(engine)
    body = compute_use_report(30, NOW, transcripts=False)
    item = body["items"][0]
    assert body["transcript_derived"] is False
    assert (item["loaded"], item["retrieved"]) == (2, 2)
    assert (item["searched"], item["cited"], item["candidate_misses"]) == (None, None, None)
    assert body["totals"]["candidate_misses"] is None


class _Judge:
    model = "claude-haiku-5-5"

    def __init__(self):
        self.prompts = []
        self.last_usage = None

    def extract_json(self, *, prompt, max_tokens, json_schema, schema_name, system, max_attempts, before_attempt):
        assert max_attempts == 1
        before_attempt()
        self.prompts.append(prompt)
        self.last_usage = {"input_tokens": 500, "output_tokens": 50}
        return {"judgements": [{"item_id": "m_vat", "applies": True, "used": False}]}


def test_use_judge_prices_without_calling_and_stops_at_its_cap(engine):
    from src.corporate_memory import use_judge

    _seed(engine)
    judge = _Judge()
    estimate = use_judge.estimate(30, NOW, 2.0, extractor=judge)
    assert (estimate["conversations"], estimate["calls"], estimate["pairs"]) == (3, 3, 3)
    assert estimate["fits_cap"] and judge.prompts == []
    body = use_judge.run(30, NOW, 2.0, extractor=judge)
    item = body["items"][0]
    assert (body["calls_made"], body["stopped"], body["calls_priced_by_estimate"]) == (3, None, 0)
    assert (item["judged_loaded"], item["applied_when_loaded"], item["used_when_loaded"]) == (1, 1, 0)
    assert (item["judged_candidates"], item["confirmed_misses"]) == (2, 2)
    assert all("```sources" not in prompt for prompt in judge.prompts)
    capped = use_judge.run(30, NOW, 0.000001, extractor=_Judge())
    assert (capped["calls_made"], capped["stopped"]) == (0, "max_usd")


def test_use_judge_sends_no_answer_past_the_checked_part_while_sensitivity_is_on(engine, monkeypatch):
    from app import instance_config
    from src.corporate_memory import use_judge
    from src.repositories import session_classification_repo
    from src.session_sensitivity.events import chat_message_events, chat_messages
    from src.session_sensitivity.policy import SensitivityConfig

    _seed(engine)
    monkeypatch.setattr(instance_config, "get_session_sensitivity_config", lambda: SensitivityConfig())
    for thread in ("c_cited", "c_loaded", "c_searched", "c_topic", "c_terms", "c_none"):
        events = chat_message_events(chat_messages(thread))
        session_classification_repo().save_rating(
            "chat",
            thread,
            user_id="u1",
            provider="p",
            status="ok",
            error=None,
            categories={},
            extras={},
            versions={},
            checked=[(event.key, event.sha256) for event in events],
            checked_chars=0,
            decision="normal",
            last_event_at=None,
            chunks=[],
            content_seen_at=NOW - timedelta(days=1),
        )
    _exec(
        engine,
        "INSERT INTO chat_messages (id, session_id, role, content, created_at) "
        "VALUES ('msg_tail', 'c_topic', 'assistant', 'Unrated tail answer.', :t)",
        t=NOW - timedelta(hours=1),
    )
    assert use_judge.estimate(30, NOW, 2.0, extractor=_Judge())["conversations"] == 2
    judge = _Judge()
    use_judge.run(30, NOW, 2.0, extractor=judge)
    assert len(judge.prompts) == 2
    assert all("Unrated tail answer." not in prompt for prompt in judge.prompts)


def _task():
    from src.corporate_memory import use_judge

    item = {"id": "m_vat", "title": "VAT", "statement": "net"}
    return use_judge.Task("t1", "summary", "answer", (item,), {"m_vat": use_judge.ROLE_LOADED})


def test_use_judge_counts_actual_cost_and_stops_before_the_next_call_would_pass_the_cap():
    from src.corporate_memory import use_judge

    task = _task()
    ceiling = use_judge.attempt_ceiling_usd("claude-haiku-5-5", task)
    calls = []

    def call(task, reservation):
        reservation()
        calls.append(task)
        return {"judgements": []}

    body = use_judge.judge(
        [task, task, task],
        [{"id": "m_vat", "title": "VAT"}],
        model="claude-haiku-5-5",
        max_usd=1.0,
        call=call,
        actual_cost=lambda: 1.0 - ceiling / 2,
    )
    assert (len(calls), body["calls_made"], body["stopped"]) == (1, 1, "max_usd")
    assert body["spent_usd"] == round(1.0 - ceiling / 2, 6)


def test_use_judge_makes_one_attempt_on_one_model():
    from connectors.llm.exceptions import LLMTruncatedError
    from src.corporate_memory import use_judge

    task = _task()
    attempts = []

    def truncated(task, reservation):
        reservation()
        attempts.append("truncated")
        raise LLMTruncatedError("cut off")

    def escalating(task, reservation):
        reservation()
        attempts.append("primary")
        reservation()
        attempts.append("secondary")
        return {"judgements": []}

    for call, failed_at in ((truncated, "truncated"), (escalating, "primary")):
        attempts.clear()
        body = use_judge.judge(
            [task],
            [{"id": "m_vat", "title": "VAT"}],
            model="claude-haiku-5-5",
            max_usd=2.0,
            call=call,
            actual_cost=lambda: None,
        )
        assert attempts == [failed_at]
        assert (body["calls_made"], body["calls_failed"], body["stopped"]) == (1, 1, None)
        assert body["calls_priced_by_estimate"] == 1


def test_use_judge_keeps_the_ceiling_when_the_model_reports_zero_tokens():
    from src.corporate_memory import use_judge

    task = _task()
    ceiling = use_judge.attempt_ceiling_usd("claude-haiku-5-5", task)
    zero_filled = {
        "claude-haiku-5-5": dict.fromkeys(
            ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"), 0
        )
    }
    assert use_judge.usage_cost_usd(zero_filled) is None

    def call(task, reservation):
        reservation()
        return {"judgements": []}

    body = use_judge.judge(
        [task, task],
        [{"id": "m_vat", "title": "VAT"}],
        model="claude-haiku-5-5",
        max_usd=ceiling * 1.5,
        call=call,
        actual_cost=lambda: use_judge.usage_cost_usd(zero_filled),
    )
    assert (body["calls_made"], body["stopped"], body["calls_priced_by_estimate"]) == (1, "max_usd", 1)
    assert body["spent_usd"] == round(ceiling, 6)
