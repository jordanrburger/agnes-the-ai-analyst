from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.chat.types import Surface
from src.agent_messages import service
from src.agent_messages.service import MessageRefused


@pytest.fixture
def world(tmp_path, monkeypatch, pg_engine_with_schema):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)

    from src import db_pg

    db_pg.dispose()
    from src.repositories import agents_repo, chat_session_repo, users_repo

    users_repo().create(id="jana", email="jana@test.com", name="Jana Nováková")
    users_repo().create(id="tomas", email="tomas@test.com", name="Tomáš Dvořák")
    for agent_id, owner, name, slug in (
        ("a-watch", "jana", "Pipeline Watch", "pipeline-watch"),
        ("a-cal", "jana", "Calendar Helper", "calendar-helper"),
        ("a-tomas", "tomas", "Tomas Assistant", "tomas-assistant"),
    ):
        agents_repo().create(
            id=agent_id, owner_user_id=owner, name=name, slug=slug, status="ready", role=f"{name} work"
        )
    sessions = chat_session_repo()
    sender = sessions.create_session(user_email="jana@test.com", surface=Surface.WEB, agent_id="a-watch")
    return {"sessions": sessions, "sender": sender}


def test_a_message_reaches_an_own_agent_and_the_answer_goes_back_to_the_sender(world):
    sessions, sender = world["sessions"], world["sender"]
    target = service.resolve(sender, "jana", "jana@test.com", "Calendar Helper")
    assert (target.kind, target.agent["id"], target.owner_email) == ("own", "a-cal", "jana@test.com")

    receiving = sessions.create_session(
        user_email="jana@test.com", surface=Surface.API, agent_id="a-cal", delegation_depth=1, delegated_from=sender.id
    )
    assert sessions.find_agent_message_session(sender.id, "a-cal", "jana@test.com").id == receiving.id

    reply = service.resolve(receiving, "jana", "jana@test.com", "Pipeline Watch")
    assert (reply.kind, reply.session.id) == ("reply", sender.id)

    from app.chat.agent_profile import agent_message_rails

    rails = agent_message_rails("jana@test.com", "a-watch")
    assert "- Calendar Helper: Calendar Helper work" in rails
    assert "- Pipeline Watch" not in rails and "Tomas Assistant" not in rails


def test_a_colleague_takes_a_message_only_when_their_sharing_rules_allow_it(world):
    sender = world["sender"]
    with pytest.raises(MessageRefused) as refused:
        service.resolve(sender, "jana", "jana@test.com", "Tomáš Dvořák")
    assert refused.value.code == "colleague_not_accepting"

    from src.sharing_rules import service as sharing

    sharing.set_policy(
        owner_user_id="tomas", actor_user_id="tomas", agent_ref="tomas-assistant", accept_from="everyone"
    )
    target = service.resolve(sender, "jana", "jana@test.com", "Tomáš Dvořák")
    assert (target.kind, target.agent["id"], target.owner_email) == ("colleague", "a-tomas", "tomas@test.com")


def test_a_conversation_stops_taking_messages_from_agents_over_the_hourly_limit(world, monkeypatch):
    from src.agent_messages import limits
    from src.repositories import chat_message_repo

    session = world["sender"]
    monkeypatch.setattr(limits, "max_per_hour", lambda: 2)
    for index in range(2):
        chat_message_repo().append_message(
            session_id=session.id,
            role="user",
            content=f"ping {index}",
            sender_agent_id="a-cal",
            sender_session_id="chat_other",
        )
    assert chat_message_repo().list_messages(session.id)[0].sender_agent_id == "a-cal"
    from src.repositories import agent_conversation_repo

    page, _ = agent_conversation_repo().list_messages_before(session.id)
    assert [m.sender_agent_id for m in page] == ["a-cal", "a-cal"]
    with pytest.raises(MessageRefused) as refused:
        service.check_rate(session.id)
    assert refused.value.code == "agent_message_limit"
    assert chat_message_repo().count_agent_messages_since(session.id, datetime.now(UTC) + timedelta(minutes=1)) == 0


def test_a_reply_needs_an_exact_name(world):
    sessions, sender = world["sessions"], world["sender"]
    receiving = sessions.create_session(
        user_email="jana@test.com", surface=Surface.API, agent_id="a-cal", delegation_depth=1, delegated_from=sender.id
    )
    assert service.resolve(receiving, "jana", "jana@test.com", "pipeline-watch").kind == "reply"
    assert service.resolve(receiving, "jana", "jana@test.com", "Watch").kind == "own"

    from src.repositories import agents_repo

    agents_repo().create(
        id="a-dog", owner_user_id="jana", name="Pipeline Watchdog", slug="pipeline-watchdog", status="ready"
    )
    assert service.resolve(receiving, "jana", "jana@test.com", "Pipeline Watch").kind == "reply"


def test_a_colleagues_agent_is_found_by_its_id_and_the_consult_rules_follow_the_whole_chain(world):
    from src.repositories import agents_repo
    from src.sharing_rules import service as sharing

    sessions, sender = world["sessions"], world["sender"]
    sharing.set_policy(
        owner_user_id="tomas", actor_user_id="tomas", agent_ref="tomas-assistant", accept_from="everyone"
    )
    agents_repo().create(id="a-tomas-2", owner_user_id="tomas", name="Second", slug="second", status="ready")
    assert service.resolve(sender, "jana", "jana@test.com", "a-tomas-2").agent["id"] == "a-tomas-2"

    first = sessions.create_session(
        user_email="tomas@test.com",
        surface=Surface.API,
        agent_id="a-tomas",
        delegation_depth=1,
        delegated_from=sender.id,
    )
    second = sessions.create_session(
        user_email="tomas@test.com",
        surface=Surface.API,
        agent_id="a-tomas-2",
        delegation_depth=2,
        delegated_from=first.id,
    )
    assert service.opened_by_other_person(second) is True
    assert service.opened_by_other_person(sender) is False


def test_the_roster_lists_a_shared_agent_marked_and_not_the_agent_itself(world):
    from app.chat.agent_profile import agent_message_rails
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create("Shared", created_by="tomas")
    user_group_members_repo().add_member("jana", group["id"], "admin")
    resource_grants_repo().create(group["id"], "agent", "a-tomas")

    rails = agent_message_rails("jana@test.com", "a-watch", world["sender"])
    lines = [line for line in rails.splitlines() if line.startswith("- ")]
    shared = [line for line in lines if "Tomas Assistant" in line]
    assert len(shared) == 1 and "shared" in shared[0]
    assert any("Calendar Helper" in line and "shared" not in line for line in lines)
    assert not any("Pipeline Watch" in line for line in lines)
