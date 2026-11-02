from __future__ import annotations

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    from app import switches

    real = switches.switch_value
    on = {"artifact_knowledge_spaces", "artifact_collection_reader", "artifact_collection_map"}
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name in on else real(name))
    return store


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def _publish(c, tok, title="Imported thing", **extra) -> dict:
    r = c.post("/api/artifacts", json={"html": "<h1>Hi</h1>", "title": title, **extra}, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()


def _engine():
    from src.repositories import artifacts_repo

    return artifacts_repo().engine


def _set_state(artifact_id: str, state: str | None, digest: str | None = None) -> None:
    with _engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET import_state = :s, import_digest = :d WHERE id = :id"),
            {"s": state, "d": digest, "id": artifact_id},
        )


def _reader(c, user_id: str = "analyst1") -> TestClient:
    from app.artifacts.reader_auth import VIEWER_COOKIE
    from src.artifacts.secrets import mint_viewer_cookie

    rc = TestClient(c.app, base_url=f"https://{HOST}")
    rc.cookies.set(f"__Host-{VIEWER_COOKIE}", mint_viewer_cookie(user_id, HOST), domain=HOST)
    return rc


def test_importing_artifact_is_not_found_on_get(world):
    c, tok = world
    art = _publish(c, tok)
    assert c.get(f"/api/artifacts/{art['id']}", headers=tok).status_code == 200
    _set_state(art["id"], "importing")
    r = c.get(f"/api/artifacts/{art['id']}", headers=tok)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "artifact_not_found"
    assert c.get(f"/api/artifacts/{art['id']}/versions", headers=tok).status_code == 404
    assert c.get(f"/api/artifacts/by-share/{art['share_id']}", headers=tok).status_code == 404


def test_failed_import_is_not_found_either(world):
    c, tok = world
    art = _publish(c, tok)
    _set_state(art["id"], "failed")
    assert c.get(f"/api/artifacts/{art['id']}", headers=tok).status_code == 404


def test_importing_artifact_is_absent_from_list_and_search(world):
    c, tok = world
    art = _publish(c, tok, title="Zebrafish census")
    ids = [row["id"] for row in c.get("/api/artifacts", headers=tok).json()["data"]]
    assert art["id"] in ids
    assert [r["id"] for r in c.get("/api/artifacts?q=Zebrafish", headers=tok).json()["data"]] == [art["id"]]
    _set_state(art["id"], "importing")
    assert art["id"] not in [row["id"] for row in c.get("/api/artifacts", headers=tok).json()["data"]]
    assert c.get("/api/artifacts?q=Zebrafish", headers=tok).json()["data"] == []
    facets = c.get("/api/artifacts/facets", headers=tok)
    assert facets.status_code == 200
    assert "Zebrafish" not in facets.text


def test_importing_artifact_has_no_knowledge_bundle(world):
    c, tok = world
    art = _publish(c, tok)
    assert c.get(f"/api/artifacts/{art['id']}/knowledge", headers=tok).status_code == 200
    _set_state(art["id"], "importing")
    r = c.get(f"/api/artifacts/{art['id']}/knowledge", headers=tok)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "artifact_not_found"


def test_importing_artifact_is_not_served_by_the_reader_host(world):
    c, tok = world
    art = _publish(c, tok)
    rc = _reader(c)
    assert rc.get(f"/p/{art['share_id']}").status_code == 200
    _set_state(art["id"], "importing")
    assert rc.get(f"/p/{art['share_id']}").status_code == 404
    assert rc.get(f"/p/{art['share_id']}/v/1").status_code == 404


def test_importing_artifact_is_not_found_as_collection(world):
    c, tok = world
    art = _publish(c, tok)
    assert c.put(f"/api/artifacts/{art['id']}/collection", json={"enabled": True}, headers=tok).status_code == 204
    assert c.get(f"/api/artifacts/{art['id']}/collection-members", headers=tok).status_code == 200
    assert c.get(f"/api/artifacts/{art['id']}/collection-map", headers=tok).status_code == 200
    _set_state(art["id"], "importing")
    assert c.get(f"/api/artifacts/{art['id']}/collection-members", headers=tok).status_code == 404
    assert c.get(f"/api/artifacts/{art['id']}/collection-map", headers=tok).status_code == 404
    assert c.get(f"/api/artifacts/{art['id']}/collection-index", headers=tok).status_code == 404


def test_importing_member_is_left_out_of_its_collections(world):
    c, tok = world
    collection = _publish(c, tok, title="Shelf")
    member = _publish(c, tok, title="Book")
    assert (
        c.put(f"/api/artifacts/{collection['id']}/collection", json={"enabled": True}, headers=tok).status_code == 204
    )
    r = c.put(f"/api/artifacts/{collection['id']}/collection-members/{member['id']}", json={}, headers=tok)
    assert r.status_code == 204, r.text
    listed = c.get(f"/api/artifacts/{collection['id']}/collection-members", headers=tok).json()["data"]
    assert [row["id"] for row in listed] == [member["id"]]
    mapped = c.get(f"/api/artifacts/{collection['id']}/collection-map", headers=tok)
    assert mapped.status_code == 200 and member["id"] in mapped.text
    _set_state(member["id"], "importing")
    assert c.get(f"/api/artifacts/{collection['id']}/collection-members", headers=tok).json()["data"] == []
    nav = c.get(f"/api/artifacts/{collection['id']}/collection-map", headers=tok)
    assert nav.status_code == 200 and member["id"] not in nav.text


def test_importing_artifact_refuses_a_normal_publish(world):
    c, tok = world
    art = _publish(c, tok)
    _set_state(art["id"], "importing")
    r = c.post(
        f"/api/artifacts/{art['id']}/versions",
        json={"html": "<h1>Two</h1>", "base_version": 1},
        headers=tok,
    )
    assert r.status_code == 404, r.text
    with _engine().connect() as conn:
        count = conn.execute(
            sa.text("SELECT COUNT(*) FROM artifact_versions WHERE artifact_id = :id"), {"id": art["id"]}
        ).scalar_one()
    assert count == 1


def test_importing_artifact_is_invisible_to_an_admin_too(world, seeded_app_both):
    c, _tok = world
    tok = _auth(seeded_app_both["analyst_token"])
    admin = _auth(seeded_app_both["admin_token"])
    art = _publish(c, tok)
    _set_state(art["id"], "importing")
    assert c.get(f"/api/artifacts/{art['id']}", headers=admin).status_code == 404
    assert art["id"] not in [row["id"] for row in c.get("/api/artifacts?view=all", headers=admin).json()["data"]]


def test_only_the_owner_scoped_method_sees_the_operation(world):
    from src.repositories import artifacts_repo

    c, tok = world
    art = _publish(c, tok)
    repo = artifacts_repo()
    assert repo.get_import_operation(art["id"], "analyst1") is None
    _set_state(art["id"], "importing", digest="d1")
    assert repo.get(art["id"]) is None
    assert repo.get_by_share_id(art["share_id"]) is None
    assert repo.get_many([art["id"]]) == {}
    op = repo.get_import_operation(art["id"], "analyst1")
    assert op is not None and op["import_state"] == "importing" and op["import_digest"] == "d1"
    assert repo.get_import_operation(art["id"], "someone-else") is None
    _set_state(art["id"], None)
    assert repo.get_import_operation(art["id"], "analyst1") is None
    assert c.get(f"/api/artifacts/{art['id']}", headers=tok).status_code == 200


def test_recovery_listing_returns_failed_and_expired_importing_only(world):
    from datetime import UTC, datetime, timedelta

    from src.repositories import artifacts_repo

    c, tok = world
    live = _publish(c, tok)
    fresh = _publish(c, tok)
    stale = _publish(c, tok)
    failed = _publish(c, tok)
    now = datetime.now(UTC)
    _set_state(fresh["id"], "importing")
    _set_state(stale["id"], "importing")
    _set_state(failed["id"], "failed")
    with _engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET import_lease_until = :t WHERE id = :id"),
            {"t": now + timedelta(minutes=5), "id": fresh["id"]},
        )
        conn.execute(
            sa.text("UPDATE artifacts SET import_lease_until = :t WHERE id = :id"),
            {"t": now - timedelta(minutes=5), "id": stale["id"]},
        )
    found = {row["id"] for row in artifacts_repo().list_import_operations_to_recover(now)}
    assert found == {stale["id"], failed["id"]}
    assert live["id"] not in found


def test_normal_artifact_behaves_as_before(world):
    c, tok = world
    art = _publish(c, tok, title="Plain one")
    assert c.get(f"/api/artifacts/{art['id']}", headers=tok).json()["imported_from"] is None
    assert art["id"] in [row["id"] for row in c.get("/api/artifacts", headers=tok).json()["data"]]
    r = c.post(f"/api/artifacts/{art['id']}/versions", json={"html": "<h1>2</h1>", "base_version": 1}, headers=tok)
    assert r.status_code == 201, r.text
    assert _reader(c).get(f"/p/{art['share_id']}").status_code == 200


def test_provenance_round_trips_through_the_api(world):
    c, tok = world
    art = _publish(c, tok)
    aid = art["id"]
    thread = c.post(f"/api/artifacts/{aid}/comments", json={"body": "Looks right", "title": "Note"}, headers=tok).json()
    reply = c.post(f"/api/artifacts/{aid}/comments/{thread['id']}/replies", json={"body": "Agreed"}, headers=tok).json()
    decision = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={"title": "Ship it", "statement": "Ship.", "rationale": "Ready.", "outcome": "accepted"},
        headers=tok,
    ).json()
    stamp = "2026-10-03T09:30:00+00:00"
    imported = {"imported_author_name": "Alice", "imported_created_at": stamp, "imported_original_id": "orig-1"}
    with _engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET imported_author_name = 'Alice', imported_created_at = :t, "
                "imported_original_id = 'orig-1' WHERE artifact_id = :id"
            ),
            {"t": stamp, "id": aid},
        )
        conn.execute(
            sa.text(
                "UPDATE artifact_comment_threads SET imported_author_name = 'Alice', imported_created_at = :t, "
                "imported_original_id = 'orig-1', imported_status_by_name = 'Bob' WHERE id = :id"
            ),
            {"t": stamp, "id": thread["id"]},
        )
        conn.execute(
            sa.text(
                "UPDATE artifact_comment_replies SET imported_author_name = 'Alice', imported_created_at = :t, "
                "imported_original_id = 'orig-1' WHERE id = :id"
            ),
            {"t": stamp, "id": reply["id"]},
        )
        conn.execute(
            sa.text(
                "UPDATE artifact_decisions SET imported_author_name = 'Alice', imported_created_at = :t, "
                "imported_original_id = 'orig-1', imported_recorder_name = 'Carol' WHERE id = :id"
            ),
            {"t": stamp, "id": decision["id"]},
        )
        conn.execute(
            sa.text("UPDATE artifacts SET imported_from = CAST(:f AS jsonb) WHERE id = :id"),
            {"f": '{"export_id": "e1", "source_base_url": "https://src.example.com"}', "id": aid},
        )

    detail = c.get(f"/api/artifacts/{aid}", headers=tok).json()
    assert detail["imported_from"]["export_id"] == "e1"
    version = c.get(f"/api/artifacts/{aid}/versions/1", headers=tok).json()
    assert {k: version[k] for k in imported if k != "imported_created_at"} == {
        k: v for k, v in imported.items() if k != "imported_created_at"
    }
    assert version["imported_created_at"].startswith("2026-10-03T09:30:00")
    threads = c.get(f"/api/artifacts/{aid}/comments", headers=tok).json()["data"]
    assert threads[0]["imported_author_name"] == "Alice"
    assert threads[0]["imported_status_by_name"] == "Bob"
    assert threads[0]["replies"][0]["imported_author_name"] == "Alice"
    assert threads[0]["replies"][0]["imported_original_id"] == "orig-1"
    decisions = c.get(f"/api/artifacts/{aid}/decisions", headers=tok).json()["data"]
    assert decisions[0]["imported_author_name"] == "Alice"
    assert decisions[0]["imported_recorder_name"] == "Carol"
    assert decisions[0]["imported_created_at"].startswith("2026-10-03T09:30:00")


def test_plain_publish_payload_cannot_set_import_fields(world):
    c, tok = world
    extra = {
        "import_state": "importing",
        "import_digest": "d",
        "imported_from": {"export_id": "x"},
        "imported_author_name": "Mallory",
        "imported_created_at": "2020-01-01T00:00:00Z",
        "imported_original_id": "o",
    }
    r = c.post("/api/artifacts", json={"html": "<h1>Hi</h1>", "title": "Sneaky", **extra}, headers=tok)
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    v = c.post(f"/api/artifacts/{aid}/versions", json={"html": "<h1>2</h1>", "base_version": 1, **extra}, headers=tok)
    assert v.status_code == 201, v.text
    with _engine().connect() as conn:
        art = conn.execute(
            sa.text("SELECT import_state, import_digest, imported_from FROM artifacts WHERE id = :id"), {"id": aid}
        ).one()
        versions = conn.execute(
            sa.text(
                "SELECT imported_author_name, imported_created_at, imported_original_id "
                "FROM artifact_versions WHERE artifact_id = :id"
            ),
            {"id": aid},
        ).all()
    assert tuple(art) == (None, None, None)
    assert len(versions) == 2 and all(tuple(row) == (None, None, None) for row in versions)


def test_digest_is_unique_per_owner_while_importing_and_free_after_failure(world):
    c, tok = world
    first = _publish(c, tok)
    second = _publish(c, tok)
    other_digest = _publish(c, tok)
    _set_state(first["id"], "importing", digest="same")
    with pytest.raises(IntegrityError):
        _set_state(second["id"], "importing", digest="same")
    _set_state(other_digest["id"], "importing", digest="different")
    _set_state(first["id"], "failed", digest="same")
    _set_state(second["id"], "importing", digest="same")
    with _engine().connect() as conn:
        rows = conn.execute(
            sa.text("SELECT id, import_state FROM artifacts WHERE import_digest = 'same' ORDER BY id")
        ).all()
    assert {r[1] for r in rows} == {"failed", "importing"}


def test_import_state_refuses_unknown_values(world):
    c, tok = world
    art = _publish(c, tok)
    with pytest.raises(IntegrityError):
        _set_state(art["id"], "half-done")


def _plant_workflow(artifact_id: str, owner: str = "analyst1") -> None:
    with _engine().begin() as conn:
        conn.execute(
            sa.text("INSERT INTO workflows (artifact_id, owner_user_id) VALUES (:id, :o)"),
            {"id": artifact_id, "o": owner},
        )


def test_workflow_routes_refuse_a_hidden_artifact(world, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_agent_workflows_enabled", lambda: True)
    c, tok = world
    art = _publish(c, tok)
    _plant_workflow(art["id"])
    assert c.get(f"/api/workflows/{art['id']}/deputies", headers=tok).status_code != 404
    _set_state(art["id"], "importing")
    base = f"/api/workflows/{art['id']}"
    assert c.get(f"{base}/readiness?probe=false", headers=tok).status_code == 404
    assert c.get(f"{base}/consents", headers=tok).status_code == 404
    assert c.get(f"{base}/deputies", headers=tok).status_code == 404
    assert c.post(f"{base}/pause", headers=tok).status_code == 404
    assert c.post(f"{base}/resume", headers=tok).status_code == 404
    assert c.delete(f"{base}/activation", headers=tok).status_code == 404
    assert c.post(f"{base}/activation", json={}, headers=tok).status_code == 404
    with _engine().connect() as conn:
        paused = conn.execute(
            sa.text("SELECT paused_at FROM workflows WHERE artifact_id = :id"), {"id": art["id"]}
        ).scalar_one()
    assert paused is None


def test_operator_resolution_refuses_a_hidden_artifact(world):
    from src.workflows import operators
    from src.workflows.errors import WorkflowError

    c, tok = world
    art = _publish(c, tok)
    _plant_workflow(art["id"])
    assert operators.resolve_operator("analyst1", art["id"], "pause").role == "owner"
    _set_state(art["id"], "failed")
    with pytest.raises(WorkflowError):
        operators.resolve_operator("analyst1", art["id"], "pause")


def test_invocation_reconcile_refuses_a_hidden_artifact(world, monkeypatch):
    from src.workflows import reconcile

    c, tok = world
    art = _publish(c, tok)
    _plant_workflow(art["id"])
    _set_state(art["id"], "importing")
    run = {"id": "R", "root_run_id": "R", "artifact_id": art["id"], "initiator_user_id": "analyst1"}
    invocation = {
        "id": "I",
        "root_run_id": "R",
        "run_id": "R",
        "state": "outcome_unknown",
        "consent_id": None,
        "credential_subject_user_id": None,
    }

    class Runs:
        def get(self, run_id):
            return run

    class Dispatch:
        def get_invocation(self, invocation_id):
            return invocation

        def latest_receipt(self, invocation_id):
            raise AssertionError("a hidden workflow must not be reconciled")

    monkeypatch.setattr("src.repositories.workflow_runs_repo", lambda: Runs())
    monkeypatch.setattr("src.repositories.workflow_dispatch_repo", lambda: Dispatch())
    with pytest.raises(reconcile.ReconcileRefused) as refused:
        reconcile.reconcile_invocation(user_id="analyst1", run_id="R", invocation_id="I", outcome="not_sent", note=None)
    assert (refused.value.status, refused.value.code) == (404, "invocation_not_found")


def test_summarize_job_skips_a_hidden_artifact(world, monkeypatch):
    from src.artifacts import summaries

    c, tok = world
    art = _publish(c, tok)
    with _engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifact_versions SET summary = NULL WHERE artifact_id = :id"), {"id": art["id"]})
    _set_state(art["id"], "importing")
    monkeypatch.setattr(
        "app.instance_config.artifacts_config", lambda: {"enabled": True, "summaries_llm_enabled": True}
    )

    def refuse():
        raise AssertionError("the model must not see a hidden artifact")

    monkeypatch.setattr(summaries, "_extractor", refuse)
    result = summaries.run_summarize_job({"artifact_id": art["id"], "number": 1})
    assert result["status"] == "skipped"
    with _engine().connect() as conn:
        summary = conn.execute(
            sa.text("SELECT summary FROM artifact_versions WHERE artifact_id = :id"), {"id": art["id"]}
        ).scalar_one()
    assert summary is None


def test_code_review_job_skips_a_hidden_artifact(world):
    from src.artifacts import code_review

    c, tok = world
    art = _publish(c, tok)
    with _engine().begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET code_review_state = 'pending', code_review_run = 'R1' "
                "WHERE artifact_id = :id"
            ),
            {"id": art["id"]},
        )
    _set_state(art["id"], "importing")
    result = code_review.run_code_review_job({"artifact_id": art["id"], "number": 1, "run": "R1"})
    assert result["status"] == "skipped"
    with _engine().connect() as conn:
        state = conn.execute(
            sa.text("SELECT code_review_state FROM artifact_versions WHERE artifact_id = :id"), {"id": art["id"]}
        ).scalar_one()
    assert state == "pending"


def test_explicit_version_read_refuses_a_hidden_artifact(world):
    from src.artifacts.errors import NotFound
    from src.artifacts.service import service

    c, tok = world
    art = _publish(c, tok)
    assert service()._require_version(art["id"], 1)["number"] == 1
    _set_state(art["id"], "importing")
    with pytest.raises(NotFound):
        service()._require_version(art["id"], 1)


def _store_blob(artifact_id: str, key: str) -> None:
    with _engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET imported_queries_key = :k WHERE artifact_id = :id"),
            {"k": key, "id": artifact_id},
        )


def test_imported_queries_blob_is_kept_by_gc_and_purged_with_the_artifact(world, _artifacts_env):
    from src.artifacts.gc import reconcile
    from src.repositories import artifacts_repo

    c, tok = world
    art = _publish(c, tok)
    key = f"artifacts/{art['id']}/v1/imported-queries.json"
    _artifacts_env.put_bytes(key, b"{}", "x")
    _store_blob(art["id"], key)
    assert key in artifacts_repo().all_referenced_keys()
    reconcile(repo=artifacts_repo(), store=_artifacts_env, grace_seconds=0)
    assert key in _artifacts_env.objects
    assert key in artifacts_repo().delete(art["id"])


def test_deleting_a_version_queues_its_imported_queries_blob(world):
    from src.repositories import artifacts_repo

    c, tok = world
    art = _publish(c, tok)
    published = c.post(
        f"/api/artifacts/{art['id']}/versions", json={"html": "<h1>2</h1>", "base_version": 1}, headers=tok
    )
    assert published.status_code == 201, published.text
    key = f"artifacts/{art['id']}/v1/imported-queries.json"
    _store_blob(art["id"], key)
    assert c.delete(f"/api/artifacts/{art['id']}/versions/1", headers=tok).status_code in (200, 204)
    assert key in {row["object_key"] for row in artifacts_repo().pending_blob_deletions()}


def test_gc_never_touches_an_artifact_that_carries_an_import_operation(world, _artifacts_env):
    from datetime import UTC, datetime, timedelta

    from src.artifacts.gc import reconcile
    from src.repositories import artifacts_repo

    c, tok = world
    live = _publish(c, tok)
    expired = _publish(c, tok)
    failed = _publish(c, tok)
    plain = _publish(c, tok)
    keys = {}
    for art, state, lease in (
        (live, "importing", timedelta(minutes=10)),
        (expired, "importing", timedelta(minutes=-10)),
        (failed, "failed", timedelta(minutes=-10)),
        (plain, None, timedelta(minutes=-10)),
    ):
        key = f"artifacts/{art['id']}/import/upload.zip"
        keys[art["id"]] = key
        _artifacts_env.put_bytes(key, b"zip", "x")
        _set_state(art["id"], state)
        with _engine().begin() as conn:
            conn.execute(
                sa.text("UPDATE artifacts SET import_lease_until = :t WHERE id = :id"),
                {"t": datetime.now(UTC) + lease, "id": art["id"]},
            )
    reconcile(repo=artifacts_repo(), store=_artifacts_env, grace_seconds=0)
    for art in (live, expired, failed):
        assert keys[art["id"]] in _artifacts_env.objects
    assert keys[plain["id"]] not in _artifacts_env.objects


def test_hidden_notifications_are_left_out_of_the_inbox(world):
    from src.repositories import notifications_inbox_repo

    c, tok = world
    art = _publish(c, tok)
    other = _publish(c, tok)
    with _engine().begin() as conn:
        for aid in (art["id"], other["id"]):
            conn.execute(
                sa.text(
                    "INSERT INTO notifications (id, user_id, kind, title, target_type, target_id, event_key) "
                    "VALUES (:n, 'analyst1', 'artifact_comment', 't', 'artifact', :a, :n)"
                ),
                {"n": f"n-{aid}", "a": aid},
            )
    inbox = notifications_inbox_repo()
    assert {r["target_id"] for r in inbox.list_for_user("analyst1")} == {art["id"], other["id"]}
    assert inbox.unread_count("analyst1") == 2
    _set_state(art["id"], "importing")
    assert {r["target_id"] for r in inbox.list_for_user("analyst1")} == {other["id"]}
    assert inbox.unread_count("analyst1") == 1


def test_related_link_to_a_hidden_artifact_cannot_be_removed(world):
    from src.repositories import artifacts_repo

    c, tok = world
    visible = _publish(c, tok)
    hidden = _publish(c, tok)
    assert artifacts_repo().add_related_link(visible["id"], hidden["id"], "analyst1")
    _set_state(hidden["id"], "importing")
    r = c.delete(f"/api/artifacts/{visible['id']}/related/{hidden['id']}", headers=tok)
    assert r.status_code == 404
    with _engine().connect() as conn:
        left = conn.execute(sa.text("SELECT COUNT(*) FROM artifact_links WHERE kind = 'related'")).scalar_one()
    assert left == 1


def test_reserved_expiry_spares_every_artifact_with_an_import_operation(world):
    from datetime import UTC, datetime, timedelta

    from src.repositories import artifacts_repo

    c, tok = world
    art = _publish(c, tok)
    with _engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_versions (artifact_id, number, state, title, source_type, html_key, "
                "reserved_at) VALUES (:id, 2, 'reserved', 't', 'html', :k, now() - interval '2 days')"
            ),
            {"id": art["id"], "k": f"artifacts/{art['id']}/v2/index.html"},
        )
        conn.execute(
            sa.text("INSERT INTO artifact_pages (id, artifact_id, title, position) VALUES ('pg1', :id, 'p', 0)"),
            {"id": art["id"]},
        )
        conn.execute(sa.text("UPDATE artifact_pages SET created_at = now() - interval '2 days' WHERE id = 'pg1'"))
    cutoff = datetime.now(UTC) - timedelta(hours=1)
    for state, lease in (("importing", timedelta(minutes=-1)), ("importing", timedelta(minutes=10)), ("failed", None)):
        _set_state(art["id"], state)
        with _engine().begin() as conn:
            conn.execute(
                sa.text("UPDATE artifacts SET import_lease_until = :t WHERE id = :id"),
                {"t": datetime.now(UTC) + lease if lease else None, "id": art["id"]},
            )
        assert artifacts_repo().claim_expired_reserved(cutoff) == []
    with _engine().connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM artifact_pages WHERE id = 'pg1'")).scalar_one() == 1
    _set_state(art["id"], None)
    assert [row["number"] for row in artifacts_repo().claim_expired_reserved(cutoff)] == [2]


def test_operation_row_cannot_grant_a_level(world):
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo

    c, tok = world
    art = _publish(c, tok)
    _set_state(art["id"], "importing")
    repo = artifacts_repo()
    with repo.engine.connect() as conn:
        row = repo.get_in(conn, art["id"], include_import=True)
        assert repo.get_in(conn, art["id"]) is None
    assert row is not None and row["import_state"] == "importing"
    assert effective_level({"id": "analyst1", "is_admin": False}, row) is None
    assert effective_level({"id": "admin1", "is_admin": True}, row) is None


def test_operation_is_readable_by_its_owner_after_completion(world):
    from src.repositories import artifacts_repo

    c, tok = world
    art = _publish(c, tok)
    repo = artifacts_repo()
    with _engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET imported_from = CAST(:f AS jsonb) WHERE id = :id"),
            {"f": '{"export_id": "e1"}', "id": art["id"]},
        )
    done = repo.get_import_operation(art["id"], "analyst1")
    assert done is not None and done["import_state"] is None and done["imported_from"]["export_id"] == "e1"
    assert repo.get_import_operation(art["id"], "someone-else") is None
    assert c.get(f"/api/artifacts/{art['id']}", headers=tok).status_code == 200


def test_reader_host_payloads_carry_the_provenance(world):
    c, tok = world
    art = _publish(c, tok)
    thread = c.post(
        f"/api/artifacts/{art['id']}/comments", json={"body": "Looks right", "title": "T"}, headers=tok
    ).json()
    reply = c.post(
        f"/api/artifacts/{art['id']}/comments/{thread['id']}/replies", json={"body": "Agreed"}, headers=tok
    ).json()
    with _engine().begin() as conn:
        for table, row_id in (
            ("artifact_comment_threads", thread["id"]),
            ("artifact_comment_replies", reply["id"]),
        ):
            conn.execute(sa.text(f"UPDATE {table} SET imported_author_name = 'Alice' WHERE id = :id"), {"id": row_id})
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET imported_author_name = 'Alice', "
                "imported_created_at = '2026-10-03T09:30:00+00:00' WHERE artifact_id = :id"
            ),
            {"id": art["id"]},
        )
    rc = _reader(c)
    comments = rc.get(f"/p/{art['share_id']}/comments")
    assert comments.status_code == 200, comments.text
    thread_row = comments.json()["threads"][0]
    assert thread_row["imported_author_name"] == "Alice"
    assert thread_row["replies"][0]["imported_author_name"] == "Alice"
    versions = rc.get(f"/p/{art['share_id']}/versions")
    assert versions.status_code == 200, versions.text
    version_row = versions.json()["versions"][0]
    assert version_row["imported_author_name"] == "Alice"
    assert version_row["imported_created_at"].startswith("2026-10-03T09:30:00")
    page = rc.get(f"/p/{art['share_id']}/versions?format=html")
    assert page.status_code == 200, page.text
    assert "Originally Alice" in page.text


def test_workflow_routes_answer_alike_for_unknown_and_inaccessible_artifacts(world, seeded_app_both, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_agent_workflows_enabled", lambda: True)
    c, tok = world
    admin = _auth(seeded_app_both["admin_token"])
    secret = _publish(c, admin, title="Admin only")
    with_workflow = _publish(c, admin, title="Admin workflow")
    _plant_workflow(with_workflow["id"], owner="admin1")
    assert c.get(f"/api/artifacts/{secret['id']}", headers=tok).status_code == 404
    calls = (
        ("get", "/readiness?probe=false"),
        ("get", "/consents"),
        ("get", "/deputies"),
        ("post", "/pause"),
        ("post", "/resume"),
        ("delete", "/activation"),
    )
    for method, suffix in calls:
        unknown = getattr(c, method)(f"/api/workflows/no-such-artifact{suffix}", headers=tok)
        for target in (secret, with_workflow):
            existing = getattr(c, method)(f"/api/workflows/{target['id']}{suffix}", headers=tok)
            assert (existing.status_code, existing.json()) == (unknown.status_code, unknown.json()), suffix


def test_a_person_without_artifact_access_still_reaches_the_consent_routes(world, seeded_app_both, monkeypatch):
    monkeypatch.setattr("app.instance_config.get_agent_workflows_enabled", lambda: True)
    c, tok = world
    admin = _auth(seeded_app_both["admin_token"])
    private = _publish(c, admin, title="Private workflow")
    _plant_workflow(private["id"], owner="admin1")
    assert c.get(f"/api/artifacts/{private['id']}", headers=tok).status_code == 404
    unknown = c.post(
        "/api/workflows/no-such-artifact/consents", json={"connection": "x", "operations": ["read"]}, headers=tok
    )
    granted = c.post(
        f"/api/workflows/{private['id']}/consents", json={"connection": "x", "operations": ["read"]}, headers=tok
    )
    assert unknown.json()["detail"]["error"] == "not_a_workflow"
    assert granted.json()["detail"]["error"] != "not_a_workflow"
    monkeypatch.setattr("app.instance_config.get_agent_workflows_enabled", lambda: False)
    withdrawn = c.delete(f"/api/workflows/{private['id']}/consents/c-1", headers=tok)
    gone = c.delete("/api/workflows/no-such-artifact/consents/c-1", headers=tok)
    assert gone.json()["detail"]["error"] == "not_a_workflow"
    assert withdrawn.json()["detail"]["error"] != "not_a_workflow"
