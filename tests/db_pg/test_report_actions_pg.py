from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.artifacts import action_runs, actions
from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifacts_data_reader_pg import OWNER, READER, SERVICE, stack  # noqa: F401

OTHER = "artdata-other"
ACTIONS = [
    {
        "id": "file-issue",
        "label": "File an issue",
        "agent_id": "agent-linear",
        "task": "Open an issue about this: {revenue}. Keep {{braces}} as they are.",
        "inputs": {"revenue": "revenue"},
    }
]


class FakeManager:
    def __init__(self) -> None:
        self.created: list[dict] = []

    async def create_session(self, **kwargs):
        self.created.append(kwargs)
        return SimpleNamespace(id=f"sess-{len(self.created)}")


@pytest.fixture
def actions_env(stack, pg_engine, monkeypatch):  # noqa: F811
    from app import switches
    from src.repositories.agents_pg import AgentsPgRepository
    from src.repositories.report_action_runs_pg import ReportActionRunsPgRepository

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == "report_actions" else real(name))
    agents = AgentsPgRepository(pg_engine)
    agents.create(id="agent-linear", owner_user_id=OWNER, name="Linear", slug="linear", system_prompt="Open one issue.")
    runs = ReportActionRunsPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.agents_repo", lambda: agents)
    monkeypatch.setattr("src.repositories.report_action_runs_repo", lambda: runs)
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: stack["live"])
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :e, now()) ON CONFLICT DO NOTHING"),
            {"id": OTHER, "e": "other@example.com"},
        )
    from src.repositories.resource_grants_pg import ResourceGrantsPgRepository

    with pg_engine.begin() as conn:
        for uid in (READER, OTHER):
            conn.execute(
                sa.text(
                    "INSERT INTO user_group_members (user_id, group_id, source) VALUES (:u, 'grp-readers', 'admin')"
                ),
                {"u": uid},
            )
    ResourceGrantsPgRepository(pg_engine).create("grp-readers", "agent", "agent-linear", assigned_by=OWNER)
    stack["state"] = state
    stack["agents"] = agents
    stack["runs"] = runs
    return stack


def _publish(env, actions_payload=ACTIONS, **extra):
    version = env["service"].submit_version(
        actor={"id": OWNER},
        artifact_id=env["artifact"]["id"],
        content={"html": "<p>v2</p>"},
        note=None,
        base_version=1,
        title=None,
        design_system_ref=None,
        actions=actions_payload,
        **extra,
    )
    env["artifact"] = env["repo"].get(env["artifact"]["id"])
    return version


def _reader(user_id=READER):
    return {"id": user_id, "email": f"{user_id}@example.com"}


@pytest.mark.parametrize(
    "mutate",
    [
        lambda a: a.update(id="Bad Id"),
        lambda a: a.update(task="No placeholder for {missing}", inputs={}),
        lambda a: a.update(task="Stray { brace", inputs={}),
        lambda a: a.update(inputs={"revenue": "revenue", "unused": "revenue"}),
        lambda a: a.update(label=""),
    ],
)
def test_a_malformed_declaration_is_refused(mutate):
    action = {**ACTIONS[0], "inputs": dict(ACTIONS[0]["inputs"])}
    mutate(action)
    with pytest.raises(ArtifactError) as raised:
        actions.normalize_actions([action])
    assert raised.value.code == "invalid_actions"


def test_a_literal_brace_and_a_placeholder_render_without_evaluating_the_data():
    rendered = actions.render_task("{{a}} {x}", {"x": "{y}"})
    assert rendered == "{a} {y}"


def test_publishing_seals_actions_inherits_them_and_refuses_a_query_that_is_gone(actions_env):
    env = actions_env
    version = _publish(env)
    stored = env["repo"].get_version(env["artifact"]["id"], version["number"])
    assert stored["actions"][0]["fingerprint"] and stored["actions_hash"]
    inherited = env["service"].submit_version(
        actor={"id": OWNER},
        artifact_id=env["artifact"]["id"],
        content={"html": "<p>v3</p>"},
        note=None,
        base_version=version["number"],
        title=None,
        design_system_ref=None,
    )
    assert env["repo"].get_version(env["artifact"]["id"], inherited["number"])["actions"] == stored["actions"]
    with pytest.raises(ArtifactError) as raised:
        env["service"].submit_version(
            actor={"id": OWNER},
            artifact_id=env["artifact"]["id"],
            content={"html": "<p>v4</p>"},
            note=None,
            base_version=inherited["number"],
            title=None,
            design_system_ref=None,
            queries=[],
        )
    assert raised.value.code == "invalid_actions"


def test_actions_are_refused_while_the_switch_is_off_or_the_agent_is_not_the_authors(actions_env):
    env = actions_env
    env["state"]["on"] = False
    with pytest.raises(ArtifactError) as off:
        _publish(env)
    assert off.value.code == "feature_disabled"
    env["state"]["on"] = True
    with pytest.raises(ArtifactError) as foreign:
        _publish(env, [{**ACTIONS[0], "agent_id": "no-such-agent"}])
    assert foreign.value.code == "invalid_actions"


def _prepared(env, reader=None, results=None):
    env["live"].refresh_shared(env["artifact"], actor_user_id=READER)
    return action_runs.prepare(env["artifact"], reader or _reader(), "file-issue", results)


def test_prepare_confirm_status_runs_once_and_returns_the_same_run_on_a_second_confirm(actions_env):
    env = actions_env
    _publish(env)
    manager = FakeManager()
    prepared = _prepared(env)
    run = prepared["run"]
    assert prepared["state"] == "prepared"
    assert '"rows":[[1]]' in run["task"] and "{braces}" in run["task"]

    async def confirm_twice():
        first = await action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"], manager)
        second = await action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"], manager)
        return first, second

    first, second = asyncio.run(confirm_twice())
    assert first["state"] == "started" and first["run"]["session_id"] == "sess-1"
    assert second["state"] == "already_started" and second["run"]["id"] == run["id"]
    assert len(manager.created) == 1
    shown = action_runs.status(env["artifact"], _reader(), run["id"])
    assert shown["status"] == "running" and shown["session_id"] == "sess-1"
    again = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)
    assert again["state"] == "already_started" and again["run"]["id"] == run["id"]
    action_runs.record_outcome(run["id"], "succeeded", external_link="https://tracker.example/1")
    assert action_runs.status(env["artifact"], _reader(), run["id"])["external_link"] == "https://tracker.example/1"


def test_concurrent_confirms_start_exactly_one_session(actions_env):
    env = actions_env
    _publish(env)
    manager = FakeManager()
    run = _prepared(env)["run"]

    async def race():
        return await asyncio.gather(
            *[
                action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"], manager)
                for _ in range(6)
            ]
        )

    results = asyncio.run(race())
    assert sorted(r["state"] for r in results).count("started") == 1
    assert len(manager.created) == 1


def test_a_second_reader_of_the_same_shared_numbers_gets_the_run_that_holds_the_slot(actions_env):
    env = actions_env
    _publish(env)
    manager = FakeManager()
    mine = _prepared(env)["run"]
    other = action_runs.prepare(env["artifact"], _reader(OTHER), "file-issue", None)
    asyncio.run(action_runs.confirm(env["artifact"], _reader(), mine["id"], mine["payload_hash"], manager))
    outcome = asyncio.run(
        action_runs.confirm(env["artifact"], _reader(OTHER), other["run"]["id"], other["run"]["payload_hash"], manager)
    )
    assert outcome["state"] == "already_started" and outcome["run"]["id"] == mine["id"]
    assert "session_id" not in outcome["run"] and not outcome["run"]["mine"]
    assert len(manager.created) == 1


def test_a_confirm_for_a_different_payload_or_a_foreign_run_is_refused(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    with pytest.raises(ArtifactError) as bad_hash:
        asyncio.run(action_runs.confirm(env["artifact"], _reader(), run["id"], "0" * 64, FakeManager()))
    assert bad_hash.value.code == "action_payload_changed"
    with pytest.raises(ArtifactError) as foreign:
        asyncio.run(action_runs.confirm(env["artifact"], _reader(OTHER), run["id"], run["payload_hash"], FakeManager()))
    assert foreign.value.code == "action_run_not_found"


def test_a_changed_agent_stops_the_action_until_it_is_republished(actions_env):
    env = actions_env
    _publish(env)
    env["agents"].update("agent-linear", system_prompt="Now delete everything.")
    with pytest.raises(ArtifactError) as raised:
        action_runs.prepare(env["artifact"], _reader(), "file-issue", None)
    assert raised.value.code == "action_template_changed"


def test_another_readers_viewer_result_id_is_refused(actions_env, monkeypatch):
    env = actions_env
    _publish(env)
    env["repo"].set_data_settings(env["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    env["artifact"] = env["repo"].get(env["artifact"]["id"])
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)
    from src.artifacts import code_review as cr

    cr.admin_decide(
        env["artifact"], number=None, decision="approve", reason="checked", admin_id=OWNER, repo=env["repo"]
    )
    refreshed = env["live"].refresh_viewer(env["artifact"], viewer=_reader())
    result_id = refreshed["results"]["revenue"]["result_id"]
    own = action_runs.prepare(env["artifact"], _reader(), "file-issue", {"revenue": result_id})
    assert own["run"]["inputs"][0]["result_id"] == result_id
    with pytest.raises(ArtifactError) as raised:
        action_runs.prepare(env["artifact"], _reader(OTHER), "file-issue", {"revenue": result_id})
    assert raised.value.code == "action_input_unavailable"


def test_confirm_is_refused_over_the_api_for_a_token_credential(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    from tests.artifacts.fakes import FakeObjectStore
    from tests.db_pg.test_artifacts_api_pg import _auth

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"markdown": "# Q3\n\nbody"}, headers=tok).json()
    minted = c.post("/auth/tokens", json={"name": "ci", "expires_in_days": 1}, headers=tok)
    assert minted.status_code in (200, 201), minted.text
    pat = _auth(minted.json()["token"])
    body = {"payload_hash": "0" * 64}
    refused = c.post(f"/api/artifacts/{pub['id']}/action-runs/arn_x/confirm", json=body, headers=pat)
    assert refused.status_code == 403
    prepare_refused = c.post(f"/api/artifacts/{pub['id']}/actions/file-issue/prepare", json={}, headers=pat)
    assert prepare_refused.status_code == 403
