from __future__ import annotations

import contextlib
import itertools
import json
import uuid
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

OWNER = "owner@test.com"
GRANTEE = "grantee@test.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("agent conversations are Postgres-only")
    from app.auth.jwt import create_access_token
    from src.repositories import (
        agents_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    users_repo().create(id="owner1", email=OWNER, name="owner1")
    users_repo().create(id="grantee1", email=GRANTEE, name="grantee1")
    everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
    for uid in ("owner1", "grantee1"):
        with contextlib.suppress(Exception):
            user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    with contextlib.suppress(Exception):
        resource_grants_repo().create(everyone["id"], "chat", "chat", assigned_by="test")
    agent_id = str(uuid.uuid4())
    agents_repo().create(id=agent_id, owner_user_id="owner1", name="Researcher", slug="researcher")
    shared = user_groups_repo().create(name=f"share-{uuid.uuid4().hex[:6]}", created_by="admin1")
    user_group_members_repo().add_member("grantee1", shared["id"], source="admin", added_by="admin1")
    resource_grants_repo().create(shared["id"], "agent", agent_id, assigned_by="admin1")
    return SimpleNamespace(
        client=seeded_app_both["client"],
        agent_id=agent_id,
        owner_token=create_access_token("owner1", OWNER),
        grantee_token=create_access_token("grantee1", GRANTEE),
    )


def test_ensure_main_is_one_conversation_under_a_race(world):
    from src.repositories import agent_conversation_repo

    repo = agent_conversation_repo()
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _: repo.ensure_main(user_email=GRANTEE, agent_id=world.agent_id), range(8)))

    assert len({session.id for session, _ in results}) == 1
    assert sum(1 for _, created in results if created) == 1
    assert repo.get_main(OWNER, world.agent_id) is None


def test_agent_owner_cannot_reach_another_persons_main_conversation(world):
    from src.repositories import agent_conversation_repo

    session, _ = agent_conversation_repo().ensure_main(user_email=GRANTEE, agent_id=world.agent_id)

    own = world.client.get(f"/api/v1/sessions/{session.id}", headers=_auth(world.grantee_token))
    owner = world.client.get(f"/api/v1/sessions/{session.id}", headers=_auth(world.owner_token))
    refused = world.client.delete(f"/api/v1/sessions/{session.id}", headers=_auth(world.grantee_token))

    assert own.status_code == 200
    assert owner.status_code == 404
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "main_conversation"


def test_history_pages_back_to_the_oldest_message(world):
    from src.repositories import agent_conversation_repo, chat_message_repo

    session, _ = agent_conversation_repo().ensure_main(user_email=GRANTEE, agent_id=world.agent_id)
    for index in range(5):
        chat_message_repo().append_message(session_id=session.id, role="user", content=f"m{index}")

    url = f"/api/v1/sessions/{session.id}"
    headers = _auth(world.grantee_token)
    first = world.client.get(url, params={"direction": "backward", "limit": 2}, headers=headers).json()
    second = world.client.get(
        url, params={"direction": "backward", "limit": 2, "cursor": first["next_cursor"]}, headers=headers
    ).json()
    last = world.client.get(
        url, params={"direction": "backward", "limit": 2, "cursor": second["next_cursor"]}, headers=headers
    ).json()
    everything = world.client.get(url, headers=headers).json()

    assert [m["content"] for m in first["messages"]] == ["m3", "m4"]
    assert [m["content"] for m in second["messages"]] == ["m1", "m2"]
    assert [m["content"] for m in last["messages"]] == ["m0"] and last["next_cursor"] is None
    assert [m["content"] for m in everything["messages"]] == ["m0", "m1", "m2", "m3", "m4"]
    assert first["agent_post_seq"] == 0 and everything["agent_post_seq"] == 0
    assert "agent_post_seq" not in second and "agent_post_seq" not in last


def _artifact_read(artifact_id: str) -> dict:
    return {
        "type": "tool",
        "tool_use_id": f"read-{artifact_id}",
        "tool": "mcp__agnes__artifact_read",
        "args": {"artifact_id": artifact_id},
        "state": "output-available",
        "result": json.dumps({"artifact_id": artifact_id, "version": 1, "content": "…"}),
        "is_error": False,
    }


def test_chat_history_newest_page_carries_the_artifact_strip(world, monkeypatch):
    from app.chat.persistence import ChatRepository
    from src.repositories import agent_conversation_repo, artifacts_repo, chat_message_repo

    monkeypatch.setitem(world.client.app.state._state, "chat_repo", ChatRepository(None))

    readable = artifacts_repo().create(
        owner_user_id="grantee1", title="Report", visibility="private", instance_audience="shared", reader_menu=False
    )
    hidden = artifacts_repo().create(
        owner_user_id="owner1", title="Secret", visibility="private", instance_audience="shared", reader_menu=False
    )
    session, _ = agent_conversation_repo().ensure_main(user_email=GRANTEE, agent_id=world.agent_id)
    messages = chat_message_repo()
    messages.append_message(session_id=session.id, role="user", content="m0")
    messages.append_message(
        session_id=session.id,
        role="assistant",
        content="m1",
        parts=[_artifact_read(readable["id"]), _artifact_read(hidden["id"]), {"type": "text", "text": "m1"}],
    )
    messages.append_message(session_id=session.id, role="user", content="m2")

    url = f"/api/chat/sessions/{session.id}/messages"
    headers = _auth(world.grantee_token)

    def page(**params):
        return world.client.get(url, params={"direction": "backward", **params}, headers=headers).json()

    with_answer = page(limit=2)
    assert [m["content"] for m in with_answer["messages"]] == ["m1", "m2"]
    assert [a["artifact_id"] for a in with_answer["messages"][0]["artifacts"]] == [readable["id"]]
    assert "artifacts" not in with_answer["messages"][1]

    without_answer = page(limit=1)
    assert [m["content"] for m in without_answer["messages"]] == ["m2"]
    assert [a["artifact_id"] for a in without_answer["messages"][0]["artifacts"]] == [readable["id"]]

    older = page(limit=1, cursor=without_answer["next_cursor"])
    assert [m["content"] for m in older["messages"]] == ["m1"]
    assert all("artifacts" not in m for m in older["messages"])


def test_agent_post_with_the_same_key_is_stored_once(world):
    from src.db_pg import get_engine
    from src.repositories import agent_conversation_repo

    pg_engine = get_engine()

    repo = agent_conversation_repo()
    session, _ = repo.ensure_main(user_email=GRANTEE, agent_id=world.agent_id)

    with pg_engine.begin() as conn:
        first = repo.append_agent_post(conn, session_id=session.id, content="hello", client_msg_id="post:1")
    with pg_engine.begin() as conn:
        again = repo.append_agent_post(conn, session_id=session.id, content="hello", client_msg_id="post:1")

    assert first.created and not again.created
    assert again.message.id == first.message.id
    refreshed = repo.get_main(GRANTEE, world.agent_id)
    assert refreshed.thread_agent_post_seq == 1 and refreshed.message_count == 1
    history = world.client.get(f"/api/v1/sessions/{session.id}", headers=_auth(world.grantee_token)).json()
    assert history["agent_post_seq"] == 1
    assert repo.mark_read(session.id, 5) == 1


@pytest.fixture
def topics_on(monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: True if name in ("agent_conversations", "agent_topics") else real(name),
    )
    monkeypatch.setenv("AGNES_CHAT_ENABLED", "true")


def _new_topic(repo, agent_id, *, email=GRANTEE, title="t", limit=20, created_by="person"):
    return repo.create_topic(
        session_id=f"chat_{uuid.uuid4().hex[:12]}",
        main_session_id=f"chat_{uuid.uuid4().hex[:12]}",
        user_email=email,
        agent_id=agent_id,
        title=title,
        created_by=created_by,
        limit=limit,
    )


def _open_run(session_id, agent_id):
    from src.repositories import agent_runs_repo

    agent_runs_repo().open_run(
        f"run_{uuid.uuid4().hex[:10]}",
        agent_id,
        "owner1",
        "schedule",
        "go",
        status="running",
        session_id=session_id,
    )


def _producer_session(agent_id, email=GRANTEE, turn="turn-1"):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    session = chat_session_repo().create_session(user_email=email, surface=Surface.API, agent_id=agent_id)
    _open_run(session.id, agent_id)
    return session


def test_open_topic_limit_holds_under_concurrent_creates(world):
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_conversations_pg import TopicLimitReached

    repo = agent_conversation_repo()

    def attempt(index):
        try:
            return _new_topic(repo, world.agent_id, title=f"t{index}", limit=3)
        except TopicLimitReached:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        created = [topic for topic in pool.map(attempt, range(8)) if topic is not None]

    assert len(created) == 3
    assert len(repo.list_threads(GRANTEE, world.agent_id, include_closed=False)) == 4
    closed = repo.close_topic(created[0].id, turn_in_flight=lambda: False)
    assert closed.thread_closed_at is not None
    assert _new_topic(repo, world.agent_id, limit=3).thread_created_by == "person"
    with pytest.raises(TopicLimitReached):
        repo.reopen_topic(created[0].id, limit=3)


def test_agent_never_posts_into_a_closed_topic_even_racing_the_close(world):
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_conversations_pg import TopicClosed

    repo = agent_conversation_repo()
    from src.db_pg import get_engine

    engine = get_engine()
    for _ in range(5):
        topic = _new_topic(repo, world.agent_id)

        def post(index, topic_id=topic.id):
            try:
                with engine.begin() as conn:
                    repo.append_agent_post(
                        conn, session_id=topic_id, content=f"p{index}", client_msg_id=f"agent_post:{topic_id}:{index}"
                    )
                return True
            except TopicClosed:
                return False

        with ThreadPoolExecutor(max_workers=6) as pool:
            closer = pool.submit(repo.close_topic, topic.id, turn_in_flight=lambda: False)
            posts = [pool.submit(post, index) for index in range(5)]
            closed = closer.result()
            landed = sum(1 for future in posts if future.result())

        final = repo.get_thread(topic.id)
        assert final.thread_closed_at is not None
        assert final.message_count == landed
        with engine.begin() as conn:
            late = conn.execute(
                sa.text("SELECT COUNT(*) FROM chat_messages WHERE session_id = :id AND created_at > :closed"),
                {"id": topic.id, "closed": closed.thread_closed_at},
            ).scalar()
        assert late == 0
        with pytest.raises(TopicClosed), engine.begin() as conn:
            repo.append_agent_post(conn, session_id=topic.id, content="late", client_msg_id="agent_post:late")


def test_closing_is_refused_while_a_turn_runs_and_interactive_sends_to_a_closed_topic_are_refused(world, topics_on):
    import asyncio

    from app.chat.manager import refuse_revoked_main_conversation
    from src.repositories import agent_conversation_repo, chat_session_repo
    from src.repositories.agent_conversations_pg import TurnRunning

    repo = agent_conversation_repo()
    topic = _new_topic(repo, world.agent_id)
    with pytest.raises(TurnRunning):
        repo.close_topic(topic.id, turn_in_flight=lambda: True)
    assert repo.get_thread(topic.id).thread_closed_at is None

    repo.close_topic(topic.id, turn_in_flight=lambda: False)
    with pytest.raises(RuntimeError, match="topic_closed"):
        asyncio.run(refuse_revoked_main_conversation(chat_session_repo(), topic.id))


def test_post_receipt_makes_a_retry_idempotent_and_refuses_a_changed_payload(world):
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_conversations_pg import OperationKeyConflict

    repo = agent_conversation_repo()
    topic = _new_topic(repo, world.agent_id)
    producer = _producer_session(world.agent_id)

    def post(text, *, fingerprint, topic_id=topic.id, new_title=None, producer_id="run:1"):
        return repo.post_to_thread(
            producer_id=producer_id,
            operation_key="k1",
            fingerprint=fingerprint,
            from_session_id=producer.id,
            user_email=GRANTEE,
            agent_id=world.agent_id,
            content=text,
            topic_id=topic_id,
            new_topic_title=new_title,
            new_session_id=f"chat_{uuid.uuid4().hex[:12]}",
            new_main_session_id=f"chat_{uuid.uuid4().hex[:12]}",
            topic_limit=20,
            max_posts_per_run=2,
        )

    first = post("hello", fingerprint="f1")
    repo.rename_topic(topic.id, "renamed")
    repo.close_topic(topic.id, turn_in_flight=lambda: False)
    again = post("hello", fingerprint="f1")

    assert not first.replayed and again.replayed
    assert again.message_id == first.message_id and again.seq == first.seq
    assert again.title == first.title == topic.title and again.topic_created == first.topic_created
    assert repo.get_thread(topic.id).message_count == 1
    with pytest.raises(OperationKeyConflict):
        post("different", fingerprint="f2")
    assert repo.get_thread(topic.id).message_count == 1


@pytest.mark.parametrize("earlier_post", [None, "progress", "identical"])
def test_scheduled_result_retries_coalesce_only_the_identical_explicit_result(world, monkeypatch, earlier_post):
    from src.repositories import agent_conversation_repo, agent_runs_repo, chat_message_repo

    repo = agent_conversation_repo()
    source = _producer_session(world.agent_id, email=OWNER)
    runs = agent_runs_repo()
    run_id = runs.open_run_id_for_session(source.id)
    content = "Completed sales: 400 USD."
    prior = None
    if earlier_post:
        prior = repo.post_to_thread(
            producer_id=f"run:{run_id}",
            operation_key="a" * 64,
            fingerprint="explicit-fingerprint",
            from_session_id=source.id,
            user_email=OWNER,
            agent_id=world.agent_id,
            content=content if earlier_post == "identical" else "Checking the metric.",
            topic_id=None,
            new_topic_title=None,
            new_session_id=f"chat_{uuid.uuid4().hex[:12]}",
            new_main_session_id="",
            topic_limit=20,
            max_posts_per_run=20,
        )
    assert runs.close_run(run_id, "succeeded")
    from src.repositories import jobs_repo

    jobs_repo().enqueue(
        "agent-schedule-result-post", {"run_id": run_id}, idempotency_key="agent-schedule-result-post:" + run_id
    )

    def deliver(_):
        with repo.engine.begin() as conn:
            return repo.post_scheduled_result_on(
                conn,
                run_id=run_id,
                content=content,
                fingerprint="terminal-fingerprint",
                new_session_id=f"chat_{uuid.uuid4().hex[:12]}",
            )

    with pytest.raises(RuntimeError, match="after publication"), repo.engine.begin() as conn:
        repo.post_scheduled_result_on(
            conn,
            run_id=run_id,
            content=content,
            fingerprint="terminal-fingerprint",
            new_session_id=f"chat_{uuid.uuid4().hex[:12]}",
        )
        raise RuntimeError("after publication")
    before = repo.get_main(OWNER, world.agent_id)
    if prior is None:
        assert before is None
    else:
        assert before.thread_agent_post_seq == 1
        assert repo.unseen_agent_posts(before.id)[0].parts is None
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(deliver, range(8)))
    assert len({result.message_id for result in results}) == 1
    assert sum(not result.replayed for result in results) == 1
    main = repo.get_main(OWNER, world.agent_id)
    expected_seq = 2 if earlier_post == "progress" else 1
    assert main.thread_agent_post_seq == expected_seq
    posts = repo.unseen_agent_posts(main.id)
    assert len(posts) == expected_seq
    final = posts[-1]
    assert final.content == content
    assert final.parts == [{"type": "text", "text": content, "scheduled_run_result": {"v": 1, "run_id": run_id}}]
    if earlier_post == "identical":
        assert final.id == prior.message_id
        assert final.client_msg_id == f"agent_post:run:{run_id}:" + "a" * 64
    else:
        assert final.client_msg_id == f"agent_post:run:{run_id}:schedule-result-v1"
    with repo.engine.connect() as conn:
        receipts = (
            conn.execute(
                sa.text(
                    "SELECT producer_key, message_id, seq FROM agent_thread_post_receipts WHERE producer_id = :producer"
                ),
                {"producer": f"run:{run_id}"},
            )
            .mappings()
            .all()
        )
    terminal = next(row for row in receipts if row["producer_key"] == f"run:{run_id}:schedule-result-v1")
    assert terminal["message_id"] == final.id and terminal["seq"] == expected_seq
    assert len(receipts) == (2 if earlier_post else 1)
    from app.chat.persistence import ChatRepository
    from src.duckdb_conn import _open_duckdb

    background = chat_message_repo().append_message(
        session_id=main.id,
        role="assistant",
        content="US completed sales: 200 USD.",
        client_msg_id=f"agent_post:run:{run_id}:background-result-v1",
        parts=[
            {
                "type": "text",
                "text": "US completed sales: 200 USD.",
                "background_run_result": {"v": 1, "run_id": run_id},
            }
        ],
    )
    forged = []
    for marker_field in ("scheduled_run_result", "background_run_result"):
        marker_run_id = f"{run_id}_{marker_field}"
        for index, (role, client_key, marker, part_type) in enumerate(
            [
                ("user", f"agent_post:run:{marker_run_id}:user", {"v": 1, "run_id": marker_run_id}, "text"),
                ("assistant", f"submit-other-{marker_field}", {"v": 1, "run_id": marker_run_id}, "text"),
                (
                    "assistant",
                    f"agent_post:run:run_other:result-{marker_field}",
                    {"v": 1, "run_id": marker_run_id},
                    "text",
                ),
                ("assistant", None, {"v": 1, "run_id": marker_run_id}, "text"),
                ("assistant", f"agent_post:run:{marker_run_id}:bool", {"v": True, "run_id": marker_run_id}, "text"),
                ("assistant", f"agent_post:run:{marker_run_id}:unknown", {"v": 2, "run_id": marker_run_id}, "text"),
                (
                    "assistant",
                    f"agent_post:run:run_../unsafe:result-{marker_field}",
                    {"v": 1, "run_id": "run_../unsafe"},
                    "text",
                ),
                ("assistant", f"agent_post:run:{marker_run_id}:tool", {"v": 1, "run_id": marker_run_id}, "tool"),
                ("assistant", f"agent_post:run:{marker_run_id}:", {"v": 1, "run_id": marker_run_id}, "text"),
            ]
            + (
                [
                    (
                        "assistant",
                        f"agent_post:run:{marker_run_id}:schedule-result-v1",
                        {"v": 1, "run_id": marker_run_id},
                        "text",
                    )
                ]
                if marker_field == "background_run_result"
                else []
            )
        ):
            part = {"type": part_type, "text": f"diagnostic-{index}", "retained_metadata": "kept"}
            if part_type == "tool":
                part.update(tool_use_id="synthetic-tool", tool="catalog", state="output-available", result="verified")
            message = chat_message_repo().append_message(
                session_id=main.id,
                role=role,
                content=f"diagnostic-{index}",
                client_msg_id=client_key,
                parts=[{**part, marker_field: marker}],
            )
            forged.append((message.id, part))
    with _open_duckdb(":memory:") as temporary, monkeypatch.context() as patch:
        patch.setattr(world.client.app.state, "chat_repo", ChatRepository(temporary), raising=False)
        response = world.client.get(
            f"/api/chat/sessions/{main.id}/messages",
            params={"direction": "backward", "limit": 50},
            headers=_auth(world.owner_token),
        )
    assert response.status_code == 200
    delivered = next(row for row in response.json()["messages"] if row["id"] == final.id)
    assert delivered["parts"] == final.parts
    assert delivered["client_msg_id"] is None
    by_id = {row["id"]: row for row in response.json()["messages"]}
    assert by_id[background.id]["parts"] == background.parts
    assert by_id[background.id]["client_msg_id"] is None
    for message_id, part in forged:
        assert by_id[message_id]["parts"] == [part]


def _completed_scheduled_result(world, *, review=None, content="Sales: 400 USD."):
    from src.repositories import agent_runs_repo, chat_message_repo

    source = _producer_session(world.agent_id, email=OWNER)
    runs = agent_runs_repo()
    run_id = runs.open_run_id_for_session(source.id)
    with runs._engine.begin() as conn:
        conn.execute(sa.text("UPDATE agent_runs SET turn_id = 'scheduled-turn' WHERE id = :id"), {"id": run_id})
    runs.record_end_facts(
        session_id=source.id,
        turn_id="scheduled-turn",
        run_id=run_id,
        compactions=None,
        end_detail={
            "v": 1,
            "engine": "copilot",
            "turn_id": "scheduled-turn",
            "final": True,
            "terminal_observed": True,
            "terminal_reason": "completed",
            **({"review": review} if review is not None else {}),
        },
    )
    chat_message_repo().append_message(
        session_id=source.id, role="assistant", content=content, turn_id="scheduled-turn"
    )
    assert runs.close_run(run_id, "succeeded")
    from src.repositories import jobs_repo

    jobs_repo().enqueue(
        "agent-schedule-result-post", {"run_id": run_id}, idempotency_key="agent-schedule-result-post:" + run_id
    )
    return source, run_id


@pytest.mark.parametrize("long_result", [False, True])
def test_scheduled_result_worker_defers_live_switch_and_pause_then_posts_saved_final_once(
    world, topics_on, monkeypatch, long_result
):
    from app import switches
    from app.chat import tool_runtime
    from app.worker.kinds_agent_schedule_result_post import run_agent_schedule_result_post
    from app.worker.registry import Deferred
    from src.repositories import agent_conversation_repo, agent_pauses_repo

    enabled = False
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: enabled and name in {"agent_profiles", "agent_conversations", "agent_topics"},
    )
    source, run_id = _completed_scheduled_result(
        world,
        review={"status": "reviewed", "verdicts": [{"verdict": "approve"}]},
        content="Sales: 400 USD."
        + ("x" * 8100 if long_result else "")
        + "\n```run_report\n{}\n```\n```next_actions\n[]\n```",
    )
    monkeypatch.setattr(tool_runtime, "reviews_run", lambda *a, **k: True)
    repo = agent_conversation_repo()
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE chat_sessions SET private_since = now(), knowledge_repository_touched_at = now() WHERE id = :id"
            ),
            {"id": source.id},
        )
    assert isinstance(run_agent_schedule_result_post({"run_id": run_id}), Deferred)
    assert repo.get_main(OWNER, world.agent_id) is None
    enabled = True
    agent_pauses_repo().pause(world.agent_id, "owner1")
    assert isinstance(run_agent_schedule_result_post({"run_id": run_id}), Deferred)
    agent_pauses_repo().resume(world.agent_id)
    first = run_agent_schedule_result_post({"run_id": run_id})
    again = run_agent_schedule_result_post({"run_id": run_id})
    assert first["message_id"] == again["message_id"] and again["replayed"] is True
    main = repo.get_main(OWNER, world.agent_id)
    assert main.thread_agent_post_seq == 1
    assert main.private_since is not None and main.knowledge_repository_touched_at is not None
    posted = repo.unseen_agent_posts(main.id)
    assert len(posted) == 1
    if long_result:
        assert len(posted[0].content) <= 8000 and posted[0].content.startswith("Sales: 400 USD.")
        assert posted[0].content.endswith(f"[Read the full result](/chat?session={source.id})")
    else:
        assert posted[0].content == "Sales: 400 USD."


@pytest.mark.parametrize(
    "refusal",
    [
        "owner",
        "transferred_owner",
        "chat_grant",
        "cancel",
        "source_audience",
        "task",
        "review",
        "required_review",
        "interrupted",
        "legacy_missing",
    ],
)
def test_scheduled_result_refuses_ineligible_completed_runs_without_a_canonical_effect(
    world, topics_on, monkeypatch, refusal
):
    from app.chat import tool_runtime
    from app.chat.scheduled_results import post_scheduled_result
    from src.repositories import agent_conversation_repo, users_repo
    from src.repositories.agent_conversations_pg import ScheduledResultNotEligible

    review = {"status": "reviewed", "verdicts": [{"verdict": "revise"}]} if refusal == "review" else None
    source, run_id = _completed_scheduled_result(world, review=review)
    repo = agent_conversation_repo()
    if refusal == "legacy_missing":
        with repo.engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM jobs WHERE idempotency_key=:key"), {"key": "agent-schedule-result-post:" + run_id}
            )
    elif refusal == "owner":
        users_repo().update("owner1", active=False)
    elif refusal == "required_review":
        monkeypatch.setattr(tool_runtime, "reviews_run", lambda *a, **k: True)
    elif refusal == "task":
        from datetime import UTC, datetime

        from src.repositories.agent_tasks_pg import bind_run_on, create_on

        topic = _new_topic(repo, world.agent_id, email=OWNER)
        now = datetime.now(UTC)
        with repo.engine.begin() as conn:
            create_on(
                conn,
                task_id="task-scheduled",
                agent_id=world.agent_id,
                owner_user_id="owner1",
                subject_id="subject",
                subject_label="Subject",
                topic_session_id=topic.id,
                origin_prompt="task",
                state="running",
                now=now,
            )
            bind_run_on(conn, run_id=run_id, task_id="task-scheduled", generation=1, now=now)
    else:
        statements = {
            "transferred_owner": "UPDATE agents SET owner_user_id = 'grantee1' WHERE id = :agent_id",
            "chat_grant": "DELETE FROM resource_grants WHERE resource_type = 'chat'",
            "cancel": "UPDATE agent_runs SET cancel_requested_at = now() WHERE id = :run_id",
            "source_audience": "UPDATE chat_sessions SET user_email = 'grantee@test.com' WHERE id = :source_id",
            "interrupted": "UPDATE agent_runs SET end_detail = CAST(:detail AS JSON) WHERE id = :run_id",
        }
        if refusal in statements:
            with repo.engine.begin() as conn:
                conn.execute(
                    sa.text(statements[refusal]),
                    {
                        "run_id": run_id,
                        "agent_id": world.agent_id,
                        "source_id": source.id,
                        "detail": json.dumps(
                            {"v": 1, "final": True, "terminal_observed": True, "terminal_reason": "aborted_tools"}
                        ),
                    },
                )
    before = repo.get_main(OWNER, world.agent_id)
    with pytest.raises(ScheduledResultNotEligible):
        post_scheduled_result(run_id)
    after = repo.get_main(OWNER, world.agent_id)
    assert ((after.id, after.thread_agent_post_seq) if after else None) == (
        (before.id, before.thread_agent_post_seq) if before else None
    )
    with repo.engine.connect() as conn:
        assert conn.execute(sa.text("SELECT count(*) FROM agent_thread_post_receipts")).scalar() == 0


def test_a_run_cannot_post_more_than_its_limit_and_new_topic_posts_are_limited_atomically(world):
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_conversations_pg import PostRateLimited, TopicLimitReached

    repo = agent_conversation_repo()
    producer = _producer_session(world.agent_id)

    def post(key, title, *, topic_limit=20, max_posts=2):
        return repo.post_to_thread(
            producer_id="run:2",
            operation_key=key,
            fingerprint=key,
            from_session_id=producer.id,
            user_email=GRANTEE,
            agent_id=world.agent_id,
            content=key,
            topic_id=None,
            new_topic_title=title,
            new_session_id=f"chat_{uuid.uuid4().hex[:12]}",
            new_main_session_id=f"chat_{uuid.uuid4().hex[:12]}",
            topic_limit=topic_limit,
            max_posts_per_run=max_posts,
        )

    first = post("a", "Matter A")
    assert first.topic_created and first.thread.thread_created_by == "agent"
    replay = post("a", "Matter A")
    assert replay.replayed and replay.topic_created and replay.title == "Matter A"
    assert replay.session_id == first.session_id and replay.message_id == first.message_id
    assert repo.get_main(GRANTEE, world.agent_id) is not None
    with pytest.raises(TopicLimitReached):
        post("b", "Matter B", topic_limit=1)
    post("c", "Matter C")
    with pytest.raises(PostRateLimited):
        post("d", "Matter D")


def test_another_person_cannot_reach_or_post_into_a_topic(world, topics_on):
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_conversations_pg import TopicNotFound

    repo = agent_conversation_repo()
    topic = _new_topic(repo, world.agent_id, email=GRANTEE)
    url = f"/api/v1/agent-threads/{topic.id}"

    owned = world.client.patch(url, json={"title": "mine"}, headers=_auth(world.grantee_token))
    by_agent_owner = world.client.patch(url, json={"title": "theirs"}, headers=_auth(world.owner_token))
    read_by_agent_owner = world.client.post(f"{url}/read", json={"seq": 0}, headers=_auth(world.owner_token))
    history_by_agent_owner = world.client.get(f"/api/v1/sessions/{topic.id}", headers=_auth(world.owner_token))
    deleted = world.client.delete(f"/api/v1/sessions/{topic.id}", headers=_auth(world.grantee_token))

    assert owned.status_code == 200 and owned.json()["title"] == "mine"
    assert by_agent_owner.status_code == 404
    assert read_by_agent_owner.status_code == 404
    assert history_by_agent_owner.status_code == 404
    assert deleted.status_code == 409 and deleted.json()["detail"]["code"] == "agent_topic"
    producer = _producer_session(world.agent_id, email=OWNER)
    with pytest.raises(TopicNotFound):
        repo.post_to_thread(
            producer_id="run:3",
            operation_key="k",
            fingerprint="f",
            from_session_id=producer.id,
            user_email=OWNER,
            agent_id=world.agent_id,
            content="x",
            topic_id=topic.id,
            new_topic_title=None,
            new_session_id="",
            new_main_session_id="",
            topic_limit=20,
            max_posts_per_run=20,
        )


def test_topic_lifecycle_and_rail_over_http(world, topics_on):
    headers = _auth(world.grantee_token)
    created = world.client.post(
        f"/api/v1/agents/{world.agent_id}/topics", json={"title": "  Q3   close "}, headers=headers
    )
    assert created.status_code == 201 and created.json()["title"] == "Q3 close"
    topic_id = created.json()["session_id"]

    listed = world.client.get(f"/api/v1/agents/{world.agent_id}/threads", headers=headers).json()["data"]
    assert [row["kind"] for row in listed] == ["main", "topic"]
    rail = world.client.get("/api/v1/agent-conversations", headers=headers).json()
    assert [t["session_id"] for t in rail[0]["topics"]] == [topic_id]

    closed = world.client.patch(f"/api/v1/agent-threads/{topic_id}", json={"closed": True}, headers=headers)
    assert closed.status_code == 200 and closed.json()["closed_at"] is not None
    assert [
        row["kind"]
        for row in world.client.get(f"/api/v1/agents/{world.agent_id}/threads", headers=headers).json()["data"]
    ] == ["main"]
    assert (
        len(
            world.client.get(f"/api/v1/agents/{world.agent_id}/threads?include_closed=true", headers=headers).json()[
                "data"
            ]
        )
        == 2
    )
    assert world.client.get("/api/v1/agent-conversations", headers=headers).json()[0]["topics"] == []

    from app.chat.persistence import ChatRepository

    world.client.app.state.chat_repo = ChatRepository(None)
    reopened = world.client.put(f"/api/chat/sessions/{topic_id}/archived", json={"archived": False}, headers=headers)
    assert reopened.status_code == 200
    assert (
        world.client.put(
            f"/api/chat/sessions/{topic_id}/archived", json={"archived": True}, headers=headers
        ).status_code
        == 200
    )
    assert (
        world.client.patch(f"/api/v1/agent-threads/{topic_id}", json={"closed": False}, headers=headers).status_code
        == 200
    )
    reopened_rows = world.client.get(f"/api/v1/agents/{world.agent_id}/threads", headers=headers).json()["data"]
    assert reopened_rows[1]["closed_at"] is None
    assert world.client.patch(f"/api/v1/agent-threads/{topic_id}", json={}, headers=headers).status_code == 422


def test_topic_routes_refuse_while_the_switch_is_off(world, monkeypatch):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: {"agent_conversations": True, "agent_topics": False}.get(name, real(name)),
    )
    response = world.client.post(
        f"/api/v1/agents/{world.agent_id}/topics", json={"title": "x"}, headers=_auth(world.grantee_token)
    )
    assert response.status_code == 409 and response.json()["detail"]["code"] == "agent_topics_disabled"


def test_me_reports_agent_destinations_through_their_dependency_chain(world, monkeypatch):
    from app import switches

    real = switches.switch_value
    flags = {"agent_conversations": True, "agent_topics": True, "chat_channels": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: flags[name] if name in flags else real(name))

    def destinations() -> tuple[bool, bool, bool, bool]:
        features = world.client.get("/api/me", headers=_auth(world.grantee_token)).json()["features"]
        return (
            features["can_agent_conversations"],
            features["can_agent_topics"],
            features["can_chat_channels"],
            features["can_notifications"],
        )

    assert destinations() == (True, True, True, True)
    flags["agent_topics"] = False
    assert destinations() == (True, False, True, True)
    flags["agent_conversations"] = False
    assert destinations() == (False, False, False, True)


def test_delegated_child_posts_into_the_callers_conversation_with_the_delegate(world, topics_on):
    from app.chat.agent_posting import PostTarget, post_to_agent_thread
    from src.repositories import agent_conversation_repo, agents_repo

    delegate_id = str(uuid.uuid4())
    agents_repo().create(id=delegate_id, owner_user_id="grantee1", name="Delegate", slug="delegate")
    child = _producer_session(delegate_id, email=GRANTEE, turn="turn-child")

    result = post_to_agent_thread(
        session_id=child.id,
        caller_email=GRANTEE,
        caller_user_id="grantee1",
        target=PostTarget(),
        text="result from the delegate",
        key=None,
        conn=None,
    )

    repo = agent_conversation_repo()
    assert result.thread.agent_id == delegate_id and result.thread.user_email == GRANTEE
    assert repo.get_main(GRANTEE, delegate_id).id == result.session_id
    assert repo.get_main(GRANTEE, world.agent_id) is None
    assert repo.get_main(OWNER, delegate_id) is None


def test_posting_refuses_a_session_that_is_not_the_authenticated_callers(world, topics_on):
    from fastapi import HTTPException

    from app.chat.agent_posting import PostTarget, post_to_agent_thread
    from src.repositories import agent_conversation_repo

    producer = _producer_session(world.agent_id, email=GRANTEE)
    with pytest.raises(HTTPException) as mismatch:
        post_to_agent_thread(
            session_id=producer.id,
            caller_email=OWNER,
            caller_user_id="owner1",
            target=PostTarget(),
            text="x",
            key=None,
            conn=None,
        )
    assert mismatch.value.status_code == 403
    main, _ = agent_conversation_repo().ensure_main(user_email=GRANTEE, agent_id=world.agent_id)
    _open_run(main.id, world.agent_id)
    with pytest.raises(HTTPException) as own_thread:
        post_to_agent_thread(
            session_id=main.id,
            caller_email=GRANTEE,
            caller_user_id="grantee1",
            target=PostTarget(),
            text="x",
            key=None,
            conn=None,
        )
    assert own_thread.value.detail["code"] == "post_own_thread"


def test_threads_are_paged_and_one_thread_is_read_by_id(world, topics_on):
    from src.repositories import agent_conversation_repo

    repo = agent_conversation_repo()
    topics = [_new_topic(repo, world.agent_id, title=f"t{index}") for index in range(3)]
    repo.close_topic(topics[0].id, turn_in_flight=lambda: False)
    headers = _auth(world.grantee_token)
    url = f"/api/v1/agents/{world.agent_id}/threads"

    first = world.client.get(url, params={"include_closed": "true", "limit": 2}, headers=headers).json()
    second = world.client.get(
        url, params={"include_closed": "true", "limit": 2, "cursor": first["next_cursor"]}, headers=headers
    ).json()
    closed = world.client.get(url, params={"closed_only": "true"}, headers=headers).json()

    assert len(first["data"]) == 2 and first["has_more"] and first["next_cursor"]
    assert len(second["data"]) == 2 and not second["has_more"] and second["next_cursor"] is None
    assert {row["session_id"] for row in first["data"] + second["data"]} == {
        repo.get_main(GRANTEE, world.agent_id).id,
        *(topic.id for topic in topics),
    }
    assert [row["session_id"] for row in closed["data"]] == [topics[0].id]
    assert world.client.get(url, params={"cursor": "junk"}, headers=headers).status_code == 400
    assert world.client.get(url, params={"limit": 500}, headers=headers).status_code == 400

    one = world.client.get(f"/api/v1/agent-threads/{topics[1].id}", headers=headers)
    other = world.client.get(f"/api/v1/agent-threads/{topics[1].id}", headers=_auth(world.owner_token))
    assert one.status_code == 200 and one.json()["agent_slug"] == "researcher" and one.json()["kind"] == "topic"
    assert other.status_code == 404


def test_close_and_message_admission_cannot_both_succeed(world):
    from concurrent.futures import ThreadPoolExecutor

    from app.api.chat import turn_status
    from src.repositories import agent_conversation_repo, chat_message_repo
    from src.repositories.agent_conversations_pg import TurnRunning
    from src.repositories.chat_messages_pg import TopicClosedOnAdmission

    repo = agent_conversation_repo()
    messages = chat_message_repo()
    for _ in range(6):
        topic = _new_topic(repo, world.agent_id)

        def admit(topic_id=topic.id):
            try:
                messages.append_message(session_id=topic_id, role="user", content="hi", turn_id=f"t-{topic_id}")
                return True
            except TopicClosedOnAdmission:
                return False

        def close(topic_id=topic.id):
            try:
                repo.close_topic(topic_id, turn_in_flight=lambda: turn_status(None, messages, topic_id).in_flight)
                return True
            except TurnRunning:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            admitted = pool.submit(admit)
            closed = pool.submit(close)
            outcome = (admitted.result(), closed.result())

        assert outcome in {(True, False), (False, True)}


def test_posting_needs_an_executing_turn(world, topics_on):
    from fastapi import HTTPException

    from app.chat.agent_posting import PostTarget, post_to_agent_thread
    from app.chat.session_status import publish_executing_turn
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    session = chat_session_repo().create_session(user_email=GRANTEE, surface=Surface.API, agent_id=world.agent_id)
    kwargs = {
        "session_id": session.id,
        "caller_email": GRANTEE,
        "caller_user_id": "grantee1",
        "target": PostTarget(new_topic_title="Matter"),
        "text": "x",
        "key": None,
        "conn": None,
    }
    with pytest.raises(HTTPException) as idle:
        post_to_agent_thread(**kwargs)
    assert idle.value.detail["code"] == "post_requires_active_turn"
    from src.repositories import agent_runs_repo

    agent_runs_repo().open_run(
        "run_queued", world.agent_id, "owner1", "schedule", "go", status="queued", session_id=session.id
    )
    with pytest.raises(HTTPException) as queued:
        post_to_agent_thread(**kwargs)
    assert queued.value.detail["code"] == "post_requires_active_turn"
    publish_executing_turn(session.id, "turn-running")
    assert post_to_agent_thread(**kwargs).topic_created


def test_a_failed_part_of_a_patch_changes_nothing_and_generic_rename_refuses_topics(world, topics_on):
    from src.repositories import agent_conversation_repo
    from src.repositories.agent_conversations_pg import TurnRunning

    repo = agent_conversation_repo()
    topic = _new_topic(repo, world.agent_id, title="before")
    with pytest.raises(TurnRunning):
        repo.update_topic(topic.id, title="after", closed=True, turn_in_flight=lambda: True, limit=20)
    unchanged = repo.get_thread(topic.id)
    assert unchanged.title == "before" and unchanged.thread_closed_at is None

    both = repo.update_topic(topic.id, title="after", closed=True, turn_in_flight=lambda: False, limit=20)
    assert both.title == "after" and both.thread_closed_at is not None

    from app.chat.persistence import ChatRepository

    world.client.app.state.chat_repo = ChatRepository(None)
    headers = _auth(world.grantee_token)
    refused = world.client.put(f"/api/chat/sessions/{topic.id}/title", json={"title": "x"}, headers=headers)
    assert refused.status_code == 409 and refused.json()["detail"]["kind"] == "agent_topic"


def test_generic_listing_never_returns_topics(world, topics_on):
    from src.repositories import agent_conversation_repo, chat_session_repo

    repo = agent_conversation_repo()
    topic = _new_topic(repo, world.agent_id)
    closed = _new_topic(repo, world.agent_id)
    repo.close_topic(closed.id, turn_in_flight=lambda: False)

    listed = chat_session_repo().list_sessions(GRANTEE, include_archived=True, hide_agent_threads=("topic",))
    everything = chat_session_repo().list_sessions(GRANTEE, include_archived=True)

    assert topic.id not in {s.id for s in listed} and closed.id not in {s.id for s in listed}
    assert {topic.id, closed.id} <= {s.id for s in everything}


@pytest.fixture
def autonomous_on(monkeypatch, topics_on):
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: True if name in ("agent_conversations", "agent_topics", "autonomous_agent") else real(name),
    )


@pytest.fixture
def slack_sends(monkeypatch):
    from services.slack_bot import sender
    from src.artifacts import watches

    monkeypatch.setattr(watches, "slack_token", lambda: "configured")
    monkeypatch.setattr(watches, "slack_user_id", lambda user_id: "U123")
    script: list = []
    calls: list = []

    async def fake_send(slack_user_id, text):
        calls.append((slack_user_id, text))
        return script.pop(0) if script else sender.SlackSendResult(sender.SENT, ref="D1:1.1")

    monkeypatch.setattr(sender, "send_dm_checked", fake_send)
    return SimpleNamespace(script=script, calls=calls)


def _unattended_post(session, text="the customer renewed", key=None, sources=None):
    from app.chat.agent_posting import PostTarget, post_to_agent_thread

    return post_to_agent_thread(
        session_id=session.id,
        caller_email=GRANTEE,
        caller_user_id="grantee1",
        target=PostTarget(),
        text=text,
        key=key,
        conn=None,
        sources=sources,
    )


def _outbox_rows():
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return [dict(r) for r in conn.execute(sa.text("SELECT * FROM agent_notify_outbox ORDER BY key")).mappings()]


def _thread_texts(session_id):
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return [
            r[0]
            for r in conn.execute(
                sa.text("SELECT content FROM chat_messages WHERE session_id = :s ORDER BY created_at, id"),
                {"s": session_id},
            )
        ]


@pytest.mark.parametrize(("announcement_failure", "slack_configured"), [(False, False), (True, True)])
def test_scheduled_result_stays_one_in_app_message_without_slack_delivery_or_fallback_notes(
    world, autonomous_on, slack_sends, monkeypatch, announcement_failure, slack_configured
):
    from app import notifications, switches
    from app.chat.agent_notify import sweep
    from app.worker.kinds_agent_schedule_result_post import run_agent_schedule_result_post
    from src.artifacts import watches
    from src.repositories import agent_conversation_repo

    current = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: True if name in {"agent_profiles"} else current(name),
    )
    if not slack_configured:
        monkeypatch.setattr(watches, "slack_token", lambda: "")
    if announcement_failure:

        def unavailable(*args, **kwargs):
            raise RuntimeError("in-app transport unavailable")

        monkeypatch.setattr(notifications, "coordination", lambda: SimpleNamespace(publish=unavailable))
    _, run_id = _completed_scheduled_result(world)
    result = run_agent_schedule_result_post({"run_id": run_id})
    swept = sweep()

    main = agent_conversation_repo().get_main(OWNER, world.agent_id)
    assert main.thread_agent_post_seq == 1
    assert _thread_texts(main.id) == ["Sales: 400 USD."]
    assert result["status"] == "posted" and result["replayed"] is False
    assert swept == {} and _outbox_rows() == [] and slack_sends.calls == []


def test_unattended_post_shows_sources_and_queues_one_slack_link_per_run_and_thread(world, autonomous_on):
    from src.repositories import agent_runs_repo

    session = _producer_session(world.agent_id)
    run_id = agent_runs_repo().open_run_id_for_session(session.id)
    sources = ["CRM account 42", "https://example.com/report"]

    first = _unattended_post(session, key="k1", sources=sources)
    again = _unattended_post(session, key="k1", sources=sources)
    other = _unattended_post(session, key="k2", text="a second finding")

    assert again.replayed and not first.replayed
    posted = _thread_texts(first.session_id)[0]
    assert "CRM account 42" in posted
    assert "example.com/report" in posted
    rows = _outbox_rows()
    assert other.session_id == first.session_id
    assert [r["key"] for r in rows] == [f"post:{run_id}:{first.session_id}"]
    assert rows[0]["state"] == "pending" and rows[0]["user_id"] == "grantee1"
    assert "renewed" not in " ".join(str(v) for v in rows[0].values())


def test_too_many_sources_are_refused_even_when_most_are_blank(world, autonomous_on):
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as refused:
        _unattended_post(_producer_session(world.agent_id), sources=["a", *[" "] * 25])
    assert refused.value.detail["code"] == "post_sources_invalid"


def test_a_post_and_its_slack_notification_commit_or_fail_together(world, autonomous_on):
    from src.db_pg import get_engine
    from src.repositories import agent_conversation_repo

    session = _producer_session(world.agent_id)
    engine = get_engine()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "CREATE FUNCTION agent_notify_outbox_refuse() RETURNS trigger AS "
                "$$ BEGIN RAISE EXCEPTION 'outbox refused'; END $$ LANGUAGE plpgsql"
            )
        )
        conn.execute(
            sa.text(
                "CREATE TRIGGER agent_notify_outbox_refuse BEFORE INSERT ON agent_notify_outbox "
                "FOR EACH ROW EXECUTE FUNCTION agent_notify_outbox_refuse()"
            )
        )
    try:
        with pytest.raises(sa.exc.DBAPIError):
            _unattended_post(session, key="k1")
    finally:
        with engine.begin() as conn:
            conn.execute(sa.text("DROP TRIGGER agent_notify_outbox_refuse ON agent_notify_outbox"))
            conn.execute(sa.text("DROP FUNCTION agent_notify_outbox_refuse()"))

    main = agent_conversation_repo().get_main(GRANTEE, world.agent_id)
    assert main is None or _thread_texts(main.id) == []
    assert _outbox_rows() == []


def test_a_source_cannot_turn_into_a_link_or_markup(world, autonomous_on):
    from markdown_it import MarkdownIt

    hostile = [
        "[click](https://evil.example/x) <b>hi</b>",
        "- **injected** `code`",
        "https://evil.example/bare",
        "www.evil.example/bare",
        "someone@evil.example",
    ]
    posted = _unattended_post(_producer_session(world.agent_id), sources=hostile)

    body = _thread_texts(posted.session_id)[0]
    listing = body.split("**Sources**\n", 1)[1]
    rendered = MarkdownIt("commonmark", {"html": True, "linkify": True}).enable("linkify").render(listing)
    assert "<a " not in rendered and "<b>" not in rendered and "<strong>" not in rendered and "<code>" not in rendered
    assert rendered.count("<li>") == len(hostile)
    for needle in ("click", "evil.example/bare", "injected", "someone@evil.example"):
        assert needle in rendered


def test_claim_sources_go_into_the_sources_block_the_chat_reads(world, autonomous_on):
    from app.chat.sources import verdict

    assumption = "assumption: active customers only | origin: judgment | why: the ask named no period"
    sources = [assumption, "table: orders", "assumption:", "CRM account 42"]
    posted = _unattended_post(_producer_session(world.agent_id), sources=sources)

    body = _thread_texts(posted.session_id)[0]
    claims = verdict(body, checked=False).claims
    assert [(c.kind, c.ref, c.verified) for c in claims] == [
        ("assumption", "active customers only", None),
        ("table", "orders", None),
    ]
    for kept in ("assumption:", "CRM account 42"):
        assert kept in body


def test_no_slack_notification_while_the_switch_is_off(world, topics_on):
    _unattended_post(_producer_session(world.agent_id), key="off")
    assert _outbox_rows() == []


def test_an_interactive_turn_does_not_queue_a_slack_notification(world, autonomous_on):
    from app.chat.session_status import publish_executing_turn
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    interactive = chat_session_repo().create_session(user_email=GRANTEE, surface=Surface.API, agent_id=world.agent_id)
    publish_executing_turn(interactive.id, "turn-live")
    _unattended_post(interactive, key="typing")
    assert _outbox_rows() == []


def test_a_rejected_slack_send_is_retried_once_then_sent(world, autonomous_on, slack_sends):
    from datetime import UTC, datetime, timedelta

    from app.chat.agent_notify import sweep
    from services.slack_bot import sender

    posted = _unattended_post(_producer_session(world.agent_id), key="k", text="private body text")
    assert _outbox_rows()[0]["state"] == "pending"
    slack_sends.script.append(sender.SlackSendResult(sender.REJECTED, error="ratelimited"))
    now = datetime.now(UTC)

    assert sweep(now) == {"retry": 1}
    assert sweep(now) == {}
    assert sweep(now + timedelta(minutes=3)) == {"sent": 1}

    row = _outbox_rows()[0]
    assert row["state"] == "sent" and row["attempts"] == 2 and row["remote_ref"] == "D1:1.1"
    assert len(slack_sends.calls) == 2
    assert all("private body text" not in text for _, text in slack_sends.calls)
    assert len(_thread_texts(posted.session_id)) == 1


def test_two_rejections_leave_one_note_in_the_conversation_and_keep_the_message(world, autonomous_on, slack_sends):
    from datetime import UTC, datetime, timedelta

    from app.chat.agent_notify import sweep
    from services.slack_bot import sender

    posted = _unattended_post(_producer_session(world.agent_id), key="k")
    slack_sends.script.extend(sender.SlackSendResult(sender.REJECTED, error="channel_not_found") for _ in range(2))
    now = datetime.now(UTC)

    sweep(now)
    assert sweep(now + timedelta(minutes=3)) == {"failed": 1}
    assert sweep(now + timedelta(hours=1)) == {}

    texts = _thread_texts(posted.session_id)
    assert len(texts) == 2 and "could not be delivered" in texts[1]
    assert _outbox_rows()[0]["state"] == "failed" and len(slack_sends.calls) == 2


def test_an_ambiguous_slack_answer_is_never_retried(world, autonomous_on, slack_sends):
    from datetime import UTC, datetime, timedelta

    from app.chat.agent_notify import sweep
    from services.slack_bot import sender

    posted = _unattended_post(_producer_session(world.agent_id), key="k")
    slack_sends.script.append(sender.SlackSendResult(sender.AMBIGUOUS, error="readtimeout"))
    now = datetime.now(UTC)

    assert sweep(now) == {"unknown": 1}
    assert sweep(now + timedelta(hours=1)) == {}

    assert len(slack_sends.calls) == 1
    assert "may not have been delivered" in _thread_texts(posted.session_id)[1]


def test_without_slack_the_person_is_told_once_per_conversation(world, autonomous_on, slack_sends, monkeypatch):
    from app.chat.agent_notify import sweep
    from src.artifacts import watches

    monkeypatch.setattr(watches, "slack_user_id", lambda user_id: None)
    first = _unattended_post(_producer_session(world.agent_id), key="a")
    _unattended_post(_producer_session(world.agent_id), key="b", text="the next day")

    assert sweep() == {"skipped": 2}

    assert {r["state"] for r in _outbox_rows()} == {"skipped"}
    notes = [t for t in _thread_texts(first.session_id) if t.startswith("Notice from Agnes")]
    assert len(notes) == 1 and "not linked" in notes[0]
    assert slack_sends.calls == []

    monkeypatch.setattr(watches, "slack_token", lambda: "")
    third = _unattended_post(_producer_session(world.agent_id), key="c", text="and again")
    assert sweep() == {"skipped": 1}
    assert len([t for t in _thread_texts(third.session_id) if "not set up" in t]) == 1


def test_a_crashed_sender_is_never_resent_and_a_stale_claim_cannot_overwrite(world, autonomous_on, slack_sends):
    from datetime import UTC, datetime, timedelta

    from app.chat.agent_notify import LEASE, sweep
    from src.db_pg import get_engine
    from src.repositories import agent_notify_outbox_repo

    posted = _unattended_post(_producer_session(world.agent_id), key="k")
    repo = agent_notify_outbox_repo()
    now = datetime.now(UTC)
    claimed = [repo.claim_next(lease=LEASE, now=now)]
    assert claimed[0] is not None and repo.claim_next(lease=LEASE, now=now) is None

    assert sweep(now + timedelta(minutes=10)) == {"unknown": 1}
    with get_engine().begin() as conn:
        late = repo.settle_on(conn, claimed[0]["key"], claimed[0]["claim_token"], state="sent", remote_ref="D9:9")

    assert late is False
    row = _outbox_rows()[0]
    assert row["state"] == "unknown" and row["remote_ref"] is None
    assert slack_sends.calls == []
    assert len(_thread_texts(posted.session_id)) == 2


def test_concurrent_claims_never_hand_one_notification_to_two_senders(world, autonomous_on):
    from datetime import UTC, datetime

    from app.chat.agent_notify import LEASE
    from src.db_pg import get_engine
    from src.repositories import agent_notify_outbox_repo

    repo = agent_notify_outbox_repo()
    with get_engine().begin() as conn:
        for index in range(12):
            repo.enqueue_on(
                conn, key=f"post:r{index}:s", user_id="grantee1", title="t", url=None, thread_session_id="s"
            )
    now = datetime.now(UTC)

    def drain(_):
        rows = []
        while (row := repo.claim_next(lease=LEASE, now=now)) is not None:
            rows.append(row)
        return rows

    with ThreadPoolExecutor(max_workers=6) as pool:
        batches = list(pool.map(drain, range(6)))
    batches.append(drain(0))

    keys = [row["key"] for batch in batches for row in batch]
    assert len(keys) == 12 and len(set(keys)) == 12
    assert len({row["claim_token"] for batch in batches for row in batch}) == 12


def test_topic_created_without_title(world, topics_on):
    created = world.client.post(f"/api/v1/agents/{world.agent_id}/topics", json={}, headers=_auth(world.grantee_token))
    assert created.status_code == 201, created.text
    assert created.json()["title"] is None


def test_topic_blank_title_still_refused(world, topics_on):
    created = world.client.post(
        f"/api/v1/agents/{world.agent_id}/topics", json={"title": "   "}, headers=_auth(world.grantee_token)
    )
    assert created.status_code == 422


def _insert_message(session_id, role, content, *, copied_from=None, at=None, turn_id=None, parts=None, tokens=None):
    from datetime import UTC, datetime

    from src.repositories import agent_conversation_repo
    from src.repositories.chat_messages_pg import insert_message_on

    with agent_conversation_repo().engine.begin() as conn:
        insert_message_on(
            conn,
            msg_id=f"msg_{uuid.uuid4().hex[:12]}",
            now=at or datetime.now(UTC),
            session_id=session_id,
            role=role,
            content=content,
            tool_calls=None,
            parts=parts,
            tokens_in=tokens,
            tokens_out=tokens,
            cache_read_tokens=None,
            cache_creation_tokens=None,
            llm_calls=None,
            llm_duration_ms=None,
            llm_ttfb_ms=None,
            model=None,
            sender_email=GRANTEE,
            turn_id=turn_id,
            client_msg_id=None,
            copied_from_message_id=copied_from,
        )


def test_first_user_message_skips_copies(world):
    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_conversation_repo, chat_message_repo

    topic = _new_topic(agent_conversation_repo(), world.agent_id, title=None)
    start = datetime.now(UTC)
    _insert_message(topic.id, "user", "copied question", copied_from="msg_source", at=start)
    _insert_message(topic.id, "user", "typed question", at=start + timedelta(seconds=1))
    assert chat_message_repo().get_first_user_message(topic.id) == "typed question"


def test_corpus_export_keeps_copies_and_analysis_reads_only_typed(world):
    from datetime import UTC, datetime, timedelta

    from dataclasses import replace

    from src.conversation_export import ConversationExportRepoBundle, records_for_session_ids
    from src.repositories import agent_conversation_repo, chat_message_repo, chat_session_repo

    topic = _new_topic(agent_conversation_repo(), world.agent_id, title=None)
    start = datetime.now(UTC)
    _insert_message(topic.id, "user", "copied question", copied_from="msg_source", at=start)
    _insert_message(topic.id, "user", "typed question", at=start + timedelta(seconds=1))

    class _Empty:
        def __getattr__(self, name):
            return lambda *a, **k: {}

    bundle = ConversationExportRepoBundle(
        sessions=chat_session_repo(),
        messages=chat_message_repo(),
        calls=_Empty(),
        feedback=_Empty(),
        memories=_Empty(),
        users=_Empty(),
        content_mode="full",
    )
    exported = records_for_session_ids(bundle, [topic.id])[0]["messages_json"]
    assert [m["content"] for m in exported] == ["copied question", "typed question"]
    assert [m["copied_from_message_id"] for m in exported] == ["msg_source", None]
    analysed = records_for_session_ids(bundle, [topic.id], typed_only=True)
    assert [m["content"] for m in analysed[0]["messages_json"]] == ["typed question"]
    checked: list[list[str]] = []

    def _view(session_id, rows):
        checked.append([m.content for m in rows])
        return rows, {}

    viewed = records_for_session_ids(replace(bundle, message_view=_view), [topic.id], typed_only=True)
    assert checked == [["copied question", "typed question"]]
    assert [m["content"] for m in viewed[0]["messages_json"]] == ["typed question"]


_TURN_SEQ = itertools.count(1)


def _turn(session_id, turn_id, outcome):
    from src.repositories import agent_conversation_repo

    with agent_conversation_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO chat_turns(chat_id, turn_id, seq, generation, sandbox_id, user_email, exec_state, outcome) "
                "VALUES (:c, :t, :s, 1, 'sb1', :e, 'delivered', :o)"
            ),
            {"c": session_id, "t": turn_id, "s": next(_TURN_SEQ), "e": GRANTEE, "o": outcome},
        )


def _main_with_two_turns(world):
    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_conversation_repo

    main, _ = agent_conversation_repo().ensure_main(user_email=GRANTEE, agent_id=world.agent_id)
    start = datetime.now(UTC) - timedelta(minutes=5)
    for i, (turn, q, a) in enumerate((("turn_1", "Q1", "A1"), ("turn_2", "Q2", "A2"))):
        _insert_message(main.id, "user", q, at=start + timedelta(seconds=10 * i), turn_id=turn)
        _insert_message(main.id, "assistant", a, at=start + timedelta(seconds=10 * i + 5), turn_id=turn, tokens=50)
        _turn(main.id, turn, "answered")
    return main


def _continue(world, session_id, turn_id):
    return world.client.post(
        f"/api/v1/agent-threads/{session_id}/continue",
        json={"through_turn_id": turn_id},
        headers=_auth(world.grantee_token),
    )


def test_continue_copies_up_to_the_turn(world, topics_on):
    from src.repositories import chat_message_repo

    main = _main_with_two_turns(world)
    r = _continue(world, main.id, "turn_1")
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["copied"] == 2 and body["title"] is None and body["kind"] == "topic"
    msgs = chat_message_repo().list_messages(body["session_id"])
    assert [m.content for m in msgs[:2]] == ["Q1", "A1"]
    assert all(m.copied_from_message_id for m in msgs[:2])
    from src.repositories import agent_conversation_repo

    with agent_conversation_repo().engine.connect() as conn:
        usage = conn.execute(
            sa.text(
                "SELECT coalesce(sum(tokens_in), 0) + coalesce(sum(tokens_out), 0) + coalesce(sum(spend_usd), 0) "
                "FROM chat_messages WHERE session_id = :s"
            ),
            {"s": body["session_id"]},
        ).scalar()
    assert usage == 0
    assert msgs[0].turn_id and msgs[0].turn_id != "turn_1" and msgs[0].turn_id == msgs[1].turn_id
    assert msgs[-1].role == "system" and msgs[-1].parts[0]["type"] == "continued_from"
    assert msgs[-1].parts[0]["source_session_id"] == main.id
    assert len(chat_message_repo().list_messages(main.id)) == 4


def test_continue_respects_clear(world, topics_on):
    from datetime import UTC, datetime

    from app.chat.context_clear import marker_parts
    from src.repositories import chat_message_repo

    main = _main_with_two_turns(world)
    _insert_message(main.id, "system", "/clear", parts=marker_parts(), at=datetime.now(UTC))
    _insert_message(main.id, "user", "Q3", turn_id="turn_3", at=datetime.now(UTC))
    _insert_message(main.id, "assistant", "A3", turn_id="turn_3", at=datetime.now(UTC))
    _turn(main.id, "turn_3", "answered")
    r = _continue(world, main.id, "turn_3")
    assert r.status_code == 201, r.text
    msgs = chat_message_repo().list_messages(r.json()["session_id"])
    assert [m.content for m in msgs if m.role != "system"] == ["Q3", "A3"]


def test_continue_from_a_private_conversation_keeps_the_copy_private(world, topics_on):
    from src.repositories import agent_conversation_repo

    main = _main_with_two_turns(world)
    with agent_conversation_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE chat_sessions SET private_since = now() WHERE id = :id"), {"id": main.id})
    r = _continue(world, main.id, "turn_1")
    assert r.status_code == 201, r.text
    with agent_conversation_repo().engine.connect() as conn:
        private_since = conn.execute(
            sa.text("SELECT private_since FROM chat_sessions WHERE id = :id"), {"id": r.json()["session_id"]}
        ).scalar()
    assert private_since is not None


def test_continue_unknown_turn_404(world, topics_on):
    main = _main_with_two_turns(world)
    r = _continue(world, main.id, "turn_x")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "turn_not_found"


def test_continue_running_turn_409(world, topics_on):
    from datetime import UTC, datetime

    from src.repositories import agent_conversation_repo

    main = _main_with_two_turns(world)
    _insert_message(main.id, "user", "Q3", turn_id="turn_3", at=datetime.now(UTC))
    _turn(main.id, "turn_3", None)
    before = len(agent_conversation_repo().list_threads(GRANTEE, world.agent_id, include_closed=True))
    r = _continue(world, main.id, "turn_3")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "turn_running"
    assert len(agent_conversation_repo().list_threads(GRANTEE, world.agent_id, include_closed=True)) == before


def test_continue_held_session_409(world, topics_on, monkeypatch):
    import app.auth.session_sensitivity as sensitivity

    main = _main_with_two_turns(world)
    monkeypatch.setattr(sensitivity, "chat_held", lambda chat_id: chat_id == main.id)
    r = _continue(world, main.id, "turn_1")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "session_restricted"


def test_continue_at_limit_409(world, topics_on, monkeypatch):
    import app.api.agent_topics as topics_api

    main = _main_with_two_turns(world)
    monkeypatch.setattr(topics_api, "max_open_topics", lambda: 0)
    r = _continue(world, main.id, "turn_1")
    assert r.status_code == 409 and r.json()["detail"] == {"code": "topic_limit_reached", "limit": 0}


def _delete(world, session_id, token=None):
    return world.client.delete(f"/api/v1/agent-threads/{session_id}", headers=_auth(token or world.grantee_token))


@pytest.fixture
def killed(monkeypatch):
    import app.api.chat as chat_api

    seen: list[str] = []

    async def _kill(request, chat_id, *, reason, confirm=False):
        seen.append(chat_id)
        return True, ""

    monkeypatch.setattr(chat_api, "_kill_quietly", _kill)
    return seen


def test_delete_topic(world, topics_on, killed):
    from datetime import UTC, datetime

    from src.repositories import agent_conversation_repo

    topic = _new_topic(agent_conversation_repo(), world.agent_id, title="Q3")
    _insert_message(topic.id, "user", "hello", at=datetime.now(UTC))
    _insert_message(topic.id, "assistant", "hi", at=datetime.now(UTC))
    r = _delete(world, topic.id)
    assert r.status_code == 204, r.text
    assert killed == [topic.id]
    assert world.client.get(f"/api/v1/agent-threads/{topic.id}", headers=_auth(world.grantee_token)).status_code == 404
    with agent_conversation_repo().engine.connect() as conn:
        left = conn.execute(
            sa.text("SELECT count(*) FROM chat_messages WHERE session_id = :s"), {"s": topic.id}
        ).scalar()
    assert left == 0


def _audit_params(action, resource):
    import json

    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, resource=resource, limit=10)
    assert len(rows) == 1, rows
    params = rows[0]["params"]
    return json.loads(params) if isinstance(params, str) else params


def test_continue_audit_names_source_topic_and_count(world, topics_on):
    main = _main_with_two_turns(world)
    r = _continue(world, main.id, "turn_1")
    assert r.status_code == 201, r.text
    topic_id = r.json()["session_id"]
    params = _audit_params("agent.topic.continue", f"session:{topic_id}")
    assert params["source_session_id"] == main.id
    assert params["topic_id"] == topic_id
    assert params["copied"] == 2


def test_delete_audit_carries_the_purge_report(world, topics_on, killed):
    from src.repositories import agent_conversation_repo

    topic = _new_topic(agent_conversation_repo(), world.agent_id, title="Q3")
    assert _delete(world, topic.id).status_code == 204
    params = _audit_params("agent.topic.delete", f"session:{topic.id}")
    assert params["failed"] == []


def test_delete_main_conversation_refused(world, topics_on):
    from src.repositories import agent_conversation_repo

    main, _ = agent_conversation_repo().ensure_main(user_email=GRANTEE, agent_id=world.agent_id)
    r = _delete(world, main.id)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "main_conversation"


def test_delete_topic_with_task_refused(world, topics_on, killed):
    from src.repositories import agent_conversation_repo

    topic = _new_topic(agent_conversation_repo(), world.agent_id, title="Ticket 42")
    with agent_conversation_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO agent_tasks (id, agent_id, owner_user_id, subject_id, subject_label, topic_session_id, "
                "state, origin_prompt) VALUES (:id, :a, 'grantee1', 'ticket-42', 'Ticket 42', :t, 'done', 'p')"
            ),
            {"id": f"task_{uuid.uuid4().hex[:8]}", "a": world.agent_id, "t": topic.id},
        )
    r = _delete(world, topic.id)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "topic_has_task"
    assert killed == []
    assert world.client.get(f"/api/v1/agent-threads/{topic.id}", headers=_auth(world.grantee_token)).status_code == 200


def test_delete_other_persons_topic_404(world, topics_on):
    from src.repositories import agent_conversation_repo

    topic = _new_topic(agent_conversation_repo(), world.agent_id, title="mine")
    r = _delete(world, topic.id, token=world.owner_token)
    assert r.status_code == 404


@pytest.fixture
def live_main(pg_engine_at_head, monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from app.chat.workdir import WorkdirManager
    from app.coordination.factory import reset_coordination_for_tests
    from src.duckdb_conn import _open_duckdb
    from tests.chat_fakes import FakeProvider

    reset_coordination_for_tests()
    repo = ChatRepository(_open_duckdb(":memory:"))
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("d")
    workdir_mgr = WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )
    provider = FakeProvider()
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=5, provider="docker"),
    )
    yield SimpleNamespace(engine=pg_engine_at_head, mgr=mgr, provider=provider)
    reset_coordination_for_tests()
    db_pg.dispose()


def test_a_connection_attached_after_the_main_conversation_started_reaches_it_at_the_next_message(live_main):
    import asyncio

    from app.api.agents_builder_shared import _sync_builder_scope
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories import (
        agent_conversation_repo,
        agents_repo,
        mcp_sources_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )
    from app.chat import toolset_snapshot
    from tests.chat_fakes import FakeWS, _wait_until

    users_repo().create(id="owner1", email=OWNER, name="owner1")
    admins = user_groups_repo().get_by_name(SYSTEM_ADMIN_GROUP) or user_groups_repo().create(
        name=SYSTEM_ADMIN_GROUP, description="admins", created_by="test"
    )
    user_group_members_repo().add_member("owner1", admins["id"], source="system_seed")
    mcp_sources_repo().upsert(
        id="src_tracker", name="Tracker", transport="stdio", command="/bin/true", args=[], scope="shared"
    )
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="owner1",
        name="Fresh",
        slug="fresh",
        system_prompt="You help.",
        plugins_mode="selected",
        connections_mode="selected",
        tables_mode="selected",
        memory_mode="selected",
    )
    session, _ = agent_conversation_repo().ensure_main(user_email=OWNER, agent_id=agent_id)
    mgr, provider = live_main.mgr, live_main.provider

    def connections_at_each_spawn():
        return [
            json.loads(row["effective_scope"])["connections"]
            for row in agents_repo().list_scope_snapshots(session.id)
        ]

    def renewals():
        with live_main.engine.connect() as conn:
            return [
                json.loads(row) if isinstance(row, str) else row
                for row in conn.execute(
                    sa.text("SELECT params FROM audit_log WHERE action = 'chat.session_segment_renewed'")
                ).scalars()
            ]

    async def say(text):
        await mgr.send_user_message(session.id, text, sender_email=OWNER)
        live = mgr._live[session.id]
        live.handle.emit({"type": "assistant_message", "content": "ok"})
        live.handle.emit({"type": "done"})
        assert await _wait_until(lambda: not live.turn_in_flight)

    async def run():
        ws = FakeWS()
        attach = asyncio.create_task(mgr.attach(session.id, ws))
        await _wait_until(lambda: any(e.sink is ws for e in getattr(mgr._live.get(session.id), "sinks", [])))
        first = mgr._live[session.id].handle
        assert connections_at_each_spawn() == [[]]
        noted_at_start = toolset_snapshot.recall(session.id)["tools_checked_at"]

        await say("anything new?")
        assert len(provider.spawned) == 1 and not first.killed

        _sync_builder_scope(agent_id, [], [], "owner1", connections=["src_tracker"])
        await say("search your tools for the tracker")

        assert first.killed and len(provider.spawned) == 2
        assert mgr._live[session.id].handle is provider.spawned[1]
        assert any(e.sink is ws for e in mgr._live[session.id].sinks)
        assert connections_at_each_spawn() == [[], ["src_tracker"]]
        assert [r.get("reason") for r in renewals()] == ["tool_set"]
        noted_after_attach = toolset_snapshot.recall(session.id)["tools_checked_at"]
        assert noted_after_attach != noted_at_start

        await say("and again")
        assert len(provider.spawned) == 2
        assert toolset_snapshot.recall(session.id)["tools_checked_at"] == noted_after_attach

        await mgr.kill(session.id, reason="test_done")
        for handle in provider.spawned:
            handle.emit_eof()
        await asyncio.wait({attach}, timeout=5)

    asyncio.run(run())
