from __future__ import annotations

import asyncio
import json
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
import yaml


def _configure_monitoring(*, enabled=True):
    from app.secrets import _state_dir

    overlay = _state_dir() / "instance.yaml"
    config = yaml.safe_load(overlay.read_text()) if overlay.exists() else {}
    config = config or {}
    config.setdefault("features", {})["monitored_indicators"] = enabled
    config["features"]["inprocess_llm_runtime_enabled"] = False
    config["features"]["home_usage_numbers"] = True
    config["features"]["home_semantic_metric_numbers"] = True
    config.setdefault("chat", {})["foundation_mcp_enabled"] = False
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text(yaml.safe_dump(config))


def test_shared_run_uses_only_humans_and_rejects_customized_implicit_instructions(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres-only monitoring")
    from src.monitoring.authority import proof_is_current, provision_default_evaluator, resolve_authority
    from src.monitoring.schemas import MonitoringRefused
    from src.repositories import (
        agents_repo,
        jobs_repo,
        metric_repo,
        monitoring_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    _configure_monitoring()
    users = users_repo()
    owner = users.get_by_email("analyst@test.com")
    group = user_groups_repo().create("Monitoring audience")
    users.create(id="monitoring-reader", email="reader@example.com", name="Reader")
    users.create_service_account(
        id="monitoring-service",
        email="service@example.com",
        name="Service",
        owner_group_id=group["id"],
        purpose="Test",
    )
    for uid in [owner["id"], "monitoring-reader", "monitoring-service"]:
        user_group_members_repo().add_member(uid, group["id"], source="admin")
    agent = provision_default_evaluator(owner["id"])
    row = monitoring_repo().save_set(
        owner["id"],
        {"name": "Shared numbers", "scope": "shared", "group_ids": [group["id"]]},
    )
    metric_repo().create(
        id="monitoring-constant",
        name="monitoring-constant",
        display_name="Current margin",
        category="Finance",
        sql="SELECT 38.4 AS value",
        grain="current",
    )
    monitoring_repo().save_indicator(
        row["id"],
        {"name": "Current margin", "source": {"kind": "metric", "metric_id": "monitoring-constant"}},
    )
    row = monitoring_repo().get_set(row["id"])
    principal, proof, selected = resolve_authority(row)
    assert set(principal.member_user_ids) == {owner["id"], "monitoring-reader"}
    assert selected["id"] == agent["id"]
    assert principal.personal_user_id is None
    assert proof_is_current(row, proof)
    assert not proof_is_current(row, {"observed_at": proof["observed_at"]})
    from src.monitoring.sources import _metric, build_inputs, caller_can_read_sources

    inputs = build_inputs(row, principal, proof)
    assert inputs["observations"][0].get("value") == 38.4, inputs["observations"]
    assert inputs["observations"][0]["status"] == "ready"
    assert caller_can_read_sources(row, {})
    table_registry_repo().register(id="monitored_values", name="monitored_values", source_type="local")
    metric_repo().create(
        id="monitoring-table-number",
        name="monitoring-table-number",
        display_name="Restricted total",
        category="Finance",
        sql="SELECT SUM(amount) AS value FROM monitored_values",
        grain="current",
    )
    with pytest.raises(MonitoringRefused) as source_refusal:
        _metric("monitoring-table-number", principal)
    assert source_refusal.value.code == "monitoring_source_not_shared"
    scoped = replace(principal, intersection={"table": frozenset({"monitored_values"})})
    metric, tables = _metric("monitoring-table-number", scoped)
    assert metric["id"] == "monitoring-table-number"
    assert [table["id"] for table in tables] == ["monitored_values"]
    from pydantic_ai.exceptions import ToolFailed
    from src.monitoring.toolset import MonitoringToolset

    evaluation = monitoring_repo().begin_evaluation(row["id"], row["config_revision"])
    job = jobs_repo().enqueue("monitoring-evaluate", {"evaluation_id": evaluation["id"]})
    with monitoring_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE jobs SET status='running', lease_token='monitor-test' WHERE id=:id"),
            {"id": job["id"]},
        )
    monitoring_repo().set_evaluation_job(evaluation["id"], job["id"])
    from src.monitoring.runtime import assert_evaluation_current, run_evaluation

    _configure_monitoring(enabled=False)
    with pytest.raises(MonitoringRefused) as queued_refusal:
        run_evaluation(
            {"evaluation_id": evaluation["id"]}, SimpleNamespace(job_id=job["id"], lease_token="monitor-test")
        )
    assert queued_refusal.value.code == "monitored_indicators_disabled"
    assert monitoring_repo().get_evaluation(evaluation["id"])["status"] == "queued"
    assert monitoring_repo().get_evaluation(evaluation["id"])["session_id"] is None
    _configure_monitoring()
    monitoring_repo().claim_evaluation(evaluation["id"], "monitor-test", job_id=job["id"])
    monitoring_repo().update_evaluation_context(evaluation["id"], "monitor-test", proof)
    from app.chat.tool_runtime import tools_runtime_available
    from app.chat.tool_runtime_turn import ToolTurn, TurnLimits, TurnState

    turn = ToolTurn(
        agent=selected,
        session_id="isolated-monitoring-session",
        turn_id="isolated-monitoring-turn",
        prompt="Assess the admitted indicators.",
        caller_id=owner["id"],
        caller_email=owner["email"],
        monitoring_evaluation_id=evaluation["id"],
        monitoring_attempt_token="monitor-test",
    )
    state = TurnState(turn=turn, limits=TurnLimits(4, 8, 10, 30), deadline=time.monotonic() + 30)
    assert not tools_runtime_available()
    assert state.stop_now() is None
    toolset = MonitoringToolset(
        SimpleNamespace(
            monitoring_evaluation_id=evaluation["id"],
            monitoring_attempt_token="monitor-test",
            monitoring_input={"context": [{"text": "Approved shared context"}]},
        )
    )
    tools = asyncio.run(toolset.get_tools(None))
    content = asyncio.run(toolset.call_tool("monitoring_context", {}, None, tools["monitoring_context"]))
    assert json.loads(content) == [{"text": "Approved shared context"}]
    _configure_monitoring(enabled=False)
    with pytest.raises(MonitoringRefused) as running_refusal:
        assert_evaluation_current(evaluation["id"], "monitor-test")
    assert running_refusal.value.code == "monitored_indicators_disabled"
    assert state.stop_now().kind == "monitored_indicators_disabled"
    with pytest.raises(ToolFailed, match="monitored indicators disabled"):
        asyncio.run(toolset.call_tool("monitoring_context", {}, None, tools["monitoring_context"]))
    _configure_monitoring()
    with pytest.raises(ToolFailed):
        asyncio.run(toolset.call_tool("external_network", {}, None, tools["monitoring_context"]))
    users.create(id="monitoring-later", email="later@example.com", name="Later")
    user_group_members_repo().add_member("monitoring-later", group["id"], source="admin")
    assert not proof_is_current(row, proof)
    with pytest.raises(ToolFailed, match="monitoring access changed"):
        asyncio.run(toolset.call_tool("monitoring_context", {}, None, tools["monitoring_context"]))
    _principal, proof, _selected = resolve_authority(row)
    assert proof_is_current(row, proof)
    agents_repo().update(agent["id"], system_prompt="A private instruction belonging to the owner.")
    assert not proof_is_current(row, proof)
    with pytest.raises(MonitoringRefused, match="monitoring default modified"):
        resolve_authority(row)


def test_outside_owner_cannot_read_shared_agent_findings_or_personal_context(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres-only monitoring")
    from app.auth.access import has_resource_access
    from app.auth.session_principal import AgentPrincipal
    from app.resource_types import ResourceType
    from app.services.monitoring import list_sets
    from src.agent_scope_intersection import reach_resolver, resolve_agent_authority
    from src.monitoring.authority import may_manage_set, may_read_set, proof_is_current, resolve_authority
    from src.monitoring.schemas import MonitoringRefused
    from src.request_memo import request_memo
    from src.repositories import (
        agents_repo,
        file_corpora_repo,
        monitoring_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    _configure_monitoring()
    owner = users_repo().get_by_email("analyst@test.com")
    admin = users_repo().get_by_email("admin@test.com")
    users_repo().create(id="private-group-reader", email="groupreader@example.com", name="Group reader")
    reader = users_repo().get_by_id("private-group-reader")
    group = user_groups_repo().create("Private monitoring audience")
    user_group_members_repo().add_member(reader["id"], group["id"], source="admin")
    collection = file_corpora_repo().create(
        name="Group private context", slug="group-private-context", description=None, created_by=reader["id"]
    )
    resource_grants_repo().ensure_grant(group["id"], "collection", collection)
    agents_repo().create(
        id="group-monitoring-evaluator",
        owner_user_id=reader["id"],
        name="Group evaluator",
        slug="group-evaluator",
        system_prompt="Assess our shared business situation.",
        status="ready",
        runtime="tools",
        tables_mode="selected",
        plugins_mode="none",
        memory_mode="none",
    )
    agents_repo().set_scope("group-monitoring-evaluator", [("collection", collection)], granted_by=admin["id"])
    resource_grants_repo().ensure_grant(group["id"], "agent", "group-monitoring-evaluator")
    assert collection in resolve_agent_authority("group-monitoring-evaluator")["collection"]
    assert collection not in reach_resolver()(owner["id"], "collection")
    assert has_resource_access(reader, ResourceType.AGENT, "group-monitoring-evaluator")
    assert not has_resource_access(owner, ResourceType.AGENT, "group-monitoring-evaluator")
    row = monitoring_repo().save_set(
        owner["id"],
        {
            "name": "Audience-only assessment",
            "scope": "shared",
            "group_ids": [group["id"]],
            "agent_id": "group-monitoring-evaluator",
            "context": {"collection_ids": [collection]},
        },
    )
    with pytest.raises(MonitoringRefused) as refusal:
        resolve_authority(row)
    assert refusal.value.code == "monitoring_owner_not_in_audience"
    assert not may_read_set(row, owner)
    assert not may_read_set(row, reader)
    assert row["id"] not in {entry["id"] for entry in list_sets(owner)["data"]}
    user_group_members_repo().add_member(owner["id"], group["id"], source="admin")
    with request_memo():
        principal, proof, agent = resolve_authority(row)
        assert collection in principal.intersection["collection"]
        assert agent["id"] == "group-monitoring-evaluator"
        assert proof_is_current(row, proof)
        resource_grants_repo().delete_by_resource("collection", collection)
        assert not proof_is_current(row, proof)
        resource_grants_repo().ensure_grant(group["id"], "collection", collection)
        assert proof_is_current(row, proof)
    assert may_read_set(row, owner)
    user_group_members_repo().remove_member(owner["id"], group["id"])
    assert not proof_is_current(row, proof)
    assert not may_read_set(row, owner)
    personal = monitoring_repo().save_set(
        owner["id"], {"name": "Private note", "scope": "personal", "context": {"text": "Owner-only rationale"}}
    )
    scoped = AgentPrincipal(
        session_id="restricted-turn",
        agent_id="group-monitoring-evaluator",
        owner_user_id=owner["id"],
        owner_email=owner["email"],
        intersection={},
    )
    assert may_read_set(personal, owner)
    assert not may_read_set(personal, scoped)
    assert not may_manage_set(personal, scoped)


def test_home_pin_sources_bind_live_personal_origin_and_usage_profile_scope(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres-only monitoring")
    from app.api.monitoring_models import MonitoringObservationOut
    from src.monitoring.authority import proof_is_current, provision_default_evaluator, resolve_authority
    from src.monitoring.sources import _observation, build_inputs
    from src.repositories import (
        agents_repo,
        home_pins_repo,
        metric_repo,
        monitoring_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    _configure_monitoring()
    owner = users_repo().get_by_email("analyst@test.com")
    agent = provision_default_evaluator(owner["id"])
    pin, _created = home_pins_repo().add(owner["id"], "", "my_agent_runs", kind="usage", limit=20)
    source = {"kind": "usage", "key": "my_agent_runs", "_home_pin_id": pin["id"]}
    row = monitoring_repo().save_set(owner["id"], {"name": "Pinned numbers", "scope": "personal"})
    indicator = monitoring_repo().save_indicator(row["id"], {"name": "My completed runs", "source": source})
    metric_repo().create(
        id="pinned-margin",
        name="pinned-margin",
        display_name="Pinned margin",
        category="Finance",
        sql="SELECT 38.4 AS value",
        grain="current",
    )
    metric_pin, _created = home_pins_repo().add(owner["id"], "", "pinned-margin", kind="metric", limit=20)
    metric_indicator = monitoring_repo().save_indicator(
        row["id"],
        {
            "name": "Pinned margin",
            "source": {"kind": "metric", "metric_id": "pinned-margin", "_home_pin_id": metric_pin["id"]},
        },
    )
    row = monitoring_repo().get_set(row["id"])
    principal, proof, _agent = resolve_authority(row)
    inputs = build_inputs(row, principal, proof)
    observation = MonitoringObservationOut.model_validate(inputs["observations"][0], strict=True)
    assert observation.value == 0
    assert observation.status == "ready"
    assert observation.period == "Last 30 days"
    assert (
        next(item for item in inputs["observations"] if item["indicator_id"] == metric_indicator["id"])["value"] == 38.4
    )
    assert proof_is_current(row, proof)
    for changed_source, error in [
        ({**source, "_home_pin_id": "missing-pin"}, "monitoring_home_pin_unavailable"),
        ({**source, "key": "instance_agent_runs"}, "monitoring_home_pin_changed"),
        ({"kind": "usage", "key": "my_agent_runs"}, "monitoring_home_pin_required"),
    ]:
        refused, _evidence = _observation({**indicator, "source": changed_source}, principal)
        assert refused["error"] == error
    shared = replace(principal, personal_user_id=None, personal_email=None)
    refused, _evidence = _observation(indicator, shared)
    assert refused["error"] == "monitoring_home_pin_personal_only"
    agents_repo().update(agent["id"], tables_mode="selected")
    restricted, _proof, _agent = resolve_authority(row)
    refused, _evidence = _observation(indicator, restricted)
    assert refused["error"] == "monitoring_usage_outside_agent_scope"
    agents_repo().update(agent["id"], tables_mode="all")
    assert home_pins_repo().delete(owner["id"], pin["id"])
    assert not proof_is_current(row, proof)
    refused, _evidence = _observation(indicator, principal)
    assert refused["error"] == "monitoring_home_pin_unavailable"
    assert home_pins_repo().delete(owner["id"], metric_pin["id"])
    refused, _evidence = _observation(metric_indicator, principal)
    assert refused["error"] == "monitoring_home_pin_unavailable"
    admin = users_repo().get_by_email("admin@test.com")
    provision_default_evaluator(admin["id"])
    instance_pin, _created = home_pins_repo().add(admin["id"], "", "instance_agent_runs", kind="usage", limit=20)
    admin_row = monitoring_repo().save_set(admin["id"], {"name": "Instance usage", "scope": "personal"})
    instance_indicator = monitoring_repo().save_indicator(
        admin_row["id"],
        {
            "name": "Finished instance runs",
            "source": {"kind": "usage", "key": "instance_agent_runs", "_home_pin_id": instance_pin["id"]},
        },
    )
    admin_row = monitoring_repo().get_set(admin_row["id"])
    admin_principal, admin_proof, _agent = resolve_authority(admin_row)
    instance, _evidence = _observation(instance_indicator, admin_principal)
    assert instance["status"] == "ready" and instance["value"] == 0
    foreign, _evidence = _observation(instance_indicator, principal)
    assert foreign["error"] == "monitoring_home_pin_unavailable"
    user_group_members_repo().remove_member(admin["id"], user_groups_repo().get_by_name("Admin")["id"])
    assert not proof_is_current(admin_row, admin_proof)
    refused, _evidence = _observation(instance_indicator, admin_principal)
    assert refused["error"] == "monitoring_usage_access_denied"


def test_shared_derived_inputs_require_caller_skill_scope_and_normalize_instruction_refusals(
    state_backend, seeded_app_both
):
    if state_backend != "pg":
        pytest.skip("Postgres-only monitoring")
    from app.auth.session_principal import AgentPrincipal
    from app.utils import get_marketplaces_dir
    from src.monitoring.authority import may_read_set, proof_is_current, resolve_authority
    from src.monitoring.schemas import MonitoringRefused
    from src.repositories import (
        agent_prompt_bindings_repo,
        agents_repo,
        artifacts_repo,
        marketplace_plugins_repo,
        marketplace_registry_repo,
        monitoring_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    _configure_monitoring()
    owner = users_repo().get_by_email("analyst@test.com")
    users_repo().create(id="derived-reader", email="derived-reader@example.com", name="Reader")
    group = user_groups_repo().create("Derived input audience")
    for uid in (owner["id"], "derived-reader"):
        user_group_members_repo().add_member(uid, group["id"], source="admin")
    marketplace_registry_repo().register("monitoring-skills", "Monitoring skills", "https://example.com/skills.git")
    marketplace_plugins_repo().replace_for_marketplace(
        "monitoring-skills", [{"name": "used", "version": "1"}, {"name": "unused", "version": "1"}]
    )
    root = get_marketplaces_dir() / "monitoring-skills" / "plugins"
    skill = root / "used" / "skills" / "finance" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: finance-context\n---\nUse the approved campaign context.\n")
    (root / "unused").mkdir()
    for name in ("used", "unused"):
        resource_grants_repo().ensure_grant(group["id"], "marketplace_plugin", f"monitoring-skills/{name}")
    agents_repo().create(
        id="derived-evaluator",
        owner_user_id=owner["id"],
        name="Derived evaluator",
        slug="derived-evaluator",
        system_prompt="Assess the shared business situation.",
        status="ready",
        plugins_mode="all",
    )
    resource_grants_repo().ensure_grant(group["id"], "agent", "derived-evaluator")
    row = monitoring_repo().save_set(
        owner["id"],
        {"name": "Derived inputs", "scope": "shared", "group_ids": [group["id"]], "agent_id": "derived-evaluator"},
    )
    principal, proof, _agent = resolve_authority(row)
    assert set(principal.intersection["marketplace_plugin"]) == {
        "monitoring-skills/used",
        "monitoring-skills/unused",
    }
    admitted = next(source for source in proof["base"]["sources"] if source["kind"] == "skills")
    assert admitted["plugin_ids"] == ["monitoring-skills/used"]
    caller = AgentPrincipal(
        session_id="scoped-derived-reader",
        agent_id="caller-agent",
        owner_user_id=owner["id"],
        owner_email=owner["email"],
        caller_user_id=owner["id"],
        caller_email=owner["email"],
        intersection={},
    )
    assert not may_read_set(row, caller)
    assert not may_read_set(
        row, replace(caller, intersection={"marketplace_plugin": frozenset({"monitoring-skills/unused"})})
    )
    allowed = replace(caller, intersection={"marketplace_plugin": frozenset({"monitoring-skills/used"})})
    assert may_read_set(row, allowed)
    candidate = {key: value for key, value in row.items() if key != "config_revision"}
    assert may_read_set({**candidate, "id": "new"}, allowed)
    assert may_read_set(row, owner)
    assert proof_is_current(row, proof)
    artifact = artifacts_repo().create(
        owner_user_id=owner["id"],
        title="Private evaluator instructions",
        visibility="private",
        instance_audience="none",
        reader_menu=False,
    )
    agent_prompt_bindings_repo().bind_artifact("derived-evaluator", artifact_id=artifact["id"], updated_by=owner["id"])
    with pytest.raises(MonitoringRefused) as private_instructions:
        resolve_authority(row)
    assert private_instructions.value.status == 403
    assert private_instructions.value.code == "monitoring_instructions_not_shared"
    assert not proof_is_current(row, proof)
    assert not may_read_set(row, allowed)
    client = seeded_app_both["client"]
    denied = client.post(
        "/api/v1/monitoring/sets",
        headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        json={
            "name": "Unreadable instructions",
            "scope": "shared",
            "group_ids": [group["id"]],
            "agent_id": "derived-evaluator",
        },
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["detail"]["error"] == "monitoring_instructions_not_shared"
    assert artifact["id"] not in denied.text and artifact["title"] not in denied.text
    resource_grants_repo().ensure_grant(group["id"], "artifact", artifact["id"])
    unavailable = client.post(
        "/api/v1/monitoring/sets",
        headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        json={
            "name": "Unavailable instructions",
            "scope": "shared",
            "group_ids": [group["id"]],
            "agent_id": "derived-evaluator",
        },
    )
    assert unavailable.status_code == 409, unavailable.text
    assert unavailable.json()["detail"]["error"] == "monitoring_instructions_unavailable"
    assert artifact["id"] not in unavailable.text and artifact["title"] not in unavailable.text


def test_inherited_assessment_and_finding_keep_consulted_document_provenance(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres-only monitoring")
    import hashlib
    from datetime import UTC, datetime

    from src.monitoring.authority import proof_is_current, provision_default_evaluator, resolve_authority
    from src.monitoring.runtime import _inherit_previous_context
    from src.monitoring.schemas import validated_assessment
    from src.monitoring.sources import build_inputs
    from src.repositories import (
        corpus_chunks_repo,
        corpus_files_repo,
        file_corpora_repo,
        metric_repo,
        monitoring_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    _configure_monitoring()
    owner = users_repo().get_by_email("analyst@test.com")
    provision_default_evaluator(owner["id"])
    group = user_groups_repo().create("Campaign readers")
    user_group_members_repo().add_member(owner["id"], group["id"], source="admin")
    collection = file_corpora_repo().create(
        name="Campaign context", slug="campaign-context", description=None, created_by="admin1"
    )
    other_collection = file_corpora_repo().create(
        name="Other context", slug="other-context", description=None, created_by="admin1"
    )
    resource_grants_repo().ensure_grant(group["id"], "collection", collection)
    resource_grants_repo().ensure_grant(group["id"], "collection", other_collection)
    text = "Campaign margin includes a confidential promotion approved for October."
    document = seeded_app_both["data_dir"] / "campaign.txt"
    document.write_text(text)
    file_id = corpus_files_repo().add(
        corpus_id=collection,
        filename="campaign.txt",
        sha256=hashlib.sha256(text.encode()).hexdigest(),
        file_type="text/plain",
        size_bytes=len(text),
        storage_path=str(document),
    )
    corpus_chunks_repo().add_many([{"corpus_id": collection, "file_id": file_id, "ordinal": 0, "text": text}])
    metric_repo().create(
        id="campaign-margin",
        name="campaign-margin",
        display_name="Margin",
        category="Finance",
        sql="SELECT 38.4 AS value",
        grain="current",
    )
    repo = monitoring_repo()
    row = repo.save_set(
        owner["id"], {"name": "Campaign", "scope": "personal", "context": {"collection_ids": [collection]}}
    )
    indicator = repo.save_indicator(
        row["id"], {"name": "Margin", "source": {"kind": "metric", "metric_id": "campaign-margin"}}
    )
    row = repo.get_set(row["id"])
    principal, proof, agent = resolve_authority(row)
    initial = build_inputs(row, principal, proof)
    assert initial["context"][0]["text"] == text
    assert initial["proof"]["dependencies"] == [
        {"kind": "file", "id": file_id, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    ]

    def publish(bundle, authority, key, *, unknown=False):
        draft = validated_assessment(
            json.dumps(
                {
                    "summary": "Current context missing" if unknown else text,
                    "assessments": [
                        {
                            "indicator_id": indicator["id"],
                            "status": "unknown" if unknown else "attention",
                            "headline": "Campaign",
                            "explanation": "Current context missing" if unknown else text,
                            "evidence": [bundle["evidence"][0]["id"]],
                        }
                    ],
                }
            ),
            bundle["observations"],
            bundle["evidence"],
        )
        evaluation = repo.begin_evaluation(row["id"], row["config_revision"], idempotency_key=key)
        repo.claim_evaluation(evaluation["id"], key)
        repo.update_evaluation_context(evaluation["id"], key, authority)
        findings = [] if unknown else [{**draft["assessments"][0], "status": "open"}]
        assert repo.publish_evaluation(
            evaluation["id"],
            key,
            row["config_revision"],
            authority,
            {
                **draft,
                "observations": bundle["observations"],
                "evidence": bundle["evidence"],
                "agent_id": agent["id"],
                "evaluated_at": datetime.now(UTC).isoformat(),
            },
            findings,
        )
        return evaluation["id"]

    publish(initial, initial["proof"], "document-origin")
    corpus_chunks_repo().delete_for_file(file_id)
    for key in ("retrieval-omits-document", "inherited-descendant"):
        row = repo.get_set(row["id"])
        principal, fresh, _agent = resolve_authority(row)
        current = build_inputs(row, principal, fresh)
        assert current["context"] == [] and current["proof"]["dependencies"] == []
        inherited = _inherit_previous_context(row, current, current["proof"], repo)
        assert current["previous"] is not None and current["previous_findings"][0]["explanation"] == text
        assert inherited["dependencies"] == initial["proof"]["dependencies"]
        last = publish(current, inherited, key, unknown=key == "retrieval-omits-document")
    row = repo.get_set(row["id"])
    assert proof_is_current(row, inherited)
    assert corpus_files_repo().move_to_corpus(file_id, other_collection, expected_corpus_id=collection)
    principal, fresh, _agent = resolve_authority(row)
    assert fresh["base_hash"] == inherited["base_hash"]
    assert proof_is_current(row, fresh)
    assert not proof_is_current(row, inherited)
    auth = {"Authorization": f"Bearer {seeded_app_both['analyst_token']}"}
    hidden = seeded_app_both["client"].get(f"/api/v1/monitoring/evaluations/{last}", headers=auth)
    assert hidden.status_code == 200 and hidden.json()["result"] is None
    findings = seeded_app_both["client"].get("/api/v1/monitoring/findings", params={"set_id": row["id"]}, headers=auth)
    assert findings.status_code == 200 and findings.json()["data"] == []
    assert corpus_files_repo().move_to_corpus(file_id, collection, expected_corpus_id=other_collection)
    assert proof_is_current(row, inherited)
    corpus_files_repo().delete(file_id)
    assert not proof_is_current(row, inherited)
    after_revocation = build_inputs(row, principal, fresh)
    _inherit_previous_context(row, after_revocation, after_revocation["proof"], repo)
    assert after_revocation["previous"] is None and after_revocation["previous_findings"] == []


def test_removed_or_invalid_artifact_queries_leave_other_metric_inputs_available(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres-only monitoring")
    import hashlib

    from app.instance_config import reset_cache
    from app.secrets import _state_dir
    from src.artifacts.errors import ArtifactError
    from src.artifacts.live_data import live_data_service
    from src.artifacts.store import artifacts_object_store
    from src.monitoring.authority import provision_default_evaluator, resolve_authority
    from src.monitoring.sources import build_inputs
    from src.repositories import artifacts_repo, metric_repo, monitoring_repo, resource_grants_repo, user_groups_repo

    _configure_monitoring()
    overlay = _state_dir() / "instance.yaml"
    config = yaml.safe_load(overlay.read_text())
    config["artifacts"] = {
        "enabled": True,
        "host": "artifacts.example.com",
        "object_store": {"backend": "local", "root": str(seeded_app_both["data_dir"] / "artifact-blobs")},
    }
    overlay.write_text(yaml.safe_dump(config))
    reset_cache()
    client = seeded_app_both["client"]
    auth = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    created = client.post(
        "/api/artifacts",
        headers=auth,
        json={
            "title": "Pinned report",
            "markdown": "# Report",
            "queries": [{"name": "retired", "sql": "SELECT 100.25 AS revenue, 'EUR' AS unit"}],
        },
    )
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    resource_grants_repo().ensure_grant(user_groups_repo().get_by_name("Admin")["id"], "artifact", aid)
    configured = client.put(f"/api/artifacts/{aid}/data-settings", headers=auth, json={"data_mode": "viewer"})
    assert configured.status_code == 200, configured.text
    provision_default_evaluator("admin1")
    metric_repo().create(
        id="healthy-margin",
        name="healthy-margin",
        display_name="Healthy margin",
        category="Finance",
        sql="SELECT 38.4 AS value",
        grain="current",
    )
    repo = monitoring_repo()
    row = repo.save_set("admin1", {"name": "Mixed sources", "scope": "personal"})
    broken = repo.save_indicator(
        row["id"],
        {"name": "Retired report", "source": {"kind": "artifact", "artifact_id": aid, "query_name": "retired"}},
    )
    healthy = repo.save_indicator(
        row["id"], {"name": "Healthy margin", "source": {"kind": "metric", "metric_id": "healthy-margin"}}
    )
    row = repo.get_set(row["id"])
    principal, proof, _agent = resolve_authority(row)
    initial = build_inputs(row, principal, proof)
    working = next(item for item in initial["observations"] if item["indicator_id"] == broken["id"])
    assert working["status"] == "ready" and working["value"] == 100.25 and working["unit"] == "EUR"
    changed = client.post(
        f"/api/artifacts/{aid}/versions",
        headers=auth,
        json={
            "base_version": 1,
            "markdown": "# New report",
            "queries": [{"name": "replacement", "sql": "SELECT 200 AS revenue"}],
        },
    )
    assert changed.status_code == 201, changed.text
    artifact = artifacts_repo().get(aid)
    with pytest.raises(ArtifactError) as removed:
        live_data_service().snapshot(artifact, "retired")
    assert removed.value.code == "no_such_query"
    for expected in ("no_such_query", "invalid_queries"):
        principal, proof, _agent = resolve_authority(row)
        descriptor = next(item for item in proof["base"]["sources"] if item.get("indicator_id") == broken["id"])
        assert descriptor["revision"]["unavailable"] == expected
        bundle = build_inputs(row, principal, proof)
        observations = {item["indicator_id"]: item for item in bundle["observations"]}
        assert observations[broken["id"]]["status"] == "unavailable" and observations[broken["id"]]["error"] == expected
        assert observations[healthy["id"]]["status"] == "ready" and observations[healthy["id"]]["value"] == 38.4
        version = artifacts_repo().get_version(aid, artifact["head_version"])
        raw = b"{invalid-json"
        artifacts_object_store().put_bytes(
            version["queries_key"], raw, hashlib.md5(raw, usedforsecurity=False).hexdigest()
        )


def test_a_check_refreshes_a_shared_report_whose_snapshot_went_stale(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Postgres-only monitoring")
    from app.instance_config import reset_cache
    from app.secrets import _state_dir
    from src.artifacts.live_data import live_data_service
    from src.monitoring.authority import provision_default_evaluator, resolve_authority
    from src.monitoring.sources import build_inputs, refresh_shared_sources
    from src.repositories import artifacts_repo, monitoring_repo, resource_grants_repo, user_groups_repo

    _configure_monitoring()
    overlay = _state_dir() / "instance.yaml"
    config = yaml.safe_load(overlay.read_text())
    config["artifacts"] = {
        "enabled": True,
        "host": "artifacts.example.com",
        "object_store": {"backend": "local", "root": str(seeded_app_both["data_dir"] / "artifact-blobs")},
    }
    overlay.write_text(yaml.safe_dump(config))
    reset_cache()
    client = seeded_app_both["client"]
    auth = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    created = client.post(
        "/api/artifacts",
        headers=auth,
        json={
            "title": "Shared report",
            "markdown": "# Report",
            "queries": [{"name": "revenue", "sql": "SELECT 100.25 AS revenue, 'EUR' AS unit"}],
        },
    )
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    admins = user_groups_repo().get_by_name("Admin")["id"]
    resource_grants_repo().ensure_grant(admins, "artifact", aid)
    account = client.post(
        "/api/admin/service-accounts", headers=auth, json={"name": "Report data", "slug": "report-data"}
    )
    assert account.status_code == 201, account.text
    audience = client.put(
        f"/api/admin/service-accounts/{account.json()['id']}/artifact-audience",
        headers=auth,
        json={"group_ids": [admins]},
    )
    assert audience.status_code == 200, audience.text
    configured = client.put(
        f"/api/artifacts/{aid}/data-settings",
        headers=auth,
        json={"data_mode": "shared", "data_identity_user_id": account.json()["id"]},
    )
    assert configured.status_code == 200, configured.text
    live_data_service().refresh_shared(artifacts_repo().get(aid), actor_user_id="admin1")
    with monitoring_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_data_snapshots SET refreshed_at = now() - interval '3 days', "
                "last_attempt_at = now() - interval '3 days' WHERE artifact_id = :id"
            ),
            {"id": aid},
        )
    provision_default_evaluator("admin1")
    repo = monitoring_repo()
    row = repo.save_set("admin1", {"name": "Shared report numbers", "scope": "personal"})
    repo.save_indicator(
        row["id"], {"name": "Gone", "source": {"kind": "artifact", "artifact_id": aid, "query_name": "gone"}}
    )
    indicator = repo.save_indicator(
        row["id"], {"name": "Revenue", "source": {"kind": "artifact", "artifact_id": aid, "query_name": "revenue"}}
    )
    row = repo.get_set(row["id"])
    principal, proof, _agent = resolve_authority(row)
    before = next(
        o for o in build_inputs(row, principal, proof)["observations"] if o["indicator_id"] == indicator["id"]
    )
    assert before["status"] == "stale"
    generations = live_data_service().data_repo.latest_generation

    stale_generation = generations(aid)
    refresh_shared_sources(row, principal)

    principal, proof, _agent = resolve_authority(row)
    after = next(o for o in build_inputs(row, principal, proof)["observations"] if o["indicator_id"] == indicator["id"])
    assert after["status"] == "ready" and after["value"] == 100.25 and after["unit"] == "EUR"
    fresh_generation = generations(aid)
    assert fresh_generation > stale_generation

    refresh_shared_sources(row, principal)
    assert generations(aid) == fresh_generation
