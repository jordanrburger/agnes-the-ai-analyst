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
    r = c.post(
        "/api/artifacts",
        json={
            "html": "<h1>Hi</h1>",
            "title": "Sneaky",
            "import_state": "importing",
            "imported_from": {"export_id": "x"},
            "imported_author_name": "Mallory",
        },
        headers=tok,
    )
    assert r.status_code in (201, 422), r.text
    if r.status_code == 201:
        got = c.get(f"/api/artifacts/{r.json()['id']}", headers=tok)
        assert got.status_code == 200
        assert got.json()["imported_from"] is None
        with _engine().connect() as conn:
            state = conn.execute(
                sa.text("SELECT import_state FROM artifacts WHERE id = :id"), {"id": r.json()["id"]}
            ).scalar_one()
        assert state is None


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
