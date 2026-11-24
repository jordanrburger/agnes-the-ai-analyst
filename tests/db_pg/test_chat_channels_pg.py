from __future__ import annotations

import asyncio
import contextlib
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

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
    monkeypatch.setenv("KAI_BROKER_MCP_ENABLED", "true")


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
        "scope": scope if scope is not None else [{"type": "data_package", "id": world.package_id}],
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
    def __init__(self, answer: str | Exception = "the answer", before_answer=None, finish: bool = True) -> None:
        from app.chat.config import ChatConfig

        self.config = ChatConfig(max_session_tokens=0)
        self.answer = answer
        self.before_answer = before_answer
        self.finish = finish
        self.sent: list[tuple[str, str, str | None, str | None]] = []
        self.killed: list[str] = []
        self.sinks: dict[str, object] = {}
        self.seat_ids: list[str] = []
        self._repo = SimpleNamespace(session_total_tokens=lambda _seat: 0)

    def active_count_for_user(self, _email: str) -> int:
        return 0

    def cap_counted_session_ids(self, _email: str) -> set[str]:
        return set()

    def get_live(self, _chat_id):
        return None

    def channel_seat_ids(self):
        return list(self.seat_ids)

    def channel_workdir_ids(self):
        return []

    def purge_channel_workdir(self, _chat_id):
        return None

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
        if self.finish:
            await sink.send_json({"type": "done", "turn_id": turn_id})
        else:
            await sink.close()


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
    _chat_id, prompt, sender, sent_turn = manager.sent[0]
    assert sender == world.people["bob"].email and sent_turn == turn_id
    assert "Carol: @analyst can I ask too?" in prompt and "Bob: @analyst how are sales?" in prompt
    assert "Alice: @analyst and margin?" not in prompt
    assert _call(world, "GET", f"/api/v1/chat-channel-turns/{turn_id}", "carol").json()["status"] == "done"

    again = _mention(world, thread["id"], "alice", "@analyst thanks, and margin?")
    assert again.status_code == 201
    _run_turn(manager, again.json()["turn"]["id"])
    second_prompt = manager.sent[1][1]
    assert "Alice: @analyst thanks, and margin?" in second_prompt and "Alice: @analyst and margin?" in second_prompt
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
        assert response.status_code == 204, response.text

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
    messages = repo.list_messages(thread["id"])
    assert all(m["author_kind"] != "agent" for m in messages)
    assert messages[-1]["body"] == "turn_failed:lease_expired"


def _running_seat(world, monkeypatch, who: str = "alice", *, session_id: str | None = None, scope=None):
    from app.auth.access import mint_channel_session_jwt
    from src.repositories import chat_channel_repo

    channel = _make_channel(world, scope=scope)
    _add_member(world, channel["id"], "bob")
    thread = _thread(world, channel["id"], who)
    manager = FakeManager()
    _install_manager(monkeypatch, manager)
    turn = _mention(world, thread["id"], who).json()["turn"]
    repo = chat_channel_repo()
    seat_id, _retired = repo.prepare_seat(
        turn_id=turn["id"],
        channel_id=channel["id"],
        agent_id=world.agent_id,
        new_session_id=session_id or f"chat_{uuid.uuid4().hex[:12]}",
        renew=False,
        epoch=repo.get_channel(channel["id"])["context_epoch"],
    )
    token = mint_channel_session_jwt(seat_id, turn["id"], 1)
    return SimpleNamespace(channel=channel, thread=thread, turn=turn, seat_id=seat_id, token=token)


def test_a_seat_credential_reaches_only_the_declared_scope_and_nothing_else(world, monkeypatch):
    seat = _running_seat(world, monkeypatch)
    bearer = _auth(seat.token)

    catalog = world.client.get("/api/v2/catalog", headers=bearer)
    assert catalog.status_code == 200, catalog.text
    assert {t["id"] for t in catalog.json()["tables"]} == {"t_sales", "t_margin"}

    assert world.client.get("/api/metrics", headers=bearer).status_code == 200

    internal = world.client.post("/api/query", headers=bearer, json={"sql": "SELECT * FROM agnes_sessions"})
    assert internal.status_code == 403 and internal.json()["detail"] == "channel_internal_tables_not_available"

    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id="t_hr", name="t_hr", source_type="local", query_mode="local", registered_by="admin1"
    )
    outside = world.client.post("/api/query", headers=bearer, json={"sql": "SELECT * FROM t_hr"})
    assert outside.status_code == 403, outside.text

    hidden = world.client.get("/api/v2/schema/t_hr", headers=bearer)
    assert hidden.status_code in (403, 404)

    for method, path in (
        ("GET", "/api/v1/chat-channels"),
        ("GET", "/api/v1/agents"),
    ):
        response = world.client.request(method, path, headers=bearer, json={} if method == "POST" else None)
        assert response.status_code == 401, (method, path, response.text)
        assert response.json()["detail"] == "channel_capability_not_allowed"


def test_a_channel_without_data_is_created_and_its_seat_reads_no_table(world, monkeypatch):
    seat = _running_seat(world, monkeypatch, scope=[])
    bearer = _auth(seat.token)

    declared = _call(world, "GET", f"/api/v1/chat-channels/{seat.channel['id']}/scope").json()["data"]
    assert declared == []
    assert _call(world, "GET", f"/api/v1/chat-channels/{seat.channel['id']}").json()["status"] == "open"

    catalog = world.client.get("/api/v2/catalog", headers=bearer)
    assert catalog.status_code == 200, catalog.text
    assert catalog.json()["tables"] == []
    refused = world.client.post("/api/query", headers=bearer, json={"sql": "SELECT * FROM t_sales"})
    assert refused.status_code == 403, refused.text


def test_a_seat_credential_stops_working_the_moment_its_turn_is_revoked(world, monkeypatch):
    seat = _running_seat(world, monkeypatch)
    bearer = _auth(seat.token)
    assert world.client.get("/api/v2/catalog", headers=bearer).status_code == 200

    stopped = _call(world, "POST", f"/api/v1/chat-channel-turns/{seat.turn['id']}/stop")
    assert stopped.status_code == 200 and stopped.json()["status"] == "cancelled"

    after = world.client.get("/api/v2/catalog", headers=bearer)
    assert after.status_code == 401 and after.json()["detail"] == "channel_turn_not_running"


def test_no_authenticated_route_outside_the_allowlist_serves_a_seat_credential(world, monkeypatch):
    import re

    from fastapi.routing import APIRoute

    from app.auth.dependencies import get_current_user
    from src.chat_channels.capabilities import channel_capability_allowed

    seat = _running_seat(world, monkeypatch)
    bearer = _auth(seat.token)

    def authenticates(dependant) -> bool:
        return dependant.call is get_current_user or any(authenticates(d) for d in dependant.dependencies)

    checked = 0
    for route in world.client.app.routes:
        if not isinstance(route, APIRoute) or not authenticates(route.dependant):
            continue
        path = re.sub(r"\{[^}]+\}", "x", route.path)
        for method in route.methods - {"HEAD", "OPTIONS"}:
            if channel_capability_allowed(method, path):
                continue
            response = world.client.request(
                method, path, headers=bearer, json={} if method != "GET" else None, follow_redirects=False
            )
            to_login = response.status_code in (302, 303, 307) and "/login" in response.headers.get("location", "")
            assert 400 <= response.status_code < 500 or to_login, (
                method,
                route.path,
                response.status_code,
                response.text[:200],
            )
            if response.status_code == 401:
                assert response.json().get("detail") in (
                    "channel_capability_not_allowed",
                    "Not authenticated",
                    "Missing or invalid Authorization header",
                ), (method, route.path, response.text[:200])
            checked += 1
    assert checked > 200


def test_a_row_policy_on_a_scope_table_seals_the_channel_until_it_is_removed(world, monkeypatch):
    from src.repositories import chat_channel_repo, table_registry_repo

    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)
    path = f"/api/v1/chat-channel-threads/{thread['id']}/messages"
    assert _call(world, "POST", path, "bob", json={"text": "before the policy"}).status_code == 201
    epoch = chat_channel_repo().get_channel(channel_id)["context_epoch"]

    table_registry_repo().set_access_policy("t_sales", "user_email = $user_email", None, "admin1")

    for who in ("alice", "bob"):
        sealed = _call(world, "GET", path, who)
        assert sealed.status_code == 409 and sealed.json()["detail"]["code"] == "channel_sealed"
    view = _call(world, "GET", f"/api/v1/chat-channels/{channel_id}", "alice").json()
    assert view["status"] == "sealed" and view["sealed_items"] == ["table:t_sales"]
    assert chat_channel_repo().get_channel(channel_id)["context_epoch"] == epoch + 1
    assert _add_member(world, channel_id, "carol").status_code in (409, 422)
    assert _call(world, "POST", path, "bob", json={"text": "after"}).status_code == 409

    table_registry_repo().set_access_policy("t_sales", None, None, "admin1")

    assert _call(world, "GET", path, "bob").status_code == 200
    assert chat_channel_repo().get_channel(channel_id)["context_epoch"] == epoch + 2


def test_a_new_epoch_starts_the_seat_from_the_visible_messages_not_from_old_context(world, monkeypatch):
    from src.repositories import chat_channel_repo, table_registry_repo

    channel = _make_channel(world)
    thread = _thread(world, channel["id"])
    manager = FakeManager("first")
    _install_manager(monkeypatch, manager)
    first = _mention(world, thread["id"], "alice", "@analyst one").json()["turn"]["id"]
    _run_turn(manager, first)
    seat_id = chat_channel_repo().seat_session_id(thread["id"])
    assert seat_id and manager.killed == []

    table_registry_repo().set_access_policy("t_sales", "user_email = $user_email", None, "admin1")
    assert _call(world, "GET", f"/api/v1/chat-channels/{channel['id']}", "alice").json()["status"] == "sealed"
    table_registry_repo().set_access_policy("t_sales", None, None, "admin1")
    assert _call(world, "GET", f"/api/v1/chat-channels/{channel['id']}", "alice").json()["status"] == "open"

    second = _mention(world, thread["id"], "alice", "@analyst two").json()["turn"]["id"]
    manager.answer = "second"
    _run_turn(manager, second)

    assert manager.killed == [seat_id]
    assert chat_channel_repo().seat_session_id(thread["id"]) != seat_id
    prompt = manager.sent[1][1]
    assert "Alice: @analyst one" in prompt and "Alice: @analyst two" in prompt
    assert (
        chat_channel_repo().get_thread(thread["id"])["seat_epoch"]
        == chat_channel_repo().get_channel(channel["id"])["context_epoch"]
    )


def test_channel_content_never_reaches_per_person_surfaces_exports_or_run_history(world, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from app.chat.session_export import export_chat_session_jsonl
    from src.db_pg import get_engine
    from src.repositories import chat_channel_repo, chat_message_repo, chat_session_repo
    import sqlalchemy as sa

    channel = _make_channel(world)
    _add_member(world, channel["id"], "bob")
    thread = _thread(world, channel["id"])
    manager = FakeManager("a team answer")
    _install_manager(monkeypatch, manager)
    turn_id = _mention(world, thread["id"], "bob").json()["turn"]["id"]
    _run_turn(manager, turn_id)
    seat_id = chat_channel_repo().seat_session_id(thread["id"])
    chat_message_repo().append_message(session_id=seat_id, role="assistant", content="a team answer")

    now = datetime.now(UTC)
    window = {"since": now - timedelta(days=1), "until": now + timedelta(days=1)}
    assert all(row["id"] != seat_id for row in chat_session_repo().list_completed_between(**window))
    assert all(s.id != seat_id for s in chat_session_repo().list_recently_active())
    assert export_chat_session_jsonl(seat_id) is None

    for who in ("alice", "bob", "carol", "admin"):
        response = _call(world, "GET", f"/api/v1/sessions/{seat_id}", who)
        assert response.status_code in (403, 404), (who, response.status_code)
        assert "a team answer" not in response.text
    for who in ("alice", "bob"):
        assert seat_id not in _call(world, "GET", "/api/v1/agent-conversations", who).text

    with get_engine().connect() as conn:
        runs = conn.execute(
            sa.text("SELECT COUNT(*) FROM agent_runs WHERE agent_id = :a"), {"a": world.agent_id}
        ).scalar()
    assert runs == 0


def test_the_turn_actor_not_the_seat_is_who_pays_and_who_the_broker_names(world, monkeypatch):
    from app.api.broker import _agent_and_caller_for_ticket
    from app.chat import channel_turns
    from app.chat.channel_seat import ChannelSeatRefused
    from src.repositories import chat_session_repo

    seat = _running_seat(world, monkeypatch, "bob")
    session = chat_session_repo().get_session(seat.seat_id)

    agent_row, caller_id = _agent_and_caller_for_ticket({"session_id": seat.seat_id}, session)
    assert agent_row["id"] == world.agent_id and caller_id == world.people["bob"].id

    channel_turns.assert_deliverable(session, seat.turn["id"], world.people["bob"].email)
    with pytest.raises(ChannelSeatRefused) as wrong_person:
        channel_turns.assert_deliverable(session, seat.turn["id"], world.people["alice"].email)
    assert wrong_person.value.code == "channel_actor_mismatch"
    with pytest.raises(ChannelSeatRefused):
        channel_turns.assert_deliverable(session, None, world.people["bob"].email)


def test_ticket_scopes_other_than_the_data_and_llm_ones_are_refused_for_a_seat(world, monkeypatch):
    from app.chat import channel_turns

    seat = _running_seat(world, monkeypatch)
    for scope in ("mcp", "data_apps", "foundation_mcp", "git"):
        assert (
            channel_turns.gate_broker_ticket({"session_id": seat.seat_id, "scope": scope})
            == "channel_ticket_scope_not_allowed"
        )
    assert channel_turns.gate_broker_ticket({"session_id": seat.seat_id, "scope": "main"}) is None
    assert channel_turns.gate_broker_ticket({"session_id": seat.seat_id, "scope": "llm"}) is None


def test_channel_routes_answer_a_typed_501_on_a_duckdb_instance(state_backend, seeded_app_both, channels_on):
    if state_backend != "duckdb":
        pytest.skip("only the frozen DuckDB backend refuses")
    response = seeded_app_both["client"].get("/api/v1/chat-channels", headers=_auth(seeded_app_both["admin_token"]))
    assert response.status_code == 501
    assert response.json()["error"] == "requires_postgres_backend"


def test_channel_routes_are_unreachable_while_the_switch_is_off(state_backend, seeded_app_both):
    response = seeded_app_both["client"].get("/api/v1/chat-channels", headers=_auth(seeded_app_both["analyst_token"]))
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "chat_channels_disabled"
    allow = seeded_app_both["client"].put(
        "/api/v1/agents/any/allow-in-channels",
        headers=_auth(seeded_app_both["analyst_token"]),
        json={"allowed": True},
    )
    assert allow.status_code == 404
    assert allow.json()["detail"]["code"] == "chat_channels_disabled"


def test_the_prompt_always_carries_the_triggering_message_within_the_history_cap(world, monkeypatch):
    from app.chat import channel_turns

    monkeypatch.setattr(channel_turns, "PROMPT_HISTORY_MAX_MESSAGES", 2)
    channel = _make_channel(world)
    thread = _thread(world, channel["id"])
    manager = FakeManager("ok")
    _install_manager(monkeypatch, manager)
    for text in ("chatter one", "chatter two", "chatter three"):
        stored = _call(
            world, "POST", f"/api/v1/chat-channel-threads/{thread['id']}/messages", "alice", json={"text": text}
        )
        assert stored.status_code == 201, stored.text
    turn_id = _mention(world, thread["id"], "alice", "@analyst now?").json()["turn"]["id"]

    _run_turn(manager, turn_id)

    prompt = manager.sent[0][1]
    assert "Alice: @analyst now?" in prompt and "chatter three" in prompt
    assert "chatter two" not in prompt and "chatter one" not in prompt


def test_a_failed_turn_leaves_no_context_behind_and_the_next_turn_gets_a_new_seat_with_the_questions(
    world, monkeypatch
):
    from src.repositories import chat_channel_repo, chat_session_repo, table_registry_repo

    channel = _make_channel(world)
    thread = _thread(world, channel["id"])
    manager = FakeManager(RuntimeError("boom"))
    _install_manager(monkeypatch, manager)
    first = _mention(world, thread["id"], "alice", "@analyst one").json()["turn"]["id"]
    _run_turn(manager, first)
    repo = chat_channel_repo()
    failed_seat = repo.seat_session_id(thread["id"])
    assert repo.get_turn(first)["status"] == "failed" and repo.get_turn(first)["seat_session_id"] == failed_seat
    assert repo.get_thread(thread["id"])["seat_fed_seq"] == 0

    manager.answer = "second answer"
    second = _mention(world, thread["id"], "alice", "@analyst two").json()["turn"]["id"]
    _run_turn(manager, second)

    new_seat = repo.seat_session_id(thread["id"])
    assert new_seat != failed_seat and failed_seat in manager.killed
    assert chat_session_repo().get_session(failed_seat).archived is True
    assert repo.get_turn(second)["seat_session_id"] == new_seat
    assert "Alice: @analyst one" in manager.sent[1][1] and "Alice: @analyst two" in manager.sent[1][1]
    assert repo.get_turn(second)["status"] == "done"

    manager.answer = "third answer"
    third = _mention(world, thread["id"], "alice", "@analyst three").json()["turn"]["id"]
    _run_turn(manager, third)
    assert repo.seat_session_id(thread["id"]) == new_seat
    assert "second answer" not in manager.sent[2][1]

    table_registry_repo().set_access_policy("t_sales", "user_email = $user_email", None, "admin1")
    assert _call(world, "GET", f"/api/v1/chat-channels/{channel['id']}", "alice").json()["status"] == "sealed"
    table_registry_repo().set_access_policy("t_sales", None, None, "admin1")
    assert _call(world, "GET", f"/api/v1/chat-channels/{channel['id']}", "alice").json()["status"] == "open"
    manager.answer = "fourth answer"
    fourth = _mention(world, thread["id"], "alice", "@analyst explain your second option").json()["turn"]["id"]
    _run_turn(manager, fourth)
    assert repo.seat_session_id(thread["id"]) != new_seat
    assert "You (your earlier answer): second answer" in manager.sent[3][1]
    assert "You (your earlier answer): third answer" in manager.sent[3][1]


def test_an_answer_whose_sink_closed_without_completing_is_never_published(world, monkeypatch):
    from src.repositories import chat_channel_repo

    channel = _make_channel(world)
    thread = _thread(world, channel["id"])
    manager = FakeManager("half an ans", finish=False)
    _install_manager(monkeypatch, manager)
    turn_id = _mention(world, thread["id"], "alice").json()["turn"]["id"]

    _run_turn(manager, turn_id)

    turn = chat_channel_repo().get_turn(turn_id)
    assert turn["status"] == "failed" and turn["refusal_code"] == "turn_interrupted"
    assert all(m["author_kind"] != "agent" for m in _messages(world, thread["id"]))


def _real_manager(tmp_path, handle):
    from unittest.mock import AsyncMock, MagicMock

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager

    bundled = tmp_path / "bundled"
    bundled.mkdir(exist_ok=True)
    (bundled / "CLAUDE.md").write_text("d")
    repo = ChatRepository(None)
    workdir = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    provider = MagicMock()
    provider.spawn = AsyncMock(return_value=handle)
    return ChatManager(
        provider=provider,
        workdir_mgr=workdir,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )


def test_the_lifecycle_sweep_frees_a_thread_whose_turn_went_stale_while_no_seat_was_live(world, monkeypatch, tmp_path):
    from src.repositories import chat_channel_repo
    from tests.chat_fakes import FakeHandle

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
    manager = _real_manager(tmp_path, FakeHandle())
    assert not manager._live

    asyncio.run(manager._sweep_channel_turns())

    assert repo.get_turn(turn["id"])["status"] == "failed"
    assert repo.running_turn_for_thread(thread["id"]) is None


def test_a_seat_on_the_real_manager_streams_nothing_to_members_and_runs_as_the_actor(world, monkeypatch, tmp_path):
    from app.chat.channel_seat import ChannelSeatRefused
    from app.chat.channel_turns import run_channel_turn
    from app.chat.manager import SinkEntry
    from app.chat.turn_context import read_turn
    from app.coordination.factory import coordination
    from src.db_pg import get_engine
    from src.repositories import chat_channel_repo
    from tests.chat_fakes import FakeHandle, FakeWS, _wait_until
    import sqlalchemy as sa

    monkeypatch.setenv("AGNES_CHAT_PROVIDER", "docker")
    channel = _make_channel(world)
    _add_member(world, channel["id"], "bob")
    thread = _thread(world, channel["id"])
    _install_manager(monkeypatch, FakeManager())
    turn_id = _mention(world, thread["id"], "bob", "@analyst totals?").json()["turn"]["id"]

    handle = FakeHandle()
    manager = _real_manager(tmp_path, handle)
    leak = FakeWS()
    seen = {}

    async def feeder():
        await _wait_until(lambda: any(b'"user_msg"' in line for line in handle._stdin_buf))
        seat_id = chat_channel_repo().seat_session_id(thread["id"])
        live = manager._live[seat_id]
        seen["email"] = live.user_email
        seen["record"] = read_turn(seat_id)
        live.sinks.append(SinkEntry(participant_email="member@test.com", sink=leak))
        handle.emit({"type": "token", "text": "partial secret"})
        handle.emit({"type": "assistant_message", "content": "Team answer", "tokens_in": 1, "tokens_out": 1})
        handle.emit({"type": "done"})

    async def scenario():
        feeder_task = asyncio.create_task(feeder())
        await run_channel_turn(manager, turn_id)
        await feeder_task
        seat_id = chat_channel_repo().seat_session_id(thread["id"])
        with pytest.raises(ChannelSeatRefused) as attach_refused:
            await manager.attach(seat_id, FakeWS())
        with pytest.raises(ChannelSeatRefused):
            await manager.add_sink(seat_id, FakeWS(), world.people["bob"].email)
        with pytest.raises(ChannelSeatRefused) as ended:
            await manager.send_user_message(seat_id, "again", sender_email=world.people["bob"].email, turn_id=turn_id)
        await manager.kill(seat_id, reason="test_done")
        handle.emit_eof()
        return seat_id, attach_refused.value.code, ended.value.code

    seat_id, attach_code, ended_code = asyncio.run(scenario())

    assert attach_code == "channel_seat_not_attachable" and ended_code == "channel_turn_not_running"
    assert leak.sent == []
    assert coordination().stream_read(f"chat-out:{seat_id}") == []
    assert seen["email"] == world.people["bob"].email
    assert seen["record"].user_id == world.people["bob"].id
    usage = manager._repo.daily_usage_by_model(world.people["bob"].email)
    assert len(usage) == 1 and usage[0]["spend_usd"] > 0
    tickets = [json.loads(line) for line in handle._stdin_buf if b'"ticket_push"' in line]
    assert tickets and set(tickets[0]) == {"type", "main"}
    messages = _messages(world, thread["id"], "bob")
    assert [m["body"] for m in messages if m["author_kind"] == "agent"] == ["Team answer"]
    assert "partial secret" not in str(messages)
    with get_engine().connect() as conn:
        runs = conn.execute(
            sa.text("SELECT COUNT(*) FROM agent_runs WHERE agent_id = :a"), {"a": world.agent_id}
        ).scalar()
        persona = (tmp_path / "data" / "channel_sessions" / seat_id / "CLAUDE.md").read_text()
    assert runs == 0
    assert "Team channel" in persona


def test_the_agent_losing_a_scope_item_starts_a_new_context_epoch(world):
    from src.repositories import chat_channel_repo, resource_grants_repo

    channel = _make_channel(world)
    repo = chat_channel_repo()
    epoch = repo.get_channel(channel["id"])["context_epoch"]
    assert _call(world, "GET", f"/api/v1/chat-channels/{channel['id']}", "alice").status_code == 200
    assert repo.get_channel(channel["id"])["context_epoch"] == epoch

    for grant in resource_grants_repo().list_all(resource_type="data_package"):
        if grant["resource_id"] == world.package_id:
            resource_grants_repo().delete(grant["id"])

    view = _call(world, "GET", f"/api/v1/chat-channels/{channel['id']}", "alice").json()
    assert view["status"] in ("blocked", "agent_unavailable")
    refreshed = repo.get_channel(channel["id"])
    assert refreshed["context_epoch"] == epoch + 1 and refreshed["agent_gap"].startswith("agent_lost:")


def test_erasing_a_channel_revokes_seat_tickets_and_the_gateway_sweep_kills_the_orphaned_seat(world, monkeypatch):
    from app.chat.channel_turns import gate_broker_ticket, sweep_channel_turns
    from src.repositories import ticket_repo

    seat = _running_seat(world, monkeypatch)
    ticket = ticket_repo().mint(seat.seat_id, "main")
    assert gate_broker_ticket({"session_id": seat.seat_id, "scope": "main"}) is None

    manager = FakeManager()
    manager.seat_ids = [seat.seat_id]
    _install_manager(monkeypatch, manager)
    erased = _call(world, "DELETE", f"/api/v1/chat-channels/{seat.channel['id']}")
    assert erased.status_code == 204

    assert ticket_repo().resolve(ticket) is None
    asyncio.run(sweep_channel_turns(manager))
    assert manager.killed == [seat.seat_id]


def test_an_answer_is_withheld_when_the_agent_lost_part_of_its_scope_during_the_turn(world, monkeypatch):
    from src.repositories import agents_repo, chat_channel_repo

    def narrow_the_agent():
        agents_repo().update(world.agent_id, tables_mode="selected")
        agents_repo().set_scope(world.agent_id, [("table", "t_sales")])

    channel = _make_channel(world)
    thread = _thread(world, channel["id"])
    manager = FakeManager("an answer about margin", before_answer=narrow_the_agent)
    _install_manager(monkeypatch, manager)
    turn_id = _mention(world, thread["id"], "alice").json()["turn"]["id"]

    _run_turn(manager, turn_id)

    turn = chat_channel_repo().get_turn(turn_id)
    assert turn["status"] == "refused" and turn["refusal_code"] == "context_epoch_changed"
    assert all(m["author_kind"] != "agent" for m in _messages(world, thread["id"]))


def test_two_simultaneous_mentions_by_one_person_cannot_both_pass_the_concurrency_cap(world):
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from src.repositories import chat_channel_repo
    from src.repositories.chat_channels_pg import ActorCapReached

    channel = _make_channel(world)
    first = _thread(world, channel["id"])
    second = _thread(world, channel["id"])
    repo = chat_channel_repo()
    started: list[str] = []
    arrivals = threading.Condition()

    def slow_validate(*_args):
        with arrivals:
            arrivals.wait_for(lambda: len(started) == 2, timeout=5)

    def admit(thread_id: str) -> str:
        with arrivals:
            started.append(thread_id)
            arrivals.notify_all()
        try:
            repo.admit_turn(
                thread_id,
                actor_user_id=world.people["alice"].id,
                message_id=None,
                kind="mention",
                lease_seconds=60,
                validate=slow_validate,
                actor_cap=(1, 0),
            )
        except ActorCapReached:
            return "cap"
        return "admitted"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = sorted(pool.map(admit, [first["id"], second["id"]]))

    assert outcomes == ["admitted", "cap"]


def test_the_sweep_purges_the_workdirs_of_retired_and_erased_seats_only(world, monkeypatch, tmp_path):
    from tests.chat_fakes import FakeHandle

    seat = _running_seat(world, monkeypatch)
    manager = _real_manager(tmp_path, FakeHandle())
    root = tmp_path / "data" / "channel_sessions"
    orphan = "chat_" + uuid.uuid4().hex[:12]
    for name in (seat.seat_id, orphan):
        (root / name / "work").mkdir(parents=True)

    asyncio.run(manager._sweep_channel_turns())

    assert (root / seat.seat_id).is_dir() and not (root / orphan).exists()


def test_a_kai_mention_is_refused_while_the_engine_tool_broker_is_off(world, monkeypatch):
    channel = _make_channel(world)
    thread = _thread(world, channel["id"])
    _install_manager(monkeypatch, FakeManager())
    monkeypatch.setenv("KAI_BROKER_MCP_ENABLED", "false")

    refused = _mention(world, thread["id"])

    assert refused.status_code == 503 and refused.json()["detail"]["code"] == "channel_tools_unavailable"
    assert refused.json()["detail"]["message"]["body"].startswith("@analyst")


def test_a_seat_on_the_kai_engine_is_served_only_the_channel_tools(world, monkeypatch):
    import gzip
    import io
    import tarfile

    from src.chat_channels.mcp_tools import CHANNEL_TOOLS
    from src.repositories import ticket_repo

    monkeypatch.setenv("KAI_HOST_JWT_SECRET", "k" * 40)
    monkeypatch.setenv("KAI_BROKER_MCP_ENABLED", "true")
    seat = _running_seat(world, monkeypatch, session_id=str(uuid.uuid4()))
    mcp_ticket = ticket_repo().mint(seat.seat_id, "kai_mcp")
    credential = ticket_repo().mint(seat.seat_id, "kai_session", ttl_seconds=3600)

    def rpc(method: str, params: dict | None = None):
        body: dict = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            body["params"] = params
        return world.client.post("/api/kai/mcp", headers=_auth(mcp_ticket), json=body)

    listed = rpc("tools/list").json()["result"]["tools"]
    assert {tool["name"] for tool in listed} == {tool.name for tool in CHANNEL_TOOLS}
    assert all(tool["annotations"]["readOnlyHint"] is True for tool in listed)
    odd = world.client.post(
        "/api/kai/mcp",
        headers=_auth(mcp_ticket),
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": ["x"]}},
    )
    assert odd.status_code == 200 and odd.json()["result"]["protocolVersion"]

    unknown = rpc("tools/call", {"name": "remember", "arguments": {"text": "x"}}).json()
    assert unknown["error"]["code"] == -32602 and "result" not in unknown

    catalog = rpc("tools/call", {"name": "catalog", "arguments": {}}).json()["result"]
    assert catalog["isError"] is False and "t_sales" in catalog["content"][0]["text"]

    for name, arguments in (
        ("query", {"sql": "SELECT * FROM agnes_sessions"}),
        ("schema", {"table": "../../admin/users"}),
        ("collection_get", {"collection_id": "a/../../admin"}),
        ("query", {"sql": "SELECT 1", "extra": True}),
    ):
        refused = rpc("tools/call", {"name": name, "arguments": arguments}).json()["result"]
        assert refused["isError"] is True, (name, arguments)

    paged = rpc(
        "tools/call",
        {"name": "collection_files", "arguments": {"collection_id": "nope", "offset": 5, "limit": 5}},
    ).json()["result"]
    assert "invalid arguments" not in paged["content"][0]["text"]

    tickets = world.client.post("/api/kai/tickets", headers=_auth(credential))
    assert tickets.status_code == 200 and set(tickets.json()) == {"llm", "mcp", "otlp"}

    workspace = world.client.get("/api/kai/workspace", headers=_auth(credential))
    assert workspace.status_code == 200
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(workspace.content))) as archive:
        assert archive.getnames() == ["CLAUDE.md"]
        assert b"Team channel" in archive.extractfile("CLAUDE.md").read()

    stopped = _call(world, "POST", f"/api/v1/chat-channel-turns/{seat.turn['id']}/stop")
    assert stopped.status_code == 200
    assert rpc("tools/list").status_code == 401
    after = world.client.post("/api/kai/tickets", headers=_auth(credential))
    assert after.status_code == 403 and after.json()["detail"] == "channel_turn_not_running"


def _rail(world, who: str = "alice"):
    return _call(world, "GET", "/api/v1/chat-channels/rail", who)


def _rail_channel(world, channel_id: str, who: str = "alice") -> dict | None:
    response = _rail(world, who)
    assert response.status_code == 200, response.text
    for group in response.json()["data"]:
        for row in group["channels"]:
            if row["id"] == channel_id:
                return row
    return None


def _post(world, thread_id: str, who: str = "alice", text: str = "hello") -> dict:
    response = _call(world, "POST", f"/api/v1/chat-channel-threads/{thread_id}/messages", who, json={"text": text})
    assert response.status_code == 201, response.text
    return response.json()["message"]


def _read(world, thread_id: str, who: str, seq: int):
    return _call(world, "POST", f"/api/v1/chat-channel-threads/{thread_id}/read", who, json={"seq": seq})


def test_the_rail_groups_channels_by_agent_and_unread_follows_read_marks(world):
    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)
    for text in ("one", "two", "three"):
        _post(world, thread["id"], "alice", text)

    rail = _rail(world, "bob").json()
    assert rail["source"] == "server"
    assert len(rail["data"]) == 1
    group = rail["data"][0]
    assert group["agent_id"] == world.agent_id and group["agent_name"] == "Analyst"
    assert group["channels"] == [
        {
            "id": channel_id,
            "name": "Pricing",
            "unread": 3,
            "blocked": False,
            "sealed": False,
            "mentioned": False,
            "kind": None,
            "agent_channel": False,
        }
    ]
    assert _rail_channel(world, channel_id, "alice")["unread"] == 0

    marked = _read(world, thread["id"], "bob", 2)
    assert marked.status_code == 200 and marked.json()["read_seq"] == 2 and marked.json()["unread"] == 1
    assert _read(world, thread["id"], "bob", 1).json()["read_seq"] == 2
    assert _rail_channel(world, channel_id, "bob")["unread"] == 1

    beyond = _read(world, thread["id"], "bob", 99)
    assert beyond.status_code == 422
    assert beyond.json()["detail"] == {"code": "read_beyond_thread", "last_seq": 3}
    assert _read(world, thread["id"], "carol", 1).status_code == 404

    page = _call(world, "GET", f"/api/v1/chat-channel-threads/{thread['id']}/messages", "bob").json()
    assert page["last_seq"] == 3 and page["read_seq"] == 2 and page["thread_closed"] is False and page["turn"] is None
    listed = _call(world, "GET", f"/api/v1/chat-channels/{channel_id}/threads", "bob").json()["data"][0]
    assert listed["unread"] == 1 and listed["read_seq"] == 2


def test_a_new_member_starts_at_every_threads_last_message_and_a_rejoin_starts_over(world):
    from src.repositories import chat_channel_repo

    channel = _make_channel(world)
    channel_id = channel["id"]
    open_thread = _thread(world, channel_id)
    closed_thread = _thread(world, channel_id)
    _post(world, open_thread["id"], "alice", "a")
    _post(world, open_thread["id"], "alice", "b")
    _post(world, closed_thread["id"], "alice", "c")
    closed = _call(world, "PATCH", f"/api/v1/chat-channel-threads/{closed_thread['id']}", json={"closed": True})
    assert closed.status_code == 200, closed.text

    _add_member(world, channel_id, "bob")
    bob = world.people["bob"].id
    baseline = chat_channel_repo().get_member(channel_id, bob)["joined_seq_by_thread"]
    assert baseline == {open_thread["id"]: 2, closed_thread["id"]: 1}
    assert _rail_channel(world, channel_id, "bob")["unread"] == 0

    _post(world, open_thread["id"], "alice", "d")
    assert _rail_channel(world, channel_id, "bob")["unread"] == 1
    assert _add_member(world, channel_id, "bob").status_code == 201
    assert chat_channel_repo().get_member(channel_id, bob)["joined_seq_by_thread"] == baseline
    assert _rail_channel(world, channel_id, "bob")["unread"] == 1

    removed = _call(world, "DELETE", f"/api/v1/chat-channels/{channel_id}/members/{bob}")
    assert removed.status_code == 204
    _post(world, open_thread["id"], "alice", "e")
    assert _add_member(world, channel_id, "bob").status_code == 201
    assert chat_channel_repo().get_member(channel_id, bob)["joined_seq_by_thread"][open_thread["id"]] == 4
    assert _rail_channel(world, channel_id, "bob")["unread"] == 0

    later = _thread(world, channel_id)
    _post(world, later["id"], "alice", "f")
    assert _rail_channel(world, channel_id, "bob")["unread"] == 1


def test_a_join_that_races_a_post_gets_an_exact_baseline(world):
    import threading

    from src.repositories import chat_channel_repo
    from tests._wait import wait_until

    channel = _make_channel(world)
    channel_id = channel["id"]
    thread = _thread(world, channel_id)
    _post(world, thread["id"], "alice", "before")
    repo = chat_channel_repo()
    holding = threading.Event()
    release = threading.Event()

    def hold_the_lock(*_args) -> None:
        holding.set()
        assert release.wait(timeout=10)

    def post() -> dict:
        return repo.post_message(
            thread["id"],
            author_user_id=world.people["alice"].id,
            body="during",
            mentions_agent=False,
            precheck=hold_the_lock,
        )

    def join() -> dict:
        return repo.add_member(
            channel_id, world.people["bob"].id, role="member", added_by_user_id=world.people["alice"].id, max_members=50
        )

    def join_is_waiting_for_the_lock() -> bool:
        with repo._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                        "AND query LIKE '%FROM chat_channels WHERE id%FOR UPDATE%'"
                    )
                ).first()
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        posting = pool.submit(post)
        assert holding.wait(timeout=10)
        joining = pool.submit(join)
        wait_until(join_is_waiting_for_the_lock)
        release.set()
        posted = posting.result(timeout=10)
        joining.result(timeout=10)

    assert posted["seq"] == 2
    joined = repo.get_member(channel_id, world.people["bob"].id)
    assert joined["joined_seq_by_thread"] == {thread["id"]: 2}
    assert _rail_channel(world, channel_id, "bob")["unread"] == 0


def test_unread_and_thread_content_follow_what_each_person_may_read(world):
    from src.repositories import table_registry_repo, user_group_members_repo, user_groups_repo

    _grant_scope(world, "carol")
    channel = _make_channel(world)
    channel_id = channel["id"]
    for who in ("bob", "carol"):
        _add_member(world, channel_id, who)
    thread = _thread(world, channel_id)
    path = f"/api/v1/chat-channel-threads/{thread['id']}/messages"
    _post(world, thread["id"], "alice", "first")

    user_group_members_repo().remove_member(world.people["bob"].id, world.data_group_id)
    _post(world, thread["id"], "alice", "second")

    bob_row = _rail_channel(world, channel_id, "bob")
    assert bob_row["blocked"] is True and bob_row["unread"] == 0
    for denied in (
        _call(world, "GET", path, "bob"),
        _call(world, "GET", f"/api/v1/chat-channels/{channel_id}/threads", "bob"),
        _read(world, thread["id"], "bob", 1),
    ):
        assert denied.status_code == 409 and denied.json()["detail"]["code"] == "channel_scope_not_shared"
    carol_row = _rail_channel(world, channel_id, "carol")
    assert carol_row["blocked"] is True and carol_row["unread"] == 2
    assert _read(world, thread["id"], "carol", 2).json()["unread"] == 0
    assert _rail_channel(world, channel_id, "carol")["unread"] == 0

    removed = _call(world, "DELETE", f"/api/v1/chat-channels/{channel_id}/members/{world.people['carol'].id}")
    assert removed.status_code == 204
    assert _rail_channel(world, channel_id, "carol") is None
    assert _call(world, "GET", path, "carol").status_code == 404
    assert _read(world, thread["id"], "carol", 2).status_code == 404

    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    user_group_members_repo().add_member(world.people["bob"].id, world.data_group_id, source="admin", added_by="admin1")
    user_group_members_repo().remove_member(world.people["bob"].id, everyone["id"])
    assert _rail(world, "bob").status_code == 403
    assert _call(world, "GET", path, "bob").status_code == 403

    user_group_members_repo().add_member(world.people["bob"].id, everyone["id"], source="system_seed")
    table_registry_repo().set_access_policy("t_sales", "user_email = $user_email", None, "admin1")
    for who in ("alice", "bob"):
        sealed = _rail_channel(world, channel_id, who)
        assert sealed["sealed"] is True and sealed["unread"] == 0
        assert _call(world, "GET", path, who).json()["detail"]["code"] == "channel_sealed"
        assert _read(world, thread["id"], who, 1).json()["detail"]["code"] == "channel_sealed"


def test_a_post_moves_the_authors_mark_even_when_the_mention_is_refused(world, monkeypatch):
    _install_manager(monkeypatch, FakeManager())
    _grant_scope(world, "carol")
    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "carol")
    thread = _thread(world, channel_id)
    _post(world, thread["id"], "alice", "one")
    _post(world, thread["id"], "alice", "two")
    assert _rail_channel(world, channel_id, "carol")["unread"] == 2

    refused = _mention(world, thread["id"], "carol", "@analyst may I ask?")

    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "mention_requires_agent_access"
    assert _rail_channel(world, channel_id, "carol")["unread"] == 0
    page = _call(world, "GET", f"/api/v1/chat-channel-threads/{thread['id']}/messages", "carol").json()
    assert page["read_seq"] == 3 and page["last_seq"] == 3


def test_the_agent_and_scope_options_offer_only_what_the_caller_and_the_agent_may_use(world):
    from src.repositories import table_registry_repo

    _allow_agent(world)
    mine = _call(world, "GET", "/api/v1/chat-channels/agent-options", "alice").json()["data"]
    assert [a["slug"] for a in mine] == ["analyst"] and mine[0]["id"] == world.agent_id
    assert [a["slug"] for a in _call(world, "GET", "/api/v1/chat-channels/agent-options", "bob").json()["data"]] == [
        "analyst"
    ]
    assert _call(world, "GET", "/api/v1/chat-channels/agent-options", "carol").json()["data"] == []
    assert _call(world, "GET", "/api/v1/chat-channels/agent-options/analyst/scope", "carol").status_code == 404

    options = _call(world, "GET", f"/api/v1/chat-channels/agent-options/{world.agent_id}/scope", "bob").json()
    assert [p["id"] for p in options["data_packages"]] == [world.package_id]
    assert {t["id"] for t in options["tables"]} == {"t_sales", "t_margin"}

    table_registry_repo().set_access_policy("t_margin", "user_email = $user_email", None, "admin1")
    restricted = _call(world, "GET", "/api/v1/chat-channels/agent-options/analyst/scope", "alice").json()
    assert restricted["data_packages"] == []
    assert {t["id"] for t in restricted["tables"]} == {"t_sales"}

    _allow_agent(world, False)
    assert _call(world, "GET", "/api/v1/chat-channels/agent-options", "alice").json()["data"] == []
    off = _call(world, "GET", "/api/v1/chat-channels/agent-options/analyst/scope", "alice")
    assert off.status_code == 403 and off.json()["detail"]["code"] == "agent_not_allowed_in_channels"


def test_the_agent_owner_sees_the_names_of_only_the_channels_they_belong_to(world):
    _allow_agent(world)
    mine = _make_channel(world, name="Pricing")
    bob_channel = _call(
        world,
        "POST",
        "/api/v1/chat-channels",
        "bob",
        json={"name": "Bobs", "agent": world.agent_id, "scope": [{"type": "data_package", "id": world.package_id}]},
    )
    assert bob_channel.status_code == 201, bob_channel.text

    view = _call(world, "GET", "/api/v1/agents/analyst/allow-in-channels", "alice").json()

    assert view["channel_count"] == 2
    assert view["channels"] == [{"id": mine["id"], "name": "Pricing"}]


def test_thread_state_is_content_free_and_goes_dark_for_anyone_who_is_not_a_live_member(world):
    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)
    _post(world, thread["id"], "alice", "secret plan")
    path = f"/api/v1/chat-channel-threads/{thread['id']}/state"

    seen = _call(world, "GET", path, "bob")
    assert seen.status_code == 200
    assert seen.json() == {"source": "server", "last_seq": 1, "read_seq": 0, "thread_closed": False, "turn": None}
    assert "secret plan" not in seen.text

    outsider = _call(world, "GET", path, "carol")
    assert outsider.status_code == 404 and outsider.json()["detail"]["code"] == "thread_not_found"

    removed = _call(world, "DELETE", f"/api/v1/chat-channels/{channel_id}/members/{world.people['bob'].id}")
    assert removed.status_code == 204
    gone = _call(world, "GET", path, "bob")
    assert gone.status_code == 404 and gone.json() == outsider.json()
    assert "secret plan" not in gone.text


def test_a_refused_thread_state_is_not_remembered_once_access_is_back(world):
    from src.repositories import user_group_members_repo

    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)
    path = f"/api/v1/chat-channel-threads/{thread['id']}/state"
    user_group_members_repo().remove_member(world.people["bob"].id, world.data_group_id)

    refused = _call(world, "GET", path, "bob")
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "channel_scope_not_shared"

    _grant_scope(world, "bob")
    assert _call(world, "GET", path, "bob").status_code == 200


def test_a_person_mention_notifies_a_current_member_once_and_marks_the_rail_until_read(world):
    from src.repositories import notifications_inbox_repo

    channel = _make_channel(world)
    channel_id = channel["id"]
    _add_member(world, channel_id, "bob")
    thread = _thread(world, channel_id)

    posted = _call(
        world,
        "POST",
        f"/api/v1/chat-channel-threads/{thread['id']}/messages",
        "alice",
        json={"text": "@bob please look, @bob again. @carol and @alice too"},
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["turn"] is None

    def mentions(user_id: str) -> list[dict]:
        rows = notifications_inbox_repo().list_for_user(user_id, limit=50)
        return [r for r in rows if r["kind"] == "channel_mention"]

    bob_rows = mentions(world.people["bob"].id)
    assert len(bob_rows) == 1
    assert thread["id"] in bob_rows[0]["url"]
    notice = json.dumps({k: bob_rows[0].get(k) for k in ("title", "body")})
    assert "please look" not in notice and channel["name"] not in notice and thread["title"] not in notice
    assert mentions(world.people["carol"].id) == []
    assert mentions(world.people["alice"].id) == []

    assert _rail_channel(world, channel_id, "bob")["mentioned"] is True
    assert _rail_channel(world, channel_id, "alice")["mentioned"] is False

    _read(world, thread["id"], "bob", posted.json()["message"]["seq"])
    assert _rail_channel(world, channel_id, "bob")["mentioned"] is False


def test_an_archived_channel_refuses_a_rename_and_a_new_description_but_a_second_archive_stays_quiet(world):
    channel = _make_channel(world)
    channel_id = channel["id"]
    path = f"/api/v1/chat-channels/{channel_id}"

    assert _call(world, "PATCH", path, json={"archived": True}).status_code == 200

    for body in ({"name": "Renamed"}, {"description": "Edited"}, {"name": "Renamed", "archived": True}):
        refused = _call(world, "PATCH", path, json=body)
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"]["code"] == "channel_archived"

    assert _call(world, "PATCH", path, json={"archived": True}).status_code == 200
    kept = _call(world, "GET", path).json()
    assert kept["name"] == channel["name"] and kept["archived_at"] is not None
