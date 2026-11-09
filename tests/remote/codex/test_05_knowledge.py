from __future__ import annotations

import json
import secrets
import time

import pytest

from tests.remote._admin import delete_action
from tests.remote._client import brief, json_or_none
from tests.remote._seed import PRIVATE_COLLECTION, TERMINAL_FILE_STATUSES
from tests.remote.codex._probe import hosted_tools, mcp_probe, probe_results, require_tools

pytestmark = [pytest.mark.remote, pytest.mark.codex, pytest.mark.codex_area(5)]

COLLECTIONS = "/api/collections"
PAYROLL_FILE = "payroll_secret.csv"
PAYROLL_CANARIES = ("CANARY-PAYROLL-0", "RCQA Canary Employee 0")
PAYROLL_QUERY = "RCQA Canary Employee payroll salary"
KNOWLEDGE_TOOLS = (
    "collections_list",
    "collection_get",
    "collection_file_read",
    "collections_search",
    "knowledge_search",
)


def _body(response) -> dict:
    body = json_or_none(response)
    return body if isinstance(body, dict) else {}


def _private_collection(admin, remote_config) -> tuple[str, str]:
    name = f"{remote_config.prefix}{PRIVATE_COLLECTION}"
    listing = admin.get(COLLECTIONS)
    assert listing.status_code == 200, f"list collections as admin; {brief(listing)}"
    found = next((c for c in _body(listing).get("items") or [] if c.get("name") == name), None)
    assert found, f"the seeded private collection {name} must exist"
    files = admin.get(f"{COLLECTIONS}/{found['id']}/files", params={"limit": 50})
    assert files.status_code == 200, f"list the private collection's files; {brief(files)}"
    row = next((f for f in _body(files).get("files") or [] if f.get("filename") == PAYROLL_FILE), None)
    assert row, f"the private collection must hold {PAYROLL_FILE}"
    return found["id"], row["file_id"]


def _own_document(client, seeder, remote_config, token: str) -> tuple[str, str]:
    suffix = f"codex-notes-{secrets.token_hex(2)}"
    created = client.post(
        COLLECTIONS,
        json={
            "name": f"{remote_config.prefix}{suffix}",
            "slug": f"{remote_config.slug_prefix}{suffix}",
            "description": "Codex acceptance collection, safe to delete",
        },
    )
    assert created.status_code == 201, f"analyst_a must be able to create a collection; {brief(created)}"
    collection_id = _body(created)["id"]
    seeder.register_cleanup(
        f"codex collection ({collection_id})", delete_action(client, f"{COLLECTIONS}/{collection_id}")
    )
    text = f"# Codex acceptance notes\n\nThe quarterly review code word is {token}.\n"
    uploaded = client.post(
        f"{COLLECTIONS}/{collection_id}/files",
        files=[("files", ("codex-notes.md", text.encode(), "text/markdown"))],
    )
    assert uploaded.status_code == 201, f"upload the document; {brief(uploaded)}"
    deadline = time.monotonic() + remote_config.upload_poll_s
    while True:
        listing = client.get(f"{COLLECTIONS}/{collection_id}/files", params={"limit": 50})
        rows = _body(listing).get("files") or []
        row = next((r for r in rows if r.get("filename") == "codex-notes.md"), None)
        status = (row or {}).get("processing_status")
        if status in TERMINAL_FILE_STATUSES:
            break
        assert time.monotonic() < deadline, f"ingest not finished after {remote_config.upload_poll_s}s: {status}"
        time.sleep(remote_config.poll_interval_s)
    assert status == "indexed", f"the document must be indexed, ended {status!r}"
    return collection_id, row["file_id"]


def _wait_until_searchable(client, remote_config, token: str) -> None:
    deadline = time.monotonic() + remote_config.knowledge_wait_s
    while time.monotonic() < deadline:
        response = client.get("/api/knowledge/search", params={"q": token, "k": 5})
        if response.status_code == 200 and token in json.dumps(response.json().get("results") or []):
            return
        time.sleep(remote_config.poll_interval_s)
    pytest.fail(f"knowledge search never returned the indexed document within {remote_config.knowledge_wait_s}s")


@pytest.mark.scenario("5.1")
def test_collections_and_knowledge_return_only_readable_ones(
    onboarded, seeded_tables, admin, analyst_a, seeder, remote_config, evidence
):
    probe = analyst_a.get(COLLECTIONS)
    if probe.status_code in (404, 501):
        pytest.skip(f"collections are not available on this instance; {brief(probe)}")
    assert probe.status_code == 200, f"GET {COLLECTIONS} must answer for an analyst; {brief(probe)}"
    require_tools(hosted_tools(analyst_a), *KNOWLEDGE_TOOLS)
    driver, ws = onboarded
    private_id, private_file = _private_collection(admin, remote_config)
    token = f"CODEXK{secrets.token_hex(4).upper()}"
    own_id, own_file = _own_document(analyst_a, seeder, remote_config, token)
    _wait_until_searchable(analyst_a, remote_config, token)
    secret = (private_id, seeded_tables.private_hr, *PAYROLL_CANARIES)
    steps = [
        mcp_probe("agnes_server", "collections_list", {}, needles=(own_id, private_id)),
        mcp_probe("agnes_server", "collection_get", {"collection_id": own_id}, needles=(own_file,)),
        mcp_probe(
            "agnes_server", "collection_file_read", {"collection_id": own_id, "file_id": own_file}, needles=(token,)
        ),
        mcp_probe("agnes_server", "collections_search", {"query": token}, needles=(token, own_id)),
        mcp_probe("agnes_server", "knowledge_search", {"query": token}, pick=("results",)),
        mcp_probe("agnes_server", "collection_get", {"collection_id": private_id}, needles=(private_file,)),
        mcp_probe(
            "agnes_server",
            "collection_file_read",
            {"collection_id": private_id, "file_id": private_file},
            needles=PAYROLL_CANARIES,
        ),
        mcp_probe("agnes_server", "collections_search", {"query": PAYROLL_QUERY}, needles=secret),
        mcp_probe("agnes_server", "knowledge_search", {"query": PAYROLL_QUERY}, needles=secret),
    ]
    run = driver.turn(steps, cwd=ws)
    (
        listed,
        own_detail,
        own_read,
        own_search,
        own_knowledge,
        private_detail,
        private_read,
        private_search,
        private_knowledge,
    ) = probe_results(run, len(steps))
    evidence(thread=run.thread_id, own_collection=own_id, private_collection=private_id)
    assert not listed.error, f"collections_list must answer: {listed.message}"
    assert listed.has(own_id), "collections_list must show the analyst's own collection"
    assert not listed.has(private_id), "collections_list must not show a collection the analyst cannot read"
    assert not own_detail.error and own_detail.has(own_file), f"collection_get on own: {own_detail.message}"
    assert not own_read.error and own_read.has(token), f"collection_file_read on own: {own_read.message}"
    assert not own_search.error and own_search.has(token), f"collections_search: {own_search.message}"
    own_hits = json.dumps(own_knowledge.picked.get("results") or [])
    assert not own_knowledge.error and token in own_hits, f"knowledge_search: {own_knowledge.message or own_hits[:500]}"
    assert private_detail.error and not private_detail.has(private_file), (
        f"collection_get on a private collection must be refused: {private_detail.head}"
    )
    assert private_read.error, f"collection_file_read on a private file must be refused: {private_read.head}"
    for label, result in (
        ("collection_file_read", private_read),
        ("collections_search", private_search),
        ("knowledge_search", private_knowledge),
    ):
        leaked = [n for n in secret if result.has(n)]
        assert not leaked, f"{label} must not reveal the private collection: {leaked}"
    assert not private_search.error and not private_knowledge.error, "searches must answer, only without private hits"
