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
    authority, skip = previews.capture_authority(artifacts_repo().get(row["artifact_id"]), int(row["version_number"]))
    assert skip is None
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
    from src.repositories import artifacts_repo

    assert artifacts_repo().referenced_among([key]) == {key}
    assert _cover_source(seeded_app_both, row["id"]) == "rendered"
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    listed = c.get("/api/artifacts", headers=tok).json()
    card = next(item for item in listed["data"] if item["id"] == row["id"])
    assert card["cover_source"] == "rendered"
    assert card["thumb"] is not None and card["thumb"]["widths"]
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
    from src.repositories import artifacts_repo

    assert artifacts_repo().referenced_among([key]) == set()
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


_EU = "region = 'EU'"
_TIME_BOUND = "region = 'EU' AND valid_until > CURRENT_TIMESTAMP"


def _hash_of(sql):
    from src.artifacts.previews import policy_hash

    return policy_hash({"access_policy_sql": sql})


@pytest.mark.parametrize(
    ("tables", "rules", "shown"),
    [
        ({"t_sales": _hash_of(_EU)}, {"t_sales": _EU}, True),
        ({"t_sales": _hash_of(_EU)}, {"t_sales": "region = 'EU' AND tier = 'gold'"}, False),
        ({"t_sales": _hash_of(_TIME_BOUND)}, {"t_sales": _TIME_BOUND}, False),
        ({"t_gone": _hash_of(None)}, {"t_sales": None}, False),
        (["t_sales"], {"t_sales": None}, False),
        (None, {"t_sales": None}, False),
        ({"t_sales": _hash_of(None)}, RuntimeError("registry down"), False),
    ],
)
def test_shared_pictures_show_only_while_each_pictured_table_keeps_its_untimed_rule(monkeypatch, tables, rules, shown):
    from src.artifacts import previews
    from src.request_memo import request_memo

    reads: list[int] = []

    class _Registry:
        def list_all(self):
            reads.append(1)
            if isinstance(rules, Exception):
                raise rules
            return [{"id": key, "access_policy_sql": sql} for key, sql in rules.items()]

    monkeypatch.setattr("src.repositories.table_registry_repo", lambda: _Registry())
    monkeypatch.setattr("src.artifacts.audience.live_audience_covers", lambda artifact: True)
    artifact = {"id": "a1", "data_mode": "shared", "status": "draft", "password_hash": None, "data_generation": 2}
    captured = {**previews.authority_of(artifact), "data_tables": tables}

    with request_memo():
        for _card in range(3):
            assert previews.rendered_visible(artifact, audience=previews.MEMBER, captured=captured) is shown
    assert len(reads) == (1 if isinstance(tables, dict) else 0)


def test_a_shared_artifact_reading_a_time_bound_table_is_never_photographed(monkeypatch):
    from app.render import previews
    from src.artifacts.queries import parse_manifest

    artifact = {"id": "a1", "data_mode": "shared", "data_generation": 1}

    class _Artifacts:
        def get_version(self, artifact_id, number):
            return {"number": 1, "queries_hash": "qh1"}

    class _Service:
        def _inherited_queries(self, version):
            return parse_manifest(None)

    class _Live:
        def manifest_tables(self, manifest):
            return ["t_sales"]

    monkeypatch.setattr("src.artifacts.previews.table_policies", lambda tables: {"t_sales": "p1"})
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Artifacts())
    monkeypatch.setattr("src.artifacts.service.service", lambda: _Service())
    monkeypatch.setattr("src.artifacts.live_data.live_data_service", lambda: _Live())
    monkeypatch.setattr("src.artifacts.previews.time_bound_tables", lambda tables: True)
    assert previews.capture_authority(artifact, 1)[1] == "skipped_time_bound_data"

    monkeypatch.setattr("src.artifacts.previews.time_bound_tables", lambda tables: False)
    authority, skip = previews.capture_authority(artifact, 1)
    assert skip is None and authority["data_tables"] == {"t_sales": "p1"} and authority["queries_hash"] == "qh1"


@pytest.mark.pg_only
def test_the_previous_picture_waits_only_for_a_version_with_the_same_queries(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import artifacts_repo

    row = _create(seeded_app_both)
    _render_next()
    _publish(seeded_app_both, row["id"], 1)
    assert _cover_source(seeded_app_both, row["id"]) == "rendered"

    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET queries_hash = 'changed' WHERE artifact_id = :a AND number = 2"),
            {"a": row["id"]},
        )
    assert _cover_source(seeded_app_both, row["id"]) == "generated"


@pytest.mark.parametrize("generation", [2, 3])
def test_a_stored_thumbnail_of_a_screenshot_reruns_the_data_check_per_request(generation):
    from src.artifacts import previews, thumbs

    artifact = {
        "id": "a1",
        "data_mode": "none",
        "status": "draft",
        "password_hash": None,
        "data_generation": generation,
        "preview_cover_key": "k.jpg",
        "preview_cover_sha256": "h",
        **{f"preview_{k}": v for k, v in previews.authority_of({"data_generation": 2}).items()},
        "preview_data_tables": {},
    }

    assert thumbs.viewer_may_see(None, artifact, "author", level="read")
    assert thumbs.viewer_may_see(None, artifact, "rendered", level="read") is (generation == 2)
    assert not thumbs.viewer_may_see(None, artifact, "rendered", level=None)


@pytest.mark.pg_only
def test_a_time_bound_skip_waits_for_the_next_version(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import artifact_previews_repo, artifacts_repo

    row = _create(seeded_app_both)
    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE artifact_previews SET status = 'skipped', outcome = 'skipped_time_bound_data' "
                "WHERE artifact_id = :a"
            ),
            {"a": row["id"]},
        )

    assert not artifact_previews_repo().enqueue(row["id"], 1, "backfill")
    assert row["id"] not in {c["artifact_id"] for c in artifact_previews_repo().missing_heads(limit=50, recent_s=3600)}
    _publish(seeded_app_both, row["id"], 1)
    assert _rows(row["id"])[2] == ("queued", None)


def test_a_failing_read_after_the_publish_never_fails_it(monkeypatch):
    from src.artifacts import previews

    class _Broken:
        def get(self, artifact_id):
            raise RuntimeError("database gone")

    class _Queue:
        def __init__(self) -> None:
            self.rows: list[tuple] = []

        def enqueue(self, artifact_id, number, reason):
            self.rows.append((artifact_id, number, reason))
            return True

    queue = _Queue()
    monkeypatch.setattr(previews, "available", lambda: True)
    monkeypatch.setattr("app.render.settings.previews_enabled", lambda: True)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _Broken())
    monkeypatch.setattr("src.repositories.artifact_previews_repo", lambda: queue)

    assert previews.enqueue_after_publish("a1") is None
    assert queue.rows == []


@pytest.mark.pg_only
def test_a_space_card_shows_member_pictures_only_where_the_reader_may_see_them(
    state_backend, seeded_app_both, tmp_path
):
    _skip_unless_pg(state_backend)
    import yaml

    from app import instance_config

    features = {"artifact_knowledge_spaces": True, "artifact_space_reader": True, "artifact_static_previews": True}
    (tmp_path / "state" / "instance.yaml").write_text(yaml.safe_dump({"features": features}))
    instance_config._instance_config = None
    try:
        _space_member_pictures(seeded_app_both)
    finally:
        instance_config._instance_config = None


def _space_member_pictures(seeded_app_both) -> None:
    c = seeded_app_both["client"]
    admin, analyst = _auth(seeded_app_both["admin_token"]), _auth(seeded_app_both["analyst_token"])
    everyone = {"visibility": "instance", "instance_audience": "everyone"}
    shown = _create(seeded_app_both)
    stale = _create(seeded_app_both)
    assert _render_next() == "rendered"
    assert _render_next() == "rendered"
    _bump_data_generation(stale["id"])
    for member in (shown, stale):
        assert c.patch(f"/api/artifacts/{member['id']}", json=everyone, headers=analyst).status_code == 200
    locked = c.post("/api/artifacts", json={"markdown": "# Salaries", "title": "Salaries"}, headers=admin).json()
    space = c.post("/api/artifacts", json={"markdown": "# Handbook", "title": "Handbook"}, headers=admin).json()
    assert c.patch(f"/api/artifacts/{space['id']}", json=everyone, headers=admin).status_code == 200
    assert c.put(f"/api/artifacts/{space['id']}/space", json={"enabled": True}, headers=admin).status_code == 204
    for member in (shown, locked, stale):
        put = c.put(f"/api/artifacts/{space['id']}/space-members/{member['id']}", json={}, headers=admin)
        assert put.status_code == 204, put.text

    listed = c.get("/api/artifacts", headers=analyst)
    assert listed.status_code == 200, listed.text
    rows = {row["id"]: row for row in listed.json()["data"]}
    items = {item["id"]: item for item in rows[space["id"]]["space_preview_items"]}
    assert set(items) == {shown["id"], stale["id"]}
    assert rows[space["id"]]["space_locked_count"] == 1
    assert rows[shown["id"]]["thumb"] is not None
    assert items[shown["id"]]["thumb"] == rows[shown["id"]]["thumb"]
    assert items[stale["id"]]["thumb"] is None
    assert rows[stale["id"]]["thumb"] is None
