from __future__ import annotations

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


@pytest.fixture
def actions_env(stack, pg_engine, monkeypatch):  # noqa: F811
    from app import switches
    from src.repositories.agents_pg import AgentsPgRepository
    from src.repositories.report_action_dispatches_pg import ReportActionDispatchesPgRepository
    from src.repositories.report_action_runs_pg import ReportActionRunsPgRepository

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == "report_actions" else real(name))
    agents = AgentsPgRepository(pg_engine)
    agents.create(id="agent-linear", owner_user_id=OWNER, name="Linear", slug="linear", system_prompt="Open one issue.")
    runs = ReportActionRunsPgRepository(pg_engine)
    dispatches = ReportActionDispatchesPgRepository(pg_engine)
    monkeypatch.setattr("app.api.chat.agents_repo", lambda: agents)
    monkeypatch.setattr("src.repositories.agents_repo", lambda: agents)
    monkeypatch.setattr("src.repositories.report_action_runs_repo", lambda: runs)
    monkeypatch.setattr("src.repositories.report_action_dispatches_repo", lambda: dispatches)
    monkeypatch.setattr("app.auth.run_identity.agent_is_paused", lambda agent_id: False)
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


def _publish(env, actions_payload=ACTIONS, base_version=1, **extra):
    version = env["service"].submit_version(
        actor={"id": OWNER},
        artifact_id=env["artifact"]["id"],
        content={"html": "<p>v2</p>"},
        note=None,
        base_version=base_version,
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


def test_prepare_freezes_a_private_preview_that_the_reader_can_read_back(actions_env):
    env = actions_env
    _publish(env)
    preview = _prepared(env)
    assert preview["agent"]["id"] == "agent-linear" and preview["action_id"] == "file-issue"
    assert "{braces}" in preview["task"] and "rows" not in preview["inputs"][0]
    again = action_runs.load_preview(env["artifact"], _reader(), "file-issue", preview["id"])
    assert again["id"] == preview["id"] and again["status"] == "prepared"
    assert action_runs.preview_view(again, env["artifact"])["task"] == preview["task"]


def test_a_prepare_from_a_stale_report_version_is_refused(actions_env):
    env = actions_env
    _publish(env)
    head = int(env["artifact"]["head_version"])
    env["live"].refresh_shared(env["artifact"], actor_user_id=READER)
    with pytest.raises(ArtifactError) as refused:
        action_runs.prepare(env["artifact"], _reader(), "file-issue", None, expected_version=head - 1)
    assert refused.value.status == 409 and refused.value.code == "action_version_changed"
    assert action_runs.prepare(env["artifact"], _reader(), "file-issue", None, expected_version=head)["id"]


def test_a_preview_is_refused_to_another_reader_for_another_action_and_once_it_expired(actions_env):
    env = actions_env
    _publish(env)
    preview = _prepared(env)
    with pytest.raises(ArtifactError) as foreign:
        action_runs.load_preview(env["artifact"], _reader(OTHER), "file-issue", preview["id"])
    assert foreign.value.status == 404 and foreign.value.code == "action_preview_not_found"
    with pytest.raises(ArtifactError) as mismatched:
        action_runs.load_preview(env["artifact"], _reader(), "another-action", preview["id"])
    assert mismatched.value.code == "action_preview_not_found"
    with pytest.raises(ArtifactError) as unknown:
        action_runs.load_preview(env["artifact"], _reader(), "file-issue", "arn_missing")
    assert unknown.value.code == "action_preview_not_found"

    with env["runs"]._engine.begin() as conn:
        conn.execute(sa.text("UPDATE report_action_runs SET prepared_expires_at = now() - interval '1 minute'"))
    with pytest.raises(ArtifactError) as expired:
        action_runs.load_preview(env["artifact"], _reader(), "file-issue", preview["id"])
    assert expired.value.status == 409 and expired.value.code == "action_preview_expired"


def test_a_newer_preview_replaces_the_open_one_and_the_old_one_is_refused(actions_env):
    env = actions_env
    _publish(env)
    old = _prepared(env)
    new = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)
    assert new["id"] != old["id"]
    with pytest.raises(ArtifactError) as replaced:
        action_runs.load_preview(env["artifact"], _reader(), "file-issue", old["id"])
    assert replaced.value.code == "action_preview_expired"
    assert action_runs.load_preview(env["artifact"], _reader(), "file-issue", new["id"])["id"] == new["id"]


def test_a_preview_is_refused_once_the_report_is_republished(actions_env):
    env = actions_env
    version = _publish(env)
    preview = _prepared(env)
    _publish(env, None, base_version=version["number"])
    with pytest.raises(ArtifactError) as republished:
        action_runs.load_preview(env["artifact"], _reader(), "file-issue", preview["id"])
    assert republished.value.status == 409 and republished.value.code == "action_version_changed"


def test_concurrent_prepares_leave_one_open_preview(actions_env):
    env = actions_env
    _publish(env)
    env["live"].refresh_shared(env["artifact"], actor_user_id=READER)
    with ThreadPoolExecutor(6) as pool:
        previews = list(
            pool.map(lambda _: action_runs.prepare(env["artifact"], _reader(), "file-issue", None), range(6))
        )
    assert len({p["id"] for p in previews}) == 6
    with env["runs"]._engine.connect() as conn:
        open_rows = conn.execute(
            sa.text("SELECT count(*) FROM report_action_runs WHERE status = 'prepared'")
        ).scalar_one()
    assert open_rows == 1


def _viewer_stack(env, monkeypatch):
    env["repo"].set_data_settings(env["artifact"]["id"], data_mode="viewer", data_identity_user_id=None)
    env["artifact"] = env["repo"].get(env["artifact"]["id"])
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: uid == OWNER)
    from src.artifacts import code_review as cr

    cr.admin_decide(
        env["artifact"], number=None, decision="approve", reason="checked", admin_id=OWNER, repo=env["repo"]
    )
    return env["live"].refresh_viewer(env["artifact"], viewer=_reader())["results"]["revenue"]["result_id"]


def test_another_readers_viewer_result_id_is_refused(actions_env, monkeypatch):
    env = actions_env
    _publish(env)
    result_id = _viewer_stack(env, monkeypatch)
    own = action_runs.prepare(env["artifact"], _reader(), "file-issue", {"revenue": result_id})
    assert own["id"]
    with pytest.raises(ArtifactError) as raised:
        action_runs.prepare(env["artifact"], _reader(OTHER), "file-issue", {"revenue": result_id})
    assert raised.value.code == "action_input_unavailable"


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
    assert runs.action_result(artifact, "res-1", _reader(), disclosed_to=_reader()) is None
    seed(f"shared:{SERVICE}")
    assert runs.action_result(artifact, "res-1", _reader(), disclosed_to=_reader()) is not None


def test_a_preview_is_refused_once_viewer_data_authorization_is_gone(actions_env, monkeypatch):
    env = actions_env
    _publish(env)
    result_id = _viewer_stack(env, monkeypatch)
    preview = action_runs.prepare(env["artifact"], _reader(), "file-issue", {"revenue": result_id})
    assert action_runs.load_preview(env["artifact"], _reader(), "file-issue", preview["id"])["id"] == preview["id"]
    monkeypatch.setattr("src.artifacts.viewer_authors.is_approved_author", lambda uid: False)
    with pytest.raises(ArtifactError) as withheld:
        action_runs.load_preview(env["artifact"], _reader(), "file-issue", preview["id"])
    assert withheld.value.code == "action_input_unavailable"


def test_a_preview_is_refused_to_a_reader_who_lost_the_table_grant_after_preparing(actions_env, monkeypatch):
    from fastapi import HTTPException

    from app.api import chat as chat_mod

    env = actions_env
    _publish(env)
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    result_id = _viewer_stack(env, monkeypatch)
    with monkeypatch.context() as drift:
        drift.setattr(env["live"], "_policy_revision", lambda table_id, viewer: "revision-after-the-result")
        with pytest.raises(ArtifactError) as drifted:
            action_runs.prepare(env["artifact"], _reader(), "file-issue", {"revenue": result_id})
        assert drifted.value.code == "action_input_unavailable"
    preview = action_runs.prepare(env["artifact"], _reader(), "file-issue", {"revenue": result_id})
    assert action_runs.load_preview(env["artifact"], _reader(), "file-issue", preview["id"])["id"] == preview["id"]
    monkeypatch.setattr(env["live"], "_table_access", lambda user, table_id: False)
    with pytest.raises(ArtifactError) as lost:
        action_runs.load_preview(env["artifact"], _reader(), "file-issue", preview["id"])
    assert lost.value.code == "action_input_unavailable"
    ref = chat_mod.ActionPreviewRef(artifact=env["artifact"]["id"], action="file-issue", preview=preview["id"])
    with pytest.raises(HTTPException) as refused:
        chat_mod._action_preview_for_create(ref, _reader(), SimpleNamespace(state=SimpleNamespace()))
    assert refused.value.status_code == 409


def test_a_viewer_action_without_inputs_opens(actions_env, monkeypatch):
    env = actions_env
    _publish(env, [{**ACTIONS[0], "task": "Say hello.", "inputs": {}}])
    _viewer_stack(env, monkeypatch)
    preview = action_runs.prepare(env["artifact"], _reader(), "file-issue", None)
    assert action_runs.load_preview(env["artifact"], _reader(), "file-issue", preview["id"])["id"] == preview["id"]


def test_a_chat_session_for_a_preview_runs_the_agent_the_action_names(actions_env, monkeypatch):
    from fastapi import HTTPException

    from app.api import chat as chat_mod

    env = actions_env
    _publish(env)
    monkeypatch.setattr("app.artifacts.access.effective_level", lambda user, pub: "read")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    preview = _prepared(env)
    request = SimpleNamespace(state=SimpleNamespace())
    ref = chat_mod.ActionPreviewRef(artifact=env["artifact"]["id"], action="file-issue", preview=preview["id"])

    run = chat_mod._action_preview_for_create(ref, _reader(), request)
    assert chat_mod._resolve_agent_id(str(run["agent_id"]), _reader()) == "agent-linear"

    with pytest.raises(HTTPException) as foreign:
        chat_mod._action_preview_for_create(ref, _reader(OTHER), request)
    assert foreign.value.status_code == 404
    mismatched = chat_mod.ActionPreviewRef(artifact=env["artifact"]["id"], action="other", preview=preview["id"])
    with pytest.raises(HTTPException) as wrong_action:
        chat_mod._action_preview_for_create(mismatched, _reader(), request)
    assert wrong_action.value.status_code == 404

    action_runs.bind_preview_session(preview["id"], "chat-1")
    action_runs.bind_preview_session(preview["id"], "chat-2")
    assert env["runs"].get(preview["id"])["session_id"] == "chat-1"


def _legacy_running_run(env, session_id):
    preview = _prepared(env)
    row = env["runs"].get(preview["id"])
    outcome, reserved = env["runs"].reserve(preview["id"], READER, row["payload_hash"])
    assert outcome == "reserved" and reserved["status"] == "running"
    if session_id:
        env["runs"].bind_session(preview["id"], session_id)
    return preview["id"]


def test_a_legacy_running_action_can_no_longer_ask_for_or_make_a_change(actions_env):
    from src.artifacts import action_dispatch

    env = actions_env
    _publish(env)
    run_id = _legacy_running_run(env, "chat-legacy")
    frame = {
        "type": "approval_request",
        "request_id": "appr-1",
        "tool": "mcp__agnes__Linear.create_issue",
        "arguments": {"team": "ENG"},
    }
    assert action_dispatch.admit("chat-legacy", frame, 1).kind == "refuse"
    retired = env["runs"].get(run_id)
    assert retired["status"] == "unknown" and retired["error_code"] == "execution_retired"

    env["runs"].finish(run_id, "failed", from_statuses=("unknown",))
    second = _legacy_running_run(env, "chat-legacy-2")
    authority = SimpleNamespace(action_mode=True, session_id="chat-legacy-2")
    with pytest.raises(action_dispatch.DispatchRefused) as refused:
        action_dispatch.prepare_guard(authority, {"mutating": True}, {}, {"team": "ENG"}, lambda *_a: None)
    assert refused.value.code == "execution_retired"
    assert env["runs"].get(second)["status"] == "unknown"


def test_a_queued_start_job_settles_its_run_without_starting_anything(actions_env):
    from app.worker import kinds

    env = actions_env
    _publish(env)
    run_id = _legacy_running_run(env, None)
    assert kinds._run_report_action_start({"run_id": run_id}) == {"outcome": "failed"}
    assert env["runs"].get(run_id)["error_code"] == "execution_retired"
    assert kinds._run_report_action_start({"run_id": run_id}) == {"outcome": "skipped"}


def test_the_legacy_confirm_and_approval_endpoints_answer_gone(state_backend, seeded_app_both, monkeypatch):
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
    confirm = c.post(f"/api/artifacts/{pub['id']}/action-runs/arn_x/confirm", json={}, headers=tok)
    assert confirm.status_code == 410, confirm.text
    assert confirm.json()["detail"]["error"] == "report_action_execution_retired"
    approval = c.post(f"/api/artifacts/{pub['id']}/action-runs/arn_x/approval", json={}, headers=tok)
    assert approval.status_code == 410, approval.text
    assert approval.json()["detail"]["error"] == "report_action_execution_retired"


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


def test_a_tool_without_an_explicit_read_only_classification_counts_as_mutating():
    from src.artifacts import action_dispatch

    assert action_dispatch.is_mutating({}) is True
    assert action_dispatch.is_mutating({"mutating": False}) is True
    assert action_dispatch.is_mutating({"mutating": False, "read_only_hint": False}) is True
    assert action_dispatch.is_mutating({"mutating": True, "read_only_hint": True}) is True
    assert action_dispatch.is_mutating({"mutating": False, "read_only_hint": True}) is False


def test_arguments_are_normalized_once_and_non_json_values_are_refused():
    from src.artifacts import action_dispatch

    first = action_dispatch.normalize_arguments({"b": 1, "a": [1, {"z": None}], "skip": None})
    second = action_dispatch.normalize_arguments({"a": [1, {"z": None}], "b": 1})
    assert first.digest == second.digest and first.canonical == '{"a":[1,{"z":null}],"b":1}'
    for bad in ({"a": {1, 2}}, {"a": float("nan")}, {"a": object()}, {1: "x"}, ["not", "an", "object"]):
        with pytest.raises(action_dispatch.ArgumentsRefused):
            action_dispatch.normalize_arguments(bad)


def test_the_generic_session_routes_cannot_answer_an_action_approval():
    import asyncio
    from types import MethodType

    from app.chat.manager import ChatManager

    from app.chat.card_answers import CardAnswers

    stub = SimpleNamespace(
        _live={},
        _repo=SimpleNamespace(get_session=lambda chat_id: SimpleNamespace(profile="agent-action")),
        _card_answers=CardAnswers(),
    )
    for name in ("_is_action_chat", "_runs_here", "_route_approval_decision", "_answered_delivery"):
        setattr(stub, name, MethodType(getattr(ChatManager, name), stub))
    delivery = asyncio.run(ChatManager.deliver_approval_decision(stub, "chat-1", "appr-1", "allow"))
    assert delivery.outcome.value == "failed" and delivery.reason == "action_mode_approval_via_run"
