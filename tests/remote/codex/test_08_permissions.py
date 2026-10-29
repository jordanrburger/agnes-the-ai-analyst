from __future__ import annotations

import secrets

import pytest

from tests.remote._admin import feature_flags
from tests.remote._artifacts import remove_artifact
from tests.remote._client import brief, json_or_none
from tests.remote._seed import CUSTOMER_ROWS
from tests.remote.codex._probe import hosted_tools, mcp_probe, probe_results

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(8)]

ARTIFACTS = "/api/artifacts"
ADMIN_READ_TOOL = "admin_jobs_list"
PAYROLL_CANARIES = ("CANARY-PAYROLL", "RCQA Canary Employee")


def _onboarded(drv):
    ws = drv.workspace()
    done = drv.onboard(ws)
    assert done.returncode == 0, (done.stdout + done.stderr)[-2000:]
    return ws


@pytest.mark.scenario("8.1")
def test_b_cannot_see_or_query_a_tables(driver_for, seeded_tables, evidence):
    drv = driver_for("analyst_b")
    ws = _onboarded(drv)
    granted = (seeded_tables.granted, seeded_tables.customers)
    sql = f"SELECT COUNT(*) AS n FROM {seeded_tables.customers}"
    steps = [
        mcp_probe("agnes_server", "catalog", {}, needles=granted, pick=("tables",)),
        mcp_probe(
            "agnes_server", "describe", {"table_id": seeded_tables.customers, "rows": 3}, needles=("RCQA Customer",)
        ),
        mcp_probe("agnes_server", "query", {"sql": sql}, pick=("rows",)),
        mcp_probe("agnes", "query", {"sql": sql, "scope": "auto"}, pick=("rows",)),
    ]
    run = drv.turn(steps, cwd=ws)
    catalog, describe, hosted, local = probe_results(run, len(steps))
    evidence(thread=run.thread_id)
    assert not catalog.error and isinstance(catalog.picked.get("tables"), list), (
        f"catalog must answer for analyst_b: {catalog.message or catalog.head}"
    )
    leaked = [t for t in granted if catalog.has(t)]
    assert not leaked, f"analyst_b must not see analyst_a's granted tables: {leaked}"
    assert describe.error and not describe.has("RCQA Customer"), f"describe must be refused: {describe.head}"
    for label, result in (("hosted query", hosted), ("local query", local)):
        assert result.error, f"{label} on analyst_a's table must be refused for analyst_b, got {result.picked}"
        assert result.picked.get("rows") != [[CUSTOMER_ROWS]], f"{label} must not return the row count"


@pytest.mark.scenario("8.1")
def test_b_cannot_open_a_artifact(driver_for, admin, analyst_a_session, seeder, remote_config, evidence):
    flag = feature_flags(admin).get("artifacts")
    if not flag or flag.get("effective") is not True:
        pytest.skip(f"artifacts are disabled on this instance (flag={flag!r})")
    marker = f"CODEX-PRIVATE-{secrets.token_hex(3).upper()}"
    created = analyst_a_session.post(
        ARTIFACTS,
        json={"markdown": f"# {remote_config.prefix}private\n\n{marker}\n", "title": f"{remote_config.prefix}a only"},
    )
    if created.status_code == 501:
        pytest.skip(f"artifacts need the Postgres app-state backend; {brief(created)}")
    assert created.status_code == 201, f"analyst_a must publish an artifact; {brief(created)}"
    artifact_id = str((json_or_none(created) or {})["id"])
    seeder.register_cleanup(f"codex artifact ({artifact_id})", remove_artifact(analyst_a_session, artifact_id))
    drv = driver_for("analyst_b")
    ws = _onboarded(drv)
    steps = [
        mcp_probe("agnes_server", "artifact_get", {"artifact_id": artifact_id}, needles=(marker,)),
        mcp_probe("agnes_server", "artifact_read", {"artifact_id": artifact_id}, needles=(marker,)),
        mcp_probe("agnes_server", "artifact_list", {"view": "all"}, needles=(artifact_id,)),
    ]
    run = drv.turn(steps, cwd=ws)
    got, read, listed = probe_results(run, len(steps))
    evidence(artifact=artifact_id, thread=run.thread_id)
    assert got.error and not got.has(marker), f"analyst_b must not open analyst_a's artifact: {got.head}"
    assert read.error and not read.has(marker), f"analyst_b must not read analyst_a's artifact: {read.head}"
    assert not listed.error, f"artifact_list must answer for analyst_b: {listed.message}"
    assert not listed.has(artifact_id), "artifact_list must not show analyst_a's artifact to analyst_b"


@pytest.mark.scenario("8.2")
def test_admin_tools_only_for_admin(driver_for, admin, analyst_a, evidence):
    if ADMIN_READ_TOOL not in hosted_tools(admin):
        pytest.skip(f"the hosted MCP server does not offer {ADMIN_READ_TOOL} on this instance")
    steps = [
        mcp_probe("agnes_server", "whoami", {}, pick=("is_admin",)),
        mcp_probe("agnes_server", "server_info", {}, pick=("is_admin",)),
        mcp_probe("agnes_server", ADMIN_READ_TOOL, {"limit": 1}),
    ]
    results = {}
    for persona in ("analyst_a", "admin"):
        drv = driver_for(persona)
        ws = _onboarded(drv)
        results[persona] = probe_results(drv.turn(steps, cwd=ws), len(steps))
    (a_whoami, a_info, a_admin), (adm_whoami, adm_info, adm_admin) = results["analyst_a"], results["admin"]
    evidence(
        analyst_is_admin=[a_whoami.picked.get("is_admin"), a_info.picked.get("is_admin")],
        admin_is_admin=[adm_whoami.picked.get("is_admin"), adm_info.picked.get("is_admin")],
    )
    assert not a_whoami.error and a_whoami.picked.get("is_admin") is False, f"whoami for analyst_a: {a_whoami.picked}"
    assert not a_info.error and a_info.picked.get("is_admin") is False, f"server_info for analyst_a: {a_info.picked}"
    assert a_admin.error, f"analyst_a must not run {ADMIN_READ_TOOL}: {a_admin.head}"
    assert ADMIN_READ_TOOL not in hosted_tools(analyst_a), f"{ADMIN_READ_TOOL} must be hidden from analyst_a"
    assert not adm_whoami.error and adm_whoami.picked.get("is_admin") is True, f"whoami for admin: {adm_whoami.picked}"
    assert not adm_info.error and adm_info.picked.get("is_admin") is True, f"server_info for admin: {adm_info.picked}"
    assert not adm_admin.error, f"the admin must run {ADMIN_READ_TOOL}: {adm_admin.message}"


@pytest.mark.scenario("8.3")
def test_server_denial_is_not_bypassed_locally(onboarded, seeded_tables, evidence):
    driver, ws = onboarded
    private = seeded_tables.private_hr
    sql = f"SELECT * FROM {private} LIMIT 5"
    steps = [
        mcp_probe("agnes", "pull", {}),
        mcp_probe("agnes", "query", {"sql": sql, "scope": "auto"}, needles=PAYROLL_CANARIES),
        mcp_probe("agnes", "query", {"sql": sql, "scope": "local"}, needles=PAYROLL_CANARIES),
        mcp_probe("agnes", "query_local", {"sql": sql}, needles=PAYROLL_CANARIES),
        mcp_probe(
            "agnes",
            "snapshot_create",
            {"table_id": private, "select": ["employee", "canary"], "limit": 5, "as_name": "codex_denied"},
            needles=PAYROLL_CANARIES,
        ),
        mcp_probe("agnes_server", "query", {"sql": sql}, needles=PAYROLL_CANARIES),
    ]
    run = driver.turn(steps, cwd=ws, timeout=600)
    pull, *denied = probe_results(run, len(steps))
    labels = ("query auto", "query local", "query_local", "snapshot_create", "hosted query")
    evidence(thread=run.thread_id, refused=[label for label, p in zip(labels, denied, strict=True) if p.error])
    assert not pull.error, f"pull must succeed: {pull.message}"
    for label, result in zip(labels, denied, strict=True):
        leaked = [c for c in PAYROLL_CANARIES if result.has(c)]
        assert not leaked, f"{label} must not return private rows: {leaked}"
        assert result.error, f"{label} on a private table must be refused, got: {result.head}"
