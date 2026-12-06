from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest import mock

from src.corporate_memory import fast_path
from src.corporate_memory.fast_path import Head, score, windows
from src.corporate_memory.fast_path_report import build, compare, daily_rows
from src.session_analysis.record import ConversationRecord, Message


def _record(*messages: tuple[str, str]) -> ConversationRecord:
    return ConversationRecord(
        source="chat",
        thread_id="t1",
        conversation_start=None,
        conversation_end=None,
        transcript="",
        messages=tuple(Message(role=role, content=text) for role, text in messages),
        turn_count=0,
        message_count=len(messages),
        tool_call_count=0,
        tool_names=(),
        tool_error_count=0,
        last_run_status=None,
        error_types=(),
        explicit_feedback_rating=None,
        total_tokens=None,
        total_cost=None,
        primary_model=None,
    )


def _head(**cutoffs: float) -> Head:
    return Head(model="m", version="v1", weights=(1.0, 0.0, 2.0), bias=-1.0, cutoffs={0.75: 0.3, 0.9: 0.2, **cutoffs})


def test_windows_pair_each_new_message_with_the_answer_before_it():
    record = _record(("user", "q1"), ("assistant", "a1"), ("user", "no, it is X"), ("assistant", "a2"), ("user", "ok"))
    found = windows(record, after=0)
    assert [(w.turn_index, w.user, w.prev) for w in found] == [(1, "no, it is X", "a1"), (2, "ok", "a2")]


def test_cutoff_takes_the_nearest_target_that_catches_at_least_as_much():
    head = _head()
    assert head.cutoff(0.9) == 0.2
    assert head.cutoff(0.8) == 0.2
    assert head.cutoff(0.99) == 0.2
    assert head.cutoff(0.6) == 0.3


def test_score_skips_when_the_instance_embeds_with_another_model():
    with mock.patch("src.ingest.embeddings.builtin_model_name", return_value="other"):
        scoring = score([fast_path.Window(0, "u", "p")], _head())
    assert scoring.skipped_reason == fast_path.SKIPPED_MODEL_MISMATCH and not scoring.scored


def test_every_built_in_model_ships_a_head_of_its_size():
    from src.ingest.embeddings import BUILTIN_MODELS

    for name, dimension in BUILTIN_MODELS.values():
        head = fast_path.load_head(name)
        assert head is not None and head.model == name and len(head.weights) == dimension + 1


def test_score_uses_the_message_and_its_similarity_to_the_answer():
    vectors = [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0], [1.0, 0.0]]
    with (
        mock.patch("src.ingest.embeddings.builtin_model_name", return_value="m"),
        mock.patch("src.ingest.embeddings.embed_builtin_texts", return_value=vectors),
    ):
        scoring = score([fast_path.Window(0, "a", "p"), fast_path.Window(1, "b", "p")], _head())
    first, second = (s.score for s in scoring.scored)
    assert scoring.skipped_reason is None and first > second


def test_decision_model_scores_the_trained_state_and_keeps_what_answered():
    from src.decision_model import Answer, DecisionModelError

    head = fast_path.load_head("kev-latest")
    assert head is not None and head.scorer == fast_path.DECISION_MODEL and head.question in head.questions
    seen = []

    def ask(state, questions, deadline=None):
        seen.append(state)
        if state["person_message"] == "down":
            raise DecisionModelError("unavailable")
        return Answer({name: 0.4 for name in questions}, 1, 1, 1)

    backlog = [fast_path.Window(i, "old", "") for i in range(-fast_path.DECISION_MODEL_MAX_MESSAGES, -1)]
    found = [
        *backlog,
        fast_path.Window(0, "<system-reminder>x</system-reminder> no, it is X", ""),
        fast_path.Window(1, "down", "a" * 2000),
    ]
    with (
        mock.patch.object(fast_path, "scorer", return_value=fast_path.DECISION_MODEL),
        mock.patch("src.decision_model.settings", return_value=mock.Mock(model="kev-latest")),
        mock.patch("src.decision_model.ask", side_effect=ask),
    ):
        scoring = score(found)
    by_message = {s["person_message"]: s for s in seen}
    assert by_message["no, it is X"]["previous_assistant_answer"] == fast_path.FIRST_MESSAGE
    assert by_message["down"]["previous_assistant_answer"] == "a" * fast_path.PREV_CHARS
    assert [(s.window.turn_index, s.score) for s in scoring.scored if s.window.turn_index >= 0] == [(0, 0.4)]
    assert scoring.reason(1) == "decision_model_unavailable"
    assert scoring.reason(-fast_path.DECISION_MODEL_MAX_MESSAGES) == fast_path.SKIPPED_BACKLOG
    assert len(seen) == fast_path.DECISION_MODEL_MAX_MESSAGES


def test_compare_matches_signals_by_kind_and_subject_words():
    fast = [{"kind": "user_corrected", "subject": "invoices are booked the next day"}]
    normal = [
        {"kind": "user_corrected", "subject": "invoices booked the next day"},
        {"kind": "user_taught", "subject": "fiscal year starts in April"},
    ]
    assert compare(fast, normal) == {"both": 1, "fast_only": 0, "normal_only": 1}


def test_report_counts_caught_conversations_and_the_comparison():
    now = datetime(2026, 11, 24, tzinfo=UTC)
    decisions = [
        {
            "source": "chat",
            "thread_id": "a",
            "decided_at": now,
            "score": 0.9,
            "flagged": True,
            "language": "cs",
            "analysed_at": now + timedelta(minutes=2),
            "improved_at": now + timedelta(minutes=3),
            "fast_signals": [{"kind": "user_corrected", "subject": "margin excludes freight"}],
            "latency_ms": 40,
        },
        {
            "source": "chat",
            "thread_id": "b",
            "decided_at": now,
            "score": 0.1,
            "flagged": False,
            "language": "en",
            "latency_ms": 30,
        },
    ]
    learning = [
        {
            "source": "chat",
            "thread_id": "a",
            "signal_kind": "user_corrected",
            "subject": "margin excludes freight",
            "created_at": now + timedelta(hours=1),
        },
        {"source": "chat", "thread_id": "b", "signal_kind": "user_taught", "subject": "x", "created_at": now},
        {"source": "chat", "thread_id": "c", "signal_kind": "user_taught", "subject": "y", "created_at": now},
    ]
    decisions.append(
        {"source": "chat", "thread_id": "c", "decided_at": now, "score": None, "skipped_reason": "no_head"}
    )
    report = build(
        decisions,
        learning,
        cutoffs={0.9: 0.5},
        cost_usd=0.03,
        proposal_statuses={"applied": 1},
        extracted_at={("chat", "a"): now + timedelta(hours=1)},
    )
    assert report["caught"] == 1 and report["conversations_with_learning"] == 2 and report["catch_rate"] == 0.5
    assert report["catch_by_language"]["cs"]["caught"] == 1
    assert report["comparison"] == {"both": 1, "fast_only": 0, "normal_only": 0, "no_later_analysis": 0}
    assert report["median_minutes_to_analysis"] == 2.0 and report["precision"] == 1.0
    assert report["what_if"] == [{"catch_target": 0.9, "conversations_analysed_early": 0.5, "catch_rate": 0.5}]
    same_pass = build(
        decisions,
        learning,
        cutoffs={},
        cost_usd=0.0,
        proposal_statuses={},
        extracted_at={("chat", "a"): now + timedelta(minutes=2, seconds=30)},
    )
    assert same_pass["comparison"]["no_later_analysis"] == 1


def test_daily_rows_split_by_day_source_and_language_with_cost_of_early_analyses():
    now = datetime(2026, 11, 24, 10, tzinfo=UTC)
    decisions = [
        {
            "source": "chat",
            "thread_id": "a",
            "decided_at": now,
            "score": 0.9,
            "flagged": True,
            "language": "cs",
            "analysed_at": now + timedelta(seconds=90),
            "fast_signals": [],
            "job_id": "j1",
        },
        {
            "source": "analyst",
            "thread_id": "b",
            "decided_at": now,
            "score": 0.1,
            "flagged": False,
            "language": "en",
            "job_id": "j2",
        },
        {
            "source": "chat",
            "thread_id": "a",
            "decided_at": now,
            "score": 0.8,
            "flagged": True,
            "language": "cs",
            "analysed_at": now + timedelta(seconds=90),
            "analysis_status": "covered",
            "job_id": "j1",
        },
    ]
    rows = daily_rows(decisions, [], {"j1": 0.03, "j2": 0.5})
    cs = next(r for r in rows if r["language"] == "cs")
    en = next(r for r in rows if r["language"] == "en")
    assert cs["cost_micro_usd"] == 30000 and cs["median_seconds_to_analysis"] == 90 and cs["early_analyses"] == 1
    assert en["cost_micro_usd"] == 0 and en["median_seconds_to_analysis"] is None and en["turns_scored"] == 1


def test_what_if_counts_only_scores_of_the_current_head():
    now = datetime(2026, 11, 25, tzinfo=UTC)
    decisions = [
        {"source": "chat", "thread_id": t, "decided_at": now, "score": score, "head_version": version}
        for t, score, version in (("a", 0.9, "old"), ("b", 0.1, "new"))
    ]
    learning = [{"source": "chat", "thread_id": "b", "signal_kind": "user_taught", "subject": "x", "created_at": now}]
    report = build(decisions, learning, cutoffs={0.9: 0.5}, cost_usd=0.0, proposal_statuses={}, head_version="new")
    assert report["what_if"] == [{"catch_target": 0.9, "conversations_analysed_early": 0.0, "catch_rate": 0.0}]
