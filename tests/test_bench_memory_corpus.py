from pathlib import Path

import pytest

from scripts.bench_memory.corpus import (
    ACTIONS,
    CASES,
    CORPUS_ROOT,
    FAILURE_TAGS,
    NO_SIGNAL_CASES,
    CorpusError,
    load_corpus,
    person_tokens,
)
from services.session_processors.facets import record_from_turns

REQUIRED_CASES = {"taught", "corrected", "source_gap", "no_signal", "personal", "contradiction", "multi_lesson", "pii"}
RUBRIC_CASES = {"instance_state", "restates_source", "unsupported_figure", "capture_negative"}


@pytest.fixture(scope="module")
def corpus():
    return load_corpus()


def test_the_corpus_loads_and_covers_criterion_two(corpus):
    assert len(corpus.conversations) >= 40
    covered = {case for label in corpus.labels.values() for case in label.cases}
    assert REQUIRED_CASES | RUBRIC_CASES <= covered
    assert set(corpus.labels) == set(corpus.conversations)


def test_every_conversation_parses_as_session_analysis_reads_it(corpus):
    emails = {u["email"] for u in corpus.company.users}
    for conversation in corpus.conversations.values():
        record = record_from_turns(conversation.turns, thread_id=conversation.id)
        assert any(m.role == "user" and m.content for m in record.messages), conversation.id
        assert any(m.role == "assistant" and m.content for m in record.messages), conversation.id
        assert conversation.author in emails, conversation.id


def test_labels_use_closed_vocabularies_and_consistent_cases(corpus):
    for label in corpus.labels.values():
        where = label.conversation_id
        assert set(label.cases) <= set(CASES), where
        for expected in label.expected:
            assert expected.action in ACTIONS, where
            assert set(expected.failure_tags) <= set(FAILURE_TAGS), where
            assert expected.rubric in (0, 1, 2, 3), where
        if set(label.cases) & NO_SIGNAL_CASES:
            assert not label.expected, where
        if "multi_lesson" in label.cases:
            assert len({e.lesson for e in label.expected if e.lesson}) >= 2, where
        if "contradiction" in label.cases:
            assert label.seed_items and any(e.action == "resolve_conflict" for e in label.expected), where


def test_lessons_name_no_person_and_carry_a_question_when_taught(corpus):
    tokens = person_tokens(corpus.company)
    taught = {
        e.lesson
        for label in corpus.labels.values()
        for e in label.expected
        if e.kind in ("user_taught", "user_corrected")
    }
    for lesson in corpus.lessons.values():
        words = {w.strip(".,;:()'\"").lower() for w in lesson.statement.split()}
        assert not words & tokens, lesson.id
        if lesson.id in taught:
            assert lesson.questions, lesson.id
            for question in lesson.questions:
                assert question["expect"]["must_contain"] or question["expect"]["must_not_contain"], lesson.id


def test_a_label_naming_an_unknown_lesson_is_refused(tmp_path: Path):
    root = tmp_path / "cbb"
    for sub in ("conversations", "labels", "lessons"):
        (root / sub).mkdir(parents=True)
    (root / "company.yaml").write_text((CORPUS_ROOT / "company.yaml").read_text())
    (root / "conversations" / "x.jsonl").write_text(
        '{"type":"user","sessionId":"x","timestamp":"2026-03-04T10:00:00Z","message":{"role":"user","content":"hi"}}\n'
    )
    (root / "labels" / "x.yaml").write_text(
        "conversation: x\ncases: [taught]\nexpected:\n"
        "  - {kind: user_taught, lesson: missing, rubric: 3, failure_tags: [], action: create}\n"
    )
    with pytest.raises(CorpusError, match="missing"):
        load_corpus(root)
