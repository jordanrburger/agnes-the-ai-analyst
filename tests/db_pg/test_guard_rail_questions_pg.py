from __future__ import annotations

import os

import pytest
import sqlalchemy as sa


@pytest.fixture
def channel(state_backend):
    if state_backend != "pg":
        pytest.skip("Collaborative Sessions are Postgres-only")
    engine = sa.create_engine(os.environ["AGNES_DB_URL"], future=True)
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_channels (id, name, agent_id, created_by_user_id, context_mode) "
                "VALUES ('ch_q1', 'Offsite', 'agent-1', 'u-ana', 'contributed')"
            )
        )
    engine.dispose()
    return "ch_q1"


def _ask(repo, channel, **overrides):
    fields = {
        "channel_id": channel,
        "lender_user_id": "u-ana",
        "asker_user_id": "u-petr",
        "contribution_id": None,
        "turn_id": None,
        "thread_id": None,
        "request": {"tool": "calendar_cancel_event", "arguments": {"event_id": "e1"}},
        "reason": "the rails leave it open",
        "proposal": "refuse",
    }
    fields.update(overrides)
    return repo.create_question(**fields)


def test_a_question_is_asked_kept_as_a_classifier_refusal_and_answered_on_postgres(channel):
    from src.repositories import chat_channel_contributions_repo

    repo = chat_channel_contributions_repo()
    asked = _ask(repo, channel)
    assert asked["status"] == "open" and asked["answered_at"] is None

    refused = _ask(
        repo,
        channel,
        request={"tool": "search_repositories", "decided_by": "classifier"},
        proposal=None,
        status="refused",
    )
    assert refused["status"] == "refused" and refused["answered_at"] is not None

    answered = repo.answer_question_and_close_calls(
        asked["id"], status="allowed", note="fine for this session", call_status="allowed", call_note="fine"
    )
    assert answered["status"] == "allowed" and answered["note"] == "fine for this session"
    assert (
        repo.answer_question_and_close_calls(
            asked["id"], status="refused", note=None, call_status="blocked", call_note="x"
        )
        is None
    )

    overturned = repo.overturn_refusal(refused["id"], note="my call, my responsibility")
    assert overturned["status"] == "allowed" and overturned["request"]["overturned"] is True
    assert repo.overturn_refusal(asked["id"], note=None) is None

    mine = repo.list_questions(channel, lender_user_id="u-ana")
    assert [q["id"] for q in mine] == [asked["id"]]
    everything = repo.list_questions(channel, lender_user_id="u-ana", include_decided=True)
    assert {q["id"] for q in everything} == {asked["id"], refused["id"]}
