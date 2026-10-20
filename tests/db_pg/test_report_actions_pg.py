from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.artifacts import action_inputs, action_runs, actions
from src.artifacts.errors import ArtifactError
from tests.db_pg.test_artifacts_data_reader_pg import OWNER, READER, SERVICE, stack  # noqa: F401

pytestmark = pytest.mark.pg_only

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
    def __init__(self, fail_send: bool = False) -> None:
        self.created: list[dict] = []
        self.sent: list[tuple[str, str]] = []
        self.sinks: list = []
        self.fail_send = fail_send

    async def create_action_session(self, **kwargs):
        self.created.append(kwargs)
        return SimpleNamespace(id=f"sess-{len(self.created)}")

    async def attach(self, session_id, sink, is_primary=True):
        self.sinks.append(sink)

    async def detach_sink(self, session_id, sink):
        self.sinks.remove(sink)

    async def send_user_message(self, session_id, text, sender_email=None):
        if self.fail_send:
            raise RuntimeError("runner down")
        self.sent.append((session_id, text))


class FakeJobs:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def enqueue(self, kind, payload, *, max_attempts=3, idempotency_key=None):
        if idempotency_key and any(r["key"] == idempotency_key for r in self.rows):
            return None
        row = {"kind": kind, "payload": payload, "key": idempotency_key}
        self.rows.append(row)
        return row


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
    from src.repositories.agent_action_policy_pg import AgentActionPolicyPgRepository

    policies = AgentActionPolicyPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.agent_action_policy_repo", lambda: policies)
    stack["policies"] = policies
    runs = ReportActionRunsPgRepository(pg_engine)
    policies.replace("agent-linear", {"linear_create_issue": {"team": {"fixed": "ENG"}}}, OWNER)
    monkeypatch.setattr("src.repositories.agents_repo", lambda: agents)
    from src.repositories.report_action_dispatches_pg import ReportActionDispatchesPgRepository

    monkeypatch.setattr("src.repositories.report_action_runs_repo", lambda: runs)
    dispatch_repo = ReportActionDispatchesPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.report_action_dispatches_repo", lambda: dispatch_repo)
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
    jobs = FakeJobs()
    monkeypatch.setattr("src.repositories.jobs_repo", lambda: jobs)
    stack["action_jobs"] = jobs
    stack["state"] = state
    stack["agents"] = agents
    stack["runs"] = runs
    return stack


def _starts(env):
    return [row for row in env["action_jobs"].rows if row["kind"] == "report-action-start"]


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


def test_an_input_renders_as_plain_text_in_the_task():
    render = action_inputs.render_text
    assert "33750419.88" in render(["value"], [[33750419.8849]], 1, False)
    small = render(["r", "t", "s"], [[0.153, 0.0012, 0.000012]], 1, False)
    assert all(v in small for v in ("0.153", "0.0012", "0.000012")) and "e-" not in small
    table = render(["m", "v"], [["a", 1.5], ["b", 2]], 5, True)
    assert table.count("m") == 1 and "a" in table and "1.5" in table and "2" in table
    assert "2" in table and "5" in table and "{" not in table
    empty = render(["v"], [], 0, False)
    oversized = render(["v"], [], 3, True)
    assert "3" in oversized and not any(ch.isdigit() for ch in empty) and oversized != empty
    complete = render(["v"], [[1], [2]], 2, False)
    capped = render(["v"], [[1], [2]], 2, True)
    assert capped != complete and capped.startswith(complete)

    wide = [f"column_{n}" for n in range(40)]
    many = [[f"value_{r}_{n}" for n in range(40)] for r in range(400)]
    frozen = action_inputs._freeze("a", "q", {"columns": wide, "rows": many}, "p")
    assert frozen.truncated and 0 < frozen.shown_rows < 400
    assert len(frozen.serialized.encode()) < action_inputs.MAX_INPUT_BYTES
    assert str(frozen.shown_rows) in frozen.serialized and "400" in frozen.serialized
    assert frozen.serialized.count("column_0 ") == 1

    huge = action_inputs._freeze("a", "q", {"columns": ["v"], "rows": [["x" * 40000]]}, "p")
    assert "1" in huge.serialized and "x" * 100 not in huge.serialized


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


def test_prepare_confirm_start_status_runs_once_and_returns_the_same_run_on_a_second_confirm(actions_env):
    env = actions_env
    _publish(env)
    manager = FakeManager()
    prepared = _prepared(env)
    run = prepared["run"]
    assert prepared["state"] == "prepared"
    assert '{"query"' not in run["task"] and "{braces}" in run["task"] and "{braces}" in run["task"]

    first = action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    second = action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    assert first["state"] == "started" and second["state"] == "already_started"
    assert [row["payload"] for row in _starts(env)] == [{"run_id": run["id"]}]

    assert asyncio.run(action_runs.start_run(manager, run["id"])) == "started"
    assert asyncio.run(action_runs.start_run(manager, run["id"])) == "skipped"
    assert manager.sent == [("sess-1", run["task"])]
    shown = action_runs.status(env["artifact"], _reader(), run["id"])
    assert shown["status"] == "running" and shown["session_id"] == "sess-1"
    again = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)
    assert again["state"] == "already_started" and again["run"]["id"] == run["id"]
    action_runs.record_outcome(run["id"], "succeeded", external_link="https://tracker.example/1")
    assert action_runs.status(env["artifact"], _reader(), run["id"])["external_link"] == "https://tracker.example/1"


def test_a_prepare_from_a_stale_report_version_is_refused(actions_env):
    env = actions_env
    _publish(env)
    head = int(env["artifact"]["head_version"])
    env["live"].refresh_shared(env["artifact"], actor_user_id=READER)
    with pytest.raises(ArtifactError) as refused:
        action_runs.prepare(env["artifact"], _reader(), "file-issue", None, expected_version=head - 1)
    assert refused.value.status == 409 and refused.value.code == "action_version_changed"
    current = action_runs.prepare(env["artifact"], _reader(), "file-issue", None, expected_version=head)
    assert current["state"] == "prepared"


def test_the_reader_is_told_once_per_outcome_and_again_when_unknown_turns_into_success(actions_env, monkeypatch):
    env = actions_env
    told: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload, **kw: told.append((user, payload))
    )
    _publish(env)
    run = _prepared(env)["run"]
    action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    action_runs.record_outcome(run["id"], "unknown", error_code="write_result_uncertain")
    action_runs.record_outcome(run["id"], "succeeded", external_link="https://tracker.example/1")
    assert action_runs.record_outcome(run["id"], "succeeded") is None
    assert [user for user, _ in told] == [READER, READER]
    assert [payload["event_key"] for _, payload in told] == [
        f"report_action_outcome:{run['id']}:unknown",
        f"report_action_outcome:{run['id']}:succeeded",
    ]
    assert told[1][1]["url"] == f"/artifacts/{env['artifact']['id']}/actions/file-issue?run={run['id']}"


def test_a_task_that_cannot_be_delivered_fails_the_run_and_frees_the_slot(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    assert asyncio.run(action_runs.start_run(FakeManager(fail_send=True), run["id"])) == "failed"
    assert action_runs.status(env["artifact"], _reader(), run["id"])["status"] == "failed"
    retry = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)
    assert retry["state"] == "prepared" and retry["run"]["id"] != run["id"]


def test_concurrent_confirms_queue_exactly_one_start(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    with ThreadPoolExecutor(8) as pool:
        results = list(
            pool.map(
                lambda _: action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"]), range(8)
            )
        )
    assert [r["state"] for r in results].count("started") == 1
    assert len(_starts(env)) == 1


def test_a_newer_preview_supersedes_the_open_one_and_the_old_run_cannot_start(actions_env):
    env = actions_env
    _publish(env)
    old = _prepared(env)["run"]
    new = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)["run"]
    assert new["id"] != old["id"]
    with pytest.raises(ArtifactError) as raised:
        action_runs.confirm(env["artifact"], _reader(), old["id"], old["payload_hash"])
    assert raised.value.code == "action_prepare_expired"
    assert _starts(env) == []
    assert env["runs"].reserve(new["id"], READER, "1" * 64) == ("not_prepared", None)
    assert action_runs.confirm(env["artifact"], _reader(), new["id"], new["payload_hash"])["state"] == "started"


def test_an_overdue_preview_reads_as_expired(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    with env["runs"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE report_action_runs SET prepared_expires_at = now() - interval '1 minute'"))
    assert action_runs.status(env["artifact"], _reader(), run["id"])["status"] == "expired"


def test_confirm_fails_closed_for_an_agent_without_an_action_policy(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    env["policies"].delete_for_agent("agent-linear")
    with pytest.raises(ArtifactError) as raised:
        action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    assert raised.value.code == "action_mode_unavailable" and raised.value.status == 409
    assert _starts(env) == []
    assert action_runs.status(env["artifact"], _reader(), run["id"])["status"] == "prepared"


def test_publishing_refuses_an_agent_without_a_policy_and_a_policy_change_stops_the_action(actions_env):
    env = actions_env
    env["policies"].delete_for_agent("agent-linear")
    with pytest.raises(ArtifactError) as bare:
        _publish(env)
    assert bare.value.code == "invalid_actions"
    env["policies"].replace("agent-linear", {"linear_create_issue": {"team": {"fixed": "ENG"}}}, OWNER)
    _publish(env)
    env["policies"].replace("agent-linear", {"linear_create_issue": {"team": {"fixed": "OPS"}}}, OWNER)
    with pytest.raises(ArtifactError) as changed:
        action_runs.prepare(env["artifact"], _reader(), "file-issue", None)
    assert changed.value.code == "action_template_changed"


class _Provider:
    def __init__(self, enforcing: bool) -> None:
        self.enforces_action_mode = enforcing


class _ManagerCore:
    def __init__(self, enforcing: bool) -> None:
        self._provider = _Provider(enforcing)
        self.created: list[dict] = []

    async def create_session(self, **kwargs):
        self.created.append(kwargs)
        return SimpleNamespace(id="sess-real")

    async def create_action_session(self, **kwargs):
        from app.chat.manager import ChatManager

        return await ChatManager.create_action_session(self, **kwargs)

    async def attach(self, session_id, sink, is_primary=True):
        return None

    async def send_user_message(self, session_id, text, sender_email=None):
        return None


def test_the_session_is_created_in_action_mode_and_refused_on_a_provider_that_cannot_enforce_it(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    enforcing = _ManagerCore(True)
    assert asyncio.run(action_runs.start_run(enforcing, run["id"])) == "started"
    created = enforcing.created[0]
    assert created["profile"] == "agent-action"
    assert created["profile_context_json"] == {"agent_id": "agent-linear"}
    assert created["agent_id"] == "agent-linear"

    again = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)
    assert again["state"] == "already_started"
    env["runs"].finish(run["id"], "failed", from_statuses=("running",))
    second = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)["run"]
    action_runs.confirm(env["artifact"], _reader(), second["id"], second["payload_hash"])
    weak = _ManagerCore(False)
    assert asyncio.run(action_runs.start_run(weak, second["id"])) == "failed"
    assert weak.created == []
    shown = action_runs.status(env["artifact"], _reader(), second["id"])
    assert shown["status"] == "failed" and shown["error_code"] == "action_mode_unsupported_provider"


def test_a_shared_filtered_result_of_another_principal_is_refused(actions_env, monkeypatch):
    import json

    from src.artifacts import filtered_runs as fr

    env = actions_env
    monkeypatch.setattr(fr, "require_governance", lambda: None)
    monkeypatch.setattr(env["live"].cache, "kv_delete", lambda key: None, raising=False)
    runs = fr.FilteredRuns(env["live"])
    artifact = env["artifact"]

    def seed(principal):
        entry = {
            "status": "ready",
            "artifact_id": artifact["id"],
            "result_id": "res-1",
            "query": "revenue",
            "principal": principal,
            "columns": ["n"],
            "rows": [[1]],
        }
        runs.index.put("res-1", "rk-1", 600)
        runs.cache.kv_set(fr._entry_key("rk-1"), json.dumps(entry), ttl_s=600)

    seed("shared:someone-else")
    assert runs.action_result(artifact, "res-1", _reader()) is None
    seed(f"shared:{SERVICE}")
    assert runs.action_result(artifact, "res-1", _reader()) is not None


def test_a_second_reader_of_the_same_shared_numbers_gets_the_run_that_holds_the_slot(actions_env):
    env = actions_env
    _publish(env)
    mine = _prepared(env)["run"]
    other = action_runs.prepare(env["artifact"], _reader(OTHER), "file-issue", None)
    action_runs.confirm(env["artifact"], _reader(), mine["id"], mine["payload_hash"])
    outcome = action_runs.confirm(env["artifact"], _reader(OTHER), other["run"]["id"], other["run"]["payload_hash"])
    assert outcome["state"] == "already_started" and outcome["run"]["id"] == mine["id"]
    assert "session_id" not in outcome["run"] and not outcome["run"]["mine"]
    assert len(_starts(env)) == 1


def test_a_confirm_for_a_different_payload_or_a_foreign_run_is_refused(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    with pytest.raises(ArtifactError) as bad_hash:
        action_runs.confirm(env["artifact"], _reader(), run["id"], "0" * 64)
    assert bad_hash.value.code == "action_payload_changed"
    with pytest.raises(ArtifactError) as foreign:
        action_runs.confirm(env["artifact"], _reader(OTHER), run["id"], run["payload_hash"])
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
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setattr(
        "app.api.artifacts.artifacts_config",
        lambda: {
            "enabled": True,
            "host": "hub.agnes.example.com",
            "external_access": "allow",
            "default_visibility": "instance",
            "reader_menu_default": True,
            "upload_grace_seconds": 900,
        },
    )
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
    approval_refused = c.post(
        f"/api/artifacts/{pub['id']}/action-runs/arn_x/approval",
        json={"approval_id": "appr-1", "decision": "allow"},
        headers=pat,
    )
    assert approval_refused.status_code == 403


def test_the_silent_sink_detaches_when_the_first_turn_is_done(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    manager = FakeManager()

    async def go():
        await action_runs.start_run(manager, run["id"])
        assert len(manager.sinks) == 1
        await manager.sinks[0].send_json({"type": "done"})
        await manager.sinks[0].settled()

    asyncio.run(go())
    assert manager.sinks == []


def test_concurrent_prepares_return_one_open_preview(actions_env):
    env = actions_env
    _publish(env)
    env["live"].refresh_shared(env["artifact"], actor_user_id=READER)
    with ThreadPoolExecutor(6) as pool:
        previews = list(
            pool.map(lambda _: action_runs.prepare(env["artifact"], _reader(), "file-issue", None), range(6))
        )
    assert all(p["state"] == "prepared" for p in previews)
    with env["runs"]._engine.connect() as conn:
        open_rows = conn.execute(
            sa.text("SELECT count(*) FROM report_action_runs WHERE status = 'prepared'")
        ).scalar_one()
    assert open_rows == 1


def test_a_failed_start_job_settles_the_run_it_was_for(actions_env, monkeypatch):
    from app.chat import manager as chat_manager
    from app.worker import kinds

    env = actions_env
    _publish(env)
    monkeypatch.setattr(chat_manager, "get_current_chat_manager", lambda: None)
    run = _prepared(env)["run"]
    action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    with pytest.raises(RuntimeError):
        kinds._run_report_action_start({"run_id": run["id"]})
    assert action_runs.status(env["artifact"], _reader(), run["id"])["status"] == "failed"

    second = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)["run"]
    action_runs.confirm(env["artifact"], _reader(), second["id"], second["payload_hash"])
    env["runs"].bind_session(second["id"], "sess-x")
    with pytest.raises(RuntimeError):
        kinds._run_report_action_start({"run_id": second["id"]})
    assert action_runs.status(env["artifact"], _reader(), second["id"])["status"] == "unknown"


def test_an_action_workspace_carries_the_agents_instructions_and_nothing_else(actions_env, tmp_path):
    from app.chat.action_mode import ACTION_MODE_CLAUDE_MD
    from app.chat.manager import ChatManager
    from app.chat.workdir import WorkdirManager

    env = actions_env

    class Core:
        def _load_agent_row(self, agent_id):
            return env["agents"].get_by_id(agent_id)

    session = SimpleNamespace(id="chat_action_1", agent_id="agent-linear")
    text = ChatManager._action_claude_md(Core(), session)
    assert text.startswith(ACTION_MODE_CLAUDE_MD) and "Open one issue." in text
    bare = SimpleNamespace(id="chat_action_2", agent_id=None)
    assert ChatManager._action_claude_md(Core(), bare) == ACTION_MODE_CLAUDE_MD

    manager = WorkdirManager.__new__(WorkdirManager)
    manager._data_dir = tmp_path
    root = manager.prepare_action_session_dir(session.id, text)
    assert sorted(p.name for p in root.iterdir()) == [".claude", "CLAUDE.md", "work"]
    assert "Open one issue." in (root / "CLAUDE.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("frames", "status", "code"),
    [
        ([{"type": "done", "completion": "executor_end"}], "failed", "no_approved_write"),
        (
            [{"type": "error", "kind": "engine_failed"}, {"type": "done", "completion": "executor_end"}],
            "failed",
            "engine_failed",
        ),
        ([{"type": "cancelled"}, {"type": "done"}], "cancelled", None),
    ],
)
def test_the_end_of_the_turn_settles_the_run(actions_env, frames, status, code):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    manager = FakeManager()

    async def go():
        await action_runs.start_run(manager, run["id"])
        sink = manager.sinks[0]
        for frame in frames:
            await sink.send_json(frame)
        await sink.settled()

    asyncio.run(go())
    shown = action_runs.status(env["artifact"], _reader(), run["id"])
    assert shown["status"] == status and shown["error_code"] == code
    assert manager.sinks == []


def test_a_start_after_the_agent_changed_refuses_the_run(actions_env):
    env = actions_env
    _publish(env)
    run = _prepared(env)["run"]
    action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    env["policies"].replace("agent-linear", {"linear_create_issue": {"team": {"fixed": "OPS"}}}, OWNER)
    manager = FakeManager()
    assert asyncio.run(action_runs.start_run(manager, run["id"])) == "failed"
    assert manager.created == []
    shown = action_runs.status(env["artifact"], _reader(), run["id"])
    assert shown["status"] == "failed" and shown["error_code"] == "action_template_changed"


def test_the_frozen_task_is_withheld_once_viewer_data_authorization_is_gone(actions_env, monkeypatch):
    env = actions_env
    _publish(env)
    env["repo"].set_data_settings(env["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    env["artifact"] = env["repo"].get(env["artifact"]["id"])
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)
    from src.artifacts import code_review as cr

    cr.admin_decide(
        env["artifact"], number=None, decision="approve", reason="checked", admin_id=OWNER, repo=env["repo"]
    )
    result_id = env["live"].refresh_viewer(env["artifact"], viewer=_reader())["results"]["revenue"]["result_id"]
    run = action_runs.prepare(env["artifact"], _reader(), "file-issue", {"revenue": result_id})["run"]
    assert action_runs.status(env["artifact"], _reader(), run["id"])["task"]
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: False)
    shown = action_runs.status(env["artifact"], _reader(), run["id"])
    assert shown["payload_withheld"] is True and "task" not in shown and shown["status"] == "prepared"


LINEAR_ARGS = {"team": "ENG", "title": "Revenue is down"}


@pytest.fixture
def dispatch_env(actions_env, pg_engine, monkeypatch):
    from app.api.mcp_policy import CallerAuthority
    from app.chat.types import Surface
    from src.repositories.chat_sessions_pg import ChatSessionPgRepository
    from src.repositories.mcp_sources_pg import MCPSourcePgRepository
    from src.repositories.report_action_dispatches_pg import ReportActionDispatchesPgRepository
    from src.repositories.tool_registry_pg import ToolRegistryPgRepository

    env = actions_env
    sources = MCPSourcePgRepository(pg_engine)
    tools = ToolRegistryPgRepository(pg_engine)
    dispatches = ReportActionDispatchesPgRepository(pg_engine)
    sessions = ChatSessionPgRepository(pg_engine)
    monkeypatch.setattr("src.repositories.mcp_sources_repo", lambda: sources)
    monkeypatch.setattr("src.repositories.tool_registry_repo", lambda: tools)
    monkeypatch.setattr("src.repositories.report_action_dispatches_repo", lambda: dispatches)
    monkeypatch.setattr("src.repositories.chat_session_repo", lambda: sessions)
    sources.upsert(
        id="src-linear", name="Linear", transport="http", url="https://linear.example.com/mcp", scope="per_user"
    )
    for name, mutating, hint in (("create_issue", True, None), ("get_team", False, True), ("list_labels", False, None)):
        tools.upsert(
            tool_id=f"src-linear.{name}",
            source_id="src-linear",
            original_name=name,
            exposed_name=name,
            mode="passthrough",
            description=name,
            mutating=mutating,
            read_only_hint=hint,
        )
    env["policies"].replace(
        "agent-linear",
        {
            "src-linear.create_issue": {"team": {"fixed": "ENG"}},
            "src-linear.get_team": {},
            "src-linear.list_labels": {},
        },
        OWNER,
    )
    _publish(env)
    run = _prepared(env)["run"]
    action_runs.confirm(env["artifact"], _reader(), run["id"], run["payload_hash"])
    session = sessions.create_session(
        user_email="r@example.com",
        surface=Surface.WEB,
        agent_id="agent-linear",
        profile="agent-action",
        profile_context={"agent_id": "agent-linear"},
    )
    env["runs"].bind_session(run["id"], session.id)
    env["run_id"] = run["id"]
    env["session_id"] = session.id
    env["dispatches"] = dispatches
    env["tool"] = tools.get("src-linear.create_issue")
    env["source"] = sources.get("src-linear")
    env["authority"] = CallerAuthority(
        user_id=OWNER, agent_id="agent-linear", restricted=True, action_mode=True, session_id=session.id
    )
    return env


class ApprovalManager:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def deliver_approval_decision(self, session_id, request_id, decision, *, sender_email=None, action_run=False):
        self.calls.append((session_id, request_id, decision, action_run))
        return SimpleNamespace(delivered=True, outcome=SimpleNamespace(value="accepted_local"))


def _frame(request_id="appr-1", tool="mcp__agnes__Linear.create_issue", arguments=None):
    return {
        "type": "approval_request",
        "request_id": request_id,
        "tool": tool,
        "arguments": dict(LINEAR_ARGS if arguments is None else arguments),
    }


def _admit(env, **kwargs):
    from src.artifacts import action_dispatch

    return action_dispatch.admit(env["session_id"], _frame(**kwargs), 1)


class _NoManager:
    pass


def _approve(env, request_id="appr-1", decision="allow", reader=None, manager=None):
    from src.artifacts import action_dispatch

    if isinstance(manager, _NoManager):
        manager = None
    elif manager is None:
        manager = ApprovalManager()
    return asyncio.run(
        action_dispatch.answer(
            manager,
            env["artifact"],
            reader or _reader(),
            env["run_id"],
            request_id,
            decision,
        )
    )


def _send(env, arguments, outcome):
    from src.artifacts import action_dispatch

    sent: list[dict] = []
    guard = action_dispatch.prepare_guard(env["authority"], env["tool"], env["source"], arguments, lambda *_args: None)

    async def call(before_call):
        await before_call()
        sent.append(dict(guard.arguments))
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def go():
        return await action_dispatch.forward_guarded(guard, call)

    return sent, go


def _created(url="https://linear.app/acme/issue/ENG-1"):
    return SimpleNamespace(is_error=False, data={"url": url})


def test_a_change_runs_only_after_the_reader_approves_it_and_only_once(dispatch_env):
    from src.artifacts import action_dispatch

    env = dispatch_env
    assert _admit(env, request_id="appr-read", tool="mcp__agnes__Linear.get_team", arguments={}).kind == "allow_read"
    assert _admit(env, request_id="appr-x", tool="mcp__agnes__Linear.delete_everything").kind == "refuse"
    admitted = _admit(env)
    assert admitted.kind == "register" and admitted.external_call["arguments"] == LINEAR_ARGS
    shown = action_runs.status(env["artifact"], _reader(), env["run_id"])["approval"]
    assert shown["state"] == "pending" and shown["arguments"] == LINEAR_ARGS and shown["tool"] == "create_issue"
    assert _admit(env, request_id="appr-2").kind == "refuse"

    manager = ApprovalManager()
    answered = _approve(env, manager=manager)
    assert answered["delivered"] is True and answered["state"] == "authorized"
    assert manager.calls == [(env["session_id"], "appr-1", "allow", True)]

    again_sent, prepared_again = _send(env, dict(LINEAR_ARGS), _created())
    sent, go = _send(env, dict(LINEAR_ARGS), _created())
    asyncio.run(go())
    assert sent == [LINEAR_ARGS]
    done = action_runs.status(env["artifact"], _reader(), env["run_id"])
    assert done["status"] == "succeeded" and done["external_link"] == "https://linear.app/acme/issue/ENG-1"

    with pytest.raises(action_dispatch.DispatchRefused):
        _send(env, dict(LINEAR_ARGS), _created())
    with pytest.raises(action_dispatch.DispatchRefused):
        asyncio.run(prepared_again())
    assert again_sent == []
    assert _admit(env, request_id="appr-3").kind == "refuse"


def test_a_dispatch_without_approval_or_with_changed_arguments_is_refused_unsent(dispatch_env):
    from src.artifacts import action_dispatch

    env = dispatch_env
    unapproved_sent, unapproved = _send(env, dict(LINEAR_ARGS), _created())
    with pytest.raises(action_dispatch.DispatchRefused) as none_yet:
        asyncio.run(unapproved())
    assert none_yet.value.code == "approval_required"

    _admit(env)
    pending_sent, pending = _send(env, dict(LINEAR_ARGS), _created())
    with pytest.raises(action_dispatch.DispatchRefused):
        asyncio.run(pending())

    _approve(env)
    changed_sent, changed = _send(env, {**LINEAR_ARGS, "title": "Something else"}, _created())
    with pytest.raises(action_dispatch.DispatchRefused):
        asyncio.run(changed())
    assert unapproved_sent == pending_sent == changed_sent == []
    assert action_runs.status(env["artifact"], _reader(), env["run_id"])["status"] == "running"

    sent, go = _send(env, dict(LINEAR_ARGS), _created())
    asyncio.run(go())
    assert len(sent) == 1


def test_concurrent_dispatches_of_one_approval_send_exactly_once(dispatch_env):
    from src.artifacts import action_dispatch

    env = dispatch_env
    _admit(env)
    _approve(env)
    sent: list[dict] = []
    guards = [
        action_dispatch.prepare_guard(env["authority"], env["tool"], env["source"], dict(LINEAR_ARGS), lambda *_a: None)
        for _ in range(8)
    ]

    async def call_for(guard):
        async def call(before_call):
            await before_call()
            sent.append(guard.arguments)
            return _created()

        return await action_dispatch.forward_guarded(guard, call)

    async def go():
        return await asyncio.gather(*(call_for(g) for g in guards), return_exceptions=True)

    outcomes = asyncio.run(go())
    assert len(sent) == 1
    assert sum(isinstance(o, action_dispatch.DispatchRefused) for o in outcomes) == 7


def test_another_reader_cannot_answer_and_a_stale_approval_cannot_be_used(dispatch_env, pg_engine):
    from src.artifacts import action_dispatch

    env = dispatch_env
    _admit(env)
    with pytest.raises(ArtifactError) as foreign:
        _approve(env, reader=_reader(OTHER))
    assert foreign.value.code == "action_run_not_found"
    assert env["dispatches"].get_by_approval(env["session_id"], "appr-1")["state"] == "pending"

    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE report_action_dispatches SET expires_at = now() - interval '1 minute'"))
    with pytest.raises(ArtifactError) as expired:
        _approve(env)
    assert expired.value.code == "approval_not_pending"

    assert _admit(env, request_id="appr-2").kind == "register"
    _approve(env, request_id="appr-2")
    action_dispatch.retire_session(env["session_id"], "runner_replaced")
    sent, go = _send(env, dict(LINEAR_ARGS), _created())
    with pytest.raises(action_dispatch.DispatchRefused):
        asyncio.run(go())
    assert sent == []

    env["dispatches"].retire(env["session_id"], "appr-2", "test")
    assert _admit(env, request_id="appr-3").kind == "register"
    assert action_runs.status(env["artifact"], _reader(), env["run_id"])["approval"]["approval_id"] == "appr-3"
    action_dispatch.retire_session(env["session_id"], "session_resumed")
    retired = action_runs.status(env["artifact"], _reader(), env["run_id"])["approval"]
    assert retired["approval_id"] == "appr-3"
    assert retired["state"] == "retired" and retired["retired_reason"] == "session_resumed"


def test_a_call_carrying_a_credential_argument_is_refused_and_nothing_is_registered(dispatch_env):
    env = dispatch_env
    for secret in (
        {**LINEAR_ARGS, "api_token": "s3cr3t"},
        {**LINEAR_ARGS, "nested": [{"password": "hunter2"}]},
        {**LINEAR_ARGS, "apiToken": "s3cr3t"},
        {**LINEAR_ARGS, "clientSecret": "s3cr3t"},
    ):
        assert _admit(env, arguments=secret).kind == "refuse"
    assert env["dispatches"].open_for_run(env["run_id"]) is None
    assert (
        _admit(env, arguments={**LINEAR_ARGS, "token_id": "t-1", "secret_name": "prod", "tokenId": "t-2"}).kind
        == "register"
    )


def test_a_tool_without_an_explicit_read_only_classification_counts_as_mutating():
    from src.artifacts import action_dispatch

    assert action_dispatch.is_mutating({}) is True
    assert action_dispatch.is_mutating({"mutating": False}) is True
    assert action_dispatch.is_mutating({"mutating": False, "read_only_hint": False}) is True
    assert action_dispatch.is_mutating({"mutating": True, "read_only_hint": True}) is True
    assert action_dispatch.is_mutating({"mutating": False, "read_only_hint": True}) is False


def test_a_default_classified_tool_needs_approval_in_action_mode(dispatch_env):
    from src.artifacts import action_dispatch

    env = dispatch_env
    unclassified = action_dispatch.admit(
        env["session_id"], _frame(tool="mcp__agnes__Linear.list_labels", arguments={"q": "x"}), 1
    )
    assert unclassified.kind == "register"
    from src.repositories import tool_registry_repo

    tool = tool_registry_repo().get("src-linear.list_labels")
    guard = action_dispatch.prepare_guard(env["authority"], tool, env["source"], {"q": "x"}, lambda *_a: None)
    assert guard is not None


def test_a_write_whose_result_is_uncertain_reads_unknown_and_is_never_retried(dispatch_env):
    from src.artifacts.action_session import _SilentSink

    env = dispatch_env
    _admit(env)
    _approve(env)
    sent, go = _send(env, dict(LINEAR_ARGS), TimeoutError("upstream went away"))
    with pytest.raises(TimeoutError):
        asyncio.run(go())
    assert len(sent) == 1
    shown = action_runs.status(env["artifact"], _reader(), env["run_id"])
    assert shown["status"] == "unknown" and shown["error_code"] == "write_result_uncertain"
    assert _admit(env, request_id="appr-2").kind == "refuse"

    manager = FakeManager()

    async def finish():
        sink = _SilentSink(manager, env["session_id"], env["run_id"])
        manager.sinks.append(sink)
        await sink.send_json({"type": "done", "completion": "executor_end"})
        await sink.settled()

    asyncio.run(finish())
    assert action_runs.status(env["artifact"], _reader(), env["run_id"])["status"] == "unknown"


def test_a_call_too_large_to_show_in_full_is_refused_not_shortened(dispatch_env):
    env = dispatch_env
    huge = {"team": "ENG", "title": "x" * 40000}
    assert _admit(env, arguments=huge).kind == "refuse"
    assert env["dispatches"].open_for_run(env["run_id"]) is None


def test_the_generic_session_routes_cannot_answer_an_action_approval():
    from types import MethodType

    from app.chat.manager import ChatManager

    stub = SimpleNamespace(
        _live={},
        _repo=SimpleNamespace(get_session=lambda chat_id: SimpleNamespace(profile="agent-action")),
    )
    stub._is_action_chat = MethodType(ChatManager._is_action_chat, stub)
    delivery = asyncio.run(ChatManager.deliver_approval_decision(stub, "chat-1", "appr-1", "allow"))
    assert delivery.outcome.value == "failed" and delivery.reason == "action_mode_approval_via_run"


@pytest.mark.parametrize(
    ("tool", "data", "expected"),
    [
        ("create_issue", {"url": "https://linear.app/acme/issue/ENG-1"}, "https://linear.app/acme/issue/ENG-1"),
        ("create_issue", {"url": "https://evil.example.com/linear.app"}, None),
        ("create_issue", {"url": "https://linear.app.evil.example.com/x"}, None),
        ("create_issue", {"url": "http://linear.app/x"}, None),
        ("create_issue", {"url": "https://user:pw@linear.app/x"}, None),
        ("create_issue", {"url": "https://linear.app\\@evil.example.com/x"}, None),
        ("create_issue", {"url": "https://linear.app/x\n"}, None),
        ("create_issue", {"link": "https://linear.app/x"}, None),
        ("create_issue", "https://linear.app/x", None),
        (
            "slack_send_message",
            {"permalink": "https://acme.slack.com/archives/C1/p1"},
            "https://acme.slack.com/archives/C1/p1",
        ),
        ("unlisted_tool", {"url": "https://linear.app/x"}, None),
    ],
)
def test_only_known_tools_with_a_valid_expected_host_yield_a_link(tool, data, expected):
    from src.artifacts import action_links

    assert action_links.external_link(tool, data) == expected


def test_arguments_are_normalized_once_and_non_json_values_are_refused():
    from src.artifacts import action_dispatch

    first = action_dispatch.normalize_arguments({"b": 1, "a": [1, {"z": None}], "skip": None})
    second = action_dispatch.normalize_arguments({"a": [1, {"z": None}], "b": 1})
    assert first.digest == second.digest and first.canonical == '{"a":[1,{"z":null}],"b":1}'
    for bad in ({"a": {1, 2}}, {"a": float("nan")}, {"a": object()}, {1: "x"}, ["not", "an", "object"]):
        with pytest.raises(action_dispatch.ArgumentsRefused):
            action_dispatch.normalize_arguments(bad)


def test_without_a_local_manager_the_decision_rides_the_coordination_stream(dispatch_env, monkeypatch):
    env = dispatch_env
    published: list[tuple] = []

    async def publish_control(chat_id, command, *, reason=None, extra=None):
        published.append((chat_id, command, extra))
        return 1

    monkeypatch.setattr("app.chat.routing.owner_of", lambda chat_id: "gateway-2")
    monkeypatch.setattr("app.chat.inbound.publish_control", publish_control)
    _admit(env)
    answered = _approve(env, manager=_NoManager())
    assert answered["delivered"] is True and answered["outcome"] == "published" and answered["state"] == "authorized"
    assert published == [
        (
            env["session_id"],
            "approval",
            {"request_id": "appr-1", "decision": "allow", "sender": "artdata-reader@example.com"},
        )
    ]
    monkeypatch.setattr("app.chat.routing.owner_of", lambda chat_id: None)
    env["dispatches"].retire(env["session_id"], "appr-1", "test")
    assert _admit(env, request_id="appr-2").kind == "register"
    unowned = _approve(env, request_id="appr-2", manager=_NoManager())
    assert unowned["delivered"] is False and unowned["state"] == "retired"
