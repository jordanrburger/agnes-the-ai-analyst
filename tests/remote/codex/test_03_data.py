from __future__ import annotations

import secrets

import pytest

from tests.remote._client import brief
from tests.remote._seed import CLEANUP_OK_STATUSES, SALES_ROWS, sales_csv
from tests.remote.codex._probe import first_cell, hosted_tools, mcp_probe, probe_results

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(3)]

PACKAGE_RESOURCE = "data_package"
SEMANTIC_CALLS = (
    ("metrics_list", {}),
    ("glossary_search", {"query": "revenue"}),
    ("get_semantic_context", {"semantic_type": ["dataset", "metric"]}),
)
PAYROLL_CANARIES = ("CANARY-PAYROLL", "RCQA Canary Employee")


def _sales_in(region: str) -> int:
    lines = sales_csv().decode().splitlines()[1:]
    return sum(1 for line in lines if line.split(",")[3] == region)


def _unsubscribe(client, package_id: str) -> None:
    response = client.delete(f"/api/stack/subscription/{PACKAGE_RESOURCE}/{package_id}")
    assert response.status_code in CLEANUP_OK_STATUSES, f"unsubscribe the granted package; {brief(response)}"


@pytest.mark.scenario("3.1")
@pytest.mark.matrix_row("data-and-connections")
def test_hosted_tools_return_only_what_the_analyst_may_see(onboarded, seeded_tables, analyst_a, evidence):
    driver, ws = onboarded
    offered = hosted_tools(analyst_a)
    core = ("catalog", "schema", "describe")
    assert set(core) <= offered, f"the hosted MCP server must offer {core} to an analyst"
    semantic = [(tool, args) for tool, args in SEMANTIC_CALLS if tool in offered]
    hidden = (seeded_tables.ungranted, seeded_tables.private_hr, *PAYROLL_CANARIES)
    steps = [
        mcp_probe(
            "agnes_server",
            "catalog",
            {},
            needles=(seeded_tables.granted, seeded_tables.customers, seeded_tables.ungranted, seeded_tables.private_hr),
        ),
        mcp_probe("agnes_server", "schema", {"table_id": seeded_tables.granted}, needles=("sale_id", "amount")),
        mcp_probe("agnes_server", "describe", {"table_id": seeded_tables.granted, "rows": 3}, needles=("S-0",)),
        mcp_probe("agnes_server", "schema", {"table_id": seeded_tables.ungranted}),
        mcp_probe(
            "agnes_server",
            "describe",
            {"table_id": seeded_tables.private_hr, "rows": 5},
            needles=PAYROLL_CANARIES,
        ),
        *[mcp_probe("agnes_server", tool, args, needles=hidden) for tool, args in semantic],
    ]
    run = driver.turn(steps, cwd=ws)
    catalog, schema, describe, schema_denied, describe_denied, *semantic_results = probe_results(run, len(steps))
    evidence(
        thread=run.thread_id,
        semantic_tools_checked=[tool for tool, _ in semantic],
        semantic_tools_not_offered=[tool for tool, _ in SEMANTIC_CALLS if tool not in offered],
    )
    assert not catalog.error, f"catalog must answer: {catalog.message}"
    assert catalog.has(seeded_tables.granted) and catalog.has(seeded_tables.customers), (
        "catalog must list both tables of the granted package"
    )
    assert not catalog.has(seeded_tables.ungranted), "catalog must not list a table of an ungranted package"
    assert not catalog.has(seeded_tables.private_hr), "catalog must not list a private collection's table"
    assert not schema.error and schema.has("sale_id") and schema.has("amount"), (
        f"schema of the granted table must return its columns: {schema.message or schema.head}"
    )
    assert not describe.error and describe.has("S-0"), (
        f"describe of the granted table must return sample rows: {describe.message or describe.head}"
    )
    assert schema_denied.error, f"schema of an ungranted table must be refused, got: {schema_denied.head}"
    assert describe_denied.error, f"describe of a private table must be refused, got: {describe_denied.head}"
    leaked = [c for c in PAYROLL_CANARIES if describe_denied.has(c)]
    assert not leaked, f"a refused describe must not carry private rows: {leaked}"
    for (tool, _), result in zip(semantic, semantic_results, strict=True):
        assert not result.error, f"{tool} must answer for an analyst: {result.message}"
        leaked = [n for n in hidden if result.has(n)]
        assert not leaked, f"{tool} must not reveal ungranted or private data: {leaked}"


@pytest.mark.scenario("3.2")
def test_query_scope_auto_local_server(onboarded, seeded_tables, analyst_a, evidence):
    driver, ws = onboarded
    package_id = seeded_tables.granted_package_id
    _unsubscribe(analyst_a, package_id)
    sql = f"SELECT COUNT(*) AS n FROM {seeded_tables.granted}"
    before = driver.turn(
        [mcp_probe("agnes", "query", {"sql": sql, "scope": "auto"}, pick=("scope", "note", "rows"))], cwd=ws
    )
    (fallback,) = probe_results(before, 1)
    subscribed = analyst_a.post(
        "/api/stack/subscribe", json={"resource_type": PACKAGE_RESOURCE, "resource_id": package_id}
    )
    try:
        assert subscribed.status_code == 200, f"subscribe to the granted package; {brief(subscribed)}"
        pulled = driver.agnes("pull", "--json", "--workspace", str(ws), cwd=ws, timeout=900)
        assert pulled.returncode == 0, (pulled.stdout + pulled.stderr)[-2000:]
        after = driver.turn(
            [
                mcp_probe("agnes", "query", {"sql": sql, "scope": scope}, pick=("scope", "note", "rows"))
                for scope in ("local", "auto", "server")
            ],
            cwd=ws,
        )
        local, auto, server = probe_results(after, 3)
    finally:
        _unsubscribe(analyst_a, package_id)
    evidence(
        fallback_scope=fallback.picked.get("scope"),
        fallback_note=str(fallback.picked.get("note"))[:300],
        scopes=[p.picked.get("scope") for p in (local, auto, server)],
    )
    assert not fallback.error, f"auto scope without local data must fall back, not fail: {fallback.message}"
    assert fallback.picked.get("scope") == "server" and fallback.picked.get("note"), (
        f"auto scope without local data must run on the server and say why: {fallback.picked}"
    )
    assert first_cell(fallback.picked.get("rows")) == SALES_ROWS
    for name, result, scope in (("local", local, "local"), ("auto", auto, "local"), ("server", server, "server")):
        assert not result.error, f"query scope={name} must answer after pull: {result.message}"
        assert result.picked.get("scope") == scope, f"query scope={name} must report scope {scope}: {result.picked}"
        assert first_cell(result.picked.get("rows")) == SALES_ROWS, f"query scope={name} counted wrong rows"


@pytest.mark.scenario("3.3")
def test_snapshots_disk_info_and_pull(onboarded, seeded_tables, evidence):
    driver, ws = onboarded
    name = f"codex_snap_{secrets.token_hex(3)}"
    expected = _sales_in("CZ")
    columns = ["sale_id", "region", "amount"]
    where = "region = 'CZ'"
    steps = [
        mcp_probe("agnes", "pull", {}),
        mcp_probe(
            "agnes",
            "snapshot_create",
            {"table_id": seeded_tables.granted, "select": columns, "where": where, "estimate": True},
            pick=("estimated_scan_bytes", "rows"),
        ),
        mcp_probe(
            "agnes",
            "snapshot_create",
            {"table_id": seeded_tables.granted, "select": columns, "where": where, "limit": 1000, "as_name": name},
            pick=("name", "rows"),
        ),
        mcp_probe("agnes", "snapshot_list", {}, needles=(name,)),
        mcp_probe("agnes", "disk_info", {}, pick=("used_bytes", "snapshot_count")),
        mcp_probe("agnes", "query_local", {"sql": f"SELECT COUNT(*) AS n FROM {name}"}, pick=("rows",)),
        mcp_probe("agnes", "snapshot_drop", {"name": name}, pick=("dropped",)),
        mcp_probe("agnes", "snapshot_list", {}, needles=(name,)),
    ]
    run = driver.turn(steps, cwd=ws, timeout=600)
    pull, estimate, created, listed, disk, counted, dropped, relisted = probe_results(run, len(steps))
    evidence(thread=run.thread_id, snapshot_rows=created.picked.get("rows"), disk=disk.picked)
    assert not pull.error, f"pull must succeed from the Codex MCP server: {pull.message}"
    assert not estimate.error, f"snapshot estimate must answer: {estimate.message}"
    assert not created.error, f"snapshot create must succeed: {created.message}"
    assert created.picked.get("name") == name and created.picked.get("rows") == expected, (
        f"the snapshot must hold the {expected} CZ rows: {created.picked}"
    )
    assert not listed.error and listed.has(name), "snapshot_list must show the new snapshot"
    assert not disk.error, f"disk_info must answer: {disk.message}"
    assert (disk.picked.get("snapshot_count") or 0) >= 1 and (disk.picked.get("used_bytes") or 0) > 0, (
        f"disk_info must count the snapshot: {disk.picked}"
    )
    assert not counted.error and first_cell(counted.picked.get("rows")) == expected, (
        f"query_local must read the snapshot: {counted.message or counted.picked}"
    )
    assert not dropped.error and dropped.picked.get("dropped") is True, f"snapshot_drop must drop it: {dropped.picked}"
    assert not relisted.error and not relisted.has(name), "a dropped snapshot must leave the list"


@pytest.mark.scenario("3.4")
def test_same_queries_work_outside_the_workspace(onboarded, seeded_tables, evidence):
    driver, _ws = onboarded
    outside = driver.workspace("elsewhere")
    sql = f"SELECT COUNT(*) AS n FROM {seeded_tables.granted}"
    steps = [
        mcp_probe("agnes_server", "catalog", {}, needles=(seeded_tables.granted,)),
        mcp_probe("agnes_server", "query", {"sql": sql}, pick=("rows",)),
        mcp_probe("agnes", "query", {"sql": sql, "scope": "auto"}, pick=("rows", "scope")),
    ]
    run = driver.turn(steps, cwd=outside)
    catalog, hosted, local = probe_results(run, len(steps))
    evidence(thread=run.thread_id, cwd=str(outside), local_scope=local.picked.get("scope"))
    assert not catalog.error and catalog.has(seeded_tables.granted), "catalog must answer outside the workspace"
    assert not hosted.error and first_cell(hosted.picked.get("rows")) == SALES_ROWS, (
        f"the hosted query must answer outside the workspace: {hosted.message or hosted.picked}"
    )
    assert not local.error and first_cell(local.picked.get("rows")) == SALES_ROWS, (
        f"the local server's query must answer outside the workspace: {local.message or local.picked}"
    )


@pytest.mark.scenario("3.5")
def test_errors_are_readable(onboarded, seeded_tables, evidence):
    driver, ws = onboarded
    missing = f"no_such_table_rcqa_{secrets.token_hex(2)}"
    oversized = f"SELECT repeat('x', 2000) AS pad, * FROM {seeded_tables.granted}"
    steps = [
        mcp_probe("agnes", "query", {"sql": f"SELECT * FROM {missing}", "scope": "auto"}),
        mcp_probe("agnes_server", "query", {"sql": oversized, "limit": 1000}),
    ]
    run = driver.turn(steps, cwd=ws)
    unknown, too_large = probe_results(run, len(steps))
    evidence(unknown=str(unknown.message)[:400], oversized=str(too_large.message)[:400])
    assert unknown.error, f"a query on an unknown table must fail: {unknown.head}"
    assert missing in (unknown.message or ""), "the error must name the unknown table"
    assert "catalog" in (unknown.message or "").lower(), "the error must point at the catalog"
    assert too_large.error, f"an oversized result must be refused, not returned: {too_large.head}"
    text = (too_large.message or "").lower()
    assert "output cap" in text and "narrow" in text, f"the refusal must say how to narrow it: {too_large.message}"
