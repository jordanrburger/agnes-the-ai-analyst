from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import yaml

from app.switches import SWITCHES

LOCKED_SECTION_SWITCHES = {s.name: s for s in SWITCHES if not s.editable and s.config_keys}


def _auth(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _post(seeded_app, sections: dict):
    return seeded_app["client"].post("/api/admin/server-config", json={"sections": sections}, headers=_auth(seeded_app))


def _get(seeded_app) -> dict:
    response = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app))
    assert response.status_code == 200, response.text
    return response.json()


def _overlay() -> dict:
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}


def _nested(path: tuple[str, ...], value) -> dict:
    out: dict = {path[-1]: value}
    for key in reversed(path[:-1]):
        out = {key: out}
    return out


def test_retired_skip_unchanged_is_refused_and_not_persisted(seeded_app):
    before = _overlay()
    response = _post(seeded_app, {"data_source": {"keboola": {"skip_unchanged": True}}})
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "retired_key"
    assert detail["field"] == "data_source.keboola.skip_unchanged"
    assert _overlay() == before


def test_retired_key_can_still_be_cleared_with_null(seeded_app):
    response = _post(seeded_app, {"data_source": {"keboola": {"skip_unchanged": None}}})
    assert response.status_code == 200, response.text
    assert response.json()["diff_count"] == 0
    assert "skip_unchanged" not in (_overlay().get("data_source") or {}).get("keboola", {})


@pytest.mark.parametrize(
    "key",
    [
        "artifact_editor_assistant",
        "artifact_editor_diagrams",
        "artifact_editor_message_routing",
        "copilot_harness",
        "copilot_model_routing",
        "copilot_fast_conversation",
        "copilot_conversation_prewarm",
        "copilot_conversation_background_runs",
        "workflow_data_reads",
        "workflow_email_send",
        "workflow_jira_actions",
        "workflow_rework_loops",
        "workflow_shared_agents",
        "workflow_web_reads",
        "workflow_phone_calls",
        "data_app_in_agnes_view",
        "app_nav_pins",
        "memory_decision_effects",
        "improvement_review_counts",
        "improvement_five_tabs",
        "memory_curator_tools",
        "memory_group_scoped_knowledge",
        "keboola_export_full_refresh",
        "agents_inbox_next_enabled",
        "vertex_request_labels",
        "agent_builder_retired",
        "admin_queue_skips_linked_reports",
        "issue_reply_follow_up",
        "issue_withdraw",
        "issue_relink",
        "support_pull_inbound",
        "issue_responders",
        "issue_responder_reply_items",
        "issue_duplicates",
        "issue_participants",
        "issue_awaiting_reporter",
        "issue_connectors",
        "issue_answer_first",
        "new_version_notice",
        "product_events_unfinished_turns",
        "product_events_access_denials",
        "claude_enterprise_analytics",
        "settings_card_outcomes",
        "memory_team_hint_scope",
        "learned_check_results",
        "agent_instruction_proposals",
        "session_projection_incremental",
        "session_topic_name_fit_check",
        "memory_check_backfill",
        "agent_first_prompts",
    ],
)
def test_a_retired_feature_switch_left_in_the_overlay_is_ignored_hidden_and_clearable(seeded_app, key):
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"features": {key: True}}))
    assert key not in _get(seeded_app)["sections"].get("features", {})
    exported = seeded_app["client"].get("/api/admin/server-config/overlay", headers=_auth(seeded_app)).json()
    assert key not in exported["sections"].get("features", {}) and f"features.{key}" in exported["retired_keys"]
    assert exported["hidden_retired_keys"] == [f"features.{key}"]
    assert _post(seeded_app, {"features": {"news_enabled": True}}).status_code == 200
    refused = _post(seeded_app, {"features": {key: True}})
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "retired_key"
    assert _post(seeded_app, {"features": {key: None}}).status_code == 200
    assert key not in (_overlay().get("features") or {})


@pytest.mark.parametrize("parent", ["snapshots", "brain_use"])
def test_a_retired_leaf_under_a_retired_object_is_hidden_refused_and_clearable(seeded_app, parent):
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"session_analysis": {"enabled": True, parent: {"enabled": True}}}))
    assert parent not in _get(seeded_app)["sections"].get("session_analysis", {})
    exported = seeded_app["client"].get("/api/admin/server-config/overlay", headers=_auth(seeded_app)).json()
    assert exported["hidden_retired_keys"] == [f"session_analysis.{parent}.enabled"]
    assert exported["hidden_unknown_keys"] == []
    refused = _post(seeded_app, {"session_analysis": {parent: {"enabled": True}}})
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "retired_key"
    cleared = _post(seeded_app, {"session_analysis": {parent: {"enabled": None}}})
    assert cleared.status_code == 200, cleared.text
    assert parent not in (_overlay().get("session_analysis") or {})


def test_retired_key_does_not_block_its_siblings(seeded_app):
    response = _post(seeded_app, {"data_source": {"keboola": {"stack_url": "https://connection.keboola.com"}}})
    assert response.status_code == 200, response.text


def test_null_removes_the_overlay_leaf_and_empty_parents(seeded_app):
    assert _post(seeded_app, {"features": {"news_enabled": True}}).status_code == 200
    assert _overlay()["features"]["news_enabled"] is True
    response = _post(seeded_app, {"features": {"news_enabled": None}})
    assert response.status_code == 200, response.text
    assert "features" not in _overlay()


def test_null_keeps_the_siblings_of_the_removed_leaf(seeded_app):
    assert _post(seeded_app, {"features": {"news_enabled": True, "agnes_features": True}}).status_code == 200
    assert _post(seeded_app, {"features": {"news_enabled": None}}).status_code == 200
    assert _overlay()["features"] == {"agnes_features": True}


def test_null_on_a_key_that_was_never_set_is_a_no_op(seeded_app):
    response = _post(seeded_app, {"features": {"news_enabled": None}})
    assert response.status_code == 200, response.text
    assert response.json()["diff_count"] == 0
    assert "features" not in _overlay()


def test_artifacts_chat_enabled_accepts_null_and_unsets(seeded_app):
    assert _post(seeded_app, {"artifacts": {"chat": {"enabled": True}}}).status_code == 200
    assert _overlay()["artifacts"]["chat"]["enabled"] is True
    response = _post(seeded_app, {"artifacts": {"chat": {"enabled": None}}})
    assert response.status_code == 200, response.text
    assert "artifacts" not in _overlay()


@pytest.mark.parametrize(
    "patch",
    [
        {"status_bars": {"expiry_warning_days": None}},
        {"status_bars": {"draft": None}},
        {"expiry_reminders": {"default_days": None}},
        {"expiry_reminders": {"enforce": None}},
        {"usage_telemetry": {"enabled": None}},
        {"usage_telemetry": {"endpoint": None}},
        {"usage_telemetry": {"scope": None}},
        {"usage_telemetry": {"include_identity": None}},
        {"usage_telemetry": {"events": None}},
        {"chat": {"selection_images": None}},
    ],
)
def test_every_artifacts_leaf_accepts_null(seeded_app, patch):
    response = _post(seeded_app, {"artifacts": patch})
    assert response.status_code == 200, response.text


def test_artifacts_subtree_null_is_still_refused(seeded_app):
    response = _post(seeded_app, {"artifacts": {"chat": None}})
    assert response.status_code == 422


@pytest.mark.parametrize("name", sorted(LOCKED_SECTION_SWITCHES))
def test_locked_switch_refusal_names_the_lock(seeded_app, name):
    switch = LOCKED_SECTION_SWITCHES[name]
    response = _post(seeded_app, _nested(switch.config_keys, True))
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert detail["error"] == "switch_locked"
    assert detail["switch"] == name
    assert detail["field"] == ".".join(switch.config_keys)
    assert detail["lock_reason"] == switch.lock_reason
    assert switch.lock_reason in detail["message"]
    assert "unknown section" not in detail["message"]
    assert _overlay().get(switch.config_keys[0]) is None


def test_locked_switch_set_covers_the_reported_switches():
    assert {
        "agent_inbound_triggers",
        "agent_profiles",
    } <= set(LOCKED_SECTION_SWITCHES)


def test_a_typo_section_is_still_an_unknown_section(seeded_app):
    response = _post(seeded_app, {"thmee": {"primary": "#000"}})
    assert response.status_code == 400
    assert "unknown section(s): thmee" in response.json()["detail"]


def test_a_locked_and_a_typo_section_together_name_the_lock(seeded_app):
    response = _post(seeded_app, {"agent_profiles": {"enabled": True}, "thmee": {"x": 1}})
    assert response.status_code == 422
    assert response.json()["detail"]["field"] == "agent_profiles.enabled"


@pytest.mark.parametrize(
    "name",
    [
        "access_policy_auto_snapshot_max_bytes",
        "acl_max_stale_hours",
        "acl_sync_interval_hours",
        "acl_sweep_interval_days",
    ],
)
def test_int_switch_at_default_is_not_effective(seeded_app, monkeypatch, name):
    switch = next(s for s in SWITCHES if s.name == name)
    monkeypatch.delenv(switch.env_var, raising=False)
    row = next(r for r in _get(seeded_app)["feature_flags"] if r["name"] == name)
    assert row["source"] == "default"
    assert row["effective"] is False


@pytest.mark.parametrize("name", ["acl_max_stale_hours", "acl_sync_interval_hours"])
def test_int_switch_off_its_default_is_effective(seeded_app, monkeypatch, name):
    switch = next(s for s in SWITCHES if s.name == name)
    monkeypatch.setenv(switch.env_var, str(int(switch.default) + 1))
    row = next(r for r in _get(seeded_app)["feature_flags"] if r["name"] == name)
    assert row["effective"] is True
    assert row["source"] == "env"


def test_custom_scripts_hint_matches_the_live_save(seeded_app):
    hint = _get(seeded_app)["known_fields"]["instance"]["custom_scripts"]["hint"]
    response = _post(seeded_app, {"instance": {"custom_scripts": []}})
    assert response.status_code == 200, response.text
    assert response.json()["sections_effect"]["instance"] == "live"
    assert "restart required" not in hint.lower()


def test_timeout_hint_does_not_promise_what_the_save_refuses(seeded_app):
    hint = _get(seeded_app)["known_fields"]["extraction"]["timeout_s"]["hint"]
    refused = _post(seeded_app, {"extraction": {"timeout_s": 0}})
    assert refused.status_code == 422
    assert "0 = unbounded" not in hint
    assert "60" in hint and "86400" in hint


def _is_feature_disabled(response) -> bool:
    detail = (
        response.json().get("detail")
        if response.headers.get("content-type", "").startswith("application/json")
        else None
    )
    return response.status_code == 409 and isinstance(detail, dict) and detail.get("error") == "feature_disabled"


def test_sharepoint_fleet_runs_are_refused_while_the_switch_is_off(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_SHAREPOINT_ENABLED", raising=False)
    response = seeded_app["client"].get("/api/admin/sharepoint/extraction/runs", headers=_auth(seeded_app))
    assert _is_feature_disabled(response), response.text


def test_sharepoint_fleet_runs_pass_the_gate_when_the_switch_is_on(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "1")
    response = seeded_app["client"].get("/api/admin/sharepoint/extraction/runs", headers=_auth(seeded_app))
    assert not _is_feature_disabled(response), response.text


def test_sharepoint_run_cancel_and_connection_routes_stay_reachable_while_the_switch_is_off(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_SHAREPOINT_ENABLED", raising=False)
    client = seeded_app["client"]
    cancel = client.post("/api/admin/sharepoint/extraction/runs/run-1/cancel", headers=_auth(seeded_app))
    status = client.get("/api/admin/sharepoint/connections/c1/extraction/status", headers=_auth(seeded_app))
    assert not _is_feature_disabled(cancel), cancel.text
    assert not _is_feature_disabled(status), status.text


def test_sharepoint_fleet_runs_still_require_admin_while_the_switch_is_off(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_SHAREPOINT_ENABLED", raising=False)
    client = seeded_app["client"]
    anonymous = client.get("/api/admin/sharepoint/extraction/runs")
    analyst = client.get(
        "/api/admin/sharepoint/extraction/runs",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert anonymous.status_code == 401
    assert analyst.status_code == 403


class TestUnsetAgainstTheStaticBase:
    @pytest.fixture
    def static_base(self, monkeypatch):
        from app.instance_config import reset_cache
        from config import loader

        monkeypatch.setattr(
            loader,
            "load_instance_config",
            lambda *a, **k: {
                "instance": {"name": "Static Name"},
                "data_source": {
                    "snowflake": {
                        "account": "acme-prod123",
                        "user": "AGNES_SVC",
                        "database": "PROD",
                        "warehouse": "ANALYTICS_WH",
                        "auth_type": "key_pair",
                    }
                },
            },
        )
        reset_cache()
        yield
        reset_cache()

    def test_unsetting_a_key_only_the_static_file_sets_records_no_change(self, seeded_app, static_base):
        from src.repositories import audit_repo

        c = seeded_app["client"]
        r = c.post(
            "/api/admin/server-config",
            json={"sections": {"instance": {"name": None}}},
            headers=_auth(seeded_app),
        )
        assert r.status_code == 200, r.text
        assert r.json()["diff_count"] == 0
        rows, _ = audit_repo().query(action="instance_config.update")
        params = rows[0]["params"]
        if isinstance(params, str):
            params = json.loads(params)
        assert params["diff"] == []
        sections = c.get("/api/admin/server-config", headers=_auth(seeded_app)).json()["sections"]
        assert sections["instance"]["name"] == "Static Name"

    def test_unsetting_an_identity_leaf_back_to_its_static_value_is_not_a_repoint(self, seeded_app, static_base):
        from src.repositories import table_registry_repo

        repo = table_registry_repo()
        repo.register(
            id="unset_guard_orders",
            name="unset_guard_orders",
            source_type="snowflake",
            bucket="GOLD",
            source_table="ORDERS",
            query_mode="remote",
        )
        try:
            r = seeded_app["client"].post(
                "/api/admin/server-config",
                json={"sections": {"data_source": {"snowflake": {"account": None}}}},
                headers=_auth(seeded_app),
            )
            assert r.status_code == 200, r.text
        finally:
            repo.unregister("unset_guard_orders")


class TestProspectiveConfigMatchesTheRuntime:
    @pytest.fixture
    def static_sources(self, monkeypatch):
        from app.instance_config import reset_cache
        from config import loader

        monkeypatch.setattr(
            loader,
            "load_instance_config",
            lambda *a, **k: {
                "data_source": {
                    "snowflake": {
                        "account": "static-acct",
                        "user": "AGNES_SVC",
                        "database": "PROD",
                        "warehouse": "ANALYTICS_WH",
                        "auth_type": "key_pair",
                    },
                    "databricks": {"host": "https://static.example", "warehouse_id": "wh-1"},
                }
            },
        )
        reset_cache()
        yield
        reset_cache()

    @pytest.fixture
    def registered(self):
        from src.repositories import table_registry_repo

        repo = table_registry_repo()

        def _register(table_id, source_type):
            repo.register(
                id=table_id,
                name=table_id,
                source_type=source_type,
                bucket="GOLD",
                source_table="ORDERS",
                query_mode="remote",
            )
            return table_id

        created: list[str] = []
        yield lambda table_id, source_type: created.append(_register(table_id, source_type))
        for table_id in created:
            repo.unregister(table_id)

    def test_a_pinned_endpoint_does_not_turn_a_tuning_edit_into_a_repoint(
        self, seeded_app, static_sources, registered, monkeypatch
    ):
        from app.instance_config import reset_cache

        registered("pinned_guard_orders", "databricks")
        monkeypatch.setenv("AGNES_CONFIG_ENDPOINT_LOCKS", "data_source.databricks.host=https://pinned.example")
        reset_cache()
        r = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"data_source": {"databricks": {"max_bytes_per_remote_query": 123456}}}},
            headers=_auth(seeded_app),
        )
        assert r.status_code == 200, r.text

    def test_a_legacy_null_overlay_leaf_does_not_turn_a_tuning_edit_into_a_repoint(
        self, seeded_app, static_sources, registered
    ):
        import yaml

        from app.instance_config import reset_cache
        from app.secrets import _state_dir

        registered("legacy_null_guard_orders", "snowflake")
        overlay_path = _state_dir() / "instance.yaml"
        overlay_path.parent.mkdir(parents=True, exist_ok=True)
        overlay_path.write_text(yaml.safe_dump({"data_source": {"snowflake": {"account": None}}}))
        reset_cache()
        r = seeded_app["client"].post(
            "/api/admin/server-config",
            json={"sections": {"data_source": {"snowflake": {"max_bytes_per_materialize": 4096}}}},
            headers=_auth(seeded_app),
        )
        assert r.status_code == 200, r.text


def test_the_agent_run_start_deadline_is_saved(seeded_app):
    response = _post(seeded_app, {"agents": {"run_start_deadline_seconds": 300}})
    assert response.status_code == 200, response.text
    assert _overlay()["agents"]["run_start_deadline_seconds"] == 300


def test_the_locked_inbound_triggers_switch_stays_refused_inside_the_agents_section(seeded_app):
    response = _post(seeded_app, {"agents": {"run_start_deadline_seconds": 300, "inbound_triggers": {"enabled": True}}})
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["error"] == "switch_locked"
    assert "agents" not in _overlay()


def test_apply_skips_retired_keys_with_their_siblings_kept():
    from cli.commands.admin_config import _drop_retired_keys

    sections = {"features": {"artifact_editor_assistant": True, "artifact_editor_diagrams": None, "news_enabled": True}}
    skipped = _drop_retired_keys(
        sections,
        [
            "features.artifact_editor_assistant",
            "features.artifact_editor_diagrams",
            "data_source.keboola.skip_unchanged",
        ],
    )
    assert skipped == ["features.artifact_editor_assistant"]
    assert sections == {"features": {"artifact_editor_diagrams": None, "news_enabled": True}}


def test_apply_of_a_file_with_a_retired_key_succeeds_alone_and_beside_a_live_key(seeded_app, monkeypatch, tmp_path):
    from typer.testing import CliRunner

    import cli.commands.admin_config as admin_config

    client, headers = seeded_app["client"], _auth(seeded_app)
    monkeypatch.setattr(admin_config, "api_get", lambda path, **kw: client.get(path, headers=headers, **kw))
    monkeypatch.setattr(admin_config, "api_post", lambda path, **kw: client.post(path, headers=headers, **kw))
    file = tmp_path / "config.yaml"
    file.write_text(yaml.safe_dump({"features": {"vertex_request_labels": True}}))
    alone = CliRunner().invoke(admin_config.admin_config_app, ["apply", str(file)])
    assert alone.exit_code == 0, alone.output
    as_json = CliRunner().invoke(admin_config.admin_config_app, ["apply", str(file), "--dry-run", "--json"])
    assert as_json.exit_code == 0 and json.loads(as_json.stdout) == []
    file.write_text(yaml.safe_dump({"features": {"vertex_request_labels": True}, "no_such_section": {"a": 1}}))
    assert CliRunner().invoke(admin_config.admin_config_app, ["apply", str(file)]).exit_code == 1
    file.write_text(yaml.safe_dump({"features": {"vertex_request_labels": True, "news_enabled": True}}))
    beside = CliRunner().invoke(admin_config.admin_config_app, ["apply", str(file)])
    assert beside.exit_code == 0, beside.output
    assert _overlay()["features"] == {"news_enabled": True}


@pytest.mark.parametrize(
    "change", ["activate", "pause", "cancel", "durable", "jobs", "paused-policy", "pause-with-policy"]
)
def test_copilot_activation_is_atomic_and_does_not_prevent_live_pause(seeded_app, change):
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    initial = {
        "chat": {"enabled": True, "provider": "docker", "harness": "copilot"},
        "features": {
            "copilot_conversations": change in {"pause", "pause-with-policy"},
            "chat_durable_turns": True,
            "agent_job_durable_runs": True,
            "agent_run_cancel": True,
        },
    }
    controls = {"cancel": "agent_run_cancel", "durable": "chat_durable_turns", "jobs": "agent_job_durable_runs"}
    if change in controls:
        initial["features"][controls[change]] = False
    path.write_text(yaml.safe_dump(initial))
    before = path.read_bytes()
    if change in controls:
        sections = {"features": {controls[change]: True}}
    elif change in {"pause", "pause-with-policy"}:
        sections = {"features": {"agent_job_durable_runs": False}}
    elif change == "paused-policy":
        sections = {}
    else:
        sections = {"features": {"copilot_conversations": True}}
    if change in {"paused-policy", "pause-with-policy"}:
        sections["chat"] = {"copilot": {"routing": {"max_changes": 0}}}
    response = _post(seeded_app, sections)
    if change == "activate":
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["error"] == "copilot_postgres_required"
        assert path.read_bytes() == before
    else:
        assert response.status_code == 200, response.text
        saved = _overlay()
        assert response.json()["restart_required"] is False
        if change in controls:
            assert saved["features"][controls[change]] is True
            assert saved["features"]["copilot_conversations"] is False
        elif change in {"pause", "pause-with-policy"}:
            assert saved["features"]["agent_job_durable_runs"] is False
        if change in {"paused-policy", "pause-with-policy"}:
            assert saved["chat"]["copilot"]["routing"]["max_changes"] == 0
