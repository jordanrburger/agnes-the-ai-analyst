from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.api import collection_folder_reindex as route_module
from connectors.sharepoint.folder_reindex import (
    FOLDER_REINDEX_JOB_KIND,
    FeedingScope,
    FolderRefusal,
    RefusalReason,
    ResolvedFolder,
)
from tests.test_api_collections import _auth, _seed_collection_grant, _seed_files_direct


def _create(seeded_app, name):
    resp = seeded_app["client"].post("/api/collections", json={"name": name}, headers=_auth(seeded_app["admin_token"]))
    return resp.json()["id"]


def _resolved(collection_id: str) -> ResolvedFolder:
    return ResolvedFolder(
        connection_id="conn1",
        scope_id="b!drive1",
        drive_id="b!drive1",
        folder_item_id="F1",
        collection_id=collection_id,
        rel_path="Reports/Q1",
        destination_collection_ids=(collection_id,),
    )


@pytest.fixture
def sharepoint_feed(monkeypatch):
    state: dict = {"ready": True, "feeds": [FeedingScope({"id": "conn1"}, {"source_scope_id": "b!drive1"})]}
    monkeypatch.setattr(route_module, "_require_postgres_app_state", lambda: None)
    monkeypatch.setattr("app.api.admin_sharepoint._extraction_readiness", lambda: (state["ready"], None))
    monkeypatch.setattr(route_module, "plain_feeding_scopes", lambda _collection_id: state["feeds"])
    monkeypatch.setattr(route_module, "folder_up_to_date_as_of", lambda _collection_id, _folder: state.get("as_of"))
    return state


@pytest.fixture
def resolver(monkeypatch, sharepoint_feed):
    outcome: dict = {}

    async def _resolve(collection_id, path, *, can_access, read_scope):
        outcome["path"] = path
        outcome["can_access"] = can_access
        return outcome.get("result") or _resolved(collection_id)

    monkeypatch.setattr(route_module, "resolve_folder", _resolve)

    async def _resolve_link(collection_id, link, *, can_access, read_scope):
        outcome["link"] = link
        outcome["can_access"] = can_access
        return outcome.get("result") or _resolved(collection_id)

    monkeypatch.setattr(route_module, "resolve_link", _resolve_link)
    audits: list[dict] = []
    monkeypatch.setattr(route_module, "log_safe", lambda **kwargs: audits.append(kwargs))
    outcome["audits"] = audits
    return outcome


def _shown_collection(seeded_app, name):
    cid = _create(seeded_app, name)
    _seed_files_direct(cid, ["a.pdf", "b.pdf"], path_prefix="Reports/Q1")
    return cid


def test_a_reader_queues_a_reindex_and_follows_it(seeded_app, resolver):
    cid = _shown_collection(seeded_app, "Folder Reindex")
    _seed_collection_grant(cid, "analyst1")
    client = seeded_app["client"]
    headers = _auth(seeded_app["analyst_token"])

    resp = client.post(f"/api/collections/{cid}/folder-reindex", json={"path": "/Reports/Q1/"}, headers=headers)

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["state"] == "queued"
    assert body["files_in_folder"] == 2
    assert body["size_level"] is None
    assert resolver["path"] == "Reports/Q1"
    poll = client.get(f"/api/collections/{cid}/folder-reindex/{body['job_id']}", headers=headers)
    assert poll.status_code == 200
    assert poll.json()["state"] == "queued"
    assert poll.json()["path"] == "Reports/Q1"
    assert poll.json()["counts"] is None


def test_the_audit_record_names_the_job_and_destinations_but_never_the_path(seeded_app, resolver):
    cid = _shown_collection(seeded_app, "Folder Reindex Audit")
    resp = seeded_app["client"].post(
        f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=_auth(seeded_app["admin_token"])
    )

    (audit,) = resolver["audits"]
    assert audit["action"] == "collection.folder_reindex_requested"
    assert audit["params"]["job_id"] == resp.json()["job_id"]
    assert audit["params"]["destination_collections"] == [cid]
    assert "Reports" not in repr(audit)


def test_a_large_folder_queues_nothing_until_the_request_confirms_it(seeded_app, resolver, monkeypatch):
    from src.repositories import jobs_repo

    monkeypatch.setattr(route_module, "FOLDER_SIZE_NOTICE_FILES", 1)
    cid = _shown_collection(seeded_app, "Folder Reindex Large")
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])

    refused = client.post(f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=headers)

    assert refused.status_code == 409
    assert refused.json() == {
        "error": "folder_is_large",
        "path": "Reports/Q1",
        "files_in_folder": 2,
        "size_level": "notice",
    }
    assert jobs_repo().list(kind=FOLDER_REINDEX_JOB_KIND) == []
    assert resolver["audits"] == []

    confirmed = client.post(
        f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1", "confirm_large": True}, headers=headers
    )

    assert confirmed.status_code == 202, confirmed.text
    assert confirmed.json()["size_level"] == "notice"


def test_repeated_requests_for_one_folder_share_one_job(seeded_app, resolver):
    cid = _shown_collection(seeded_app, "Folder Reindex Dedupe")
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    first = client.post(f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=headers)
    second = client.post(f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=headers)
    assert first.json()["job_id"] == second.json()["job_id"]
    assert resolver["audits"][1]["params"]["deduped"] is True


def test_a_caller_who_cannot_read_the_collection_is_refused_before_anything_else(seeded_app, resolver):
    cid = _shown_collection(seeded_app, "Folder Reindex Private")
    resp = seeded_app["client"].post(
        f"/api/collections/{cid}/folder-reindex",
        json={"path": "Reports/Q1"},
        headers=_auth(seeded_app["analyst_token"]),
    )
    assert resp.status_code == 403
    assert "path" not in resolver


@pytest.mark.parametrize("reason", list(RefusalReason))
def test_every_refusal_is_the_same_404(seeded_app, resolver, reason):
    cid = _shown_collection(seeded_app, f"Folder Reindex Refused {reason.value}")
    resolver["result"] = FolderRefusal(reason)
    resp = seeded_app["client"].post(
        f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 404
    assert resp.json() == {"error": "folder_not_reindexable"}


@pytest.mark.parametrize("path", ["Reports/Q", "Reports/Q1/a.pdf", "Elsewhere", "../Reports/Q1"])
def test_a_folder_the_collection_does_not_show_never_reaches_graph(seeded_app, resolver, path):
    cid = _shown_collection(seeded_app, f"Folder Reindex Hidden {path}")
    resp = seeded_app["client"].post(
        f"/api/collections/{cid}/folder-reindex", json={"path": path}, headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 404
    assert resp.json() == {"error": "folder_not_reindexable"}
    assert "path" not in resolver


def test_an_instance_that_cannot_run_extraction_refuses_with_the_same_404(seeded_app, resolver, sharepoint_feed):
    cid = _shown_collection(seeded_app, "Folder Reindex Not Ready")
    sharepoint_feed["ready"] = False
    resp = seeded_app["client"].post(
        f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 404
    assert "path" not in resolver


def test_a_job_of_another_collection_is_a_404(seeded_app, resolver):
    first = _shown_collection(seeded_app, "Folder Reindex A")
    second = _shown_collection(seeded_app, "Folder Reindex B")
    client = seeded_app["client"]
    headers = _auth(seeded_app["admin_token"])
    job_id = client.post(
        f"/api/collections/{first}/folder-reindex", json={"path": "Reports/Q1"}, headers=headers
    ).json()["job_id"]

    assert client.get(f"/api/collections/{second}/folder-reindex/{job_id}", headers=headers).status_code == 404
    assert client.get(f"/api/collections/{first}/folder-reindex/{job_id}", headers=headers).status_code == 200
    assert client.get(f"/api/collections/{first}/folder-reindex/nope", headers=headers).status_code == 404


def test_a_finished_reindex_reports_its_counts_and_the_folder_date(seeded_app, resolver, sharepoint_feed):
    from src.repositories import jobs_repo

    cid = _shown_collection(seeded_app, "Folder Reindex Done")
    headers = _auth(seeded_app["admin_token"])
    job_id = (
        seeded_app["client"]
        .post(f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=headers)
        .json()["job_id"]
    )
    claimed = jobs_repo().claim_next(worker_id="w1", kinds=[FOLDER_REINDEX_JOB_KIND])
    counts = {
        "files_seen": 3,
        "files_indexed": 1,
        "files_unchanged": 1,
        "files_failed": 0,
        "files_removed": 1,
    }
    jobs_repo().complete(claimed["id"], "w1", claimed["lease_token"], {"mode": "folder_reindex", **counts})
    sharepoint_feed["as_of"] = datetime(2026, 10, 7, 9, 34, tzinfo=UTC)

    body = seeded_app["client"].get(f"/api/collections/{cid}/folder-reindex/{job_id}", headers=headers).json()

    assert body["state"] == "done"
    assert body["counts"] == counts
    assert body["up_to_date_as_of"].startswith("2026-10-07T09:34")


@pytest.mark.parametrize(
    ("stored", "public"),
    [("folder_moved", "folder_moved"), ("KeyError: 'secret/path/in/graph'", "reindex_failed")],
)
def test_a_failed_job_reports_only_a_fixed_error_code(seeded_app, resolver, stored, public):
    from src.repositories import jobs_repo

    cid = _shown_collection(seeded_app, f"Folder Reindex Failed {public}")
    headers = _auth(seeded_app["admin_token"])
    job_id = (
        seeded_app["client"]
        .post(f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=headers)
        .json()["job_id"]
    )
    claimed = jobs_repo().claim_next(worker_id="w1", kinds=[FOLDER_REINDEX_JOB_KIND])
    jobs_repo().fail(claimed["id"], "w1", claimed["lease_token"], stored, retry_in_seconds=None)

    body = seeded_app["client"].get(f"/api/collections/{cid}/folder-reindex/{job_id}", headers=headers).json()

    assert body["state"] == "failed"
    assert body["error"] == public


def test_a_link_reaches_the_resolver_even_for_a_folder_the_collection_does_not_show(seeded_app, resolver):
    cid = _create(seeded_app, "Folder Reindex Link")
    link = "https://agnes.sharepoint.com/:f:/s/team/EabcDEF"
    resp = seeded_app["client"].post(
        f"/api/collections/{cid}/folder-reindex", json={"link": link}, headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 202, resp.text
    assert resp.json()["path"] == "Reports/Q1"
    assert resolver["link"] == link
    assert resolver["audits"][0]["params"]["by_link"] is True


@pytest.mark.parametrize("body", [{}, {"path": "Reports/Q1", "link": "https://agnes.sharepoint.com/x"}])
def test_exactly_one_of_path_or_link(seeded_app, resolver, body):
    cid = _create(seeded_app, f"Folder Reindex Body {len(body)}")
    resp = seeded_app["client"].post(
        f"/api/collections/{cid}/folder-reindex", json=body, headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 422


def test_an_agent_is_authorized_through_its_own_scope_and_named_in_the_audit(seeded_app, resolver, monkeypatch):
    from app.auth.dependencies import get_current_user
    from app.auth.session_principal import AgentPrincipal

    cid = _shown_collection(seeded_app, "Folder Reindex Agent")
    agent = AgentPrincipal(
        session_id="s1",
        agent_id="agent_1",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"collection": frozenset({cid})},
    )
    seeded_app["client"].app.dependency_overrides[get_current_user] = lambda: agent
    try:
        resp = seeded_app["client"].post(f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"})
    finally:
        seeded_app["client"].app.dependency_overrides.pop(get_current_user, None)

    assert resp.status_code == 202, resp.text
    assert resolver["can_access"](cid) is True
    assert resolver["can_access"]("col_elsewhere") is False
    (audit,) = resolver["audits"]
    assert (audit["user_id"], audit["params"]["agent_id"]) == ("analyst1", "agent_1")
    from src.repositories import jobs_repo

    payload = jobs_repo().get(resp.json()["job_id"])["payload_json"]
    assert (payload["requested_by"], payload["requested_by_agent"]) == ("analyst1", "agent_1")
    assert payload["notify_user_id"] == "analyst1"


def test_a_crawl_level_graph_failure_answers_502_not_500(seeded_app, resolver, monkeypatch):
    from connectors.sharepoint import crawler

    async def _broken(collection_id, path, *, can_access, read_scope):
        raise crawler.CrawlError("could not resolve the drive-relative root")

    monkeypatch.setattr(route_module, "resolve_folder", _broken)
    cid = _shown_collection(seeded_app, "Folder Reindex Graph Down")
    resp = seeded_app["client"].post(
        f"/api/collections/{cid}/folder-reindex", json={"path": "Reports/Q1"}, headers=_auth(seeded_app["admin_token"])
    )
    assert resp.status_code == 502
    assert resp.json() == {"error": "sharepoint_unavailable", "request_id": resp.headers["x-request-id"]}
