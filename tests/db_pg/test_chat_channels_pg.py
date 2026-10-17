from __future__ import annotations

import asyncio
import contextlib
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

PASSWORD_DOMAIN = "test.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def channels_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: True if name in ("agent_conversations", "chat_channels") else real(name),
    )
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")


@pytest.fixture
def world(state_backend, seeded_app_both, channels_on):
    if state_backend != "pg":
        pytest.skip("chat channels are Postgres-only")
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        data_packages_repo,
        resource_grants_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    people = {}
    for name in ("alice", "bob", "carol", "dave"):
        users_repo().create(id=f"{name}1", email=f"{name}@{PASSWORD_DOMAIN}", name=name.title())
        people[name] = SimpleNamespace(
            id=f"{name}1",
            email=f"{name}@{PASSWORD_DOMAIN}",
            token=create_access_token(f"{name}1", f"{name}@{PASSWORD_DOMAIN}"),
        )
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for person in people.values():
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(person.id, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")

    for table_id in ("t_sales", "t_margin"):
        table_registry_repo().register(
            id=table_id, name=table_id, source_type="local", query_mode="local", registered_by="admin1"
        )
    package_id = data_packages_repo().create(
        name="Sales", slug=f"sales-{uuid.uuid4().hex[:6]}", description="", icon=None, color=None, created_by="admin1"
    )
    for table_id in ("t_sales", "t_margin"):
        data_packages_repo().add_table(package_id, table_id, added_by="admin1")
    data_group = user_groups_repo().create(name=f"data-{uuid.uuid4().hex[:6]}", created_by="admin1")
    for name in ("alice", "bob"):
        user_group_members_repo().add_member(people[name].id, data_group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(data_group["id"], "data_package", package_id, assigned_by="admin1")

    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id=people["alice"].id, name="Analyst", slug="analyst")
    agent_group = user_groups_repo().create(name=f"agent-{uuid.uuid4().hex[:6]}", created_by="admin1")
    user_group_members_repo().add_member(people["bob"].id, agent_group["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(agent_group["id"], "agent", agent_id, assigned_by="admin1")

    client = seeded_app_both["client"]
    return SimpleNamespace(
        client=client,
        people=people,
        admin_token=seeded_app_both["admin_token"],
        package_id=package_id,
        data_group_id=data_group["id"],
        agent_id=agent_id,
    )


def _call(world, method: str, path: str, who: str | None = "alice", **kwargs):
    token = world.admin_token if who == "admin" else world.people[who].token
    return world.client.request(method, path, headers=_auth(token), **kwargs)


def _allow_agent(world, allowed: bool = True):
    response = _call(world, "PUT", "/api/v1/agents/analyst/allow-in-channels", json={"allowed": allowed})
    assert response.status_code == 200, response.text
    return response.json()


def _make_channel(world, *, scope=None, name="Pricing") -> dict:
    _allow_agent(world)
    body = {
        "name": name,
        "agent": "analyst",
        "scope": scope or [{"type": "data_package", "id": world.package_id}],
    }
    response = _call(world, "POST", "/api/v1/chat-channels", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def _add_member(world, channel_id: str, who: str, role: str = "member"):
    return _call(
        world,
        "POST",
        f"/api/v1/chat-channels/{channel_id}/members",
        json={"email": world.people[who].email, "role": role},
    )


def _thread(world, channel_id: str, who: str = "alice") -> dict:
    response = _call(world, "POST", f"/api/v1/chat-channels/{channel_id}/threads", who, json={"title": "Q4"})
    assert response.status_code == 201, response.text
    return response.json()


class FakeManager:
    def __init__(self, answer: str | Exception = "the answer", before_answer=None) -> None:
        from app.chat.config import ChatConfig

        self.config = ChatConfig(max_session_tokens=0)
        self.answer = answer
        self.before_answer = before_answer
        self.sent: list[tuple[str, str, str | None, str | None]] = []
        self.killed: list[str] = []
        self.sinks: dict[str, object] = {}
        self._repo = SimpleNamespace(session_total_tokens=lambda _seat: 0)

    def active_count_for_user(self, _email: str) -> int:
        return 0

    async def attach(self, chat_id, sink, *, is_primary=True):
        self.sinks[chat_id] = sink

    async def detach_sink(self, chat_id, sink):
        self.sinks.pop(chat_id, None)

    async def kill(self, chat_id, *, reason, **_kw):
        self.killed.append(chat_id)

    async def send_user_message(self, chat_id, text, *, sender_email=None, turn_id=None, **_kw):
        self.sent.append((chat_id, text, sender_email, turn_id))
        sink = self.sinks[chat_id]
        if self.before_answer is not None:
            await asyncio.to_thread(self.before_answer)
        if isinstance(self.answer, Exception):
            raise self.answer
        await sink.send_json({"type": "assistant_message", "content": self.answer, "turn_id": turn_id})
        await sink.send_json({"type": "done", "turn_id": turn_id})


def _install_manager(monkeypatch, manager: FakeManager) -> list[str]:
    from app.chat import channel_turns
    from app.chat import manager as manager_module

    monkeypatch.setattr(manager_module, "_current_manager", manager)
    started: list[str] = []
    monkeypatch.setattr(channel_turns, "start_turn_task", lambda _mgr, turn_id: started.append(turn_id))
    return started


def _run_turn(manager: FakeManager, turn_id: str) -> None:
    from app.chat.channel_turns import run_channel_turn

    asyncio.run(run_channel_turn(manager, turn_id))


def _mention(world, thread_id: str, who: str = "alice", text: str = "@analyst how are sales?"):
    return _call(world, "POST", f"/api/v1/chat-channel-threads/{thread_id}/messages", who, json={"text": text})


def _messages(world, thread_id: str, who: str = "alice") -> list[dict]:
    response = _call(world, "GET", f"/api/v1/chat-channel-threads/{thread_id}/messages", who)
    assert response.status_code == 200, response.text
    return response.json()["data"]




def test_membership_requires_the_whole_scope_and_isolates_non_members(world):
    channel = _make_channel(world)
    channel_id = channel["id"]

    assert _add_member(world, channel_id, "bob").status_code == 201
    refused = _add_member(world, channel_id, "carol")
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "member_lacks_scope"
    assert set(refused.json()["detail"]["items"]) == {"table:t_sales", "table:t_margin"}

    thread = _thread(world, channel_id)
    assert _call(world, "GET", f"/api/v1/chat-channels/{channel_id}", "bob").status_code == 200
    for outsider in ("carol", "dave", "admin"):
        assert _call(world, "GET", f"/api/v1/chat-channels/{channel_id}", outsider).status_code == 404
        assert _call(world, "GET", f"/api/v1/chat-channel-threads/{thread['id']}/messages", outsider).status_code == 404
        posted = _call(
            world, "POST", f"/api/v1/chat-channel-threads/{thread['id']}/messages", outsider, json={"text": "hi"}
        )
        assert posted.status_code == 404
    assert _call(world, "GET", "/api/v1/chat-channels", "carol").json()["data"] == []

    scope = _call(world, "GET", f"/api/v1/chat-channels/{channel_id}/scope", "bob").json()["data"]
    assert {i["resource_id"] for i in scope} == {"t_sales", "t_margin"}
    assert {i["declared_resource_id"] for i in scope} == {world.package_id}


def test_a_member_who_loses_part_of_the_scope_cannot_read_and_blocks_the_channel(world):
    from src.repositories import user_group_members_repo

    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)
    path = f"/api/v1/chat-channel-threads/{thread['id']}/messages"
    assert _call(world, "GET", path, "bob").status_code == 200

    user_group_members_repo().remove_member(world.people["bob"].id, world.data_group_id)

    blocked = _call(world, "GET", path, "bob")
    assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "channel_scope_not_shared"
    owner_view = _call(world, "GET", f"/api/v1/chat-channels/{channel_id}", "alice").json()
    assert owner_view["status"] == "blocked"
    assert owner_view["problems"][0]["user_id"] == world.people["bob"].id
    assert "table:t_sales" in owner_view["problems"][0]["items"]
    member_view = _call(world, "GET", f"/api/v1/chat-channels/{channel_id}", "bob").json()
    assert member_view["status"] == "blocked" and member_view["problems"] is None
    assert _call(world, "GET", path, "alice").status_code == 200

    user_group_members_repo().add_member(world.people["bob"].id, world.data_group_id, source="admin", added_by="admin1")
    assert _call(world, "GET", path, "bob").status_code == 200


def _grant_scope(world, who: str) -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(world.people[who].id, world.data_group_id, source="admin", added_by="admin1")


def test_a_mention_runs_one_buffered_turn_and_publishes_the_answer_once(world, monkeypatch):
    _grant_scope(world, "carol")
    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    _add_member(world, channel_id, "carol")
    thread = _thread(world, channel_id)
    manager = FakeManager("Sales are up.")
    started = _install_manager(monkeypatch, manager)

    refused = _mention(world, thread["id"], "carol", "@analyst can I ask too?")
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "mention_requires_agent_access"
    assert refused.json()["detail"]["message"]["body"] == "@analyst can I ask too?"
    assert started == []

    first = _mention(world, thread["id"], "bob", "@analyst how are sales?")
    assert first.status_code == 201, first.text
    turn_id = first.json()["turn"]["id"]
    assert first.json()["turn"]["status"] == "running" and started == [turn_id]

    busy = _mention(world, thread["id"], "alice", "@analyst and margin?")
    assert busy.status_code == 409 and busy.json()["detail"]["code"] == "channel_thread_busy"
    assert busy.json()["detail"]["message"]["body"] == "@analyst and margin?"
    assert [m["author_kind"] for m in _messages(world, thread["id"])] == ["person", "person", "person"]
    assert _messages(world, thread["id"])[0]["author_name"] == "Carol"

    _run_turn(manager, turn_id)

    messages = _messages(world, thread["id"])
    assert [m["author_kind"] for m in messages] == ["person", "person", "person", "agent"]
    assert messages[-1]["body"] == "Sales are up." and messages[-1]["turn_id"] == turn_id
    chat_id, prompt, sender, sent_turn = manager.sent[0]
    assert sender == world.people["bob"].email and sent_turn == turn_id
    assert "Carol: @analyst can I ask too?" in prompt and "Bob: @analyst how are sales?" in prompt
    assert "Alice: @analyst and margin?" in prompt
    assert _call(world, "GET", f"/api/v1/chat-channel-turns/{turn_id}", "carol").json()["status"] == "done"

    again = _mention(world, thread["id"], "alice", "@analyst thanks, and margin?")
    assert again.status_code == 201
    _run_turn(manager, again.json()["turn"]["id"])
    second_prompt = manager.sent[1][1]
    assert "Alice: @analyst thanks, and margin?" in second_prompt
    assert "Bob: @analyst how are sales?" not in second_prompt and "Carol:" not in second_prompt


def test_an_agent_owner_withdrawing_consent_cancels_the_turn_and_nothing_is_published(world, monkeypatch):
    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)
    manager = FakeManager("secret answer", before_answer=lambda: _allow_agent(world, False))
    _install_manager(monkeypatch, manager)

    turn_id = _mention(world, thread["id"], "bob").json()["turn"]["id"]
    _run_turn(manager, turn_id)

    turn = _call(world, "GET", f"/api/v1/chat-channel-turns/{turn_id}", "bob").json()
    assert turn["status"] == "cancelled" and turn["refusal_code"] == "agent_not_allowed_in_channels"
    messages = _messages(world, thread["id"])
    assert all(m["author_kind"] != "agent" for m in messages)
    assert "secret answer" not in str(messages)
    assert messages[-1]["author_kind"] == "system"
    blocked = _mention(world, thread["id"], "bob")
    assert blocked.status_code == 403 and blocked.json()["detail"]["code"] == "agent_not_allowed_in_channels"


def test_removing_the_person_who_asked_discards_the_answer(world, monkeypatch):
    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)

    def remove_actor():
        response = _call(world, "DELETE", f"/api/v1/chat-channels/{channel_id}/members/{world.people['bob'].id}")
        assert response.status_code == 200, response.text

    manager = FakeManager("answer for a removed member", before_answer=remove_actor)
    _install_manager(monkeypatch, manager)
    turn_id = _mention(world, thread["id"], "bob").json()["turn"]["id"]
    _run_turn(manager, turn_id)

    assert _call(world, "GET", f"/api/v1/chat-channel-turns/{turn_id}", "alice").json()["status"] == "cancelled"
    assert all(m["author_kind"] != "agent" for m in _messages(world, thread["id"], "alice"))
    assert _call(world, "GET", f"/api/v1/chat-channel-threads/{thread['id']}/messages", "bob").status_code == 404


def test_publication_rechecks_every_member_even_when_no_event_fired(world, monkeypatch):
    from src.repositories import user_group_members_repo

    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)

    def lose_scope():
        user_group_members_repo().remove_member(world.people["bob"].id, world.data_group_id)

    manager = FakeManager("answer built from shared data", before_answer=lose_scope)
    _install_manager(monkeypatch, manager)
    turn_id = _mention(world, thread["id"], "alice").json()["turn"]["id"]
    _run_turn(manager, turn_id)

    turn = _call(world, "GET", f"/api/v1/chat-channel-turns/{turn_id}", "alice").json()
    assert turn["status"] == "refused" and turn["refusal_code"] == "channel_scope_not_shared"
    messages = _messages(world, thread["id"], "alice")
    assert all(m["author_kind"] != "agent" for m in messages)
    assert messages[-1]["body"] == "answer_withheld:channel_scope_not_shared"


def test_only_one_turn_can_be_admitted_per_thread_under_a_race(world):
    from src.repositories import chat_channel_repo
    from src.repositories.chat_channels_pg import ThreadBusy

    channel = _make_channel(world)
    thread = _thread(world, channel["id"])
    repo = chat_channel_repo()

    def admit(_):
        try:
            return repo.admit_turn(
                thread["id"],
                actor_user_id=world.people["alice"].id,
                message_id=None,
                kind="mention",
                lease_seconds=60,
                validate=lambda *_args: None,
            )
        except ThreadBusy:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(admit, range(8)))

    assert sum(1 for r in results if r is not None) == 1
    assert repo.running_turn_for_thread(thread["id"]) is not None


def test_a_turn_whose_lease_ran_out_is_fenced_and_frees_the_thread(world):
    from src.repositories import chat_channel_repo
    from src.repositories.chat_channels_pg import TurnFenced

    channel = _make_channel(world)
    thread = _thread(world, channel["id"])
    repo = chat_channel_repo()
    turn = repo.admit_turn(
        thread["id"],
        actor_user_id=world.people["alice"].id,
        message_id=None,
        kind="mention",
        lease_seconds=0,
        validate=lambda *_args: None,
    )

    with pytest.raises(TurnFenced):
        repo.publish_turn(turn["id"], attempt=turn["attempt"], body="late", validate=lambda *_args: None)
    assert [t["id"] for t in repo.expire_stale_turns()] == [turn["id"]]
    assert repo.running_turn_for_thread(thread["id"]) is None
    assert all(m["author_kind"] != "agent" for m in repo.list_messages(thread["id"]))
