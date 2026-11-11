from __future__ import annotations

import hashlib
import io
import json
import zipfile

import pytest

from src.artifacts import assets as asset_service
from src.artifacts.import_context import ImportAborted
from tests.db_pg.test_artifact_assets_pg import _limits, _png, _sha
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _export,
    _knowledge,
    _one,
    _pg,
    _post,
    _refused,
    _rewrite,
    _run,
    _service,
    _sql,
    fake_store,
)

pytestmark = pytest.mark.pg_only

@pytest.fixture
def store(request):
    return request.getfixturevalue("fake_store")


PDF = b"%PDF-1.7\n" + b"x" * 300


def _put(c, tok, aid: str, data: bytes) -> str:
    response = c.put(
        f"/api/artifacts/{aid}/assets", content=data, headers={**tok, "Content-Type": "application/octet-stream"}
    )
    assert response.status_code in (200, 201), response.text
    return _sha(data)


def _version(c, tok, aid: str, markdown: str, base: int) -> None:
    response = c.post(f"/api/artifacts/{aid}/versions", json={"markdown": markdown, "base_version": base}, headers=tok)
    assert response.status_code == 201, response.text


def _source(c, tok) -> dict:
    created = c.post("/api/artifacts", json={"markdown": "# Gallery", "title": "Gallery"}, headers=tok)
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    old, new, doc, page = _png(1), _png(2), PDF, _png(3)
    shas = {"old": _put(c, tok, aid, old), "new": _put(c, tok, aid, new), "doc": _put(c, tok, aid, doc)}
    _version(c, tok, aid, f"# Gallery\n\n![old](agnes-asset:{shas['old']})\n", 1)
    _version(
        c,
        tok,
        aid,
        f"# Gallery\n\n![new](agnes-asset:{shas['new']})\n\n[paper](agnes-asset:{shas['doc']})\n\n"
        f"```\nagnes-asset:{shas['old']}\n```\n",
        2,
    )
    shas["page"] = _put(c, tok, aid, page)
    made = c.post(
        f"/api/artifacts/{aid}/pages",
        json={"title": "Plates", "markdown": f"![plate](agnes-asset:{shas['page']})"},
        headers=tok,
    )
    assert made.status_code in (200, 201), made.text
    return {"id": aid, "shas": shas, "bytes": {"old": old, "new": new, "doc": doc, "page": page}}


def _members(data: bytes) -> dict[str, bytes]:
    zf = zipfile.ZipFile(io.BytesIO(data))
    return {info.filename: zf.read(info.filename) for info in zf.infolist()}


def _manifest(data: bytes) -> dict:
    return json.loads(_members(data)[".agnes/manifest.json"])


def _env(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    return (
        seeded_app_both["client"],
        _auth(seeded_app_both["analyst_token"]),
        _auth(seeded_app_both["admin_token"]),
    )


def _refs(aid: str) -> set[tuple[str, int, str]]:
    return {
        (r["holder_id"], r["revision"], r["sha256"])
        for r in _sql("SELECT holder_id, revision, sha256 FROM artifact_asset_refs WHERE artifact_id = :a", a=aid)
    }


def test_round_trip_keeps_assets_refs_and_reading_files_identical(state_backend, seeded_app_both, monkeypatch):
    c, owner, importer = _env(state_backend, seeded_app_both, monkeypatch)
    source = _source(c, owner)
    shas = source["shas"]
    first = _export(c, owner, source["id"])
    members = _members(first)
    manifest = _manifest(first)

    assert manifest["schema"] == 3 and "assets" in manifest["required_capabilities"]
    assert {a["id"] for a in manifest["assets"]} == set(shas.values())
    for entry in manifest["assets"]:
        assert entry["path"].startswith("assets/") and entry["path"] in members
        assert hashlib.sha256(members[entry["path"]]).hexdigest() == entry["id"]
    assert next(a for a in manifest["assets"] if a["id"] == shas["doc"])["path"].endswith(".bin")
    assert f"assets/{shas['new']}.png" in members["Home.md"].decode()
    assert f"agnes-asset:{shas['old']}" in members["Home.md"].decode()
    assert any(
        f"agnes-asset:{shas['new']}".encode() in b for n, b in members.items() if n.startswith(".agnes/history/home/")
    )
    assert not any(b"assets/" + shas["page"].encode() in b for n, b in members.items() if n.startswith(".agnes/history/"))

    new = _post(c, importer, first).json()["artifact_id"]
    assert _run(new)["status"] == "complete"
    assert {sha for _h, _r, sha in _refs(new)} == {shas["old"], shas["new"], shas["doc"], shas["page"]}
    assert _one("SELECT count(*) FROM artifact_assets WHERE artifact_id = :a AND state = 'ready'", a=new) == 4

    second = _members(_export(c, importer, new))
    renamed = (".agnes/history/ap_",)
    for name in set(members) | set(second):
        if name in (".agnes/manifest.json", "README.md") or name.startswith(renamed):
            continue
        assert members.get(name) == second.get(name), name
    assert sorted(b for n, b in members.items() if n.startswith(renamed)) == sorted(
        b for n, b in second.items() if n.startswith(renamed)
    )


def test_history_scope_carries_an_asset_only_an_old_revision_uses_and_current_does_not(
    state_backend, seeded_app_both, monkeypatch
):
    c, owner, _importer = _env(state_backend, seeded_app_both, monkeypatch)
    source = _source(c, owner)
    shas = source["shas"]
    history = _manifest(_export(c, owner, source["id"]))
    current_bytes = c.get(f"/api/artifacts/{source['id']}/archive", params={"scope": "current"}, headers=owner).content
    current = _manifest(current_bytes)

    assert shas["old"] in {a["id"] for a in history["assets"]}
    assert shas["old"] not in {a["id"] for a in current["assets"]}
    assert {a["id"] for a in current["assets"]} == {shas["new"], shas["doc"], shas["page"]}
    assert f"assets/{shas['old']}.png" not in _members(current_bytes)


def test_an_artifact_without_assets_declares_no_capability_and_an_old_archive_still_imports(
    state_backend, seeded_app_both, monkeypatch
):
    c, owner, importer = _env(state_backend, seeded_app_both, monkeypatch)
    aid = c.post("/api/artifacts", json={"markdown": "# Plain"}, headers=owner).json()["id"]
    archive = _export(c, owner, aid)
    manifest = _manifest(archive)
    assert manifest["assets"] == [] and "assets" not in manifest["required_capabilities"]
    assert not [n for n in _members(archive) if n.startswith("assets/")]
    assert "assets/" in _members(archive)["README.md"].decode()

    def drop_key(_files, doc):
        doc.pop("assets", None)

    new = _post(c, importer, _rewrite(archive, drop_key)).json()["artifact_id"]
    assert _run(new)["status"] == "complete"
    assert _one("SELECT count(*) FROM artifact_assets WHERE artifact_id = :a", a=new) == 0


@pytest.mark.parametrize("damage", ["missing", "other_bytes", "shorter", "undeclared", "no_capability", "bad_path"])
def test_an_archive_whose_assets_do_not_match_the_manifest_is_refused(
    damage, state_backend, seeded_app_both, monkeypatch
):
    c, owner, importer = _env(state_backend, seeded_app_both, monkeypatch)
    source = _source(c, owner)
    archive = _export(c, owner, source["id"])
    target = next(a for a in _manifest(archive)["assets"] if a["id"] == source["shas"]["new"])

    def corrupt(files, doc):
        if damage == "missing":
            files.pop(target["path"])
        elif damage == "other_bytes":
            files[target["path"]] = b"\x89PNG\r\n\x1a\n" + b"z" * (target["size"] - 8)
        elif damage == "shorter":
            files[target["path"]] = files[target["path"]][:-1]
        elif damage == "undeclared":
            files["assets/" + "a" * 64 + ".png"] = _png(9)
        elif damage == "no_capability":
            doc["required_capabilities"] = [c for c in doc["required_capabilities"] if c != "assets"]
        else:
            for entry in doc["assets"]:
                if entry["id"] == target["id"]:
                    entry["path"] = "assets/elsewhere.png"
                    files["assets/elsewhere.png"] = files.pop(target["path"])

    detail = _refused(c, importer, _rewrite(archive, corrupt), "archive_invalid")
    assert detail["reason"] in {
        "missing_file",
        "checksum_mismatch",
        "size_mismatch",
        "undeclared_file",
        "inconsistent_manifest",
        "bad_path",
    }
    assert _one("SELECT count(*) FROM artifact_assets WHERE artifact_id <> :a", a=source["id"]) == 0


def test_a_lying_referenced_by_is_ignored_and_refs_follow_the_imported_content(
    state_backend, seeded_app_both, monkeypatch
):
    c, owner, importer = _env(state_backend, seeded_app_both, monkeypatch)
    source = _source(c, owner)
    shas = source["shas"]
    archive = _export(c, owner, source["id"])

    def lie(_files, doc):
        for entry in doc["assets"]:
            entry["referenced_by"] = (
                [{"page_id": "home", "revision": 3}, {"page_id": "ghost", "revision": 9}]
                if entry["id"] == shas["doc"]
                else []
            )
            if entry["id"] == shas["old"]:
                entry["referenced_by"] = [{"page_id": "home", "revision": 1}]

    new = _post(c, importer, _rewrite(archive, lie)).json()["artifact_id"]
    assert _run(new)["status"] == "complete"
    refs = _refs(new)
    revisions: dict[str, set[int]] = {}
    for _holder, revision, sha in refs:
        revisions.setdefault(sha, set()).add(revision)
    assert set(revisions) == {shas["old"], shas["new"], shas["doc"], shas["page"]}
    assert revisions[shas["old"]] == {2}
    assert revisions[shas["doc"]] == {3}
    assert not any(holder == "ghost" for holder, _r, _s in refs)


def test_an_import_over_the_asset_quota_is_refused_and_a_run_that_passes_the_check_rolls_back_cleanly(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, owner, importer = _env(state_backend, seeded_app_both, monkeypatch)
    source = _source(c, owner)
    archive = _export(c, owner, source["id"])
    with monkeypatch.context() as scoped:
        _limits(scoped, max_asset_bytes_per_artifact=700)
        _refused(c, importer, archive, "asset_quota_exceeded", status=413)

    new = _post(c, importer, archive).json()["artifact_id"]
    from src.artifacts import transfer_import as importing

    monkeypatch.setattr(importing, "_check_assets", lambda manifest: None)
    _limits(monkeypatch, max_asset_bytes_per_artifact=700)
    assert _run(new)["status"] == "failed"
    status = c.get(f"/api/artifacts/imports/{new}", headers=importer).json()
    assert status["import_state"] == "failed" and "asset_quota_exceeded" in status["error"]
    assert _one("SELECT count(*) FROM artifact_asset_refs WHERE artifact_id = :a", a=new) == 0

    from src.artifacts.gc import drain_blob_deletions

    assert importing.sweep_imports(_service(), failed_grace_seconds=0)["imports_purged"] == 1
    assert _one("SELECT count(*) FROM artifact_assets WHERE artifact_id = :a", a=new) == 0
    drain_blob_deletions(repo=_service().repo, store=store, limit=1000)
    assert not [k for k in store.objects if k.startswith(f"artifacts/{new}/")]
    assert _one("SELECT count(*) FROM artifact_assets WHERE artifact_id = :a", a=source["id"]) == 4


def test_a_retried_import_does_not_store_an_asset_twice_and_finishes(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, owner, importer = _env(state_backend, seeded_app_both, monkeypatch)
    source = _source(c, owner)
    archive = _export(c, owner, source["id"])
    new = _post(c, importer, archive).json()["artifact_id"]
    from src.artifacts import transfer_import as importing

    real_versions = importing._Replay.versions
    calls = {"n": 0}

    def crash_once(self):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ImportAborted("lease_lost", "lost")
        return real_versions(self)

    monkeypatch.setattr(importing._Replay, "versions", crash_once)
    assert _run(new)["status"] == "abandoned"
    stored = {k: v for k, v in store.objects.items() if k.startswith(f"artifacts/{new}/assets/")}
    assert len(stored) == 4
    assert _one("SELECT count(*) FROM artifact_assets WHERE artifact_id = :a AND state = 'ready'", a=new) == 4

    uploads: list[str] = []
    real_upload = asset_service.upload

    def counting(**kwargs):
        uploads.append("upload")
        return real_upload(**kwargs)

    monkeypatch.setattr(asset_service, "upload", counting)
    _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :id", id=new)
    assert _run(new)["status"] == "complete"
    assert uploads == []
    assert {k: v for k, v in store.objects.items() if k.startswith(f"artifacts/{new}/assets/")} == stored
    assert {sha for _h, _r, sha in _refs(new)} == set(source["shas"].values())


def test_a_large_asset_fits_the_default_transfer_cap_and_an_archive_over_a_lower_cap_is_refused_clearly(
    state_backend, seeded_app_both, monkeypatch
):
    c, owner, _importer = _env(state_backend, seeded_app_both, monkeypatch)
    aid = c.post("/api/artifacts", json={"markdown": "# Film"}, headers=owner).json()["id"]
    data = b"\x00\x00\x00\x18ftypmp42" + b"\x07" * ((200 << 20) - 12)
    spool = asset_service.AssetSpool(10**10)
    spool.write(data)
    try:
        row, _created = asset_service.upload(
            artifact_id=aid,
            actor_id="analyst1",
            spool=spool,
            filename=None,
            authorize=lambda *_: None,
            store=_service().store,
        )
    finally:
        spool.discard()
    _version(c, owner, aid, f"# Film\n\n![clip](agnes-asset:{row['sha256']})\n", 1)

    archive = _export(c, owner, aid)
    manifest = _manifest(archive)
    assert [a["size"] for a in manifest["assets"]] == [len(data)]
    assert len(archive) < 512 << 20

    _limits(monkeypatch, max_transfer_bytes=100 << 20)
    refused = c.get(f"/api/artifacts/{aid}/archive", headers=owner)
    assert refused.status_code == 413
    detail = refused.json()["detail"]
    assert "max_transfer_bytes" in json.dumps(detail)


def test_a_resumed_import_takes_over_a_pending_asset_its_killed_attempt_left(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, owner, importer = _env(state_backend, seeded_app_both, monkeypatch)
    source = _source(c, owner)
    archive = _export(c, owner, source["id"])
    new = _post(c, importer, archive).json()["artifact_id"]
    from src.repositories import artifact_assets_repo

    sha = source["shas"]["new"]
    outcome, row = artifact_assets_repo().reserve(
        new,
        sha,
        size=len(source["bytes"]["new"]),
        media_type="image/png",
        media_class="image",
        filename=None,
        actor="admin1",
        holder=f"import:{new}",
        max_bytes=10**9,
        max_count=100,
        pending_ttl_s=21600,
        lease_ttl_s=86400,
    )
    assert outcome == "created" and row["state"] == "pending"
    assert _run(new)["status"] == "complete"
    done = artifact_assets_repo().get(new, sha)
    assert done["state"] == "ready" and done["generation"] != row["generation"]
    assert store.objects[done["object_key"]] == source["bytes"]["new"]


def test_abandoning_a_pending_asset_is_fenced_by_generation_and_by_the_import_lease(
    state_backend, seeded_app_both, monkeypatch
):
    c, owner, importer = _env(state_backend, seeded_app_both, monkeypatch)
    source = _source(c, owner)
    new = _post(c, importer, _export(c, owner, source["id"])).json()["artifact_id"]
    from src.repositories import artifact_assets_repo

    repo = artifact_assets_repo()
    sha = source["shas"]["new"]
    args = {
        "size": 300,
        "media_type": "image/png",
        "media_class": "image",
        "filename": None,
        "actor": "admin1",
        "holder": f"import:{new}",
        "max_bytes": 10**9,
        "max_count": 100,
        "lease_ttl_s": 86400,
    }
    _outcome, first = repo.reserve(new, sha, pending_ttl_s=21600, **args)
    _sql("UPDATE artifact_assets SET upload_expires_at = now() - interval '1 minute' WHERE artifact_id = :a", a=new)
    outcome, second = repo.reserve(new, sha, pending_ttl_s=21600, **args)
    assert outcome == "takeover" and second["generation"] != first["generation"]

    assert repo.abandon_pending(new, sha, first["generation"], lambda conn: None) is False
    assert repo.get(new, sha)["upload_expires_at"] == second["upload_expires_at"]

    def lost(conn):
        raise ImportAborted("lease_lost", "lost")

    with pytest.raises(ImportAborted):
        repo.abandon_pending(new, sha, second["generation"], lost)
    assert repo.get(new, sha)["upload_expires_at"] == second["upload_expires_at"]

    def fence(conn):
        reason = _service().repo.fence_import(conn, source["id"], "analyst1", "token", 300)
        if reason is not None:
            raise ImportAborted(reason, reason)

    with pytest.raises(ImportAborted):
        repo.abandon_pending(source["id"], sha, 1, fence)
    assert repo.abandon_pending(new, sha, second["generation"], lambda conn: None) is True
