from __future__ import annotations

import hashlib
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.artifacts import assets as asset_service
from src.artifacts.errors import ArtifactError
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _knowledge,
    _one,
    _pg,
    _sql,
    fake_store,
)

pytestmark = pytest.mark.pg_only


@pytest.fixture
def store(request) -> FakeObjectStore:
    return request.getfixturevalue("fake_store")


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _png(seed: int, size: int = 200) -> bytes:
    return PNG + seed.to_bytes(4, "big") + b"\x01" * size


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _limits(monkeypatch, **over) -> None:
    from app import instance_config

    real = instance_config.artifacts_limits
    monkeypatch.setattr(instance_config, "artifacts_limits", lambda: {**real(), **over})


def _env(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def _artifact(c, tok, **extra) -> str:
    made = c.post("/api/artifacts", json={"markdown": "# Assets", **extra}, headers=tok)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _put(c, tok, aid: str, data, name: str | None = None, content_type: str = "application/octet-stream"):
    headers = {**tok, "Content-Type": content_type}
    if name:
        headers["X-Filename"] = name
    return c.put(f"/api/artifacts/{aid}/assets", content=data, headers=headers)


def _repo():
    from src.repositories import artifact_assets_repo

    return artifact_assets_repo()


def _spool(data: bytes) -> asset_service.AssetSpool:
    spool = asset_service.AssetSpool(10**9)
    spool.write(data)
    return spool


def _upload(aid: str, data: bytes, store, *, authorize=lambda *_: None, now=None):
    spool = _spool(data)
    try:
        return asset_service.upload(
            artifact_id=aid,
            actor_id="analyst1",
            spool=spool,
            filename=None,
            authorize=authorize,
            store=store,
            now=now,
        )
    finally:
        spool.discard()


def _row(aid: str, sha: str) -> dict | None:
    return _repo().get(aid, sha)


def _asset_keys(store: FakeObjectStore, aid: str) -> list[str]:
    return [k for k in store.objects if k.startswith(f"artifacts/{aid}/assets/")]


def _temp_files() -> set[str]:
    return {p.name for p in Path(tempfile.gettempdir()).glob("agnes-asset-*")}


def _age(aid: str, sha: str, days: int) -> None:
    old = datetime.now(UTC) - timedelta(days=days)
    _sql(
        "UPDATE artifact_assets SET unused_since = :t, uploaded_at = :t, created_at = :t "
        "WHERE artifact_id = :a AND sha256 = :s",
        t=old,
        a=aid,
        s=sha,
    )
    _sql("DELETE FROM artifact_asset_leases WHERE artifact_id = :a AND sha256 = :s", a=aid, s=sha)


@pytest.mark.parametrize(
    ("head", "media_type", "media_class"),
    [
        (b"\x89PNG\r\n\x1a\n", "image/png", "image"),
        (b"\xff\xd8\xff\xe0", "image/jpeg", "image"),
        (b"GIF89a", "image/gif", "image"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp", "image"),
        (b"\x00\x00\x00\x18ftypmp42", "video/mp4", "video"),
        (b"\x1a\x45\xdf\xa3\x01\x00\x00\x00B\x82webm", "video/webm", "video"),
        (b"OggS\x00\x02", "audio/ogg", "audio"),
        (b"ID3\x04\x00", "audio/mpeg", "audio"),
        (b"\xff\xfb\x90\x00", "audio/mpeg", "audio"),
        (b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>", "application/octet-stream", "file"),
        (b"<!doctype html><script>alert(1)</script>", "application/octet-stream", "file"),
        (b"%PDF-1.7", "application/octet-stream", "file"),
        (b"\x00\x00\x00\x18ftypheic", "application/octet-stream", "file"),
        (b"\xff\xf1\x50\x80", "application/octet-stream", "file"),
        (b"\xff\xfd\x90\x00", "application/octet-stream", "file"),
    ],
)
def test_server_sniffs_a_closed_allowlist_and_everything_else_is_an_opaque_file(head, media_type, media_class):
    assert asset_service.classify(head) == (media_type, media_class)


def test_upload_dedupes_lists_shows_and_deletes_through_the_api(state_backend, seeded_app_both, monkeypatch, store):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(1)
    sha = _sha(data)

    first = _put(c, tok, aid, data, name="../dir/shot.png", content_type="text/html")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["sha256"] == sha and body["marker"] == f"agnes-asset:{sha}"
    assert body["media_type"] == "image/png" and body["media_class"] == "image" and body["filename"] == "shot.png"
    generation = _one("SELECT generation FROM artifact_assets WHERE artifact_id = :a", a=aid)
    assert store.objects[f"artifacts/{aid}/assets/{sha}/{generation}"] == data

    again = _put(c, tok, aid, data)
    assert again.status_code == 200 and again.json()["sha256"] == sha
    assert len(_asset_keys(store, aid)) == 1

    listed = c.get(f"/api/artifacts/{aid}/assets", headers=tok).json()
    assert [row["sha256"] for row in listed["data"]] == [sha]
    assert listed["usage"]["count"] == 1 and listed["usage"]["bytes"] == len(data)
    assert listed["usage"]["max_count"] == 5000

    shown = c.get(f"/api/artifacts/{aid}/assets/{sha}", headers=tok).json()
    assert shown["references"] == 0 and shown["delete_after"] is not None
    assert c.get(f"/api/artifacts/{aid}/assets/{'0' * 64}", headers=tok).status_code == 404
    assert c.get(f"/api/artifacts/{aid}/assets/not-a-hash", headers=tok).status_code == 422

    assert c.delete(f"/api/artifacts/{aid}/assets/{sha}", headers=tok).status_code == 204
    assert c.delete(f"/api/artifacts/{aid}/assets/{sha}", headers=tok).status_code == 204
    assert _row(aid, sha)["state"] == "ready"
    assert c.delete(f"/api/artifacts/{aid}/assets/{'1' * 64}", headers=tok).status_code == 404


def test_html_named_png_and_svg_are_stored_as_opaque_files(state_backend, seeded_app_both, monkeypatch, store):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)

    html = _put(c, tok, aid, b"<html><script>alert(1)</script></html>", name="x.png", content_type="image/png")
    svg = _put(c, tok, aid, b"<svg onload='alert(1)'/>", name="x.svg", content_type="image/svg+xml")

    for response in (html, svg):
        assert response.status_code == 201
        assert response.json()["media_type"] == "application/octet-stream"
        assert response.json()["media_class"] == "file"


def test_oversized_body_stops_at_the_cap_leaves_nothing_behind(state_backend, seeded_app_both, monkeypatch, store, tmp_path):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    _limits(monkeypatch, max_asset_bytes=1000)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    before = _temp_files()

    declared = _put(c, tok, aid, _png(2, 2000))
    streamed = _put(c, tok, aid, (chunk for chunk in (_png(3, 800), b"\x02" * 800)))

    assert declared.status_code == 413 and streamed.status_code == 413
    assert _sql("SELECT 1 FROM artifact_assets WHERE artifact_id = :a", a=aid) == []
    assert _asset_keys(store, aid) == []
    assert _temp_files() - before == set()


def test_empty_body_and_control_characters_in_the_label_are_refused_before_storage(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)

    assert _put(c, tok, aid, b"").status_code == 400
    assert _put(c, tok, aid, _png(4), name="bad\x01name.png").status_code == 400
    assert _put(c, tok, aid, _png(4), name="   ").status_code == 400
    assert _sql("SELECT 1 FROM artifact_assets WHERE artifact_id = :a", a=aid) == []


def test_a_tiny_file_flood_is_stopped_by_the_count_limit(state_backend, seeded_app_both, monkeypatch, store):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    _limits(monkeypatch, max_assets_per_artifact=3)

    for seed in range(3):
        assert _put(c, tok, aid, _png(seed, 10)).status_code == 201
    refused = _put(c, tok, aid, _png(99, 10))

    assert refused.status_code == 413 and refused.json()["detail"]["error"] == "asset_count_exceeded"
    assert _put(c, tok, aid, _png(0, 10)).status_code == 200
    assert _repo().usage(aid)["count"] == 3


def test_concurrent_reservations_over_the_byte_quota_commit_only_what_fits(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    repo = _repo()
    barrier = threading.Barrier(6)
    outcomes: list[str] = []

    def reserve(seed: int) -> None:
        data = _png(seed, 380)
        barrier.wait()
        outcome, _ = repo.reserve(
            aid,
            _sha(data),
            size=len(data),
            media_type="image/png",
            media_class="image",
            filename=None,
            actor="analyst1",
            holder="upload:analyst1",
            max_bytes=1000,
            max_count=100,
            pending_ttl_s=1800,
            lease_ttl_s=60,
        )
        outcomes.append(outcome)

    threads = [threading.Thread(target=reserve, args=(seed,)) for seed in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert sorted(outcomes) == ["created", "created", "over_bytes", "over_bytes", "over_bytes", "over_bytes"]
    assert repo.usage(aid)["bytes"] <= 1000


def test_an_upload_that_overlaps_a_pending_one_is_counted_and_refused(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    _limits(monkeypatch, max_asset_bytes_per_artifact=500)
    in_put, release = threading.Event(), threading.Event()
    first, second = _png(10, 300), _png(11, 300)
    real_put = store.put_file

    def slow_put(path, key, md5):
        in_put.set()
        assert release.wait(10)
        real_put(path, key, md5)

    monkeypatch.setattr(store, "put_file", slow_put)
    result: dict = {}
    worker = threading.Thread(target=lambda: result.update(done=_upload(aid, first, store)))
    worker.start()
    assert in_put.wait(10)

    with pytest.raises(ArtifactError) as over:
        _upload(aid, second, store)
    with pytest.raises(ArtifactError) as same:
        _upload(aid, first, store)
    release.set()
    worker.join()

    assert over.value.code == "asset_quota_exceeded"
    assert same.value.code == "upload_in_progress" and same.value.status == 409
    assert result["done"][1] is True
    assert _upload(aid, first, store)[1] is False
    assert _row(aid, _sha(second)) is None


def test_failed_store_put_leaves_no_reservation_and_the_same_upload_succeeds_on_retry(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(20)

    store.fail_put = True
    failed = _put(c, tok, aid, data)
    assert failed.status_code == 503 and failed.json()["detail"]["error"] == "storage_failed"
    assert _row(aid, _sha(data)) is None and _asset_keys(store, aid) == []

    store.fail_put = False
    assert _put(c, tok, aid, data).status_code == 201


def test_a_commit_whose_response_was_lost_is_an_idempotent_retry(state_backend, seeded_app_both, monkeypatch, store):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(30)
    repo_class = type(_repo())
    real_finalize = repo_class.finalize

    def commit_then_lose(self, *args, **kwargs):
        real_finalize(self, *args, **kwargs)
        raise RuntimeError("connection reset after commit")

    monkeypatch.setattr(repo_class, "finalize", commit_then_lose)
    lost = _put(c, tok, aid, data)
    monkeypatch.setattr(repo_class, "finalize", real_finalize)

    assert lost.status_code == 503
    row = _row(aid, _sha(data))
    assert row["state"] == "ready" and row["object_key"] in store.objects

    retry = _put(c, tok, aid, data)
    assert retry.status_code == 200 and retry.json()["state"] == "ready"
    assert row["object_key"] in store.objects and len(_asset_keys(store, aid)) == 1


def test_an_abandoned_pending_upload_is_taken_over_and_the_stale_worker_cannot_touch_the_new_generation(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(40)
    sha = _sha(data)
    repo = _repo()
    long_ago = datetime.now(UTC) - timedelta(hours=3)
    outcome, stale = repo.reserve(
        aid,
        sha,
        size=len(data),
        media_type="image/png",
        media_class="image",
        filename=None,
        actor="analyst1",
        holder="upload:analyst1",
        max_bytes=10**9,
        max_count=10,
        pending_ttl_s=60,
        lease_ttl_s=60,
        now=long_ago,
    )
    assert outcome == "created"
    store.objects[stale["object_key"]] = b"half-written"

    row, created = _upload(aid, data, store)

    assert created is True and row["generation"] != stale["generation"] and row["object_key"] != stale["object_key"]
    assert repo.finalize(aid, sha, stale["generation"], holder="x", lease_ttl_s=60) is None
    assert repo.abort(aid, sha, stale["generation"]) == "released"
    assert store.objects[row["object_key"]] == data
    assert _row(aid, sha)["state"] == "ready" and _row(aid, sha)["generation"] == row["generation"]
    queued = [r["object_key"] for r in repo_outbox()]
    assert stale["object_key"] in queued and row["object_key"] not in queued


def repo_outbox() -> list[dict]:
    return _sql("SELECT object_key FROM artifact_blob_deletions WHERE done_at IS NULL")


def test_an_upload_of_a_hash_that_is_being_deleted_is_refused_and_leaves_the_row_alone(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(50)
    sha = _sha(data)
    _upload(aid, data, store)
    _age(aid, sha, 30)
    now = datetime.now(UTC)
    assert _repo().claim_for_delete(aid, sha, now - timedelta(days=7), now) is not None

    refused = _put(c, tok, aid, data)

    assert refused.status_code == 409 and refused.json()["detail"]["error"] == "asset_deleting"
    assert _row(aid, sha)["state"] == "deleting"
    assert c.delete(f"/api/artifacts/{aid}/assets/{sha}", headers=tok).status_code == 404


def test_gc_claims_only_what_is_unused_unleased_and_past_the_grace_period(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    repo = _repo()
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=7)
    leased, referenced, plain = _png(60), _png(61), _png(62)
    for data in (leased, referenced, plain):
        _upload(aid, data, store)
        _age(aid, _sha(data), 30)
    _sql(
        "INSERT INTO artifact_asset_leases (artifact_id, sha256, holder, expires_at) VALUES (:a, :s, 'h', :e)",
        a=aid,
        s=_sha(leased),
        e=now + timedelta(hours=1),
    )
    _sql(
        "INSERT INTO artifact_asset_refs (artifact_id, sha256, holder_kind, holder_id, revision) "
        "VALUES (:a, :s, 'revision', 'home', 1)",
        a=aid,
        s=_sha(referenced),
    )

    assert repo.candidates(cutoff, now, 10) == [(aid, _sha(plain))]
    assert repo.claim_for_delete(aid, _sha(leased), cutoff, now) is None
    assert repo.claim_for_delete(aid, _sha(referenced), cutoff, now) is None
    assert repo.claim_for_delete(aid, _sha(plain), cutoff, now) is not None
    assert repo.claim_for_delete(aid, _sha(plain), cutoff, now) is None


def test_a_reference_inserted_while_gc_waits_for_the_artifact_lock_wins(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(70)
    sha = _sha(data)
    _upload(aid, data, store)
    _age(aid, sha, 30)
    import sqlalchemy as sa

    from src.db_pg import get_engine

    now = datetime.now(UTC)
    claimed: list = []
    with get_engine().connect() as holder:
        trans = holder.begin()
        holder.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :a FOR UPDATE"), {"a": aid})
        holder.execute(
            sa.text(
                "INSERT INTO artifact_asset_refs (artifact_id, sha256, holder_kind, holder_id, revision) "
                "VALUES (:a, :s, 'revision', 'home', 1)"
            ),
            {"a": aid, "s": sha},
        )
        gc = threading.Thread(
            target=lambda: claimed.append(_repo().claim_for_delete(aid, sha, now - timedelta(days=7), now))
        )
        gc.start()
        gc.join(0.5)
        assert gc.is_alive()
        trans.commit()
    gc.join(10)

    assert claimed == [None] and _row(aid, sha)["state"] == "ready"


def test_a_delayed_delete_of_an_old_generation_cannot_hit_a_re_upload(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.gc import drain_blob_deletions, gc_assets
    from src.repositories import artifacts_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(80)
    sha = _sha(data)
    first, _ = _upload(aid, data, store)
    _age(aid, sha, 30)
    now = datetime.now(UTC)

    done = gc_assets(assets=_repo(), store=store, grace_days=7, now=now)
    assert done["assets_claimed"] == 1 and done["assets_deleted"] == 1
    assert _row(aid, sha) is None and first["object_key"] not in store.objects

    second, created = _upload(aid, data, store)
    assert created is True and second["object_key"] != first["object_key"]
    drain_blob_deletions(repo=artifacts_repo(), store=store)
    store.delete_object(first["object_key"])

    assert store.objects[second["object_key"]] == data
    assert _row(aid, sha)["state"] == "ready"


def test_the_last_reference_going_away_restarts_the_grace_period_instead_of_using_the_age_of_the_asset(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(90)
    sha = _sha(data)
    _upload(aid, data, store)
    _age(aid, sha, 400)
    _sql("UPDATE artifact_assets SET unused_since = NULL WHERE artifact_id = :a", a=aid)
    now = datetime.now(UTC)
    cutoff = now - timedelta(days=7)
    repo = _repo()
    assert repo.candidates(cutoff, now, 10) == []

    assert c.delete(f"/api/artifacts/{aid}/assets/{sha}", headers=tok).status_code == 204

    assert repo.candidates(cutoff, now, 10) == []
    assert repo.candidates(now + timedelta(days=8) - timedelta(days=7), now + timedelta(days=8), 10) == [(aid, sha)]


def test_reconcile_never_deletes_an_asset_key_and_reports_a_missing_one(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.gc import reconcile
    from src.repositories import artifacts_repo, design_systems_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    kept, lost = _png(100), _png(101)
    kept_row, _ = _upload(aid, kept, store)
    lost_row, _ = _upload(aid, lost, store)
    stray_asset = f"artifacts/{aid}/assets/{'a' * 64}/999"
    stray_other = f"artifacts/{aid}/stray.bin"
    store.objects[stray_asset] = b"x"
    store.objects[stray_other] = b"x"
    del store.objects[lost_row["object_key"]]
    for key in store.objects:
        store.modified[key] = datetime.now(UTC) - timedelta(days=10)

    out = reconcile(repo=artifacts_repo(), store=store, grace_seconds=900, design_systems_repo=design_systems_repo())

    assert kept_row["object_key"] in store.objects and stray_asset in store.objects
    assert stray_other not in store.objects
    assert out["missing_assets"] == [lost_row["object_key"]] and lost_row["object_key"] not in out["missing"]


def test_purge_removes_every_generation_of_every_asset(state_backend, seeded_app_both, monkeypatch, store):
    from src.artifacts.gc import drain_blob_deletions
    from src.repositories import artifacts_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    one, _ = _upload(aid, _png(110), store)
    two, _ = _upload(aid, _png(111), store)
    stale_generation = f"artifacts/{aid}/assets/{one['sha256']}/1"
    store.objects[stale_generation] = b"stale worker leftover"

    assert c.delete(f"/api/artifacts/{aid}", headers=tok).status_code == 204
    assert c.delete(f"/api/artifacts/{aid}/purge", headers=tok).status_code == 204
    drain_blob_deletions(repo=artifacts_repo(), store=store, limit=500)

    assert _asset_keys(store, aid) == [] and two["object_key"] not in store.objects
    assert _sql("SELECT 1 FROM artifact_assets WHERE artifact_id = :a", a=aid) == []


def test_switch_off_hides_every_route_but_gc_keeps_maintaining_existing_assets(
    state_backend, seeded_app_both, monkeypatch, store
):
    from app.worker.kinds import _run_artifacts_reserved_expire

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(120)
    sha = _sha(data)
    row, _ = _upload(aid, data, store)
    _age(aid, sha, 30)
    _knowledge(monkeypatch, on=False)

    responses = [
        _put(c, tok, aid, _png(121)),
        c.get(f"/api/artifacts/{aid}/assets", headers=tok),
        c.get(f"/api/artifacts/{aid}/assets/{sha}", headers=tok),
        c.delete(f"/api/artifacts/{aid}/assets/{sha}", headers=tok),
    ]
    assert [r.status_code for r in responses] == [404, 404, 404, 404]
    assert {r.json()["detail"]["error"] for r in responses} == {"artifact_knowledge_spaces_disabled"}

    result = _run_artifacts_reserved_expire({})

    assert result["assets_deleted"] == 1 and _row(aid, sha) is None and row["object_key"] not in store.objects


def test_the_switch_going_off_between_the_body_and_the_reservation_reserves_nothing(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(130)
    spool = _spool(data)
    _knowledge(monkeypatch, on=False)

    try:
        with pytest.raises(ArtifactError) as refused:
            asset_service.upload(
                artifact_id=aid, actor_id="analyst1", spool=spool, filename=None, authorize=lambda *_: None, store=store
            )
    finally:
        spool.discard()

    assert refused.value.code == "artifact_knowledge_spaces_disabled"
    assert _row(aid, _sha(data)) is None and _asset_keys(store, aid) == []


def test_the_switch_going_off_after_the_reservation_lets_the_started_upload_finish_cleanly(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(131)
    real_put = store.put_file

    def put_then_switch_off(path, key, md5):
        real_put(path, key, md5)
        _knowledge(monkeypatch, on=False)

    monkeypatch.setattr(store, "put_file", put_then_switch_off)

    row, created = _upload(aid, data, store)

    assert created is True and _row(aid, _sha(data))["state"] == "ready" and row["object_key"] in store.objects


def test_access_revoked_before_the_reservation_or_before_the_commit_stores_nothing(
    state_backend, seeded_app_both, monkeypatch, store
):
    from app.api.artifact_assets import _authorizer
    from src.artifacts.service import service
    from src.repositories import artifacts_repo, users_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    users_repo().create(id="editor1", email="editor@test.com", name="Editor")
    editor = {"id": "editor1", "email": "editor@test.com"}
    repo = artifacts_repo()

    def grant(level: dict) -> None:
        with repo.engine.begin() as conn:
            repo.replace_user_grants(conn, aid, level, actor_id="analyst1")

    authorize = _authorizer(service(), editor, aid)
    grant({"editor1": "manage"})
    assert _upload(aid, _png(140), store, authorize=authorize)[1] is True

    grant({})
    with pytest.raises(ArtifactError):
        _upload(aid, _png(141), store, authorize=authorize)
    assert _row(aid, _sha(_png(141))) is None

    grant({"editor1": "manage"})
    real_put = store.put_file

    def revoke_during_put(path, key, md5):
        real_put(path, key, md5)
        grant({})

    monkeypatch.setattr(store, "put_file", revoke_during_put)
    with pytest.raises(ArtifactError):
        _upload(aid, _png(142), store, authorize=authorize)
    assert _row(aid, _sha(_png(142))) is None
    assert all(_sha(_png(140)) in key for key in _asset_keys(store, aid))


def test_a_reader_and_a_stranger_get_the_same_answer_for_a_known_and_an_unknown_hash(
    state_backend, seeded_app_both, monkeypatch, store
):
    from app.auth.jwt import create_access_token
    from src.repositories import artifacts_repo, users_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(150)
    sha = _sha(data)
    _upload(aid, data, store)
    users_repo().create(id="reader1", email="reader@test.com", name="Reader")
    users_repo().create(id="stranger1", email="stranger@test.com", name="Stranger")
    reader = _auth(create_access_token("reader1", "reader@test.com"))
    stranger = _auth(create_access_token("stranger1", "stranger@test.com"))
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, aid, {"reader1": "read"}, actor_id="analyst1")

    def probe(headers: dict, known: str) -> list[tuple[int, dict]]:
        base = f"/api/artifacts/{aid}/assets"
        calls = [c.get(f"{base}/{known}", headers=headers), c.delete(f"{base}/{known}", headers=headers)]
        calls.append(c.put(base, content=_png(151), headers={**headers, "Content-Type": "application/octet-stream"}))
        return [(r.status_code, r.json()) for r in calls[:2]] + [(calls[2].status_code, calls[2].json())]

    for who in (reader, stranger):
        assert probe(who, sha) == probe(who, "f" * 64)
    assert {status for status, _ in probe(stranger, sha)} == {404}
    assert {status for status, _ in probe(reader, sha)} == {403}
    assert _row(aid, _sha(_png(151))) is None and _row(aid, sha)["state"] == "ready"


def test_preview_streams_a_ready_asset_to_an_editor_and_answers_404_to_everyone_else(
    state_backend, seeded_app_both, monkeypatch, store
):
    from app.auth.jwt import create_access_token
    from src.repositories import artifacts_repo, users_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(160)
    sha = _sha(data)
    _upload(aid, data, store)
    users_repo().create(id="reader2", email="reader2@test.com", name="Reader")
    users_repo().create(id="stranger2", email="stranger2@test.com", name="Stranger")
    reader = _auth(create_access_token("reader2", "reader2@test.com"))
    stranger = _auth(create_access_token("stranger2", "stranger2@test.com"))
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, aid, {"reader2": "read"}, actor_id="analyst1")
    url = f"/api/artifacts/{aid}/assets/{sha}/preview"

    whole = c.get(url, headers=tok)
    assert whole.status_code == 200 and whole.content == data
    assert whole.headers["content-type"] == "image/png"
    assert whole.headers["cache-control"] == "private, no-store"
    assert whole.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in whole.headers["content-security-policy"]

    part = c.get(url, headers={**tok, "Range": "bytes=0-3"})
    assert part.status_code == 206 and part.content == data[:4]

    unknown = c.get(f"/api/artifacts/{aid}/assets/{'f' * 64}/preview", headers=tok)
    assert unknown.status_code == 404 and unknown.content == b""
    for who in (reader, stranger):
        denied = c.get(url, headers=who)
        assert denied.status_code == 404
        assert c.get(f"/api/artifacts/{aid}/assets/{'f' * 64}/preview", headers=who).status_code == 404


def test_preview_answers_404_to_an_editor_whose_access_was_revoked(state_backend, seeded_app_both, monkeypatch, store):
    from app.auth.jwt import create_access_token
    from src.repositories import artifacts_repo, users_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(170)
    sha = _sha(data)
    _upload(aid, data, store)
    users_repo().create(id="editor3", email="editor3@test.com", name="Editor")
    editor = _auth(create_access_token("editor3", "editor3@test.com"))
    repo = artifacts_repo()
    url = f"/api/artifacts/{aid}/assets/{sha}/preview"
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, aid, {"editor3": "manage"}, actor_id="analyst1")
    assert c.get(url, headers=editor).status_code == 200
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, aid, {}, actor_id="analyst1")
    assert c.get(url, headers=editor).status_code == 404


def test_the_cli_uploads_lists_shows_and_deletes_an_asset(
    state_backend, seeded_app_both, cli_client_both, monkeypatch, store, tmp_path
):
    invoke = cli_client_both["invoke"]
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    path = tmp_path / "pic.png"
    path.write_bytes(_png(160))
    sha = _sha(path.read_bytes())

    uploaded = invoke(["artifact", "asset", "upload", aid, str(path), "--json"])
    assert uploaded.exit_code == 0, uploaded.output
    assert f"agnes-asset:{sha}" in uploaded.output
    listed = invoke(["artifact", "asset", "list", aid])
    assert sha in listed.output and "1/5000 assets" in listed.output
    shown = invoke(["artifact", "asset", "show", aid, sha])
    assert shown.exit_code == 0 and "used by 0" in shown.output
    deleted = invoke(["artifact", "asset", "delete", aid, sha])
    assert deleted.exit_code == 0 and "deleted after" in deleted.output


def test_too_many_uploads_at_once_are_told_to_retry(state_backend, seeded_app_both, monkeypatch, store):
    _env(state_backend, seeded_app_both, monkeypatch)
    _limits(monkeypatch, max_concurrent_asset_uploads=1)

    with asset_service.upload_slot(), pytest.raises(ArtifactError) as busy, asset_service.upload_slot():
        pass
    assert busy.value.status == 429 and busy.value.code == "too_many_uploads"
    with asset_service.upload_slot():
        pass


def test_a_label_is_decoded_cleaned_of_bidi_controls_and_never_dot_segments():
    assert asset_service.clean_filename("p%C5%99%C3%ADloha.png") == "p\u0159\u00edloha.png"
    assert asset_service.clean_filename("a\u202egnp.exe") == "agnp.exe"
    for bad in ("..", ".", "\u202e", "%2e%2e", "dir/..", "%FF"):
        with pytest.raises(ArtifactError):
            asset_service.clean_filename(bad)


def test_the_cli_uploads_a_file_with_a_non_ascii_name(
    state_backend, seeded_app_both, cli_client_both, monkeypatch, store, tmp_path
):
    invoke = cli_client_both["invoke"]
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    path = tmp_path / "p\u0159\u00edloha.png"
    path.write_bytes(_png(170))

    uploaded = invoke(["artifact", "asset", "upload", aid, str(path), "--json"])

    assert uploaded.exit_code == 0, uploaded.output
    assert _row(aid, _sha(path.read_bytes()))["filename"] == "p\u0159\u00edloha.png"


def test_an_editor_revoked_while_waiting_for_the_artifact_lock_cannot_mutate(
    state_backend, seeded_app_both, monkeypatch, store
):
    import sqlalchemy as sa

    from app.api.artifact_assets import _authorizer
    from src.artifacts.service import service
    from src.db_pg import get_engine
    from src.repositories import artifacts_repo, users_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    kept = _png(180)
    _upload(aid, kept, store)
    unused_before = _row(aid, _sha(kept))["unused_since"]
    users_repo().create(id="editor2", email="editor2@test.com", name="Editor Two")
    editor = {"id": "editor2", "email": "editor2@test.com"}
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, aid, {"editor2": "manage"}, actor_id="analyst1")
    authorize = _authorizer(service(), editor, aid)
    data = _png(181)
    failures: list = []

    def attempt(call) -> None:
        try:
            call()
        except ArtifactError as exc:
            failures.append(exc)

    with get_engine().connect() as holder:
        trans = holder.begin()
        holder.execute(sa.text("SELECT 1 FROM artifacts WHERE id = :a FOR UPDATE"), {"a": aid})
        uploading = threading.Thread(target=attempt, args=(lambda: _upload(aid, data, store, authorize=authorize),))
        unmarking = threading.Thread(
            target=attempt, args=(lambda: _repo().mark_unused(aid, _sha(kept), guard=authorize),)
        )
        uploading.start()
        unmarking.start()
        uploading.join(0.5)
        assert uploading.is_alive() and unmarking.is_alive()
        repo.replace_user_grants(holder, aid, {}, actor_id="analyst1")
        trans.commit()
    uploading.join(10)
    unmarking.join(10)

    assert len(failures) == 2
    assert _row(aid, _sha(data)) is None and _row(aid, _sha(kept))["unused_since"] == unused_before
    pending = _repo()
    outcome, row = pending.reserve(
        aid,
        _sha(data),
        size=len(data),
        media_type="image/png",
        media_class="image",
        filename=None,
        actor="analyst1",
        holder="h",
        max_bytes=10**9,
        max_count=10,
        pending_ttl_s=60,
        lease_ttl_s=60,
    )
    assert outcome == "created"

    def refuse(*_) -> None:
        raise ArtifactError("insufficient_level", 403, "revoked")

    with pytest.raises(ArtifactError):
        pending.finalize(aid, _sha(data), row["generation"], holder="h", lease_ttl_s=60, guard=refuse)
    assert _row(aid, _sha(data))["state"] == "pending"


def test_a_late_write_that_lost_its_row_is_swept_once_old_enough_and_nothing_else_is(
    state_backend, seeded_app_both, monkeypatch, store
):
    from src.artifacts.gc import gc_assets

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    live, _ = _upload(aid, _png(190), store)
    now = datetime.now(UTC)
    sha = "b" * 64
    prefix = f"artifacts/{aid}/assets/{sha}"
    old_orphan, young_orphan, unknown_age = f"{prefix}/1", f"{prefix}/2", f"{prefix}/3"
    wrong_generation = f"artifacts/{aid}/assets/{live['sha256']}/{int(live['generation']) + 1000}"
    for key in (old_orphan, young_orphan, unknown_age, wrong_generation):
        store.objects[key] = b"late write"
    long_ago = now - timedelta(hours=13)
    store.modified[old_orphan] = long_ago
    store.modified[wrong_generation] = long_ago
    store.modified[live["object_key"]] = long_ago
    store.modified[young_orphan] = now - timedelta(minutes=5)
    store.modified.pop(unknown_age, None)

    result = gc_assets(assets=_repo(), store=store, grace_days=7, now=now)

    assert result["asset_orphans_deleted"] == 2
    assert old_orphan not in store.objects and wrong_generation not in store.objects
    assert young_orphan in store.objects and unknown_age in store.objects and live["object_key"] in store.objects


def test_the_guard_reads_the_artifact_inside_the_mutation_transaction(
    state_backend, seeded_app_both, monkeypatch, store
):
    import sqlalchemy as sa

    from app.api.artifact_assets import _authorizer
    from src.artifacts.service import service
    from src.db_pg import get_engine

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    owner = {"id": "analyst1", "email": "analyst@test.com"}
    authorize = _authorizer(service(), owner, aid)
    seen: list = []
    repo_class = type(_repo())
    real = repo_class.finalize

    def spy(self, *args, guard=None, **kwargs):
        def wrapped(conn):
            seen.append(conn.in_transaction())
            guard(conn)

        return real(self, *args, guard=wrapped, **kwargs)

    monkeypatch.setattr(repo_class, "finalize", spy)
    _upload(aid, _png(200), store, authorize=authorize)
    assert seen == [True]

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'admin1' WHERE id = :a"), {"a": aid})
        authorize()
        with pytest.raises(ArtifactError):
            authorize(conn)


def test_the_orphan_sweep_reaches_keys_far_past_the_first_batch(state_backend, seeded_app_both, monkeypatch, store):
    from src.artifacts.gc import gc_assets

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    now = datetime.now(UTC)
    for n in range(1200):
        key = f"artifacts/{aid}/assets/{'c' * 64}/{n}"
        store.objects[key] = b"x"
        store.modified[key] = now - timedelta(minutes=1)
    last = f"artifacts/{aid}/assets/{'f' * 64}/1"
    store.objects[last] = b"x"
    store.modified[last] = now - timedelta(hours=13)

    result = gc_assets(assets=_repo(), store=store, grace_days=7, now=now, limit=5)

    assert result["asset_orphans_deleted"] == 1 and last not in store.objects
    assert len([k for k in store.objects if "c" * 64 in k]) == 1200


def test_the_guard_of_a_non_owner_editor_and_a_content_grant_agent_opens_no_second_connection(
    state_backend, seeded_app_both, monkeypatch, store
):
    import sqlalchemy as sa

    from app.api.artifact_assets import _authorizer
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts.service import service
    from src.db_pg import get_engine
    from src.repositories import agents_repo, artifact_agent_content_grants_repo, artifacts_repo, users_repo

    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    users_repo().create(id="editor3", email="editor3@test.com", name="Editor Three")
    agents_repo().create(id="agt_assets", owner_user_id="analyst1", name="Assets", slug="assets-bot")
    artifact_agent_content_grants_repo().grant(aid, "agt_assets", "analyst1")
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(conn, aid, {"editor3": "manage"}, actor_id="analyst1")
    editor = {"id": "editor3", "email": "editor3@test.com"}
    agent = AgentPrincipal(
        session_id="s",
        agent_id="agt_assets",
        owner_user_id="analyst1",
        owner_email="analyst@test.com",
        intersection={"artifact": frozenset({aid})},
    )
    checkouts: list[int] = []
    sa.event.listen(get_engine(), "checkout", lambda *_: checkouts.append(1))

    def reserve_with(who, seed: int) -> int:
        data = _png(seed)
        guard = _authorizer(service(), who, aid)
        before = len(checkouts)
        outcome, _ = _repo().reserve(
            aid,
            _sha(data),
            size=len(data),
            media_type="image/png",
            media_class="image",
            filename=None,
            actor="analyst1",
            holder="h",
            max_bytes=10**9,
            max_count=100,
            pending_ttl_s=60,
            lease_ttl_s=60,
            guard=guard,
        )
        assert outcome == "created"
        return len(checkouts) - before

    assert reserve_with(editor, 210) == 1
    assert reserve_with(agent, 211) == 1


def test_uploading_an_unused_asset_again_restarts_its_grace_period(state_backend, seeded_app_both, monkeypatch, store):
    c, tok = _env(state_backend, seeded_app_both, monkeypatch)
    aid = _artifact(c, tok)
    data = _png(91)
    sha = _sha(data)
    _upload(aid, data, store)
    _sql(
        "UPDATE artifact_assets SET unused_since = :old WHERE artifact_id = :a",
        a=aid,
        old=datetime.now(UTC) - timedelta(days=6),
    )
    _upload(aid, data, store)
    now = datetime.now(UTC) + timedelta(days=2)
    assert _repo().candidates(now - timedelta(days=7), now, 10) == []
