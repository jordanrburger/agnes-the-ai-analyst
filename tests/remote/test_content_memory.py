from __future__ import annotations

import re
from dataclasses import dataclass

import pytest

from tests.remote import _corpus_agnes_data as data
from tests.remote._client import brief, json_or_none
from tests.remote._mcp import open_session
from tests.remote._seed import SeedError
from tests.remote.test_cli import AgnesCli

pytestmark = pytest.mark.remote

TOKEN_RE = re.compile(r"AGNX-\d{4}")
CREATE_VERBS = ("create", "add", "contribute", "propose", "submit", "remember", "save")
BULK_TAG = "rcqa-bulk"


@dataclass
class Posted:
    item: dict
    status: int
    body: dict
    brief: str


@pytest.fixture(scope="module")
def memory_run(admin, seeder, remote_config) -> dict:
    tag = data.slug_tag(remote_config)
    domains: dict[str, str] = {}
    for domain in data.memory_domains(tag):
        response = admin.post("/api/admin/memory-domains", json=domain)
        assert response.status_code == 201, f"create memory domain; {brief(response)}"
        domain_id = (json_or_none(response) or {})["id"]
        domains[domain["slug"]] = domain_id
        seeder.register_cleanup(
            f"memory domain {domain['slug']}", data.delete_action(admin, f"/api/admin/memory-domains/{domain_id}")
        )
    created: list[str] = []

    def revoke_all() -> None:
        if not created:
            return
        response = admin.post(
            "/api/memory/admin/batch", json={"item_ids": created, "action": "revoke", "reason": "RC corpus cleanup"}
        )
        if response.status_code != 200:
            raise SeedError(brief(response))

    seeder.register_cleanup("corpus memory items (revoke)", revoke_all)
    posted: dict[str, Posted] = {}
    for item in data.memory_items(tag):
        response = admin.post("/api/memory", json=data.memory_request(item))
        body = json_or_none(response) or {}
        if response.status_code == 201 and body.get("id") and not body.get("duplicate"):
            created.append(body["id"])
        posted[item["key"]] = Posted(item, response.status_code, body, brief(response))
    return {"tag": tag, "domains": domains, "posted": posted, "created": created}


def _stored(memory_run) -> dict[str, str]:
    return {
        key: p.body["id"]
        for key, p in memory_run["posted"].items()
        if p.status == 201 and p.body.get("id") and not p.body.get("duplicate")
    }


def _unique_keys() -> list[str]:
    duplicates = set(data.memory_near_duplicates())
    return [i["key"] for i in data.memory_facts()["items"] if i["key"] not in duplicates]


def _plain_keys() -> list[str]:
    contradicting = {b for _, b in data.memory_contradictions()}
    return [k for k in _unique_keys() if k not in contradicting]


def _statuses(admin, memory_run) -> dict[str, str]:
    by_id: dict[str, str] = {}
    for category in {p.item["category"] for p in memory_run["posted"].values()}:
        for row in data.memory_list(admin, category=category):
            by_id[row["id"]] = row.get("status")
    return by_id


@pytest.mark.llm
def test_memory_domains_are_listed(memory_run, admin):
    response = admin.get("/api/memory/domains")
    assert response.status_code == 200, f"list memory domains; {brief(response)}"
    slugs = {d.get("slug") for d in (json_or_none(response) or {}).get("domains") or []}
    missing = sorted(set(memory_run["domains"]) - slugs)
    assert not missing, f"created memory domains not listed: {missing}"


@pytest.mark.llm
def test_unique_items_are_stored(memory_run):
    failed = {k: memory_run["posted"][k].brief for k in _plain_keys() if k not in _stored(memory_run)}
    assert not failed, f"{len(failed)} unique memory item(s) were not stored as new items: {failed}"
    ids = list(_stored(memory_run).values())
    assert len(ids) == len(set(ids)), "two stored items share an id"


@pytest.mark.llm
def test_near_duplicates_return_duplicate_of_original(memory_run):
    stored = _stored(memory_run)
    declared = data.memory_near_duplicates()
    wrong = {}
    for duplicate, original in declared.items():
        posted = memory_run["posted"][duplicate]
        if posted.status not in (200, 201) or posted.body.get("duplicate") is not True:
            wrong[duplicate] = f"not flagged duplicate; {posted.brief}"
        elif posted.body.get("id") != stored.get(original):
            wrong[duplicate] = f"points at another item than {original}"
    assert not wrong, f"declared near-duplicates were not merged onto their originals: {wrong}"
    undeclared = sorted(
        k for k, p in memory_run["posted"].items() if p.body.get("duplicate") is True and k not in declared
    )
    assert not undeclared, f"items flagged duplicate that the corpus does not declare: {undeclared}"


@pytest.mark.llm
def test_contradicting_items_are_both_stored(memory_run):
    stored = _stored(memory_run)
    swallowed = [(a, b) for a, b in data.memory_contradictions() if a not in stored or b not in stored]
    assert not swallowed, (
        f"contradicting memory items were not both stored (C8-005 dedup swallows contradictions): {swallowed}"
    )
    assert all(stored[a] != stored[b] for a, b in data.memory_contradictions()), "a contradiction pair shares one id"


@pytest.mark.llm
def test_items_listed_by_category_with_domain_and_tags(memory_run, admin):
    stored = _stored(memory_run)
    by_category: dict[str, set[str]] = {}
    for key, item_id in stored.items():
        by_category.setdefault(memory_run["posted"][key].item["category"], set()).add(item_id)
    problems = []
    for category, expected in sorted(by_category.items()):
        rows = {row["id"]: row for row in data.memory_list(admin, category=category)}
        if set(rows) != expected:
            problems.append(
                f"{category}: listed {len(set(rows) & expected)} of {len(expected)}, extra {len(set(rows) - expected)}"
            )
            continue
        for key in [k for k, i in stored.items() if i in expected]:
            item = memory_run["posted"][key].item
            row = rows[stored[key]]
            if row.get("domain") != item["domain"]:
                problems.append(f"{key}: domain {row.get('domain')!r}")
            if row.get("title") != item["title"] or row.get("content") != item["content"]:
                problems.append(f"{key}: title or content changed")
            if not set(item["tags"]) <= set(row.get("tags") or []):
                problems.append(f"{key}: declared tags missing")
    assert not problems, f"memory listing does not match the corpus: {problems}"


@pytest.mark.llm
def test_items_are_searchable_by_planted_token(memory_run, admin):
    stored = _stored(memory_run)
    missed = []
    for key, item_id in sorted(stored.items()):
        item = memory_run["posted"][key].item
        token = TOKEN_RE.search(item["content"])
        assert token, f"{key}: corpus item carries no planted token"
        hits = data.memory_list(admin, search=token.group(0), category=item["category"])
        if item_id not in {h.get("id") for h in hits}:
            missed.append(token.group(0))
    assert not missed, f"memory search did not find {len(missed)} planted token(s): {missed}"


def _subsets() -> dict[str, list[str]]:
    keys = _plain_keys()
    return {
        "approve": keys[0:1],
        "reject": keys[1:2],
        "batch_approve": keys[2:4],
        "bulk_update": keys[4:7],
        "bulk_reject": keys[7:10],
    }


@pytest.mark.llm
def test_admin_approve_and_reject_single(memory_run, admin):
    stored = _stored(memory_run)
    subsets = _subsets()
    approve_id = stored[subsets["approve"][0]]
    reject_id = stored[subsets["reject"][0]]
    approved = admin.post("/api/memory/admin/approve", params={"item_id": approve_id})
    assert approved.status_code == 200, f"approve; {brief(approved)}"
    rejected = admin.post("/api/memory/admin/reject", params={"item_id": reject_id}, json={"reason": "RC corpus test"})
    assert rejected.status_code == 200, f"reject; {brief(rejected)}"
    statuses = _statuses(admin, memory_run)
    assert statuses.get(approve_id) == "approved", f"approved item has status {statuses.get(approve_id)!r}"
    assert statuses.get(reject_id) == "rejected", f"rejected item has status {statuses.get(reject_id)!r}"


@pytest.mark.llm
def test_admin_batch_approve(memory_run, admin):
    stored = _stored(memory_run)
    ids = [stored[k] for k in _subsets()["batch_approve"]]
    response = admin.post("/api/memory/admin/batch", json={"item_ids": ids, "action": "approve"})
    assert response.status_code == 200, f"batch approve; {brief(response)}"
    body = json_or_none(response) or {}
    assert sorted(body.get("success") or []) == sorted(ids), "batch approve must report every id as success"
    statuses = _statuses(admin, memory_run)
    assert all(statuses.get(i) == "approved" for i in ids), "batch-approved items are not approved"


@pytest.mark.llm
def test_admin_bulk_update_adds_tags(memory_run, admin):
    stored = _stored(memory_run)
    ids = [stored[k] for k in _subsets()["bulk_update"]]
    response = admin.post("/api/memory/admin/bulk-update", json={"item_ids": ids, "updates": {"tags_add": [BULK_TAG]}})
    assert response.status_code == 200, f"bulk update; {brief(response)}"
    body = json_or_none(response) or {}
    assert sorted(body.get("updated") or []) == sorted(ids), f"bulk update errors: {body.get('errors')}"
    category_rows = {}
    for key in _subsets()["bulk_update"]:
        category = memory_run["posted"][key].item["category"]
        if category not in category_rows:
            category_rows[category] = {r["id"]: r for r in data.memory_list(admin, category=category)}
    untagged = [
        k
        for k in _subsets()["bulk_update"]
        if BULK_TAG not in (category_rows[memory_run["posted"][k].item["category"]][stored[k]].get("tags") or [])
    ]
    assert not untagged, f"bulk update did not add the tag to {untagged}"


@pytest.mark.llm
def test_admin_bulk_reject_rejects_pending_only(memory_run, admin):
    stored = _stored(memory_run)
    ids = [stored[k] for k in _subsets()["bulk_reject"]]
    before = _statuses(admin, memory_run)
    pending = sorted(i for i in ids if before.get(i) == "pending")
    response = admin.post("/api/memory/admin/bulk-reject", json={"item_ids": ids, "reason": "RC corpus test"})
    assert response.status_code == 200, f"bulk reject; {brief(response)}"
    body = json_or_none(response) or {}
    assert sorted(body.get("rejected") or []) == pending, "bulk reject must reject exactly the pending items"
    assert sorted(body.get("skipped_not_pending") or []) == sorted(set(ids) - set(pending)), (
        "bulk reject must skip the non-pending items"
    )
    after = _statuses(admin, memory_run)
    assert all(after.get(i) == "rejected" for i in pending), "bulk-rejected items are not rejected"


def test_memory_create_has_cli_and_mcp_equivalent(admin, remote_config, tmp_path):
    tools = open_session(admin).tool_names()
    mcp_create = [t for t in tools if "memory" in t.lower() and any(v in t.lower() for v in CREATE_VERBS)]
    result = AgnesCli(tmp_path, remote_config.base_url).run("admin", "memory", "--help")
    assert result.code == 0, f"CLI: admin memory --help must succeed; {result.summary()}"
    help_text = result.stdout
    cli_create = [v for v in CREATE_VERBS if re.search(rf"^\s*[│|]?\s*{v}\b", help_text, re.MULTILINE)]
    assert mcp_create and cli_create, (
        "N07: POST /api/memory has no CLI or MCP equivalent "
        f"(mcp create tools: {len(mcp_create)}, `agnes admin memory` create commands: {len(cli_create)})"
    )
