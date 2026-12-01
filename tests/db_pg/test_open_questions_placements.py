from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg


@pytest.fixture
def engine(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    return pg_engine_with_schema


@pytest.fixture
def seed_signal(engine):
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    count = iter(range(1000))

    def seed(*, kind, subject):
        thread = f"t{next(count)}"
        memory_signals_repo().replace_for_conversation(
            source="chat",
            thread_id=thread,
            conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
            prompt_version=SIGNALS_PROMPT_VERSION,
            rows=[
                {
                    "signal_ordinal": 0,
                    "user_id": "u1",
                    "signal_kind": kind,
                    "subject": subject,
                    "statement": "",
                    "evidence_quote": subject,
                    "evidence_turn_ids": [1],
                    "audience_hint": "org-wide",
                    "entities": [],
                    "pii_findings": [],
                    "model": "m",
                }
            ],
        )
        with engine.begin() as conn:
            return conn.execute(
                sa.text("SELECT id FROM memory_signals WHERE thread_id = :t"), {"t": thread}
            ).scalar_one()

    return seed


def test_only_unplaced_or_question_placed_signals_make_open_questions(engine, seed_signal):
    from src.corporate_memory.scope import MemoryReader
    from src.repositories.memory_open_questions_pg import MemoryOpenQuestionsPgRepository
    from src.repositories.memory_signal_placements_pg import MemorySignalPlacementsPgRepository
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    a = seed_signal(kind="knowledge_missing", subject="is CCTV kept 14 or 30 days?")
    b = seed_signal(kind="knowledge_missing", subject="what does star mean for this account?")
    c = seed_signal(kind="knowledge_missing", subject="what counts as an active customer?")
    placements = MemorySignalPlacementsPgRepository(engine)
    placements.place(a, place="question", subject_kind=None, subject=None, scope="all", states_rule=False, reason="")
    placements.place(b, place="drop", subject_kind=None, subject=None, scope="all", states_rule=False, reason="")
    placements.place(c, place="definition", subject_kind=None, subject=None, scope="all", states_rule=False, reason="")
    seed_signal(kind="knowledge_missing", subject="who owns the Platform team?")
    rows = MemoryOpenQuestionsPgRepository(engine).questions(
        prompt_version=SIGNALS_PROMPT_VERSION, reader=MemoryReader.organisation()
    )
    assert {q["subject"] for q in rows} == {"is CCTV kept 14 or 30 days?", "who owns the Platform team?"}


def test_pinning_a_new_question_into_an_unpinned_group_makes_one_group(engine, seed_signal):
    from src.corporate_memory.open_questions import open_groups
    from src.corporate_memory.question_join import normalised_key, pin_into

    seed_signal(kind="knowledge_missing", subject="is CCTV kept 14 or 30 days?")
    seed_signal(kind="knowledge_missing", subject="how long do we keep CCTV footage?")
    first, second = sorted(open_groups(), key=lambda g: g.subject)
    pin_into(first, normalised_key(second.subject))
    groups = open_groups()
    assert len(groups) == 1
    assert len(groups[0].member_keys) == 2
