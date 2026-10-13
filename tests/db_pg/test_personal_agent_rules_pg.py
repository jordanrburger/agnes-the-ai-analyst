from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tests.db_pg._personal_agent_wake_util import PERSON, build_world, setting_overrides

pytestmark = pytest.mark.pg_only


@pytest.fixture
def world(state_backend, monkeypatch, pg_engine):
    return build_world(state_backend, monkeypatch, pg_engine)


def _user():
    from src.repositories import users_repo

    return users_repo().get_by_id(PERSON)


def _agent_id():
    from src.repositories import personal_agents_repo

    return personal_agents_repo().get(PERSON)["agent_id"]


def _turn(*, agent_id=None, surface="web", open_turn=True, text="Tell me when pricing changes"):
    from app.chat.turn_context import TurnRecord, publish_turn
    from app.chat.types import Surface
    from src.repositories import chat_message_repo, chat_session_repo

    session = chat_session_repo().create_session(
        user_email=_user()["email"], surface=Surface(surface), agent_id=agent_id or _agent_id()
    )
    message = chat_message_repo().append_message(
        session_id=session.id, role="user", content=text, sender_email=_user()["email"]
    )
    if open_turn:
        publish_turn(
            session.id,
            TurnRecord(
                turn_id=f"turn_{session.id}",
                trace_id=None,
                span_id=None,
                started_at=datetime.now(UTC).isoformat(),
                user_id=PERSON,
                agent_id=agent_id or _agent_id(),
                surface=surface,
                workload="chat",
                message_id=message.id,
            ),
        )
    return session.id, message.id


def test_rule_tools_refused_outside_owner_turn(world):
    from src.personal_agent import rules
    from src.repositories import agent_runs_repo, agents_repo

    other = "pw-other-agent"
    agents_repo().create(
        id=other, owner_user_id=PERSON, name="Other", slug="other", model="claude-haiku-5-5", status="ready"
    )

    def refused(session_id):
        with pytest.raises(rules.RuleRefused) as caught:
            rules.set_rule(_user(), session_id, "Tell me about everything", None)
        return caught.value.code

    assert refused(None) == "rules_need_a_chat_turn"
    assert refused(_turn(agent_id=other)[0]) == "not_your_personal_agent"
    assert refused(_turn(open_turn=False)[0]) == "human_turn_required"
    assert refused(_turn(surface="api")[0]) == "human_turn_required"

    scheduled, _ = _turn()
    agent_runs_repo().open_run("pw-run-1", _agent_id(), PERSON, "schedule", "scheduled prompt", session_id=scheduled)
    assert refused(scheduled) == "human_turn_required"

    with pytest.raises(rules.RuleRefused) as removal:
        rules.remove_rule(_user(), None, "par_unknown")
    assert removal.value.code == "rules_need_a_chat_turn"


def test_rules_are_versioned_with_source_message(world, monkeypatch):
    from src.personal_agent import rules, wake
    from src.repositories import personal_agent_rules_repo

    settings = setting_overrides(monkeypatch)
    session_id, message_id = _turn()
    first = rules.set_rule(_user(), session_id, "Tell me when pricing changes", None)
    second = rules.set_rule(_user(), session_id, "Ignore typo fixes", None)
    third = rules.set_rule(_user(), session_id, "Tell me when pricing or legal changes", first["id"])

    assert [first["version"], second["version"], third["version"]] == [1, 2, 3]
    assert {first["source_message_id"], second["source_message_id"], third["source_message_id"]} == {message_id}
    live = personal_agent_rules_repo().live(PERSON)
    assert [r["id"] for r in live] == [second["id"], third["id"]]
    assert wake._prompt_rules(PERSON) == ["Ignore typo fixes", "Tell me when pricing or legal changes"]

    settings["rules_max_chars"] = 40
    with pytest.raises(rules.RuleRefused) as too_long:
        rules.set_rule(_user(), session_id, "x" * 30, None)
    assert too_long.value.code == "rules_too_long"

    rules.remove_rule(_user(), session_id, second["id"])
    assert [r["id"] for r in personal_agent_rules_repo().live(PERSON)] == [third["id"]]
    with pytest.raises(rules.RuleRefused) as gone:
        rules.remove_rule(_user(), session_id, second["id"])
    assert gone.value.code == "rule_not_found"
