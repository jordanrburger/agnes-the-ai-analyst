from __future__ import annotations

import hashlib

import pytest

from src.artifacts.errors import InsufficientLevel
from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifact_import_pg import (  # noqa: F401
    _artifacts_env,
    _auth,
    _knowledge,
    _pg,
    _sql,
    fake_store,
)

pytestmark = pytest.mark.pg_only

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
OCTET = {"Content-Type": "application/octet-stream"}


@pytest.fixture
def store(request) -> FakeObjectStore:
    return request.getfixturevalue("fake_store")


def _png(seed: int) -> bytes:
    return PNG + seed.to_bytes(4, "big") + b"\x01" * 200


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _setup(state_backend, seeded_app_both, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.repositories import artifacts_repo, users_repo

    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner = _auth(seeded_app_both["analyst_token"])
    made = c.post("/api/artifacts", json={"markdown": "# Images"}, headers=owner)
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    people = {}
    for uid in ("commenter1", "commenter2", "reader1", "stranger1"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
        people[uid] = _auth(create_access_token(uid, f"{uid}@test.com"))
    repo = artifacts_repo()
    with repo.engine.begin() as conn:
        repo.replace_user_grants(
            conn,
            aid,
            {"commenter1": "contribute", "commenter2": "contribute", "reader1": "read"},
            actor_id="analyst1",
        )
    return c, aid, owner, people


def _upload(c, aid: str, headers: dict, data: bytes):
    return c.post(f"/api/artifacts/{aid}/comment-images", content=data, headers={**headers, **OCTET})


def _comment(c, aid: str, headers: dict, body: str) -> str:
    made = c.post(f"/api/artifacts/{aid}/comments", json={"body": body}, headers=headers)
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _refs(aid: str) -> list[dict]:
    return _sql(
        "SELECT sha256, holder_kind, holder_id FROM artifact_asset_refs WHERE artifact_id = :a "
        "AND holder_kind IN ('comment_thread', 'comment_reply') ORDER BY holder_kind",
        a=aid,
    )


def test_only_someone_who_may_comment_can_upload_a_comment_image(state_backend, seeded_app_both, monkeypatch, store):
    from src.artifacts.service import service

    c, aid, _owner, people = _setup(state_backend, seeded_app_both, monkeypatch)
    data = _png(1)
    ok = _upload(c, aid, people["commenter1"], data)
    assert ok.status_code == 201, ok.text
    assert ok.json()["marker"] == f"agnes-asset:{_sha(data)}"
    assert ok.json()["media_type"] == "image/png"
    assert _upload(c, aid, people["commenter1"], data).status_code == 200

    _sql("UPDATE artifacts SET comments_open = false WHERE id = :a", a=aid)
    assert _upload(c, aid, people["reader1"], _png(2)).status_code == 403
    assert _upload(c, aid, people["stranger1"], _png(3)).status_code == 404
    assert c.post(f"/api/artifacts/{aid}/comment-images", content=_png(4), headers=OCTET).status_code == 401
    artifact = service().repo.get(aid)
    with pytest.raises(InsufficientLevel):
        service().comment_image_uploader(actor={}, artifact=artifact)

    _knowledge(monkeypatch, on=False)
    off = _upload(c, aid, people["commenter1"], _png(5))
    assert off.status_code == 404 and off.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"


def test_a_non_image_a_wrong_content_type_and_an_oversized_image_are_refused(
    state_backend, seeded_app_both, monkeypatch, store
):
    from app import instance_config

    c, aid, _owner, people = _setup(state_backend, seeded_app_both, monkeypatch)
    who = people["commenter1"]
    html = _upload(c, aid, who, b"<!doctype html><script>alert(1)</script>")
    assert html.status_code == 415 and html.json()["detail"]["error"] == "not_an_image"
    plain = c.post(
        f"/api/artifacts/{aid}/comment-images", content=_png(6), headers={**who, "Content-Type": "text/plain"}
    )
    assert plain.status_code == 415 and plain.json()["detail"]["error"] == "unsupported_media_type"

    real = instance_config.artifacts_limits
    monkeypatch.setattr(instance_config, "artifacts_limits", lambda: {**real(), "max_comment_image_bytes": 100})
    big = _upload(c, aid, who, _png(7))
    assert big.status_code == 413 and big.json()["detail"]["error"] == "image_too_large"
    monkeypatch.setattr(
        instance_config,
        "artifacts_limits",
        lambda: {**real(), "max_comment_image_bytes": 10485760, "max_asset_bytes": 100},
    )
    capped = _upload(c, aid, who, _png(8))
    assert capped.status_code == 413 and capped.json()["detail"]["error"] == "image_too_large"
    assert _sql("SELECT sha256 FROM artifact_assets WHERE artifact_id = :a", a=aid) == []


def test_an_image_is_served_only_to_people_who_can_see_its_thread(state_backend, seeded_app_both, monkeypatch, store):
    c, aid, owner, people = _setup(state_backend, seeded_app_both, monkeypatch)
    data = _png(8)
    marker = _upload(c, aid, people["commenter1"], data).json()["marker"]
    thread = _comment(c, aid, people["commenter1"], f"Look:\n\n![chart]({marker})")
    other = _comment(c, aid, owner, "No image here")
    sha = _sha(data)
    url = f"/api/artifacts/{aid}/comments/{thread}/images/{sha}"

    for who in (people["commenter1"], owner, people["reader1"]):
        shown = c.get(url, headers=who)
        assert shown.status_code == 200 and shown.content == data
    titled = _comment(c, aid, people["commenter1"], f"![chart]({marker} 'Screenshot')")
    assert c.get(f"/api/artifacts/{aid}/comments/{titled}/images/{sha}", headers=owner).status_code == 200
    assert shown.headers["content-type"] == "image/png"
    assert shown.headers["x-content-type-options"] == "nosniff"
    assert shown.headers["content-disposition"] == "inline"
    assert "private" in shown.headers["cache-control"]

    _sql("UPDATE artifacts SET comments_visible = false WHERE id = :a", a=aid)
    hidden = c.get(url, headers=people["reader1"])
    assert hidden.status_code == 404 and hidden.content == b""
    assert c.get(url, headers=people["stranger1"]).status_code == 404
    assert c.get(url, headers=owner).status_code == 200
    assert c.get(f"/api/artifacts/{aid}/comments/{other}/images/{sha}", headers=owner).status_code == 404
    assert c.get(f"/api/artifacts/{aid}/comments/{thread}/images/{'f' * 64}", headers=owner).status_code == 404


def test_citing_an_image_someone_else_uploaded_links_nothing(state_backend, seeded_app_both, monkeypatch, store):
    c, aid, owner, people = _setup(state_backend, seeded_app_both, monkeypatch)
    editor_asset = _png(9)
    put = c.put(f"/api/artifacts/{aid}/assets", content=editor_asset, headers={**owner, **OCTET})
    assert put.status_code == 201, put.text
    other_image = _png(10)
    _upload(c, aid, people["commenter2"], other_image)

    body = f"![a](agnes-asset:{_sha(editor_asset)}) ![b](agnes-asset:{_sha(other_image)})"
    thread = _comment(c, aid, people["commenter1"], body)

    assert _refs(aid) == []
    for sha in (_sha(editor_asset), _sha(other_image)):
        url = f"/api/artifacts/{aid}/comments/{thread}/images/{sha}"
        assert c.get(url, headers=people["commenter1"]).status_code == 404


def test_deleting_a_thread_removes_the_links_of_its_comment_and_replies(
    state_backend, seeded_app_both, monkeypatch, store
):
    c, aid, _owner, people = _setup(state_backend, seeded_app_both, monkeypatch)
    first, second = _png(11), _png(12)
    m1 = _upload(c, aid, people["commenter1"], first).json()["marker"]
    m2 = _upload(c, aid, people["commenter2"], second).json()["marker"]
    thread = _comment(c, aid, people["commenter1"], f"![one]({m1})")
    reply = c.post(
        f"/api/artifacts/{aid}/comments/{thread}/replies", json={"body": f"![two]({m2})"}, headers=people["commenter2"]
    )
    assert reply.status_code == 201, reply.text
    assert {r["holder_kind"] for r in _refs(aid)} == {"comment_thread", "comment_reply"}
    assert (
        c.get(f"/api/artifacts/{aid}/comments/{thread}/images/{_sha(second)}", headers=people["commenter1"]).status_code
        == 200
    )

    assert c.delete(f"/api/artifacts/{aid}/comments/{thread}", headers=people["commenter1"]).status_code == 204
    assert _refs(aid) == []
    unused = _sql("SELECT unused_since FROM artifact_assets WHERE artifact_id = :a", a=aid)
    assert len(unused) == 2 and all(row["unused_since"] is not None for row in unused)


def test_comment_image_uploads_have_their_own_hourly_budget(state_backend, seeded_app_both, monkeypatch, store):
    from app import instance_config

    c, aid, _owner, people = _setup(state_backend, seeded_app_both, monkeypatch)
    real = instance_config.artifacts_limits
    monkeypatch.setattr(instance_config, "artifacts_limits", lambda: {**real(), "max_comments_per_hour": 1})
    assert _upload(c, aid, people["commenter1"], _png(13)).status_code == 201
    refused = _upload(c, aid, people["commenter1"], _png(14))
    assert refused.status_code == 429 and refused.json()["detail"]["error"] == "quota_exceeded"
    assert (
        _sql("SELECT sha256 FROM artifact_assets WHERE artifact_id = :a AND sha256 = :s", a=aid, s=_sha(_png(14))) == []
    )
    assert _upload(c, aid, people["commenter2"], _png(15)).status_code == 201
    marker = f"agnes-asset:{_sha(_png(13))}"
    _comment(c, aid, people["commenter1"], f"![chart]({marker})")
