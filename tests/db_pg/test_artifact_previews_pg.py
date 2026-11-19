from __future__ import annotations

from io import BytesIO

import pytest
import sqlalchemy as sa
from PIL import Image, ImageDraw

from tests.artifacts.fakes import FakeObjectStore

MAIN = "https://agnes.example.com"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    monkeypatch.setenv("PUBLIC_URL", MAIN)
    monkeypatch.setattr("app.render.previews.kick", lambda: None)
    return store


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("artifact_previews is Postgres-only (A3 ratchet)")


def _page_png() -> bytes:
    image = Image.new("RGB", (1280, 800), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((80, 80, 900, 200), fill=(20, 40, 90))
    draw.rectangle((80, 260, 1100, 700), fill=(200, 220, 240))
    out = BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def _rows(artifact_id: str) -> dict[int, tuple[str, str | None]]:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT version_number, status, cover_key FROM artifact_previews WHERE artifact_id = :a"),
            {"a": artifact_id},
        ).all()
    return {int(r[0]): (str(r[1]), r[2]) for r in rows}


def _create(app) -> dict:
    c, tok = app["client"], _auth(app["analyst_token"])
    r = c.post("/api/artifacts", json={"markdown": "# Plan\n\nOne.", "title": "Plan"}, headers=tok)
    assert r.status_code == 201, r.text
    return r.json()


def _publish(app, artifact_id: str, base: int) -> None:
    c, tok = app["client"], _auth(app["analyst_token"])
    r = c.post(
        f"/api/artifacts/{artifact_id}/versions",
        json={"markdown": f"# Plan\n\n{base + 1}", "base_version": base},
        headers=tok,
    )
    assert r.status_code in (200, 201), r.text


def _render_next(*, before_store=None) -> str:
    from app.render import previews
    from src.repositories import artifact_previews_repo, artifacts_repo

    row = artifact_previews_repo().claim(lease_s=120, max_attempts=previews.MAX_ATTEMPTS)
    assert row is not None
    authority = previews.capture_authority(artifacts_repo().get(row["artifact_id"]))
    if before_store is not None:
        before_store(row["artifact_id"])
    return previews._store(row, _page_png(), 1.0, 1, authority)


def _bump_data_generation(artifact_id: str) -> None:
    from src.repositories import artifacts_repo

    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET data_generation = data_generation + 1 WHERE id = :a"), {"a": artifact_id}
        )


def _cover_source(app, artifact_id: str) -> str:
    c, tok = app["client"], _auth(app["analyst_token"])
    return c.get(f"/api/artifacts/{artifact_id}", headers=tok).json()["cover_source"]


@pytest.mark.pg_only
def test_a_published_version_is_queued_photographed_and_becomes_the_card(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    row = _create(seeded_app_both)
    assert _rows(row["id"]) == {1: ("queued", None)}

    assert _render_next() == "rendered"

    status, key = _rows(row["id"])[1]
    assert status == "done" and key.startswith(f"artifacts/{row['id']}/v1/rendered-")
    assert _cover_source(seeded_app_both, row["id"]) == "rendered"
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    listed = c.get("/api/artifacts", headers=tok).json()
    card = next(item for item in listed["data"] if item["id"] == row["id"])
    assert card["cover_source"] == "rendered"
    image = c.get(card["cover_url"], headers=tok)
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"


@pytest.mark.pg_only
def test_the_previous_picture_shows_only_while_the_new_version_waits(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_previews_repo

    row = _create(seeded_app_both)
    _render_next()
    _publish(seeded_app_both, row["id"], 1)

    assert _rows(row["id"])[2] == ("queued", None)
    assert _cover_source(seeded_app_both, row["id"]) == "rendered"

    claimed = artifact_previews_repo().claim(lease_s=120, max_attempts=1)
    artifact_previews_repo().retry(row["id"], 2, claimed["lease_token"], outcome="blank", delay_s=0, max_attempts=1)
    assert _rows(row["id"])[2][0] == "failed"
    assert _cover_source(seeded_app_both, row["id"]) == "generated"


@pytest.mark.pg_only
def test_a_password_deletes_every_agnes_picture_and_cancels_the_queue(state_backend, seeded_app_both, _artifacts_env):
    _skip_unless_pg(state_backend)
    row = _create(seeded_app_both)
    _render_next()
    _publish(seeded_app_both, row["id"], 1)
    key = _rows(row["id"])[1][1]

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    r = c.put(
        f"/api/artifacts/{row['id']}/visibility", json={"visibility": "public", "password": "hunter22"}, headers=tok
    )
    assert r.status_code == 200, r.text

    assert _rows(row["id"]) == {1: ("deleted", key), 2: ("cancelled", None)}
    assert _artifacts_env.get_bytes(key) is None
    assert _cover_source(seeded_app_both, row["id"]) == "generated"


@pytest.mark.pg_only
def test_viewer_data_is_never_photographed_and_hides_an_older_picture(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from app.render import previews
    from src.repositories import artifact_previews_repo, artifacts_repo

    row = _create(seeded_app_both)
    _render_next()
    _publish(seeded_app_both, row["id"], 1)
    with artifacts_repo().engine.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET data_mode = 'viewer' WHERE id = :a"), {"a": row["id"]})

    assert _cover_source(seeded_app_both, row["id"]) == "generated"
    claimed = artifact_previews_repo().claim(lease_s=120, max_attempts=previews.MAX_ATTEMPTS)
    assert previews.process(claimed) == "skipped_viewer_data"
    assert _rows(row["id"])[2][0] == "skipped"


@pytest.mark.pg_only
def test_deleting_a_version_deletes_its_agnes_picture(state_backend, seeded_app_both, _artifacts_env):
    _skip_unless_pg(state_backend)
    row = _create(seeded_app_both)
    _render_next()
    _publish(seeded_app_both, row["id"], 1)
    key = _rows(row["id"])[1][1]
    assert _cover_source(seeded_app_both, row["id"]) == "rendered"

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    assert c.delete(f"/api/artifacts/{row['id']}/versions/1", headers=tok).status_code == 204

    assert _rows(row["id"])[1] == ("deleted", key)
    assert _artifacts_env.get_bytes(key) is None
    assert _cover_source(seeded_app_both, row["id"]) == "generated"


@pytest.mark.pg_only
def test_a_picture_belongs_to_the_data_authority_it_was_taken_under(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    row = _create(seeded_app_both)
    assert _render_next(before_store=_bump_data_generation) == "discarded_changed"
    assert _rows(row["id"])[1] == ("cancelled", None)

    _publish(seeded_app_both, row["id"], 1)
    assert _render_next() == "rendered"
    assert _cover_source(seeded_app_both, row["id"]) == "rendered"
    _bump_data_generation(row["id"])
    assert _cover_source(seeded_app_both, row["id"]) == "generated"


@pytest.mark.parametrize("withheld", [True, False, RuntimeError("catalog down")])
def test_shared_data_withheld_now_or_unknown_shows_no_picture(monkeypatch, withheld):
    from src.artifacts import previews

    class _Live:
        def shared_withheld_since(self, artifact, since):
            if isinstance(withheld, Exception):
                raise withheld
            return withheld

    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: _Live())
    monkeypatch.setattr("src.artifacts.audience.live_audience_covers", lambda artifact: True)
    artifact = {"id": "a1", "data_mode": "shared", "status": "draft", "password_hash": None, "data_generation": 2}
    captured = {**previews.authority_of(artifact), "data_since": None}

    shown = previews.rendered_visible(artifact, audience=previews.MEMBER, captured=captured)

    assert shown is (withheld is False)
