from __future__ import annotations

import re
import time
from urllib.parse import urljoin, urlsplit

import pytest

from tests.remote._admin import skip_unless_restorable
from tests.remote._client import RemoteClient, brief, error_code, json_or_none
from tests.remote._findings import (
    BUDGET_REFUSAL_S,
    TOOLS_PROMPT,
    anchors,
    create_agent,
    create_group,
    feature_flag,
    find_element,
    grant,
    js_function_body,
    overlay_value,
    script_sources,
    set_overlay_value,
    wait_until,
)
from tests.remote._mcp import open_session

pytestmark = pytest.mark.remote

DENIED_STATUSES = (403, 404)
DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
COLLECTION_ID = re.compile(r"\bcol_[0-9a-f]{12,}\b")
CLI_COMMAND = re.compile(r"\bagnes\s+(auth|login|init)\b")
FULL_DATA_ROUTES = ("agnes pull", "agnes query", "/download")
HEAD_PATHS = ("/", "/login", "/api/health")
EVERYONE = "everyone"
ACCESS_POLICIES_ENABLED = ("access_policies", "enabled")
MEMORY_BASE = (
    "In the {prefix} test domain, regional managers may approve invoices up to 5000 EUR without a second signature."
)
MEMORY_NEGATION = (
    "In the {prefix} test domain, regional managers may NOT approve invoices up to 5000 EUR without a second signature."
)
MEMORY_NUMBER = (
    "In the {prefix} test domain, regional managers may approve invoices up to 50000 EUR without a second signature."
)
POLICY_ROWS = 4
POLICY_NOTE = "RC regression probe: rows filtered to their owner, ssn masked; removed with the table"
LEGACY_GRAPH_CODE = "facts_disabled"
SKIPPED_LINK_MARKERS = ("logout",)
CSRF_VALUE = "rcqa-csrf-probe"


def test_collection_owner_can_download_knowledge_artifact(analyst_a, admin, seeder, remote_config):
    created = analyst_a.post(
        "/api/collections",
        json={
            "name": f"{remote_config.prefix}owned",
            "slug": f"{remote_config.slug_prefix}owned",
            "description": "RC regression analyst-owned collection, safe to delete",
        },
    )
    if created.status_code == 403:
        pytest.skip(f"analysts cannot create collections on this instance; {brief(created)}")
    assert created.status_code == 201, f"C6-002 setup: analyst creates a collection; {brief(created)}"
    collection_id = (json_or_none(created) or {})["id"]
    try:
        response = analyst_a.get(f"/api/knowledge/artifacts/{collection_id}/download")
    finally:
        admin.delete(f"/api/collections/{collection_id}")
    assert response.status_code in (200, 404), (
        "C6-002: the collection owner must pass the knowledge-artifact access gate (200, or 404 while not built), "
        f"so `agnes pull` does not fail for them; {brief(response)}"
    )


def test_sample_renders_dates_as_dates(admin, seeded_tables):
    response = admin.get(f"/api/v2/sample/{seeded_tables.granted}", params={"n": 3})
    assert response.status_code == 200, f"C6-005 setup: sample of the granted table; {brief(response)}"
    rows = (json_or_none(response) or {}).get("rows") or []
    values = [str(r.get("sale_date")) for r in rows if isinstance(r, dict) and "sale_date" in r]
    assert values, "C6-005 setup: the sample carries no sale_date column"
    bad = [v for v in values if not DATE_ONLY.match(v)]
    assert not bad, f"C6-005: a DATE column must render as YYYY-MM-DD like /api/query, got e.g. {bad[:2]}"


@pytest.fixture(scope="module")
def graph_off(admin):
    flag = feature_flag(admin, "graph")
    if flag is None:
        pytest.skip("server-config lists no 'graph' feature flag")
    if flag.get("effective") is True:
        pytest.skip("graph is ON on this instance; the graph-off wording check does not apply")


def test_graph_off_rest_speaks_graph_vocabulary(analyst_a, graph_off):
    response = analyst_a.get("/api/graph/type-map")
    code = error_code(response)
    assert response.status_code == 404, f"C6-007 setup: graph routes 404 while graph is off; {brief(response)}"
    assert code != LEGACY_GRAPH_CODE, (
        f"C6-007: with graph off, /api/graph answers the raw legacy code {LEGACY_GRAPH_CODE!r}, "
        f"not a graph-named, actionable reason; {brief(response)}"
    )


def test_graph_off_mcp_speaks_graph_vocabulary(analyst_a, graph_off):
    result = open_session(analyst_a).call("graph_search", {"q": "acme"})
    assert result.is_error, "C6-007 setup: graph_search must fail while graph is off"
    assert LEGACY_GRAPH_CODE not in result.text, (
        f"C6-007: with graph off, MCP graph_search surfaces the raw legacy code {LEGACY_GRAPH_CODE!r} "
        "instead of saying the graph feature is off"
    )


def test_memory_contradicting_facts_are_not_swallowed(persona_clients, admin, remote_config):
    analyst_a, analyst_b = persona_clients["analyst_a"], persona_clients["analyst_b"]
    category = f"{remote_config.prefix}rules"
    created: list[str] = []

    def post(client, text: str) -> dict:
        response = client.post(
            "/api/memory", json={"title": f"{remote_config.prefix}invoice rule", "content": text, "category": category}
        )
        assert response.status_code in (200, 201), f"C8-005 setup: POST /api/memory; {brief(response)}"
        body = json_or_none(response) or {}
        if body.get("id") and not body.get("duplicate"):
            created.append(body["id"])
        return body

    try:
        first = post(analyst_a, MEMORY_BASE.format(prefix=remote_config.prefix))
        repeat = post(analyst_a, MEMORY_BASE.format(prefix=remote_config.prefix))
        negation = post(analyst_a, MEMORY_NEGATION.format(prefix=remote_config.prefix))
        number = post(analyst_b, MEMORY_NUMBER.format(prefix=remote_config.prefix))
    finally:
        for item_id in created:
            admin.post(
                "/api/memory/admin/revoke", params={"item_id": item_id}, json={"reason": "RC regression cleanup"}
            )
    assert repeat.get("duplicate") is True and repeat.get("id") == first.get("id"), (
        "C8-005 control: re-posting the identical fact must dedup onto the first item"
    )
    swallowed = [
        label
        for label, body in (("negation", negation), ("10x number", number))
        if body.get("duplicate") is True and body.get("id") == first.get("id")
    ]
    assert not swallowed, (
        f"C8-005: a contradicting fact ({', '.join(swallowed)}) is merged into the existing item as a duplicate "
        "instead of being stored or routed to contradiction review"
    )


def test_owner_can_share_agent_with_everyone(seeder, remote_config, personas):
    owner = seeder.client("analyst_a", "session")
    targets = owner.get("/api/sharing/groups")
    assert targets.status_code == 200, f"C4-002 setup: share targets; {brief(targets)}"
    offered = {str(g.get("id")) for g in json_or_none(targets) or [] if isinstance(g, dict)}
    if EVERYONE not in offered:
        pytest.skip("'everyone' is not offered as a share target to this persona")
    agent = create_agent(owner, seeder, remote_config, "share")
    if agent is None:
        pytest.skip("agent profiles are unavailable on this instance")
    path = f"/api/sharing/agent/{agent['id']}"
    try:
        response = owner.put(path, json={"group_ids": [EVERYONE]})
    finally:
        owner.put(path, json={"group_ids": []})
    assert response.status_code in (200, 202), (
        f"C4-002: a non-admin owner sharing an agent with Everyone must be queued (202), not fail; {brief(response)}"
    )
    body = json_or_none(response) or {}
    assert EVERYONE in (body.get("pending_group_ids") or []) + (body.get("group_ids") or []), (
        "C4-002: the Everyone share must show up as pending or granted"
    )


def test_access_policy_on_collection_table_serves_schema(admin, seeder, remote_config, personas):
    flag = feature_flag(admin, "access_policies")
    if flag is None:
        pytest.skip("server-config lists no 'access_policies' feature flag")
    if flag.get("effective") is not True:
        skip_unless_restorable(admin, ACCESS_POLICIES_ENABLED)
    viewer_email = personas["analyst_b"].email
    other_email = personas["viewer"].email
    rows = [(i, viewer_email if i % 2 else other_email, f"SSN-{i}") for i in range(1, POLICY_ROWS + 1)]
    csv = ("id,owner_email,ssn\n" + "".join(f"{i},{e},{s}\n" for i, e, s in rows)).encode()
    filename = f"{remote_config.slug_prefix.replace('-', '_')}policy.csv"
    collection_id = seeder._create_collection("policy")
    table_id = seeder._upload(collection_id, {filename: csv})[filename]
    package_id = seeder._create_package("policy", [table_id])
    group_id = create_group(admin, seeder, remote_config, "policy", [viewer_email])
    grant(admin, seeder, group_id, "data_package", package_id)
    catalog = wait_until(
        lambda: admin.get("/api/v2/catalog"),
        lambda r: any(t.get("id") == table_id for t in (json_or_none(r) or {}).get("tables") or []),
        remote_config.catalog_wait_s,
        remote_config.poll_interval_s,
    )
    entry = next((t for t in (json_or_none(catalog) or {}).get("tables") or [] if t.get("id") == table_id), None)
    assert entry, "C2-F2 setup: the policy table never reached the catalog"
    had_key, prior = overlay_value(admin, "access_policies", "enabled")
    analyst = seeder.client("analyst_b")
    try:
        if flag.get("effective") is not True:
            set_overlay_value(admin, "access_policies", "enabled", True)
        server_only = admin.put(f"/api/admin/registry/{table_id}", json={"server_only": True})
        assert server_only.status_code == 200, f"C2-F2 setup: mark server_only; {brief(server_only)}"
        policy_sql = (
            f"SELECT * EXCLUDE (ssn), CAST(NULL AS VARCHAR) AS ssn FROM {entry['name']} WHERE owner_email = $user_email"
        )
        attached = admin.put(
            f"/api/admin/registry/{table_id}", json={"access_policy_sql": policy_sql, "access_policy_note": POLICY_NOTE}
        )
        assert attached.status_code == 200, f"C2-F2 setup: attach the policy; {brief(attached)}"
        sample = wait_until(
            lambda: analyst.get(f"/api/v2/sample/{table_id}", params={"n": 10}),
            lambda r: r.status_code == 200,
            remote_config.catalog_wait_s,
            remote_config.poll_interval_s,
        )
        schema = analyst.get(f"/api/v2/schema/{table_id}")
    finally:
        if flag.get("effective") is not True:
            set_overlay_value(admin, "access_policies", "enabled", prior if had_key else None)
    assert sample.status_code == 200, f"C2-F2 setup: the policied sample must answer for the grantee; {brief(sample)}"
    ids = sorted(r.get("id") for r in (json_or_none(sample) or {}).get("rows") or [] if isinstance(r, dict))
    assert ids == [i for i, e, _ in rows if e == viewer_email], f"C2-F2 setup: the policy must filter rows, got {ids}"
    assert schema.status_code == 200, (
        "C2-F2: every server-side read must apply the access policy of a collection table; /api/v2/schema fails "
        f"because the policy names the registry name while the view is named by table id; {brief(schema)}"
    )


def test_new_token_reveal_is_visible(analyst_a):
    response = analyst_a.get("/me/profile")
    assert response.status_code == 200, f"W2B-01 setup: /me/profile; {brief(response)}"
    banner = find_element(response.text, "reveal-banner")
    assert banner.found, "W2B-01 setup: /me/profile has no #reveal-banner"
    closed = [attrs.get("id") or tag for tag, attrs in banner.ancestors if tag == "details" and "open" not in attrs]
    opens_section = re.search(r"getElementById\(\s*['\"]tokens['\"]\s*\)[^;]*\.open\s*=\s*true", response.text)
    assert not closed or opens_section, (
        f"W2B-01: the one-time token reveal sits inside the collapsed <details> {closed} and nothing opens it on "
        "create, so the new token is never shown"
    )


def test_token_reveal_gives_cli_guidance(analyst_a):
    response = analyst_a.get("/me/profile")
    assert response.status_code == 200, f"W2B-22 setup: /me/profile; {brief(response)}"
    banner = find_element(response.text, "reveal-banner")
    assert banner.found, "W2B-22 setup: /me/profile has no #reveal-banner"
    assert CLI_COMMAND.search(banner.text), (
        "W2B-22: the token reveal must say how to use the PAT with the agnes CLI (e.g. agnes auth import-token)"
    )


def test_package_editor_access_summary_follows_grants(admin, seeded_tables):
    page = admin.get(f"/admin/data-packages/{seeded_tables.granted_package_id}/edit")
    assert page.status_code == 200, f"W2B-02 setup: package editor; {brief(page)}"
    script = next((src for src in script_sources(page.text) if "package_drawer" in src), None)
    assert script, "W2B-02 setup: the package editor loads no package_drawer.js"
    source = admin.get(urlsplit(urljoin(admin.base_url + "/", script)).path)
    assert source.status_code == 200, f"W2B-02 setup: package_drawer.js; {brief(source)}"
    bodies = [js_function_body(source.text, name) or "" for name in ("paintGrantRows", "hydrateGrants")]
    assert any(bodies), "W2B-02 setup: package_drawer.js has neither paintGrantRows nor hydrateGrants"
    assert any("syncAccessSummary" in body for body in bodies), (
        "W2B-02: loading the existing grants ticks the group rows but never refreshes the Access summary, "
        "so a granted package reads 'Nobody until you add a group'"
    )


def test_whats_new_links_resolve(analyst_a):
    response = analyst_a.get("/whats-new")
    assert response.status_code == 200, f"W2B-18 setup: /whats-new; {brief(response)}"
    base = analyst_a.base_url + "/whats-new"
    paths = set()
    for href, _ in anchors(response.text):
        target = urlsplit(urljoin(base, href))
        if target.netloc != urlsplit(base).netloc or not target.path or target.path == "/whats-new":
            continue
        if any(marker in target.path for marker in SKIPPED_LINK_MARKERS):
            continue
        paths.add(target.path)
    broken = sorted(p for p in paths if analyst_a.get(p).status_code == 404)
    assert not broken, f"W2B-18: /whats-new links to {len(broken)} missing same-origin page(s), e.g. {broken[:5]}"


def test_library_search_finds_tables_by_name(analyst_a, seeded_tables):
    catalog = analyst_a.get("/api/v2/catalog")
    entry = next(
        (t for t in (json_or_none(catalog) or {}).get("tables") or [] if t.get("id") == seeded_tables.granted), None
    )
    assert entry, f"W2B-19 setup: the granted table is not in the analyst's catalog; {brief(catalog)}"
    response = analyst_a.get("/api/library", params={"query": entry["name"]})
    assert response.status_code == 200, f"W2B-19 setup: library search; {brief(response)}"
    rows = [
        row
        for tab in (json_or_none(response) or {}).get("tabs") or []
        for section in tab.get("sections") or []
        for row in section.get("rows") or section.get("items") or []
        if isinstance(row, dict)
    ]
    kinds = sorted({str(r.get("kind")) for r in rows})
    tables = [r for r in rows if "table" in str(r.get("kind")) or r.get("id") == seeded_tables.granted]
    assert tables, f"W2B-19: library search for a table's name must list the table, got only kinds={kinds}"


def test_catalog_description_names_no_internal_id(analyst_a, seeded_tables):
    response = analyst_a.get("/api/v2/catalog")
    assert response.status_code == 200, f"W2B-20 setup: catalog; {brief(response)}"
    entry = next(
        (t for t in (json_or_none(response) or {}).get("tables") or [] if t.get("id") == seeded_tables.granted), None
    )
    assert entry, "W2B-20 setup: the granted table is not in the analyst's catalog"
    description = str(entry.get("description") or "")
    assert not COLLECTION_ID.search(description), (
        "W2B-20: a collection table's description names the internal collection id instead of the collection name"
    )


def test_table_page_offers_route_to_full_data(analyst_a, seeded_tables):
    response = analyst_a.get(f"/catalog/t/{seeded_tables.granted}")
    assert response.status_code == 200, f"W2B-21 setup: table page; {brief(response)}"
    assert seeded_tables.granted in response.text, "W2B-21 setup: the table page is not server-rendered for this table"
    offered = [marker for marker in FULL_DATA_ROUTES if marker in response.text]
    assert offered, f"W2B-21: the table page must offer a route to the full data (one of {FULL_DATA_ROUTES})"


@pytest.mark.parametrize("path", HEAD_PATHS)
def test_head_answers_like_get(anonymous, path):
    response = anonymous.request("HEAD", path)
    assert response.status_code != 405, f"BL-004: HEAD must answer like GET without a body; {brief(response)}"


@pytest.mark.llm
def test_run_budget_exhaustion_is_refused_by_name(seeder, remote_config, personas):
    owner = seeder.client("analyst_a", "session")
    agent = create_agent(owner, seeder, remote_config, "budget", system_prompt=TOOLS_PROMPT)
    if agent is None:
        pytest.skip("agent profiles are unavailable on this instance")
    profile = owner.put(f"/api/v1/agents/{agent['id']}/execution-profile", json={"run_budget_usd": 0.01})
    if profile.status_code == 501:
        pytest.skip(f"execution profiles need the Postgres app-state backend; {brief(profile)}")
    assert profile.status_code == 200, f"C4-003 setup: set a tiny run budget; {brief(profile)}"
    with RemoteClient(
        remote_config.base_url, personas["analyst_a"].pat, remote_config.stream_timeout_s, label="analyst_a:pat"
    ) as caller:
        started = time.monotonic()
        response = caller.post(
            f"/api/v1/agents/{agent['slug']}/responses",
            json={"input": "Call the whoami tool, then the catalog tool, then reply with exactly OK."},
        )
        elapsed = time.monotonic() - started
    code = str(error_code(response) or "")
    if response.status_code == 200:
        pytest.skip("C4-003: the run finished inside the budget; no refusal to observe")
    assert "budget" in code, f"C4-003: an exhausted run budget must be refused by name; {brief(response)}"
    assert elapsed < BUDGET_REFUSAL_S, f"C4-003: the budget refusal took {elapsed:.0f}s (limit {BUDGET_REFUSAL_S:.0f}s)"
