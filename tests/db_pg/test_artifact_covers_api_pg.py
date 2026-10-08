from __future__ import annotations

import base64
from io import BytesIO

import pytest
from PIL import Image

from tests.artifacts.fakes import FakeObjectStore


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _image_url(size=(900, 500), color=(30, 90, 200), fmt="PNG") -> str:
    buffer = BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return f"data:image/{fmt.lower()};base64,{base64.b64encode(buffer.getvalue()).decode()}"


def _html_with_og(url: str) -> str:
    return (
        "<!doctype html><html><head><title>Deck</title>"
        f'<meta property="og:image" content="{url}"></head><body><h1>Deck</h1></body></html>'
    )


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


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")


def _other_token() -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="other1", email="other@test.com", name="Other")
    return create_access_token("other1", "other@test.com")


def _make(client, tok, **body) -> dict:
    response = client.post("/api/artifacts", json={"markdown": "# Cover test\n\nbody", **body}, headers=tok)
    assert response.status_code == 201, response.text
    return response.json()


def _pending_deletions() -> list[str]:
    from src.repositories import artifacts_repo

    return [row["object_key"] for row in artifacts_repo().pending_blob_deletions(limit=500)]


def test_new_artifact_gets_a_generated_cover(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)

    detail = c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()
    assert detail["cover_source"] == "generated"
    assert detail["cover_url"].startswith(f"/api/artifacts/{pub['id']}/cover?h=")

    response = c.get(detail["cover_url"], headers=tok)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.headers["cache-control"] == "private, max-age=300"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert Image.open(BytesIO(response.content)).size == (1200, 630)
    assert [k for k in fake_store.objects if "/card/" in k]


def test_generated_card_is_cached_and_stale_cards_are_swept_by_reconcile(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    url = f"/api/artifacts/{pub['id']}/cover"

    first = c.get(url, headers=tok).content
    cards = [k for k in fake_store.objects if "/card/" in k]
    assert len(cards) == 1
    assert c.get(url, headers=tok).content == first
    assert [k for k in fake_store.objects if "/card/" in k] == cards

    url_before = c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["cover_url"]
    assert c.patch(f"/api/artifacts/{pub['id']}", json={"title": "Renamed"}, headers=tok).status_code == 200
    assert c.get(url, headers=tok).content != first
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["cover_url"] != url_before
    assert cards[0] not in _pending_deletions()

    from src.artifacts.gc import reconcile
    from src.repositories import artifacts_repo

    all_cards = [k for k in fake_store.objects if "/card/" in k]
    assert len(all_cards) == 2
    reconcile(repo=artifacts_repo(), store=fake_store, grace_seconds=0)
    remaining = [k for k in fake_store.objects if "/card/" in k]
    assert remaining == [k for k in all_cards if k != cards[0]]
    assert c.get(url, headers=tok).status_code == 200
    assert [k for k in fake_store.objects if "/card/" in k] == remaining


def test_older_row_render_never_queues_the_newer_card(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from app.api.artifacts import _service
    from src.repositories import artifacts_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    url = f"/api/artifacts/{pub['id']}/cover"
    c.get(url, headers=tok)
    old_row = artifacts_repo().get(pub["id"])
    assert c.patch(f"/api/artifacts/{pub['id']}", json={"title": "Renamed"}, headers=tok).status_code == 200
    c.get(url, headers=tok)
    newer = [k for k in fake_store.objects if "/card/" in k]
    assert len(newer) == 2

    service = _service()
    service._card_bytes(service.cover_row(old_row))
    assert _pending_deletions() == []
    assert all(k in fake_store.objects for k in newer)


def test_put_cover_sets_the_author_cover(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)

    response = c.put(f"/api/artifacts/{pub['id']}/cover", json={"image": _image_url()}, headers=tok)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cover_source"] == "author"
    assert body["cover_url"].startswith(f"/api/artifacts/{pub['id']}/cover?h=")

    image = c.get(body["cover_url"], headers=tok)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    assert Image.open(BytesIO(image.content)).size == (1200, 630)

    detail = c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()
    assert (detail["cover_source"], detail["cover_url"]) == (body["cover_source"], body["cover_url"])
    (listed,) = [r for r in c.get("/api/artifacts", headers=tok).json()["data"] if r["id"] == pub["id"]]
    assert (listed["cover_source"], listed["cover_url"]) == (body["cover_source"], body["cover_url"])

    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["head_version"] == 1


def test_replacing_the_cover_queues_the_old_blob_and_changes_the_url(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    url = f"/api/artifacts/{pub['id']}/cover"

    first = c.put(url, json={"image": _image_url(color=(255, 0, 0))}, headers=tok).json()
    (first_key,) = [k for k in fake_store.objects if "/cover/" in k]
    second = c.put(url, json={"image": _image_url(color=(0, 255, 0))}, headers=tok).json()

    assert first["cover_url"] != second["cover_url"]
    assert first_key in _pending_deletions()
    keys = [k for k in fake_store.objects if "/cover/" in k]
    assert first_key in keys and len(keys) == 2
    assert first_key.rsplit("/", 1)[0] == keys[0].rsplit("/", 1)[0]


def test_cover_change_does_not_publish_a_version_or_touch_updated_at(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import artifacts_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    before = artifacts_repo().get(pub["id"])
    c.put(f"/api/artifacts/{pub['id']}/cover", json={"image": _image_url()}, headers=tok)
    after = artifacts_repo().get(pub["id"])
    assert after["head_version"] == before["head_version"] == 1
    assert after["updated_at"] == before["updated_at"]
    assert after["cover_key"] and after["cover_sha256"] and after["cover_updated_at"]


def test_delete_cover_falls_back_and_queues_the_blob(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    url = f"/api/artifacts/{pub['id']}/cover"
    c.put(url, json={"image": _image_url()}, headers=tok)
    (key,) = [k for k in fake_store.objects if "/cover/" in k]

    response = c.delete(url, headers=tok)
    assert response.status_code == 200, response.text
    assert response.json()["cover_source"] == "generated"
    assert key in _pending_deletions()
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["cover_source"] == "generated"
    assert c.delete(url, headers=tok).json()["cover_source"] == "generated"


def test_extracted_cover_comes_from_the_head_version(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from src.repositories import artifacts_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": _html_with_og(_image_url())}, headers=tok).json()
    assert pub["head_version"] == 1

    version = artifacts_repo().get_version(pub["id"], 1)
    assert version["cover_key"] == f"artifacts/{pub['id']}/v1/cover.jpg"
    assert version["cover_sha256"]
    assert version["cover_key"] in fake_store.objects

    detail = c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()
    assert detail["cover_source"] == "extracted"
    image = c.get(detail["cover_url"], headers=tok)
    assert image.headers["content-type"] == "image/jpeg"
    assert Image.open(BytesIO(image.content)).size == (1200, 630)

    (listed,) = [r for r in c.get("/api/artifacts", headers=tok).json()["data"] if r["id"] == pub["id"]]
    assert listed["cover_source"] == "extracted"
    assert "head_cover_key" not in listed


def test_new_head_without_an_image_returns_to_the_generated_card(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": _html_with_og(_image_url())}, headers=tok).json()
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["cover_source"] == "extracted"

    submitted = c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"html": "<html><body>plain</body></html>", "base_version": 1},
        headers=tok,
    )
    assert submitted.status_code in (200, 201), submitted.text
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["cover_source"] == "generated"


def test_author_cover_wins_over_extracted_and_survives_a_publish(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": _html_with_og(_image_url())}, headers=tok).json()
    put = c.put(f"/api/artifacts/{pub['id']}/cover", json={"image": _image_url(color=(1, 2, 3))}, headers=tok)
    assert put.json()["cover_source"] == "author"

    c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"html": _html_with_og(_image_url(color=(9, 9, 9))), "base_version": 1},
        headers=tok,
    )
    detail = c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()
    assert detail["cover_source"] == "author"
    assert detail["cover_url"] == put.json()["cover_url"]


def test_extraction_failure_never_fails_the_publish(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)

    def boom(html):
        raise RuntimeError("decoder exploded")

    monkeypatch.setattr("src.artifacts.covers.extract_cover", boom)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    response = c.post("/api/artifacts", json={"html": _html_with_og(_image_url())}, headers=tok)
    assert response.status_code == 201, response.text
    assert c.get(f"/api/artifacts/{response.json()['id']}", headers=tok).json()["cover_source"] == "generated"


def test_deleting_a_version_queues_its_extracted_cover(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": _html_with_og(_image_url())}, headers=tok).json()
    c.post(
        f"/api/artifacts/{pub['id']}/versions",
        json={"html": "<html><body>two</body></html>", "base_version": 1},
        headers=tok,
    )
    assert c.delete(f"/api/artifacts/{pub['id']}/versions/1", headers=tok).status_code == 204
    assert f"artifacts/{pub['id']}/v1/cover.jpg" in _pending_deletions()


def test_purge_queues_every_cover_blob(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": _html_with_og(_image_url())}, headers=tok).json()
    c.put(f"/api/artifacts/{pub['id']}/cover", json={"image": _image_url()}, headers=tok)
    plain = _make(c, tok)
    c.get(f"/api/artifacts/{plain['id']}/cover", headers=tok)
    expected = [k for k in fake_store.objects if f"artifacts/{pub['id']}/" in k and "/cover" in k]
    expected += [k for k in fake_store.objects if f"artifacts/{plain['id']}/card/" in k]
    assert len(expected) == 3

    for artifact_id in (pub["id"], plain["id"]):
        assert c.delete(f"/api/artifacts/{artifact_id}", headers=tok).status_code == 204
        assert c.delete(f"/api/artifacts/{artifact_id}/purge", headers=tok).status_code == 204
    queued = _pending_deletions()
    for key in expected:
        assert key in queued


def test_cover_needs_editor_level(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    other = _auth(_other_token())
    pub = _make(c, tok)
    url = f"/api/artifacts/{pub['id']}/cover"

    for method, kwargs in (("put", {"json": {"image": _image_url()}}), ("delete", {})):
        hidden = getattr(c, method)(url, headers=other, **kwargs)
        assert hidden.status_code == 404, hidden.text
    assert c.get(url, headers=other).status_code == 404

    shared = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"users": [{"email": "other@test.com", "level": "read"}]},
        headers=tok,
    )
    assert shared.status_code == 200, shared.text
    assert c.get(url, headers=other).status_code == 200
    for method, kwargs in (("put", {"json": {"image": _image_url()}}), ("delete", {})):
        denied = getattr(c, method)(url, headers=other, **kwargs)
        assert denied.status_code == 403, denied.text

    promoted = c.put(
        f"/api/sharing/artifact/{pub['id']}",
        json={"users": [{"email": "other@test.com", "level": "manage"}]},
        headers=tok,
    )
    assert promoted.status_code == 200, promoted.text
    assert c.put(url, json={"image": _image_url()}, headers=other).status_code == 200
    assert c.delete(url, headers=other).status_code == 200


def test_cover_is_refused_in_the_bin(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    assert c.delete(f"/api/artifacts/{pub['id']}", headers=tok).status_code == 204
    response = c.put(f"/api/artifacts/{pub['id']}/cover", json={"image": _image_url()}, headers=tok)
    assert response.status_code == 409, response.text


def test_invalid_cover_answers_400_with_a_reason(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    url = f"/api/artifacts/{pub['id']}/cover"

    svg = "data:image/svg+xml;base64," + base64.b64encode(b"<svg/>").decode()
    response = c.put(url, json={"image": svg}, headers=tok)
    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["error"] == "cover_image_invalid" and detail["reason"] == "svg_refused"

    assert c.put(url, json={"image": "not a data url"}, headers=tok).json()["detail"]["reason"] == "not_a_data_url"
    assert c.put(url, json={}, headers=tok).status_code == 422


def test_oversized_cover_answers_413(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    huge = "data:image/png;base64," + "A" * 2_800_001
    response = c.put(f"/api/artifacts/{pub['id']}/cover", json={"image": huge}, headers=tok)
    assert response.status_code == 413
    assert response.json()["detail"]["error"] == "cover_image_too_large"


def test_failed_cover_leaves_nothing_behind(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    fake_store.fail_put = True
    response = c.put(f"/api/artifacts/{pub['id']}/cover", json={"image": _image_url()}, headers=tok)
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "storage_failed"
    fake_store.fail_put = False
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["cover_source"] == "generated"


def test_create_with_a_cover(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok, cover=_image_url())
    assert c.get(f"/api/artifacts/{pub['id']}", headers=tok).json()["cover_source"] == "author"
    assert [k for k in fake_store.objects if "/cover/" in k]


def test_create_with_an_invalid_cover_creates_nothing(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    response = c.post("/api/artifacts", json={"markdown": "# Nope", "cover": "garbage"}, headers=tok)
    assert response.status_code == 400
    assert response.json()["detail"]["error"] == "cover_image_invalid"
    assert c.get("/api/artifacts", headers=tok).json()["total"] == 0


def test_cover_changes_are_audited_without_the_image(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import audit_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    url = f"/api/artifacts/{pub['id']}/cover"
    image = _image_url()
    c.put(url, json={"image": image}, headers=tok)
    c.delete(url, headers=tok)

    rows, _ = audit_repo().query(action="artifact.cover.set", resource=pub["id"])
    assert len(rows) == 1
    assert image.split(",", 1)[1][:40] not in str(rows[0])
    cleared, _ = audit_repo().query(action="artifact.cover.clear", resource=pub["id"])
    assert len(cleared) == 1


def test_clearing_nothing_writes_no_audit_row(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import audit_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    assert c.delete(f"/api/artifacts/{pub['id']}/cover", headers=tok).status_code == 200
    rows, _ = audit_repo().query(action="artifact.cover.clear", resource=pub["id"])
    assert rows == []


def test_reconcile_keeps_covers_and_current_cards(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    from src.artifacts.gc import current_card_keys, reconcile
    from src.repositories import artifacts_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = c.post("/api/artifacts", json={"html": _html_with_og(_image_url())}, headers=tok).json()
    c.put(f"/api/artifacts/{pub['id']}/cover", json={"image": _image_url()}, headers=tok)
    unrendered = _make(c, tok)

    referenced = artifacts_repo().all_referenced_keys()
    cover_keys = [k for k in fake_store.objects if "/cover" in k]
    assert len(cover_keys) == 2
    assert all(k in referenced for k in cover_keys)

    current = current_card_keys(artifacts_repo())
    assert any(k.startswith(f"artifacts/{unrendered['id']}/card/") for k in current)
    assert not any(k in fake_store.objects for k in current)

    summary = reconcile(repo=artifacts_repo(), store=fake_store, grace_seconds=0)
    assert not [k for k in summary["missing"] if "/card/" in k]
    assert all(k in fake_store.objects for k in cover_keys)


def test_cover_rendition_480_is_a_downscale_in_the_same_format(state_backend, seeded_app_both, fake_store):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    pub = _make(c, tok)
    url = f"/api/artifacts/{pub['id']}/cover"

    card = c.get(f"{url}?w=480", headers=tok)
    assert card.status_code == 200
    assert card.headers["content-type"] == "image/png"
    assert card.headers["cache-control"] == "private, max-age=300"
    assert Image.open(BytesIO(card.content)).size == (480, 252)

    c.put(url, json={"image": _image_url()}, headers=tok)
    photo = c.get(f"{url}?w=480", headers=tok)
    assert photo.headers["content-type"] == "image/jpeg"
    assert Image.open(BytesIO(photo.content)).size == (480, 252)
    assert Image.open(BytesIO(c.get(f"{url}?w=999", headers=tok).content)).size == (1200, 630)


def test_create_whose_cover_upload_fails_commits_nothing(state_backend, seeded_app_both, fake_store, monkeypatch):
    _skip_unless_pg(state_backend)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    real_put = fake_store.put_bytes

    def put_bytes(key, data, md5):
        if "/cover/" in key:
            raise RuntimeError("boom")
        return real_put(key, data, md5)

    monkeypatch.setattr(fake_store, "put_bytes", put_bytes)
    response = c.post("/api/artifacts", json={"markdown": "# Nope", "cover": _image_url()}, headers=tok)
    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "storage_failed"
    assert c.get("/api/artifacts", headers=tok).json()["total"] == 0


def test_failed_create_discards_the_uploaded_cover(state_backend, seeded_app_both, fake_store, monkeypatch):
    _skip_unless_pg(state_backend)
    import app.instance_config as ic

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    real_limits = ic.artifacts_limits
    monkeypatch.setattr(ic, "artifacts_limits", lambda: {**real_limits(), "max_html_bytes": 200})
    response = c.post(
        "/api/artifacts",
        json={"html": "<html><body>" + "x" * 5000 + "</body></html>", "cover": _image_url()},
        headers=tok,
    )
    assert response.status_code >= 400
    assert [k for k in fake_store.objects if "/cover/" in k] == []
