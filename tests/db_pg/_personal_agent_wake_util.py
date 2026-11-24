from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import sqlalchemy as sa

from app.worker.registry import ClaimContext
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifacts_api_pg import _skip_unless_pg

OWNER = "pw-owner"
PERSON = "pw-person"


class Crash(BaseException):
    pass


class FakeMessages:
    def __init__(self, script, after_call=None):
        self.script = list(script)
        self.calls = []
        self.after_call = after_call

    def create(self, **kwargs):
        self.calls.append({**kwargs, "messages": [dict(m) for m in kwargs["messages"]]})
        step = self.script.pop(0)
        if isinstance(step, BaseException):
            raise step
        if self.after_call:
            self.after_call(len(self.calls))
        return step


def text(value):
    return SimpleNamespace(type="text", text=value)


def tool(name, tool_id, **arguments):
    return SimpleNamespace(type="tool_use", id=tool_id, name=name, input=arguments)


def reply(*blocks):
    usage = SimpleNamespace(
        input_tokens=100, output_tokens=20, cache_read_input_tokens=0, cache_creation_input_tokens=0
    )
    return SimpleNamespace(content=list(blocks), usage=usage, model="fake", stop_reason="end_turn")


def install_client(monkeypatch, script, after_call=None):
    client = SimpleNamespace(messages=FakeMessages(script, after_call))
    monkeypatch.setattr("src.personal_agent.wake.messages_client", lambda model, timeout=60.0: (client, model))
    return client.messages


def _wire_message(step):
    content = []
    for block in step.content:
        if block.type == "text":
            content.append({"type": "text", "text": block.text})
        else:
            content.append({"type": "tool_use", "id": block.id, "name": block.name, "input": dict(block.input)})
    return {
        "id": "msg_wake",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": content,
        "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": step.usage.input_tokens,
            "output_tokens": step.usage.output_tokens,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
    }


def install_runtime_client(monkeypatch, script, counted_tokens=500):
    import json

    import anthropic
    import httpx2

    from app import switches

    script = list(script)
    requests = []

    def answer(request):
        if request.url.path.endswith("/count_tokens"):
            body = json.loads(request.content)
            tokens = counted_tokens(body) if callable(counted_tokens) else counted_tokens
            return httpx2.Response(200, json={"input_tokens": tokens})
        requests.append(json.loads(request.content))
        return httpx2.Response(200, json=_wire_message(script.pop(0)))

    class WiredAnthropic(anthropic.AsyncAnthropic):
        def __init__(self, **kwargs):
            transport = httpx2.MockTransport(answer)
            super().__init__(**kwargs, http_client=anthropic.DefaultAsyncHttpxClient(transport=transport))

    monkeypatch.setattr(anthropic, "AsyncAnthropic", WiredAnthropic)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-wake-test")
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == "inprocess_llm_runtime" else real(name))
    return requests


def setting_overrides(monkeypatch):
    from app import instance_config

    state = {}
    real = instance_config.get_value

    def fake(*keys, default=None):
        if keys[0] == "personal_agent" and len(keys) == 2 and keys[1] in state:
            return state[keys[1]]
        return real(*keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", fake)
    return state


def artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "personal_artifact_agent" else real(name)
    )


def make_world(state_backend, pg_engine):
    _skip_unless_pg(state_backend)
    from src.db import SYSTEM_EVERYONE_GROUP
    from src.personal_agent.provisioning import ensure_personal_agent
    from src.repositories import user_group_members_repo, user_groups_repo, users_repo

    everyone = user_groups_repo().get_by_name(SYSTEM_EVERYONE_GROUP)
    for uid in (OWNER, PERSON):
        users_repo().create(id=uid, email=f"{uid}@example.com", name=uid)
        user_group_members_repo().add_member(uid, everyone["id"], source="system_seed")
    ensure_personal_agent(PERSON)
    from src.artifacts.service import service

    return service()


def make_artifact(svc, title="Travel policy", body="Economy class for flights under 6 hours."):
    return svc.create(
        actor={"id": OWNER},
        title=title,
        content={"markdown": f"# {title}\n\n{body}\n"},
        visibility="instance",
        instance_audience="everyone",
        reader_menu=True,
        password=None,
        design_system_ref=None,
    )


def share_event(pg_engine, artifact_id, target=PERSON, agent_owned=True):
    from src.repositories import artifact_events_repo, personal_agent_notices_repo

    with pg_engine.begin() as conn:
        event_id = artifact_events_repo().insert(
            conn,
            {
                "artifact_id": artifact_id,
                "kind": "share",
                "audience": "recipient",
                "actor_user_id": OWNER,
                "actor_agent_id": None,
                "target_user_id": target,
                "source_ref": uuid4().hex,
                "detail": {"level": "read"},
            },
        )
        if agent_owned:
            personal_agent_notices_repo().open_on(
                conn,
                user_id=target,
                event_id=event_id,
                kind="share",
                artifact_id=artifact_id,
                delay_seconds=300,
                level="read",
                actor_user_id=OWNER,
            )
    artifact_events_repo().assign_positions()
    return event_id


def narrow(pg_engine, artifact_id):
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET instance_audience = 'shared' WHERE id = :id"), {"id": artifact_id})


def claim_batch(user=PERSON):
    from datetime import UTC, datetime

    from src.personal_agent.batches import sweep
    from src.repositories import personal_agent_batches_repo

    sweep(datetime.now(UTC))
    return personal_agent_batches_repo().open_for_user(user)


def run(batch, job="job_1", lease="lease_1"):
    from src.personal_agent.wake import run_wake

    return run_wake({"user_id": batch["user_id"], "batch_id": batch["id"]}, ClaimContext(job, lease))


def rows(pg_engine, query, **params):
    with pg_engine.connect() as conn:
        return [dict(r) for r in conn.execute(sa.text(query), params).mappings()]


def build_world(state_backend, monkeypatch, pg_engine):
    artifacts_env(monkeypatch)
    return make_world(state_backend, pg_engine)
