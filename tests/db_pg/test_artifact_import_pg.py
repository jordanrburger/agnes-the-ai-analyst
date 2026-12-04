from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.artifacts.builder import BuiltDocument
from src.artifacts.import_context import ImportAborted, ImportedVersion
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def fake_store(monkeypatch) -> FakeObjectStore:
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    return store


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch, fake_store):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")


def _knowledge(monkeypatch, on: bool = True) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: on if name == "artifact_knowledge_spaces" else True if name == "artifact_viewer" else real(name),
    )


def _sql(sql: str, **params) -> list[dict]:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        result = conn.execute(sa.text(sql), params)
        return [dict(r) for r in result.mappings()] if result.returns_rows else []


def _one(sql: str, **params):
    rows = _sql(sql, **params)
    return next(iter(rows[0].values())) if rows else None


def _service():
    from src.artifacts.service import service

    return service()


def _run(artifact_id: str) -> dict:
    from src.artifacts.transfer_import import run_import

    return run_import(artifact_id)


def _post(c, headers: dict, data: bytes, **params):
    return c.post(
        "/api/artifacts/imports", content=data, headers={**headers, "Content-Type": "application/zip"}, params=params
    )


def _import_now(c, headers: dict, data: bytes, **params) -> str:
    accepted = _post(c, headers, data, **params)
    assert accepted.status_code == 202, accepted.text
    artifact_id = accepted.json()["artifact_id"]
    assert _run(artifact_id)["status"] == "complete"
    return artifact_id


def _export(c, headers: dict, artifact_id: str) -> bytes:
    response = c.get(f"/api/artifacts/{artifact_id}/archive", headers=headers)
    assert response.status_code == 200, response.text
    return response.content


def _ref(path: str, payload: bytes) -> dict:
    return {"path": path, "sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}


def _home(manifest: dict) -> list[dict]:
    return [r for r in manifest["revisions"] if r["page_id"] == "home"]


def _rewrite(data: bytes, edit: Callable[[dict, dict], None]) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    files = {info.filename: source.read(info.filename) for info in source.infolist()}
    manifest = json.loads(files.pop(".agnes/manifest.json"))
    edit(files, manifest)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr(".agnes/manifest.json", json.dumps(manifest))
        for name, payload in files.items():
            target.writestr(name, payload)
    return out.getvalue()


def _commented(data: bytes) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            target.writestr(info, source.read(info.filename))
        target.comment = b"another copy"
    return out.getvalue()


def _make_source(c, tok) -> dict:
    created = c.post("/api/artifacts", json={"markdown": "# Plan\n\nBody *one*.", "title": "Plan"}, headers=tok)
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    v2 = c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# Plan\n\ntwo", "base_version": 1}, headers=tok)
    assert v2.status_code == 201, v2.text
    v3 = c.post(
        f"/api/artifacts/{aid}/versions",
        json={
            "html": "<h1>Plan</h1><p>three</p>",
            "markdown_source": "# Plan\n\nthree",
            "base_version": 1,
            "require_head": False,
            "note": "branch",
            "summary": "Third take.",
            "keywords": ["plan"],
        },
        headers=tok,
    )
    assert v3.status_code == 201, v3.text
    v4 = c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# Plan\n\nfour", "base_version": 3}, headers=tok)
    assert v4.status_code == 201, v4.text
    assert c.delete(f"/api/artifacts/{aid}/versions/2", headers=tok).status_code == 204
    pinned = c.put(f"/api/artifacts/{aid}/head", json={"mode": "pinned", "number": 3}, headers=tok)
    assert pinned.status_code == 200, pinned.text
    t1 = c.post(f"/api/artifacts/{aid}/comments", json={"body": "Open remark", "version": 3}, headers=tok).json()
    t2 = c.post(f"/api/artifacts/{aid}/comments", json={"body": "Fixed remark", "version": 4}, headers=tok).json()
    t3 = c.post(f"/api/artifacts/{aid}/comments", json={"body": "Odd remark", "version": 1}, headers=tok).json()
    assert (
        c.patch(
            f"/api/artifacts/{aid}/comments/{t2['id']}",
            json={"status": "addressed", "addressed_in_version": 4},
            headers=tok,
        ).status_code
        == 200
    )
    assert (
        c.patch(
            f"/api/artifacts/{aid}/comments/{t3['id']}",
            json={"status": "dismissed", "note": "not needed"},
            headers=tok,
        ).status_code
        == 200
    )
    assert (
        c.post(f"/api/artifacts/{aid}/comments/{t1['id']}/replies", json={"body": "Agreed"}, headers=tok).status_code
        == 201
    )
    from src.repositories import artifact_comments_repo

    form = artifact_comments_repo().create_thread(
        artifact_id=aid, version_number=3, selector=None, body="form answer", author_user_id="analyst1", origin="form"
    )
    d1 = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={
            "title": "Go",
            "outcome": "accepted",
            "decided_by_name": "CEO",
            "version_number": 3,
            "source_thread_ids": [t1["id"]],
        },
        headers=tok,
    )
    assert d1.status_code == 201, d1.text
    d2 = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={"title": "Go again", "outcome": "accepted", "supersedes_id": d1.json()["id"]},
        headers=tok,
    )
    assert d2.status_code == 201, d2.text
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Appendix", "markdown": "# Appx"}, headers=tok).json()
    assert (
        c.post(
            f"/api/artifacts/{aid}/pages/{page['id']}/versions",
            json={"markdown": "# Appx two", "base_version": 1},
            headers=tok,
        ).status_code
        == 201
    )
    old = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Old", "markdown": "# Old"}, headers=tok).json()
    assert c.delete(f"/api/artifacts/{aid}/pages/{old['id']}", headers=tok).status_code == 204
    settings = c.patch(
        f"/api/artifacts/{aid}",
        json={"comments_open": False, "reader_menu_hidden": ["copy_link"], "status": "final", "open_as": "full_page"},
        headers=tok,
    )
    assert settings.status_code == 200, settings.text
    _sql("UPDATE artifacts SET live_cursors = false WHERE id = :id", id=aid)
    return {
        "id": aid,
        "threads": {"open": t1["id"], "addressed": t2["id"], "dismissed": t3["id"], "form": form["id"]},
        "decisions": {"first": d1.json()["id"], "second": d2.json()["id"]},
        "page": page["id"],
        "trashed_page": old["id"],
    }


def test_round_trip_keeps_bytes_version_numbers_head_statuses_and_original_names(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    source = _make_source(c, owner)
    archive = _export(c, owner, source["id"])

    accepted = _post(c, importer, archive)
    assert accepted.status_code == 202 and accepted.json()["import_state"] == "importing"
    new = accepted.json()["artifact_id"]
    assert new != source["id"]
    assert c.get(f"/api/artifacts/{new}", headers=importer).status_code == 404
    assert _run(new)["status"] == "complete"

    status = c.get(f"/api/artifacts/imports/{new}", headers=importer).json()
    assert status["import_state"] == "complete" and status["report"]["counts"]["versions"] == 3
    assert c.get(f"/api/artifacts/{new}", headers=importer).status_code == 200
    art = _sql("SELECT * FROM artifacts WHERE id = :id", id=new)[0]
    assert (art["head_mode"], art["head_version"], art["status"], art["comments_open"]) == ("pinned", 3, "final", False)
    assert art["reader_menu_hidden"] == ["copy_link"] and art["title"] == "Plan" and art["owner_user_id"] == "admin1"
    assert art["live_cursors"] is False
    assert art["open_as"] == "full_page"

    old = {r["number"]: r for r in _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id", id=source["id"])}
    now = {r["number"]: r for r in _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id", id=new)}
    assert sorted(old) == sorted(now) == [1, 3, 4]
    for before, after in {1: 1, 3: 3, 4: 4}.items():
        assert now[after]["html_sha256"] == old[before]["html_sha256"]
        assert fake_store.objects[now[after]["html_key"]] == fake_store.objects[old[before]["html_key"]]
        assert now[after]["source_type"] == old[before]["source_type"]
        assert now[after]["state"] == "live" and now[after]["author_user_id"] == "admin1"
        assert now[after]["imported_author_name"] == "Analyst" and now[after]["imported_original_id"] == str(before)
    assert (now[1]["base_version"], now[3]["base_version"], now[4]["base_version"]) == (None, 1, 3)
    assert now[3]["note"] == "branch" and now[3]["summary"] == "Third take."
    assert _one("SELECT next_version FROM artifacts WHERE id = :id", id=new) == 5

    threads = {
        r["imported_original_id"]: r
        for r in _sql("SELECT * FROM artifact_comment_threads WHERE artifact_id = :id", id=new)
    }
    ids = source["threads"]
    assert (threads[ids["open"]]["status"], threads[ids["open"]]["version_number"]) == ("open", 3)
    assert (threads[ids["addressed"]]["status"], threads[ids["addressed"]]["addressed_in_version"]) == ("addressed", 4)
    assert (threads[ids["dismissed"]]["status"], threads[ids["dismissed"]]["status_note"]) == (
        "dismissed",
        "not needed",
    )
    assert threads[ids["form"]]["origin"] == "form" and threads[ids["dismissed"]]["version_number"] == 1
    assert all(t["imported_author_name"] == "Analyst" and t["author_user_id"] == "admin1" for t in threads.values())
    replies = _sql(
        "SELECT r.* FROM artifact_comment_replies r JOIN artifact_comment_threads t ON t.id = r.thread_id "
        "WHERE t.artifact_id = :id",
        id=new,
    )
    assert [(r["body"], r["imported_author_name"]) for r in replies] == [("Agreed", "Analyst")]

    decisions = {
        r["imported_original_id"]: r for r in _sql("SELECT * FROM artifact_decisions WHERE artifact_id = :id", id=new)
    }
    first, second = decisions[source["decisions"]["first"]], decisions[source["decisions"]["second"]]
    assert second["supersedes_id"] == first["id"] and first["version_number"] == 3
    assert first["source_thread_ids"] == [threads[ids["open"]]["id"]]
    assert first["decided_by_name"] == "CEO" and first["recorded_by"] == "admin1"
    assert first["imported_recorder_name"] == "Analyst"

    pages = {
        r["title"]: r for r in _sql("SELECT * FROM artifact_pages WHERE artifact_id = :id AND kind = 'page'", id=new)
    }
    assert set(pages) == {"Appendix", "Old"} and pages["Appendix"]["id"] != source["page"]
    assert pages["Appendix"]["head_version"] == 2 and pages["Appendix"]["trashed_at"] is None
    assert pages["Old"]["trashed_at"] is not None
    assert _one("SELECT count(*) FROM artifact_page_versions WHERE page_id = :p", p=pages["Appendix"]["id"]) == 2
    assert _one("SELECT import_state FROM artifacts WHERE id = :id", id=new) is None
    assert _one("SELECT data_mode FROM artifacts WHERE id = :id", id=new) == "none"


def test_a_second_hop_keeps_the_original_author(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    analyst, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    source = _make_source(c, analyst)
    first = _import_now(c, admin, _export(c, analyst, source["id"]))
    second_archive = _export(c, admin, first)
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(second_archive)).read(".agnes/manifest.json"))
    assert manifest["artifact"]["imported_from"]["artifact_id"] == source["id"]
    assert {v["author_name"] for v in _home(manifest)} == {"Analyst"}
    assert all(v["provenance"]["author_name"] == "Analyst" for v in _home(manifest))
    assert {cm["author_name"] for cm in manifest["comments"]} == {"Analyst"}

    third = _import_now(c, analyst, second_archive)
    rows = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id", id=third)
    assert rows and {r["imported_author_name"] for r in rows} == {"Analyst"}
    assert {r["author_user_id"] for r in rows} == {"analyst1"}
    assert _one("SELECT imported_from ->> 'artifact_id' FROM artifacts WHERE id = :id", id=third) == source["id"]
    assert {r["imported_original_id"] for r in rows} == {"1", "3", "4"}


def test_a_failure_mid_replay_hides_the_artifact_and_the_sweep_purges_rows_and_blobs(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.gc import drain_blob_deletions
    from src.artifacts.transfer_import import sweep_imports

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, _make_source(c, tok)["id"])
    new = _post(c, tok, archive).json()["artifact_id"]
    real_put = fake_store.put_bytes

    def failing_put(key, data, md5):
        if key.startswith(f"artifacts/{new}/v3/"):
            raise RuntimeError("store down")
        real_put(key, data, md5)

    monkeypatch.setattr(fake_store, "put_bytes", failing_put)
    assert _run(new)["status"] == "failed"
    monkeypatch.setattr(fake_store, "put_bytes", real_put)

    status = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()
    assert status["import_state"] == "failed" and "nothing was published" in status["error"]
    assert c.get(f"/api/artifacts/{new}", headers=tok).status_code == 404
    assert new not in c.get("/api/artifacts", headers=tok).text
    assert any(k.startswith(f"artifacts/{new}/") for k in fake_store.objects)

    svc = _service()
    assert sweep_imports(svc, failed_grace_seconds=3600)["imports_purged"] == 0
    assert sweep_imports(svc, failed_grace_seconds=0)["imports_purged"] == 1
    assert _one("SELECT count(*) FROM artifacts WHERE id = :id", id=new) == 0
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :id", id=new) == 0
    drain_blob_deletions(repo=svc.repo, store=fake_store, limit=1000)
    assert not [k for k in fake_store.objects if k.startswith(f"artifacts/{new}/")]


def test_retrying_the_same_file_returns_the_same_artifact_without_a_duplicate(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"])
    first = _post(c, tok, archive)
    lost = _post(c, tok, archive)
    assert first.status_code == lost.status_code == 202
    assert first.json()["artifact_id"] == lost.json()["artifact_id"]
    assert _run(first.json()["artifact_id"])["status"] == "complete"
    done = _post(c, tok, archive)
    assert done.status_code == 200 and done.json() == {
        "artifact_id": first.json()["artifact_id"],
        "import_state": "complete",
    }
    assert _one("SELECT count(*) FROM artifacts WHERE imported_from IS NOT NULL") == 1


def test_concurrent_identical_imports_converge_on_one_artifact(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from fastapi.testclient import TestClient

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"])
    clients = [c, TestClient(c.app)]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda client: _post(client, tok, archive), clients))
    assert [r.status_code for r in results] == [202, 202]
    assert len({r.json()["artifact_id"] for r in results}) == 1
    assert _one("SELECT count(*) FROM artifacts WHERE imported_from IS NOT NULL") == 1


def test_the_same_export_id_with_other_bytes_conflicts_unless_it_is_a_keyed_copy(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"])
    original = _import_now(c, tok, archive)
    variant = _commented(archive)

    conflict = _post(c, tok, variant)
    assert conflict.status_code == 409 and conflict.json()["detail"]["error"] == "import_conflict"
    assert conflict.json()["detail"]["artifact_id"] == original

    unkeyed = _post(c, tok, variant, as_copy="true")
    assert unkeyed.status_code == 400
    keyed = {**tok, "Idempotency-Key": "copy-1"}
    first = _post(c, keyed, variant, as_copy="true")
    assert first.status_code == 202 and first.json()["artifact_id"] != original
    retry = _post(c, keyed, variant, as_copy="true")
    assert retry.json()["artifact_id"] == first.json()["artifact_id"]
    assert _run(first.json()["artifact_id"])["status"] == "complete"
    other = _post(c, {**tok, "Idempotency-Key": "copy-2"}, variant, as_copy="true")
    assert other.status_code == 202 and other.json()["artifact_id"] not in (original, first.json()["artifact_id"])


def test_a_person_runs_one_import_at_a_time(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    one = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"])
    two = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# Two"}, headers=tok).json()["id"])
    running = _post(c, tok, one)
    assert running.status_code == 202
    blocked = _post(c, tok, two)
    assert blocked.status_code == 429 and blocked.json()["detail"]["error"] == "import_in_progress"
    assert _run(running.json()["artifact_id"])["status"] == "complete"
    assert _post(c, tok, two).status_code == 202


def test_a_caller_may_raise_the_per_person_limit_but_never_the_instance_cap(
    state_backend, seeded_app_both, monkeypatch
):
    from app import instance_config
    from src.artifacts.transfer_import import ImportBusy

    _pg(state_backend)
    _knowledge(monkeypatch)
    real = instance_config.artifacts_limits
    monkeypatch.setattr(instance_config, "artifacts_limits", lambda: {**real(), "max_concurrent_imports": 2})
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    one, two, three = (_plain_archive(c, tok, f"# {title}") for title in ("One", "Two", "Three"))
    _accept_without_upload(one)
    with pytest.raises(ImportBusy) as refused:
        _accept_without_upload(two)
    assert refused.value.code == "import_in_progress"
    _accept_without_upload(two, owner_limit=2)
    with pytest.raises(ImportBusy) as capped:
        _accept_without_upload(three, owner_limit=3)
    assert capped.value.code == "import_capacity"


def test_a_switch_turned_off_before_the_worker_starts_fails_the_import_cleanly(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.transfer_import import sweep_imports

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"])
    new = _post(c, tok, archive).json()["artifact_id"]
    _knowledge(monkeypatch, False)
    assert _run(new) == {"status": "failed", "reason": "switch_off"}
    assert _one("SELECT import_state FROM artifacts WHERE id = :id", id=new) == "failed"
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :id", id=new) == 0
    assert _post(c, tok, archive).status_code == 404
    assert sweep_imports(_service(), failed_grace_seconds=0)["imports_purged"] == 1
    assert _one("SELECT count(*) FROM artifacts WHERE id = :id", id=new) == 0


def test_an_importer_deactivated_mid_import_fails_it_and_the_sweep_purges_it(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.service import ArtifactsService
    from src.artifacts.transfer_import import sweep_imports

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, _make_source(c, tok)["id"])
    new = _post(c, tok, archive).json()["artifact_id"]
    real_cover = ArtifactsService._store_version_cover

    def deactivating(self, *args, **kwargs):
        _sql("UPDATE users SET active = false WHERE id = 'analyst1'")
        return real_cover(self, *args, **kwargs)

    monkeypatch.setattr(ArtifactsService, "_store_version_cover", deactivating)
    result = _run(new)
    assert result["status"] == "failed" and result["reason"] == "owner_inactive"
    row = _sql("SELECT import_state, import_error FROM artifacts WHERE id = :id", id=new)[0]
    assert row["import_state"] == "failed" and "owner inactive" in row["import_error"]
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :id AND state = 'live'", id=new) == 0
    assert sweep_imports(_service(), failed_grace_seconds=0)["imports_purged"] == 1
    assert _one("SELECT count(*) FROM artifacts WHERE id = :id", id=new) == 0


def _pending_import(c, tok) -> str:
    archive = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"])
    return _post(c, tok, archive).json()["artifact_id"]


def test_an_expired_lease_is_taken_over_and_the_old_worker_is_fenced_out(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.transfer_import import _make_context

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    new = _pending_import(c, tok)
    svc = _service()
    row = svc.repo.get_import_row(new)
    assert svc.repo.take_import_lease(new, "worker-1", 300) is not None
    assert svc.repo.take_import_lease(new, "worker-2", 300) is None
    _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :id", id=new)
    assert svc.repo.take_import_lease(new, "worker-2", 300) is not None

    stale = _make_context(svc, row, "worker-1", 5)
    current = _make_context(svc, row, "worker-2", 5)
    with svc.repo.engine.begin() as conn, pytest.raises(ImportAborted) as lost:
        stale.fence(conn)
    assert lost.value.reason == "lease_lost"
    with svc.repo.engine.begin() as conn:
        current.fence(conn)
    with pytest.raises(ImportAborted):
        svc._write_version(
            artifact_id=new,
            actor={"id": "analyst1"},
            built=(BuiltDocument(html="<p>x</p>", title="x", source_type="html"), None, None),
            note=None,
            base_version=None,
            design_system_ref=None,
            state="live",
            import_ctx=stale,
            imported=ImportedVersion(
                original_number=1,
                original_id="1",
                html_sha256=hashlib.sha256(b"<p>x</p>").hexdigest(),
                author_name=None,
                created_at=None,
            ),
        )
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :id", id=new) == 0


def test_the_sweep_never_purges_an_import_whose_worker_renewed_its_lease(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.transfer_import import purge_import, sweep_imports

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    new = _pending_import(c, tok)
    svc = _service()
    assert sweep_imports(svc)["imports_purged"] == 0
    _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :id", id=new)
    cutoff = datetime.now(UTC)
    assert svc.repo.list_import_recovery(cutoff, cutoff) == [new]
    assert svc.repo.take_import_lease(new, "worker-3", 300) is not None
    assert purge_import(svc, new, now=cutoff, failed_before=cutoff) is False
    assert _one("SELECT count(*) FROM artifacts WHERE id = :id", id=new) == 1
    _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :id", id=new)
    assert sweep_imports(svc)["imports_purged"] == 1


def test_replay_creates_no_follows_events_jobs_or_counters_and_one_audit_row(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    archive = _export(c, owner, _make_source(c, owner)["id"])
    new = _import_now(c, importer, archive)

    assert _one("SELECT count(*) FROM artifact_events WHERE artifact_id = :id", id=new) == 0
    assert _one("SELECT count(*) FROM artifact_follows WHERE artifact_id = :id", id=new) == 0
    assert _one("SELECT count(*) FROM artifact_counters WHERE key LIKE :k", k=f"{new}:%") == 0
    assert (
        _one(
            "SELECT count(*) FROM artifact_comment_mentions m JOIN artifact_comment_threads t ON t.id = m.thread_id "
            "WHERE t.artifact_id = :id",
            id=new,
        )
        == 0
    )
    queued = {r["kind"] for r in _sql("SELECT kind FROM jobs WHERE payload_json::text LIKE :p", p=f"%{new}%")}
    assert queued <= {"artifacts-import", "artifacts-import-finalize", "artifacts-index", "artifacts-code-review"}
    actions = [r["action"] for r in _sql("SELECT action FROM audit_log WHERE resource = :id", id=new)]
    assert actions == ["artifact.imported"]


def test_queries_with_approval_pins_stay_inert_and_are_reported(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# Data"}, headers=tok).json()["id"])
    queries = json.dumps(
        {
            "schema": 1,
            "queries": [
                {"name": "revenue", "sql": "SELECT 1", "metric": "m1", "approval_id": "ap1", "definition_hash": "h"}
            ],
        }
    ).encode()

    def attach(files, manifest):
        files[".agnes/history/home/v000001/queries.json"] = queries
        manifest["revisions"][0]["files"]["queries"] = _ref(".agnes/history/home/v000001/queries.json", queries)

    new = _import_now(c, tok, _rewrite(archive, attach))
    version = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id AND number = 1", id=new)[0]
    assert version["queries_key"] is None and version["queries_hash"] is None
    assert fake_store.objects[version["imported_queries_key"]] == queries
    assert _one("SELECT data_mode FROM artifacts WHERE id = :id", id=new) == "none"
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["unresolved_queries"] == [{"version": 1, "original": 1, "queries": ["revenue"]}]


def test_a_system_reference_that_does_not_match_its_digest_is_detached_and_reported(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.content_systems import resolve, starters

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# Doc"}, headers=tok).json()["id"])
    entry = next(
        e
        for e in starters.manifest()["starters"]
        if resolve.resolve(f"agnes/{e['slug']}@{e['latest']}", "analyst1").content_kind == "structure"
    )
    ref = f"agnes/{entry['slug']}@{entry['latest']}"

    def pin(files, manifest):
        manifest["revisions"][0]["content_system_ref"] = ref
        manifest["revisions"][0]["content_system_digest"] = "0" * 64
        manifest["revisions"][0]["design_system_ref"] = "ds_missing@1"

    new = _import_now(c, tok, _rewrite(archive, pin))
    row = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id AND number = 1", id=new)[0]
    assert row["content_system_ref"] is None and row["design_system_ref"] is None
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert {(d["kind"], d["ref"]) for d in report["detached_systems"]} == {
        ("content_system", ref),
        ("design_system", "ds_missing@1"),
    }


def test_a_public_payload_cannot_reach_the_import_context(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    created = c.post(
        "/api/artifacts",
        json={"markdown": "# One", "import_ctx": {"artifact_id": "x"}, "import_state": "importing", "imported": {}},
        headers=tok,
    )
    assert created.status_code in (201, 422), created.text
    if created.status_code == 201:
        aid = created.json()["id"]
        patched = c.patch(f"/api/artifacts/{aid}", json={"import_state": "importing", "title": "T"}, headers=tok)
        assert patched.status_code in (200, 422)
        assert c.get(f"/api/artifacts/{aid}", headers=tok).status_code == 200
        row = _sql("SELECT import_state, imported_from FROM artifacts WHERE id = :id", id=aid)[0]
        assert row["import_state"] is None and row["imported_from"] is None
        version = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id", id=aid)[0]
        assert version["imported_original_id"] is None and version["imported_author_name"] is None
    schema = json.dumps(c.app.openapi())
    assert "ImportContext" not in schema and "import_ctx" not in schema


def test_import_state_can_never_be_set_on_an_existing_artifact(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    visible = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    with pytest.raises(sa.exc.DBAPIError, match="can only be set when an artifact is created"):
        _sql("UPDATE artifacts SET import_state = 'importing' WHERE id = :id", id=visible)
    pending = _pending_import(c, tok)
    _sql("UPDATE artifacts SET import_state = 'failed' WHERE id = :id", id=pending)
    for target in ("importing", "NULL"):
        value = "NULL" if target == "NULL" else f"'{target}'"
        with pytest.raises(sa.exc.DBAPIError, match="can only be purged"):
            _sql(f"UPDATE artifacts SET import_state = {value} WHERE id = :id", id=pending)
    assert c.get(f"/api/artifacts/{visible}", headers=tok).status_code == 200
    assert c.get(f"/api/artifacts/{pending}", headers=tok).status_code == 404


def _traversal(files, manifest):
    files["../escape.txt"] = b"x"


def _undeclared(files, manifest):
    files[".agnes/extra.bin"] = b"x"


def _nul_comment(files, manifest):
    manifest["comments"] = [
        {
            "id": "c1",
            "target": {"page_id": "home", "revision": 1},
            "body": "bad \x00 body",
            "origin": "comment",
            "status": "open",
        }
    ]


def _bomb(files, manifest):
    payload = b"a" * (40 * 1024 * 1024)
    files[".agnes/history/home/v000001/index.html"] = payload
    manifest["revisions"][0]["files"]["html"] = _ref(".agnes/history/home/v000001/index.html", payload)


@pytest.mark.parametrize("edit", [_traversal, _undeclared, _nul_comment, _bomb], ids=lambda f: f.__name__.strip("_"))
def test_a_hostile_archive_is_refused_before_anything_is_written(
    state_backend, seeded_app_both, monkeypatch, fake_store, edit
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"])
    before_rows = _one("SELECT count(*) FROM artifacts")
    before_keys = set(fake_store.objects)
    refused = _post(c, tok, _rewrite(archive, edit))
    assert refused.status_code in (413, 422), refused.text
    assert _one("SELECT count(*) FROM artifacts") == before_rows
    assert set(fake_store.objects) == before_keys
    garbage = _post(c, tok, b"this is not a zip file")
    assert garbage.status_code == 422 and garbage.json()["detail"]["error"] == "archive_invalid"
    assert _one("SELECT count(*) FROM artifacts") == before_rows


def test_the_import_status_belongs_to_the_person_who_started_it(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    analyst, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    new = _pending_import(c, analyst)
    mine = c.get(f"/api/artifacts/imports/{new}", headers=analyst)
    assert mine.status_code == 200 and mine.json()["import_state"] == "importing"
    assert mine.json()["progress"]["versions_total"] == 1
    assert c.get(f"/api/artifacts/imports/{new}", headers=admin).status_code == 404
    _knowledge(monkeypatch, False)
    off = c.get(f"/api/artifacts/imports/{new}", headers=analyst)
    assert off.status_code == 404 and off.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"


def _routed(c, tok, on_status: Callable[[str], None] | None = None):
    def post(path, *, timeout=30.0, params=None, content=None, headers=None, **kwargs):
        body = b"".join(content) if content is not None else b""
        sent = {k: v for k, v in (headers or {}).items() if k.lower() != "content-length"}
        return c.post(path, content=body, params=params, headers={**tok, **sent})

    def get(path, *, timeout=30.0, **kwargs):
        if on_status is not None and "/imports/" in path:
            on_status(path.rsplit("/", 1)[-1])
        return c.get(path, headers=tok, **kwargs)

    return post, get


def test_the_cli_uploads_waits_and_prints_the_report(state_backend, seeded_app_both, monkeypatch, tmp_path):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _make_source(c, tok)
    target = tmp_path / "plan.zip"
    target.write_bytes(_export(c, tok, source["id"]))
    ran: list[str] = []

    def work(artifact_id: str) -> None:
        if artifact_id not in ran:
            ran.append(artifact_id)
            _run(artifact_id)

    post, get = _routed(c, tok, work)
    monkeypatch.setattr(artifact_mod, "api_post", post)
    monkeypatch.setattr(artifact_mod, "api_get", get)
    monkeypatch.setattr(artifact_mod, "_IMPORT_POLL_S", 0.0)

    result = CliRunner().invoke(app, ["artifact", "import", str(target)])
    assert result.exit_code == 0, result.output
    assert "Imported 3 versions, 2 pages, 4 comments (1 replies), 2 decisions" in result.output
    assert "source: server" in result.output and "never matched to accounts" in result.output
    assert len(ran) == 1

    again = CliRunner().invoke(app, ["artifact", "import", str(target), "--json"])
    assert again.exit_code == 0, again.output
    assert json.loads(again.output)["artifact_id"] == ran[0]

    detached = CliRunner().invoke(app, ["artifact", "import", str(target), "--no-wait", "--as-copy"])
    assert detached.exit_code == 0 and "Import importing:" in detached.output


def test_the_cli_reports_a_failed_import_with_a_non_zero_exit(state_backend, seeded_app_both, monkeypatch, tmp_path):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    target = tmp_path / "one.zip"
    target.write_bytes(_export(c, tok, c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]))

    def sabotage(artifact_id: str) -> None:
        _sql(
            "UPDATE artifacts SET import_progress = jsonb_set(import_progress, '{sha256}', '\"bad\"') WHERE id = :id",
            id=artifact_id,
        )
        _run(artifact_id)

    post, get = _routed(c, tok, sabotage)
    monkeypatch.setattr(artifact_mod, "api_post", post)
    monkeypatch.setattr(artifact_mod, "api_get", get)
    monkeypatch.setattr(artifact_mod, "_IMPORT_POLL_S", 0.0)
    result = CliRunner().invoke(app, ["artifact", "import", str(target)])
    assert result.exit_code == 1
    assert "the import failed" in result.output


def test_links_to_the_source_instance_do_not_become_local_edges_and_are_reported(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.links import index_artifact

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    local = c.post("/api/artifacts", json={"markdown": "# Local target"}, headers=tok).json()["id"]
    body = f"# Doc\n\nSee [the other](http://testserver/artifacts/{local}) for details."
    source = c.post("/api/artifacts", json={"markdown": body}, headers=tok).json()["id"]
    svc = _service()
    index_artifact(svc, source)
    edges = "SELECT target_artifact_id FROM artifact_links WHERE source_artifact_id = :id AND kind = 'reference'"
    assert [r["target_artifact_id"] for r in _sql(edges, id=source)] == [local]

    new = _import_now(c, tok, _export(c, tok, source))
    index_artifact(svc, new)
    assert _sql(edges, id=new) == []
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["source_instance_links"] == [f"http://testserver/artifacts/{local}"]


def _plain_archive(c, tok, markdown: str = "# One") -> bytes:
    return _export(c, tok, c.post("/api/artifacts", json={"markdown": markdown}, headers=tok).json()["id"])


def _accept_without_upload(archive: bytes, owner: str = "analyst1", owner_limit: int = 1) -> str:
    from src.artifacts import transfer_import as importer

    spool = importer.UploadSpool(1 << 30)
    spool.write(archive)
    try:
        return importer.accept(
            svc=_service(),
            owner_user_id=owner,
            spool=spool,
            as_copy=False,
            idempotency_key=None,
            owner_limit=owner_limit,
        ).row["id"]
    finally:
        spool.discard()


def test_a_resumed_import_keeps_the_source_number_under_a_fresh_key_and_every_live_blob(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.gc import drain_blob_deletions

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    new = _post(c, tok, archive).json()["artifact_id"]
    svc = _service()
    with svc.repo.engine.begin() as conn:
        crashed = svc.repo.allocate_version_number(conn, new)
        stale_key = f"artifacts/{new}/v{crashed}/index.html"
        svc.repo.reserve_version(
            conn,
            new,
            crashed,
            author_user_id="analyst1",
            author_agent_id=None,
            title="t",
            note=None,
            base_version=None,
            source_type="html",
            html_key=stale_key,
            source_key=None,
            design_system_ref=None,
        )
    fake_store.put_bytes(stale_key, b"half written", "x")

    assert _run(new)["status"] == "complete"
    live = _sql("SELECT number, html_key, html_sha256 FROM artifact_versions WHERE artifact_id = :id", id=new)
    assert [r["number"] for r in live] == [crashed] and stale_key not in {r["html_key"] for r in live}
    drain_blob_deletions(repo=svc.repo, store=fake_store, limit=1000)
    for row in live:
        assert hashlib.sha256(fake_store.objects[row["html_key"]]).hexdigest() == row["html_sha256"]
    assert stale_key not in fake_store.objects


def test_an_import_resumed_from_a_renumbered_start_keeps_renumbering_without_a_collision(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifacts_pg import ArtifactsPgRepository

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    two = c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# Two", "base_version": 1}, headers=tok)
    assert two.status_code == 201, two.text
    assert (
        c.post(f"/api/artifacts/{aid}/comments", json={"body": "On two", "version": 2}, headers=tok).status_code == 201
    )
    new = _post(c, tok, _export(c, tok, aid)).json()["artifact_id"]
    svc = _service()
    with svc.repo.engine.begin() as conn:
        svc.repo.allocate_version_number(conn, new)
    real_write = ArtifactsService._write_version
    real_claim = ArtifactsPgRepository.claim_version_number
    state = {"old_code": True, "writes": 0}

    def old_claim(self, conn, artifact_id, number):
        if state["old_code"]:
            return self.allocate_version_number(conn, artifact_id)
        return real_claim(self, conn, artifact_id, number)

    def crash_after_the_first(self, **kwargs):
        if state["old_code"] and kwargs.get("import_ctx") is not None:
            state["writes"] += 1
            if state["writes"] == 2:
                raise ImportAborted("lease_lost", "lost")
        return real_write(self, **kwargs)

    monkeypatch.setattr(ArtifactsPgRepository, "claim_version_number", old_claim)
    monkeypatch.setattr(ArtifactsService, "_write_version", crash_after_the_first)
    assert _run(new)["status"] == "abandoned"
    assert _one("SELECT import_progress -> 'versions' FROM artifacts WHERE id = :id", id=new) == {"1": 2}
    state["old_code"] = False
    _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :id", id=new)

    assert _run(new)["status"] == "complete"
    rows = _sql(
        "SELECT number, base_version, imported_original_id FROM artifact_versions WHERE artifact_id = :id", id=new
    )
    assert sorted((r["imported_original_id"], r["number"], r["base_version"]) for r in rows) == [
        ("1", 2, None),
        ("2", 3, 2),
    ]
    assert _one("SELECT head_version FROM artifacts WHERE id = :id", id=new) == 3
    assert _one("SELECT version_number FROM artifact_comment_threads WHERE artifact_id = :id", id=new) == 3


def test_a_deleted_last_version_stays_a_gap_in_a_history_and_a_current_scope_import(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    for number in (2, 3, 4):
        body = {"markdown": f"# V{number}", "base_version": number - 1}
        assert c.post(f"/api/artifacts/{aid}/versions", json=body, headers=tok).status_code == 201
    assert c.put(f"/api/artifacts/{aid}/head", json={"mode": "pinned", "number": 2}, headers=tok).status_code == 200
    assert c.delete(f"/api/artifacts/{aid}/versions/4", headers=tok).status_code == 204
    history = _export(c, tok, aid)
    current = c.get(f"/api/artifacts/{aid}/archive", params={"scope": "current"}, headers=tok).content

    for archive, kept in ((history, [1, 2, 3]), (current, [2])):
        new = _import_now(c, tok, archive)
        numbers = [r["number"] for r in _sql("SELECT number FROM artifact_versions WHERE artifact_id = :id", id=new)]
        assert sorted(numbers) == kept
        body = {"markdown": "# Next", "base_version": 2, "require_head": False}
        assert c.post(f"/api/artifacts/{new}/versions", json=body, headers=tok).status_code == 201
        assert _one("SELECT max(number) FROM artifact_versions WHERE artifact_id = :id", id=new) == 5


def test_the_deletion_outbox_never_removes_an_object_a_live_row_references(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.gc import drain_blob_deletions

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Live"}, headers=tok).json()["id"]
    key = _one("SELECT html_key FROM artifact_versions WHERE artifact_id = :id", id=aid)
    svc = _service()
    with svc.repo.engine.begin() as conn:
        svc.repo.enqueue_blob_deletions(conn, aid, [key])
    drain_blob_deletions(repo=svc.repo, store=fake_store, limit=100)
    assert key in fake_store.objects
    assert _one("SELECT done_at IS NOT NULL FROM artifact_blob_deletions WHERE object_key = :k", k=key) is True


def test_a_worker_that_lost_its_lease_deletes_nothing_when_its_upload_fails(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.errors import ArtifactError
    from src.artifacts.transfer_import import _make_context

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    new = _pending_import(c, tok)
    svc = _service()
    row = svc.repo.get_import_row(new)
    assert svc.repo.take_import_lease(new, "w1", 300) is not None
    stale = _make_context(svc, row, "w1", 5)
    real_put = fake_store.put_bytes

    def stalled_then_failing(key, data, md5):
        if key.endswith("/index.html"):
            _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :id", id=new)
            assert svc.repo.take_import_lease(new, "w2", 300) is not None
            raise RuntimeError("late failure")
        real_put(key, data, md5)

    monkeypatch.setattr(fake_store, "put_bytes", stalled_then_failing)
    with pytest.raises(ArtifactError):
        svc._write_version(
            artifact_id=new,
            actor={"id": "analyst1"},
            built=(BuiltDocument(html="<p>x</p>", title="x", source_type="html"), None, None),
            note=None,
            base_version=None,
            design_system_ref=None,
            state="live",
            import_ctx=stale,
            imported=ImportedVersion(
                original_number=1,
                original_id="1",
                html_sha256=hashlib.sha256(b"<p>x</p>").hexdigest(),
                author_name=None,
                created_at=None,
            ),
        )
    assert fake_store.deleted == []
    assert _sql("SELECT state FROM artifact_versions WHERE artifact_id = :id", id=new)[0]["state"] == "reserved"
    assert _one("SELECT count(*) FROM artifact_blob_deletions WHERE artifact_id = :id", id=new) == 0


def test_retrying_the_file_after_a_crash_before_the_upload_stores_it_and_finishes_the_import(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.transfer_import import upload_key

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    new = _accept_without_upload(archive)
    assert upload_key(new) not in fake_store.objects
    retry = _post(c, tok, archive)
    assert retry.status_code == 202 and retry.json()["artifact_id"] == new
    assert upload_key(new) in fake_store.objects
    assert _run(new)["status"] == "complete"


def test_a_reclaimed_job_defers_instead_of_dropping_an_import_another_worker_holds(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app.worker.kinds import _run_artifacts_import
    from app.worker.registry import Deferred

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    new = _pending_import(c, tok)
    assert _service().repo.take_import_lease(new, "other-worker", 300) is not None
    result = _run_artifacts_import({"artifact_id": new})
    assert isinstance(result, Deferred) and result.run_after > datetime.now(UTC)
    assert _one("SELECT import_state FROM artifacts WHERE id = :id", id=new) == "importing"


def test_completion_commits_its_audit_row_and_finalizer_together_and_the_finalizer_is_repeatable(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.transfer_import import run_finalize, upload_key

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    new = _import_now(c, tok, _plain_archive(c, tok))
    audits = "SELECT count(*) FROM audit_log WHERE action = 'artifact.imported' AND resource = :id"
    assert _one(audits, id=new) == 1
    queued = _sql("SELECT kind FROM jobs WHERE payload_json::text LIKE :p", p=f"%{new}%")
    assert "artifacts-import-finalize" in {r["kind"] for r in queued}
    assert upload_key(new) in fake_store.objects
    _sql("DELETE FROM jobs WHERE kind = 'artifacts-index'")
    assert run_finalize(new)["status"] == "finalized"
    assert run_finalize(new)["status"] == "finalized"
    assert upload_key(new) not in fake_store.objects
    assert _one("SELECT count(*) FROM jobs WHERE kind = 'artifacts-index' AND payload_json LIKE :p", p=f"%{new}%") == 1
    assert _one(audits, id=new) == 1


def test_imported_content_links_only_to_this_instances_own_hosts_and_reports_the_rest(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app.auth.public_url import public_base_url
    from src.artifacts.links import index_artifact

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    target = c.post("/api/artifacts", json={"markdown": "# Target"}, headers=tok).json()
    target["share_id"] = c.get(f"/api/artifacts/{target['id']}", headers=tok).json()["share_id"]
    foreign = [
        f"https://reader.source.test/p/{target['share_id']}",
        f"https://middle.test/artifacts/{target['id']}",
        f"/artifacts/{target['id']}",
    ]
    source = c.post("/api/artifacts", json={"markdown": "# Doc\n\n" + "\n\n".join(foreign)}, headers=tok).json()["id"]
    svc = _service()
    new = _import_now(c, tok, _export(c, tok, source))
    index_artifact(svc, new)
    edges = "SELECT target_artifact_id FROM artifact_links WHERE source_artifact_id = :id AND kind = 'reference'"
    assert _sql(edges, id=new) == []
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert set(foreign) <= set(report["source_instance_links"])

    own = f"{public_base_url()}/artifacts/{target['id']}"
    second = c.post("/api/artifacts", json={"markdown": f"# Own\n\n{own}"}, headers=tok).json()["id"]
    again = _import_now(c, tok, _export(c, tok, second))
    index_artifact(svc, again)
    assert [r["target_artifact_id"] for r in _sql(edges, id=again)] == [target["id"]]


def test_control_characters_in_archive_text_never_reach_the_report_or_break_completion(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    queries = b'{"schema": 1, "queries": [{"name": "re\\u0000v\\u001b[2J", "sql": "SELECT 1", "approval_id": "x"}]}'

    def edit(files, manifest):
        files[".agnes/history/home/v000001/queries.json"] = queries
        manifest["revisions"][0]["files"]["queries"] = _ref(".agnes/history/home/v000001/queries.json", queries)
        manifest["omissions"] = ["unavailable_reference:forged\x1b[2Jline"]

    new = _import_now(c, tok, _rewrite(archive, edit))
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["unresolved_queries"][0]["queries"] == ["rev[2J"]
    assert report["dropped_references"] == ["unavailable_reference:forged[2Jline"]
    assert not any(ord(ch) < 32 for ch in json.dumps(report, ensure_ascii=False) if ch != " ")


def test_the_cli_prints_archive_text_with_control_characters_escaped(capsys):
    from cli.commands.artifact import _print_import_report

    _print_import_report(
        {
            "report": {
                "counts": {},
                "omissions": ["safe\rFORGED\x1b]52;c;c2VjcmV0\x07"],
                "detached_systems": [{"kind": "design_system", "ref": "\x1b[2Jref", "versions": [1]}],
            }
        }
    )
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\r" not in out and "\x07" not in out
    assert "\\x1b" in out and "\\x0d" in out


def test_exporting_an_imported_object_with_an_unknown_author_does_not_name_the_importer(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    analyst, admin = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    archive = _export(c, analyst, _make_source(c, analyst)["id"])

    def anonymise(files, manifest):
        for version in manifest["revisions"]:
            version.update(author_name=None, reserved_at=None, finalized_at=None)
            version.pop("provenance", None)
        for comment in manifest["comments"]:
            comment.update(author_name=None, created_at=None)
            comment.pop("provenance", None)
            for reply in comment["replies"]:
                reply.update(author_name=None, created_at=None)
                reply.pop("provenance", None)

    new = _import_now(c, admin, _rewrite(archive, anonymise))
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(_export(c, admin, new))).read(".agnes/manifest.json"))
    assert {v["author_name"] for v in manifest["revisions"]} == {None}
    assert {v["finalized_at"] for v in manifest["revisions"]} == {None}
    assert {cm["author_name"] for cm in manifest["comments"]} == {None}
    assert {r["author_name"] for cm in manifest["comments"] for r in cm["replies"]} == {None}
    assert "Admin" not in json.dumps(manifest)


def test_an_archived_version_cover_is_replayed_instead_of_derived(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from PIL import Image

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    buffer = io.BytesIO()
    Image.new("RGB", (640, 360), (200, 30, 30)).save(buffer, "PNG")
    cover = buffer.getvalue()

    def attach(files, manifest):
        files[".agnes/history/home/v000001/cover.png"] = cover
        manifest["revisions"][0]["files"]["cover"] = _ref(".agnes/history/home/v000001/cover.png", cover)

    new = _import_now(c, tok, _rewrite(archive, attach))
    row = _sql("SELECT cover_key, cover_sha256 FROM artifact_versions WHERE artifact_id = :id", id=new)[0]
    assert row["cover_key"] and row["cover_sha256"]


def test_decision_text_is_stored_verbatim(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# D"}, headers=tok).json()["id"]
    assert c.post(f"/api/artifacts/{aid}/decisions", json={"title": "Go"}, headers=tok).status_code == 201
    archive = _export(c, tok, aid)

    def indent(files, manifest):
        manifest["decisions"][0].update(statement="  indented\n  text\n", rationale="\twhy  ")

    new = _import_now(c, tok, _rewrite(archive, indent))
    row = _sql("SELECT statement, rationale FROM artifact_decisions WHERE artifact_id = :id", id=new)[0]
    assert (row["statement"], row["rationale"]) == ("  indented\n  text\n", "\twhy  ")


def test_a_completed_import_keeps_every_progress_counter(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    new = _import_now(c, tok, _export(c, tok, _make_source(c, tok)["id"]))
    progress = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["progress"]
    for name in ("versions", "page_versions", "comments", "decisions"):
        assert progress[f"{name}_done"] == progress[f"{name}_total"] > 0, name


def test_vendored_assets_missing_on_this_instance_are_reported(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    html = '<script src="/_static/library-only-on-source.js"></script><script src="/_static/highlight.min.js"></script>'
    aid = c.post("/api/artifacts", json={"html": html, "title": "Assets"}, headers=tok).json()["id"]
    new = _import_now(c, tok, _export(c, tok, aid))
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["missing_static_assets"] == ["library-only-on-source.js"]


def test_stale_import_temp_files_are_swept_but_locked_and_fresh_ones_stay(tmp_path, monkeypatch):
    import fcntl
    import os
    import tempfile

    from src.artifacts.transfer_import import sweep_stale_temp

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    old = tmp_path / "agnes-import-upload-old.zip"
    locked = tmp_path / "agnes-import-run-locked.zip"
    fresh = tmp_path / "agnes-import-upload-fresh.zip"
    for path in (old, locked, fresh):
        path.write_bytes(b"x")
    stale = os.stat(old).st_mtime - 7200
    os.utime(old, (stale, stale))
    os.utime(locked, (stale, stale))
    with open(locked, "rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert sweep_stale_temp() == 1
    assert not old.exists() and locked.exists() and fresh.exists()


def test_a_stalled_first_upload_cannot_fail_an_import_a_retry_already_repaired(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_import as importer
    from src.artifacts.errors import ArtifactError

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    spool = importer.UploadSpool(1 << 30)
    spool.write(archive)
    accepted = importer.accept(
        svc=_service(), owner_user_id="analyst1", spool=spool, as_copy=False, idempotency_key=None
    )
    new = accepted.row["id"]
    assert _post(c, tok, archive).status_code == 202
    assert importer.upload_key(new) in fake_store.objects

    def late_failure(*args, **kwargs):
        raise RuntimeError("late failure")

    monkeypatch.setattr(fake_store, "put_file", late_failure)
    with pytest.raises(ArtifactError):
        importer.finish_accept(_service(), accepted, spool)
    spool.discard()
    assert _one("SELECT import_state FROM artifacts WHERE id = :id", id=new) == "importing"
    assert _run(new)["status"] == "complete"


def _own_origin_parts():
    from urllib.parse import urlsplit

    from app.auth.public_url import public_base_url

    parts = urlsplit(public_base_url())
    return parts.scheme, parts.hostname, f":{parts.port}" if parts.port else ""


def test_only_the_exact_origin_of_this_instance_counts_as_local():
    from src.artifacts.links import is_local_origin, origin_of

    scheme, host, port = _own_origin_parts()
    other_scheme = "http" if scheme == "https" else "https"
    assert is_local_origin(f"{scheme}://{host}{port}/artifacts/x")
    assert is_local_origin(f"{scheme.upper()}://{host.upper()}{port}/artifacts/x")
    assert is_local_origin(f"{scheme}://{host}.{port}/artifacts/x")
    assert not is_local_origin(f"{scheme}://{host}:9443/artifacts/x")
    assert not is_local_origin(f"{other_scheme}://{host}{port}/artifacts/x")
    assert origin_of("https://BÜCHER.test./x") == ("https", "xn--bcher-kva.test", 443)
    assert origin_of("https://[broken/x") is None


def test_a_malformed_url_in_content_is_reported_and_never_aborts_the_import(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.links import index_artifact

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    html = '<a href="https://[broken]/p/x">old</a> <a href="HTTP://Other.test:9443/artifacts/abc">other</a>'
    aid = c.post("/api/artifacts", json={"html": html, "title": "Broken"}, headers=tok).json()["id"]
    new = _import_now(c, tok, _export(c, tok, aid))
    index_artifact(_service(), new)
    links = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]["source_instance_links"]
    assert any(link.startswith("https://[broken") for link in links)
    assert any(link.lower().startswith("http://other.test:9443") for link in links)


def test_the_finalizer_fails_and_can_be_retried_when_an_enqueue_fails(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import src.repositories as repositories
    from src.artifacts.transfer_import import run_finalize

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    new = _import_now(c, tok, _plain_archive(c, tok))
    real = repositories.jobs_repo

    class Failing:
        def enqueue(self, *args, **kwargs):
            raise RuntimeError("queue down")

    monkeypatch.setattr(repositories, "jobs_repo", lambda: Failing())
    with pytest.raises(RuntimeError):
        run_finalize(new)
    monkeypatch.setattr(repositories, "jobs_repo", real)
    _sql("DELETE FROM jobs WHERE kind = 'artifacts-index'")
    assert run_finalize(new)["status"] == "finalized"
    assert _one("SELECT count(*) FROM jobs WHERE kind = 'artifacts-index' AND payload_json LIKE :p", p=f"%{new}%") == 1


def test_static_assets_used_by_page_versions_are_checked_too(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Home"}, headers=tok).json()["id"]
    assert (
        c.post(f"/api/artifacts/{aid}/pages", json={"title": "P", "markdown": "# Page"}, headers=tok).status_code == 201
    )
    archive = _export(c, tok, aid)
    payload = b'<html><script src="/_static/page-only-on-source.js"></script></html>'

    def edit(files, manifest):
        ref = next(r for r in manifest["revisions"] if r["page_id"] != "home")["files"]["html"]
        files[ref["path"]] = payload
        ref.update(_ref(ref["path"], payload))

    new = _import_now(c, tok, _rewrite(archive, edit))
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["missing_static_assets"] == ["page-only-on-source.js"]


def test_the_import_routes_win_over_the_artifact_id_routes(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reply = c.get("/api/artifacts/imports/versions", headers=tok)
    assert reply.status_code == 404
    new = _pending_import(c, tok)
    assert c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["import_state"] == "importing"


def test_a_pending_review_without_a_job_gets_its_job_on_finalizer_retry(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import src.repositories as repositories
    from src.artifacts.code_review import request_review

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Review"}, headers=tok).json()["id"]
    real = repositories.jobs_repo

    class Failing:
        def enqueue(self, *args, **kwargs):
            raise RuntimeError("queue down")

    monkeypatch.setattr(repositories, "jobs_repo", lambda: Failing())
    with pytest.raises(RuntimeError):
        request_review(aid, 1, repo=_service().repo, strict=True)
    monkeypatch.setattr(repositories, "jobs_repo", real)
    assert _one("SELECT code_review_state FROM artifact_versions WHERE artifact_id = :id", id=aid) == "pending"
    run = _one("SELECT code_review_run FROM artifact_versions WHERE artifact_id = :id", id=aid)
    jobs = "SELECT count(*) FROM jobs WHERE kind = 'artifacts-code-review' AND payload_json LIKE :p"
    assert _one(jobs, p=f"%{run}%") == 0
    assert request_review(aid, 1, repo=_service().repo, strict=True) is True
    assert request_review(aid, 1, repo=_service().repo, strict=True) is True
    assert _one(jobs, p=f"%{run}%") == 1


def test_port_zero_and_ipv6_literals_are_never_local(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.links import is_local_origin, referenced_artifact_ids

    scheme, host, _port = _own_origin_parts()
    assert not is_local_origin(f"{scheme}://{host}:0/artifacts/x")
    assert not is_local_origin("https://[::1]:9443/p/x")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    target = c.post("/api/artifacts", json={"markdown": "# T"}, headers=tok).json()["id"]
    text = f"https://[::1]:9443/p/x {scheme}://{host}:0/artifacts/{target}"
    assert referenced_artifact_ids(_service().repo, text, imported=True) == []


def test_the_report_scan_is_linear_and_renews_the_lease(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import src.artifacts.links as links
    from src.artifacts import transfer_import as importer

    many = " ".join(f"https://other.test/p/a{n}" for n in range(5000))
    calls = {"parse": 0, "renew": 0}
    real_parse = links.parse_artifact_ref

    def counting_parse(ref):
        calls["parse"] += 1
        return real_parse(ref)

    monkeypatch.setattr(links, "parse_artifact_ref", counting_parse)
    found = importer.foreign_references(many)
    assert len(found) == importer.MAX_REPORT_ITEMS and calls["parse"] <= 3 * importer.MAX_REPORT_ITEMS

    real_renew = importer._Replay.renew

    def counting_renew(self):
        calls["renew"] += 1
        real_renew(self)

    monkeypatch.setattr(importer._Replay, "renew", counting_renew)
    monkeypatch.setattr(importer, "RENEW_EVERY", 2)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _import_now(c, tok, _export(c, tok, _make_source(c, tok)["id"]))
    assert calls["renew"] >= 3


def test_a_foreign_link_after_many_local_links_is_still_reported():
    from app.auth.public_url import public_base_url
    from src.artifacts import transfer_import as importer

    local = " ".join(f"{public_base_url()}/p/local{n}" for n in range(importer.MAX_REPORT_ITEMS + 20))
    found = importer.foreign_references(f"{local} https://elsewhere.test/p/late")
    assert found == ["https://elsewhere.test/p/late"]


def test_the_foreign_scan_stops_at_the_cap_and_at_the_ceiling(monkeypatch):
    import src.artifacts.links as links
    from src.artifacts import transfer_import as importer

    parsed: list[str] = []
    real_parse = links.parse_artifact_ref

    def counting_parse(ref):
        parsed.append(ref)
        return real_parse(ref)

    monkeypatch.setattr(links, "parse_artifact_ref", counting_parse)
    foreign = " ".join(f"https://elsewhere.test/p/f{n}" for n in range(importer.MAX_REPORT_ITEMS))
    ordinary = " ".join(f"https://example.org/page{n}" for n in range(5000))
    assert len(importer.foreign_references(f"{foreign} {ordinary}")) == importer.MAX_REPORT_ITEMS
    assert len(parsed) == importer.MAX_REPORT_ITEMS
    assert importer.foreign_references(ordinary, limit=0) == []
    assert len(parsed) == importer.MAX_REPORT_ITEMS

    parsed.clear()
    monkeypatch.setattr(importer, "SCAN_CEILING", 50)
    assert importer.foreign_references(ordinary) == []
    assert len(parsed) == 50


def test_queries_that_would_validate_here_also_stay_inert(state_backend, seeded_app_both, monkeypatch, fake_store):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    queries = json.dumps({"schema": 1, "queries": [{"name": "plain", "sql": "SELECT 1 AS one"}]}).encode()

    def attach(files, manifest):
        files[".agnes/history/home/v000001/queries.json"] = queries
        manifest["revisions"][0]["files"]["queries"] = _ref(".agnes/history/home/v000001/queries.json", queries)

    new = _import_now(c, tok, _rewrite(archive, attach))
    version = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id AND number = 1", id=new)[0]
    assert version["queries_key"] is None and version["queries_hash"] is None
    assert fake_store.objects[version["imported_queries_key"]] == queries
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["unresolved_queries"] == [{"version": 1, "original": 1, "queries": ["plain"]}]


def test_a_slow_download_renews_the_lease_and_the_sweep_leaves_the_import_alone(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_import as importer

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    new = _pending_import(c, tok)
    monkeypatch.setattr(importer, "RENEW_BYTES", 1)
    real_iter = fake_store.iter_bytes
    remaining: list[float] = []

    def slow(key, chunk_size=1 << 20):
        for part in real_iter(key, 64):
            remaining.append(
                float(
                    _one("SELECT extract(epoch FROM import_lease_until - now()) FROM artifacts WHERE id = :id", id=new)
                )
            )
            _sql("UPDATE artifacts SET import_lease_until = now() + interval '5 seconds' WHERE id = :id", id=new)
            yield part

    monkeypatch.setattr(fake_store, "iter_bytes", slow)
    assert _run(new)["status"] == "complete"
    assert len(remaining) > 2 and min(remaining[1:]) > 100
    assert importer.sweep_imports(_service())["imports_purged"] == 0
    assert _one("SELECT count(*) FROM artifacts WHERE id = :id", id=new) == 1


def _refused(c, tok, data: bytes, error: str, status: int = 422) -> dict:
    before_rows = _one("SELECT count(*) FROM artifacts")
    response = _post(c, tok, data)
    assert response.status_code == status, response.text
    detail = response.json()["detail"]
    assert detail["error"] == error
    assert _one("SELECT count(*) FROM artifacts") == before_rows
    return detail


def _edit_reading(change: Callable[[dict], None]):
    return lambda files, manifest: change(files)


@pytest.mark.parametrize(
    "change",
    [
        lambda files: files.__setitem__("Home.md", b"# I changed this\n"),
        lambda files: files.pop("Home.md"),
        lambda files: files.__setitem__("My notes.md", b"mine"),
        lambda files: files.__setitem__("sub/My notes.md", b"mine"),
        lambda files: files.pop("README.md"),
    ],
    ids=["changed", "deleted", "added", "added_in_folder", "readme_deleted"],
)
def test_an_edited_reading_file_is_refused_before_anything_is_written(
    state_backend, seeded_app_both, monkeypatch, fake_store, change
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    keys = set(fake_store.objects)
    detail = _refused(c, tok, _rewrite(archive, _edit_reading(change)), "edited_projection")
    assert detail["paths"] and "reading files were edited" in detail["message"]
    assert set(fake_store.objects) == keys


def test_corrupted_history_is_reported_as_an_invalid_archive_not_as_an_edit(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)

    def corrupt(files, manifest):
        path = ".agnes/history/home/v000001/index.html"
        files[path] = files[path][:-1] + b"X"

    detail = _refused(c, tok, _rewrite(archive, corrupt), "archive_invalid")
    assert detail["reason"] == "checksum_mismatch" and "paths" not in detail


def test_a_schema_1_archive_is_refused_with_the_re_export_message(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": "agnes-artifact-export", "schema": 1}))
        zf.writestr("versions/v1/index.html", "<h1>old</h1>")
    detail = _refused(c, tok, out.getvalue(), "unsupported_schema")
    assert "re-export" in detail["message"].lower() and detail["hint"] == "re-export from the source instance"


def test_round_trip_of_an_html_only_home_and_collision_prone_page_titles(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"html": "<h1>Hand made</h1>", "title": "Plain"}, headers=tok).json()["id"]
    titles = ["Same", "Same", "Q3/Q4 \U0001f680 plan", "CON", "Home"]
    for title in titles:
        made = c.post(f"/api/artifacts/{aid}/pages", json={"title": title, "markdown": f"# {title}"}, headers=tok)
        assert made.status_code == 201, made.text
    archive = _export(c, tok, aid)
    names = zipfile.ZipFile(io.BytesIO(archive)).namelist()
    assert "Home.html" in names and "Home 2.md" in names
    new = _import_now(c, tok, archive)
    version = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id", id=new)[0]
    old = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id", id=aid)[0]
    assert version["source_type"] == "html" and version["source_key"] is None
    assert fake_store.objects[version["html_key"]] == fake_store.objects[old["html_key"]]
    imported = sorted(
        r["title"] for r in _sql("SELECT title FROM artifact_pages WHERE artifact_id = :id AND kind = 'page'", id=new)
    )
    assert imported == sorted(titles)


def test_the_current_scope_imports_only_the_displayed_revisions(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _make_source(c, tok)
    response = c.get(f"/api/artifacts/{source['id']}/archive", params={"scope": "current"}, headers=tok)
    assert response.status_code == 200, response.text
    new = _import_now(c, tok, response.content)
    art = _sql("SELECT * FROM artifacts WHERE id = :id", id=new)[0]
    assert (art["head_mode"], art["head_version"]) == ("pinned", 3)
    versions = _sql("SELECT * FROM artifact_versions WHERE artifact_id = :id", id=new)
    assert [(v["number"], v["imported_original_id"]) for v in versions] == [(3, "3")]
    assert versions[0]["base_version"] is None
    pages = _sql("SELECT * FROM artifact_pages WHERE artifact_id = :id AND kind = 'page'", id=new)
    assert [p["title"] for p in pages] == ["Appendix"] and pages[0]["head_version"] == 1
    assert _one("SELECT count(*) FROM artifact_comment_threads WHERE artifact_id = :id", id=new) == 4
    assert _one("SELECT count(*) FROM artifact_decisions WHERE artifact_id = :id", id=new) == 2
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert report["scope"] == "current"
    unavailable = {(i["kind"], i["revision"]) for i in report["unavailable_targets"]}
    assert unavailable == {("comment", 4), ("comment", 1), ("comment_addressed_in", 4)}
    assert report["unavailable_targets_total"] == 3 and report["unavailable_targets_more"] == 0
    kept = {
        r["body"]: r["version_number"]
        for r in _sql("SELECT body, version_number FROM artifact_comment_threads WHERE artifact_id = :id", id=new)
    }
    assert kept["Open remark"] == 3 and kept["Fixed remark"] == 0 and kept["Odd remark"] == 0


def test_a_resumed_import_still_reports_every_unavailable_target(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_import as importer

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _make_source(c, tok)
    archive = c.get(f"/api/artifacts/{source['id']}/archive", params={"scope": "current"}, headers=tok).content
    new = _post(c, tok, archive).json()["artifact_id"]
    real_complete = importer._Replay.complete
    calls = {"n": 0}

    def lost_once(self):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ImportAborted("lease_lost", "lost")
        return real_complete(self)

    monkeypatch.setattr(importer._Replay, "complete", lost_once)
    assert _run(new)["status"] == "abandoned"
    _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :id", id=new)
    assert _run(new)["status"] == "complete"
    assert _one("SELECT count(*) FROM artifact_comment_threads WHERE artifact_id = :id", id=new) == 4
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    unavailable = {(i["kind"], i["revision"]) for i in report["unavailable_targets"]}
    assert unavailable == {("comment", 4), ("comment", 1), ("comment_addressed_in", 4)}


def _page_archive(c, tok) -> tuple[bytes, str]:
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "P", "markdown": "# P"}, headers=tok).json()
    return _export(c, tok, aid), page["id"]


def _page_revision(manifest: dict, page_id: str) -> dict:
    return next(r for r in manifest["revisions"] if r["page_id"] == page_id)


def _comment_on(page_id: str):
    def edit(files, manifest):
        manifest["comments"].append(
            {
                "id": "page-comment",
                "target": {"page_id": page_id, "revision": 1},
                "body": "on a page",
                "origin": "comment",
                "status": "open",
                "replies": [{"id": "r1", "body": "a reply"}],
            }
        )

    return edit


def _decision_on(page_id: str):
    def edit(files, manifest):
        manifest["decisions"].append(
            {
                "id": "page-decision",
                "title": "T",
                "outcome": "accepted",
                "decided_at": "2026-01-01T00:00:00Z",
                "target": {"page_id": page_id, "revision": 1},
            }
        )

    return edit


def _page_with(**changes):
    def make(page_id):
        def edit(files, manifest):
            _page_revision(manifest, page_id).update(changes)

        return edit

    return make


def _page_queries(page_id):
    def edit(files, manifest):
        queries = b'{"schema": 1, "queries": []}'
        revision = _page_revision(manifest, page_id)
        number = revision["number"]
        path = f".agnes/history/{page_id}/v{number:06d}/queries.json"
        files[path] = queries
        revision["files"]["queries"] = _ref(path, queries)

    return edit


def _page_html_only(page_id):
    def edit(files, manifest):
        revision = _page_revision(manifest, page_id)
        files.pop(revision["files"]["source"]["path"])
        revision["files"]["source"] = None

    return edit


UNSUPPORTED = {
    "page_queries": (_page_queries, "(queries)"),
    "page_system_ref": (_page_with(design_system_ref="ds_x@1"), "(system_refs)"),
    "page_html_only": (_page_html_only, "(html_only)"),
}


@pytest.mark.parametrize("case", sorted(UNSUPPORTED))
def test_content_this_version_cannot_hold_is_refused_before_anything_is_written(
    state_backend, seeded_app_both, monkeypatch, fake_store, case
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive, page_id = _page_archive(c, tok)
    keys = set(fake_store.objects)
    make, fragment = UNSUPPORTED[case]
    detail = _refused(c, tok, _rewrite(archive, make(page_id)), "unsupported_content")
    assert detail["count"] == 1 and fragment in detail["items"][0] and page_id in detail["items"][0]
    assert set(fake_store.objects) == keys


def test_imported_history_is_not_limited_by_the_destinations_new_write_cap(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app import instance_config

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    source = _make_source(c, tok)
    archive = _export(c, tok, source["id"])
    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_live_versions", 2)
    new = _import_now(c, tok, archive)
    assert _one("SELECT count(*) FROM artifact_versions WHERE artifact_id = :id", id=new) == 3
    page = _sql("SELECT id FROM artifact_pages WHERE artifact_id = :id AND title = 'Appendix'", id=new)[0]["id"]
    assert _one("SELECT count(*) FROM artifact_page_versions WHERE page_id = :p", p=page) == 2


def test_a_schema_1_upload_is_refused_even_when_its_idempotency_key_matches_an_import(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    keyed = {**tok, "Idempotency-Key": "K1"}
    first = _post(c, keyed, _plain_archive(c, tok), as_copy="true")
    assert first.status_code == 202, first.text
    old = io.BytesIO()
    with zipfile.ZipFile(old, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"format": "agnes-artifact-export", "schema": 1}))
    refused = _post(c, keyed, old.getvalue(), as_copy="true")
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "unsupported_schema"


def test_a_stale_import_is_not_cleaned_up_by_an_upload_that_is_then_refused(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    keyed = {**tok, "Idempotency-Key": "K2"}
    pending = _post(c, keyed, _plain_archive(c, tok), as_copy="true").json()["artifact_id"]
    _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 hour' WHERE id = :id", id=pending)
    refused = _post(c, keyed, b"this is not a zip file", as_copy="true")
    assert refused.status_code == 422
    assert _one("SELECT import_state FROM artifacts WHERE id = :id", id=pending) == "importing"


def test_an_idempotency_key_cannot_be_reused_for_a_different_file(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    keyed = {**tok, "Idempotency-Key": "K3"}
    assert _post(c, keyed, _plain_archive(c, tok, "# A"), as_copy="true").status_code == 202
    other = _post(c, keyed, _plain_archive(c, tok, "# B"), as_copy="true")
    assert other.status_code == 409 and other.json()["detail"]["error"] == "idempotency_key_reused"


def _repacked(archive: bytes, *, wrapper: str = "", junk: bool = False, nfd: bool = False) -> bytes:
    import unicodedata

    source = zipfile.ZipFile(io.BytesIO(archive))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        if wrapper:
            target.writestr(zipfile.ZipInfo(wrapper + "/"), b"")
            target.writestr(zipfile.ZipInfo(wrapper + "/.agnes/"), b"")
        for info in source.infolist():
            name = unicodedata.normalize("NFD", info.filename) if nfd else info.filename
            target.writestr(f"{wrapper}/{name}" if wrapper else name, source.read(info))
        if junk:
            target.writestr(f"{wrapper}/.DS_Store" if wrapper else ".DS_Store", b"junk")
            target.writestr(f"__MACOSX/{wrapper}/._Home.md", b"junk")
    return out.getvalue()


def test_an_unedited_vault_zipped_again_by_hand_imports_and_an_edit_inside_it_is_refused(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Cafe", "title": "Cafe"}, headers=tok).json()["id"]
    made = c.post(
        f"/api/artifacts/{aid}/pages", json={"title": "Caf\u00e9 \u2615 notes", "markdown": "# Notes"}, headers=tok
    )
    assert made.status_code == 201, made.text
    archive = _export(c, tok, aid)
    again = _repacked(archive, wrapper="My vault", junk=True, nfd=True)
    new = _import_now(c, tok, again)
    assert [
        r["title"] for r in _sql("SELECT title FROM artifact_pages WHERE artifact_id = :id AND kind = 'page'", id=new)
    ] == ["Caf\u00e9 \u2615 notes"]

    source = zipfile.ZipFile(io.BytesIO(again))
    edited = io.BytesIO()
    with zipfile.ZipFile(edited, "w") as target:
        for info in source.infolist():
            data = b"# I changed it\n" if info.filename.endswith("Home.md") else source.read(info)
            target.writestr(info, data)
    detail = _refused(c, tok, edited.getvalue(), "edited_projection")
    assert detail["paths"] == ["Home.md"]


QUERY_VERSIONS = 103


def _many_queries(files, manifest):
    first = manifest["revisions"][0]
    for number in range(1, QUERY_VERSIONS + 1):
        base = f".agnes/history/home/v{number:06d}"
        html = f"<h1>v{number}</h1>".encode()
        queries = json.dumps({"schema": 1, "queries": [{"name": f"q{number}", "sql": "SELECT 1"}]}).encode()
        files[f"{base}/index.html"] = html
        files[f"{base}/queries.json"] = queries
        entry = json.loads(json.dumps(first))
        entry.update(number=number, base_revision=number - 1 if number > 1 else None, source_type="html")
        entry["files"] = {
            "html": _ref(f"{base}/index.html", html),
            "source": None,
            "queries": _ref(f"{base}/queries.json", queries),
            "cover": None,
        }
        if number == 1:
            manifest["revisions"][0] = entry
        else:
            manifest["revisions"].append(entry)
    files.pop(".agnes/history/home/v000001/source.md", None)


def test_the_report_counts_and_bounds_every_list_and_the_whole_report(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_import as importer

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    monkeypatch.setitem(importer.REPORT_LISTS, "unresolved_queries", 40)
    new = _import_now(c, tok, _rewrite(archive, _many_queries))
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert len(report["unresolved_queries"]) == 40
    assert (report["unresolved_queries_total"], report["unresolved_queries_more"]) == (
        QUERY_VERSIONS,
        QUERY_VERSIONS - 40,
    )
    assert report["omissions_total"] == 0 and report["omissions_more"] == 0


def test_the_whole_report_stays_inside_its_byte_budget(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_import as importer

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    monkeypatch.setattr(importer, "REPORT_MAX_BYTES", 6000)
    new = _import_now(c, tok, _rewrite(archive, _many_queries))
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    assert len(json.dumps(report, ensure_ascii=False).encode()) <= 6000
    assert report["unresolved_queries_total"] == QUERY_VERSIONS
    assert report["unresolved_queries_more"] == QUERY_VERSIONS - len(report["unresolved_queries"]) > 0


def test_the_first_report_loop_renews_the_lease(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_import as importer

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    events: list[str] = []
    real_renew = importer._Replay.renew
    real_report = importer._Replay.report
    state = {"on": False}

    def renew(self):
        if state["on"]:
            events.append("renew")
        real_renew(self)

    def report(self):
        state["on"] = True
        original = self.repo.get_version

        def get_version(*args, **kwargs):
            events.append("get")
            return original(*args, **kwargs)

        self.repo.get_version = get_version
        try:
            return real_report(self)
        finally:
            self.repo.get_version = original
            state["on"] = False

    monkeypatch.setattr(importer._Replay, "renew", renew)
    monkeypatch.setattr(importer._Replay, "report", report)
    monkeypatch.setattr(importer, "RENEW_EVERY", 10)
    _import_now(c, tok, _rewrite(archive, _many_queries))
    first_renew = events.index("renew")
    assert events[:first_renew].count("get") <= 10
    assert events.count("get") == QUERY_VERSIONS and events.count("renew") >= QUERY_VERSIONS // 10


def test_the_report_lists_every_version_with_queries_and_not_just_the_first_hundred(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    new = _import_now(c, tok, _rewrite(archive, _many_queries))
    report = c.get(f"/api/artifacts/imports/{new}", headers=tok).json()["report"]
    total = QUERY_VERSIONS
    assert [item["version"] for item in report["unresolved_queries"]] == list(range(1, total + 1))
    assert report["unresolved_queries"][-1]["queries"] == [f"q{total}"]
    assert report["unresolved_queries_more"] == 0


def test_the_total_revision_count_is_checked_against_the_ceiling_before_the_import_is_accepted(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_import as importer

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, _make_source(c, tok)["id"])
    keys = set(fake_store.objects)
    monkeypatch.setattr(importer, "HISTORY_CEILING", 5)
    detail = _refused(c, tok, archive, "archive_invalid")
    assert detail["reason"] == "too_many_versions"
    assert set(fake_store.objects) == keys
    monkeypatch.setattr(importer, "HISTORY_CEILING", 6)
    _import_now(c, tok, archive)


def test_a_page_file_over_a_lowered_html_limit_is_refused_with_the_setting_named(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app import instance_config

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"html": "<p>" + "x" * 5000 + "</p>", "title": "Big"}, headers=tok)
    assert made.status_code == 201, made.text
    archive = _export(c, tok, made.json()["id"])
    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_html_bytes", 1000)
    refused = _post(c, tok, archive)
    detail = refused.json()["detail"]
    assert refused.status_code == 422 and detail["error"] == "archive_invalid"
    assert detail["reason"] == "file_too_large"
    assert "max_html_bytes" in detail["hint"]


def test_an_archive_naming_a_sheet_version_is_refused_before_anything_is_written(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    archive = _plain_archive(c, tok)
    keys = set(fake_store.objects)

    def as_sheet(files, manifest):
        _home(manifest)[0]["source_type"] = "sheet"

    detail = _refused(c, tok, _rewrite(archive, as_sheet), "archive_invalid")
    assert detail["reason"] == "unsupported" and detail["member"] == "revisions[home:v1]"
    assert set(fake_store.objects) == keys


def test_an_archived_file_name_is_restored_as_stored():
    from src.artifacts import assets

    assert assets.stored_filename("report%0A.pdf") == "report%0A.pdf"
    assert assets.stored_filename("report%2520final.pdf") == "report%2520final.pdf"
