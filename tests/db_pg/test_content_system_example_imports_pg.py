from __future__ import annotations

import dataclasses
import threading

import pytest

from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

ENDPOINT = "/api/admin/content-systems/import-examples"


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


def _skip_unless_pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Content-system example imports are Postgres-only (A3 ratchet)")


def _expected_slugs() -> list[str]:
    from src.content_systems.examples import shipped_examples

    return sorted(e.slug for e in shipped_examples())


def _changed(monkeypatch, slug: str) -> None:
    import app.api.content_system_examples as api
    from src.content_systems.examples import shipped_examples

    current = shipped_examples()
    changed = [dataclasses.replace(e, html=e.html + "\n") if e.slug == slug else e for e in current]
    monkeypatch.setattr(api, "shipped_examples", lambda: changed)


def _row(slug: str) -> dict:
    from src.repositories import content_system_example_imports_repo

    return content_system_example_imports_repo().get(slug)


def test_first_import_publishes_every_type_example_and_the_showcase(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])

    r = c.post(ENDPOINT, headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["imported"]) == _expected_slugs()
    assert len(body["imported"]) == len(_expected_slugs())
    assert body["updated"] == [] and body["skipped"] == [] and body["conflicts"] == []

    runbook = c.get(f"/api/artifacts/{_row('runbook')['artifact_id']}", headers=admin).json()
    assert runbook["visibility"] == "instance"
    assert runbook["instance_audience"] == "everyone"
    assert runbook["content_system_ref"] == "agnes/runbook@1"
    assert runbook["owner_user_id"] == "admin1"

    showcase = c.get(f"/api/artifacts/{_row('showcase')['artifact_id']}", headers=admin).json()
    assert showcase.get("content_system_ref") in (None, "")
    assert showcase.get("writing_style_ref") in (None, "")


def test_second_import_skips_everything(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)

    body = c.post(ENDPOINT, headers=admin).json()
    assert body["imported"] == [] and body["updated"] == [] and body["conflicts"] == []
    assert sorted(body["skipped"]) == _expected_slugs()
    listed = c.get("/api/artifacts", headers=admin).json()
    assert len(listed["data"]) == len(_expected_slugs())


def test_changed_shipped_content_adds_a_version_while_head_is_the_imported_one(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    _changed(monkeypatch, "runbook")

    body = c.post(ENDPOINT, headers=admin).json()
    assert body["updated"] == ["runbook"]
    assert "runbook" not in body["skipped"] and body["conflicts"] == []
    assert _row("runbook")["imported_version_number"] == 2
    again = c.post(ENDPOINT, headers=admin).json()
    assert again["updated"] == [] and "runbook" in again["skipped"]


def test_any_later_version_makes_it_a_conflict_and_is_left_alone(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    artifact_id = _row("runbook")["artifact_id"]
    pushed = c.post(
        f"/api/artifacts/{artifact_id}/versions",
        json={"html": "<h1>Our own runbook</h1><p>Edited.</p>", "base_version": 1},
        headers=admin,
    )
    assert pushed.status_code == 201, pushed.text
    _changed(monkeypatch, "runbook")

    body = c.post(ENDPOINT, headers=admin).json()
    assert body["conflicts"] == ["runbook"] and body["updated"] == []
    assert _row("runbook")["imported_version_number"] == 1
    head = c.get(f"/api/artifacts/{artifact_id}", headers=admin).json()
    assert head["head_version"] == 2


def test_a_final_example_updates_only_while_the_instance_does_not_use_draft_final(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from app import switches
    from src.repositories import artifacts_repo

    real = switches.switch_value
    state = {"on": True}
    monkeypatch.setattr(switches, "switch_value", lambda name: state["on"] if name == "artifact_status" else real(name))
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    with artifacts_repo().engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifacts SET status = 'final' WHERE id = :id"), {"id": _row("runbook")["artifact_id"]}
        )
    _changed(monkeypatch, "runbook")

    assert c.post(ENDPOINT, headers=admin).json()["conflicts"] == ["runbook"]
    state["on"] = False
    assert c.post(ENDPOINT, headers=admin).json()["updated"] == ["runbook"]
    assert _row("runbook")["imported_version_number"] == 2


def test_a_deleted_artifact_is_imported_again(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import artifacts_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    old_id = _row("runbook")["artifact_id"]
    artifacts_repo().delete(old_id)

    body = c.post(ENDPOINT, headers=admin).json()
    assert body["imported"] == ["runbook"]
    assert sorted(body["skipped"]) == sorted(s for s in _expected_slugs() if s != "runbook")
    assert _row("runbook")["artifact_id"] != old_id


def test_concurrent_imports_do_not_duplicate(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    results: list[dict] = []
    errors: list[str] = []

    def run() -> None:
        r = c.post(ENDPOINT, headers=admin)
        if r.status_code == 200:
            results.append(r.json())
        elif r.status_code != 409 or r.json()["detail"]["error"] != "content_system_import_busy":
            errors.append(r.text)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    imported = sorted(slug for body in results for slug in body["imported"])
    assert imported == _expected_slugs()
    assert len(c.get("/api/artifacts", headers=admin).json()["data"]) == len(_expected_slugs())


def test_import_writes_audit_rows(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import audit_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)

    created, _ = audit_repo().query(action="artifact.create", limit=500)
    assert len(created) == len(_expected_slugs())
    summary, _ = audit_repo().query(action="content_system.import_examples", limit=10)
    assert len(summary) == 1


def test_import_is_admin_only(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c = seeded_app_both["client"]
    assert c.post(ENDPOINT, headers=_auth(seeded_app_both["analyst_token"])).status_code == 403


def test_import_is_404_when_artifacts_are_disabled(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    assert c.post(ENDPOINT, headers=admin).status_code == 404


def test_example_artifact_for_respects_who_may_open_it(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from app.api.content_system_examples import example_artifact_for
    from src.repositories import artifacts_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    artifact_id = _row("runbook")["artifact_id"]
    analyst = {"id": "analyst1", "email": "analyst@test.com"}
    assert example_artifact_for("runbook", analyst) == artifact_id
    assert example_artifact_for("no-such-example", analyst) is None
    artifacts_repo().update_settings(artifact_id, instance_audience="shared")
    assert example_artifact_for("runbook", analyst) is None
    assert example_artifact_for("runbook", {"id": "admin1", "email": "admin@test.com"}) == artifact_id


def _second_admin() -> dict:
    import sqlalchemy as sa

    from app.auth.jwt import create_access_token
    from src.db_pg import get_engine
    from src.repositories import user_group_members_repo, users_repo

    users_repo().create(id="admin2", email="admin2@test.com", name="Admin Two")
    with get_engine().connect() as conn:
        gid = conn.execute(sa.text("SELECT id FROM user_groups WHERE name = 'Admin'")).scalar()
    user_group_members_repo().add_member("admin2", gid, source="system_seed")
    return _auth(create_access_token("admin2", "admin2@test.com"))


def _fail_once(monkeypatch, target, name):
    original = getattr(target, name)
    calls = {"n": 0}

    def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected")
        return original(*args, **kwargs)

    monkeypatch.setattr(target, name, flaky)


def _post_ignoring_crash(client, headers):
    try:
        return client.post(ENDPOINT, headers=headers)
    except RuntimeError:
        return None


def test_a_busy_import_answers_409_without_waiting(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import content_system_example_imports_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    with content_system_example_imports_repo().import_lock():
        r = c.post(ENDPOINT, headers=admin)
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "content_system_import_busy"
    assert r.json()["detail"]["hint"]
    assert c.post(ENDPOINT, headers=admin).status_code == 200


def test_a_crash_after_publishing_is_adopted_on_retry(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.repositories import content_system_example_imports_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    repo = content_system_example_imports_repo()
    _fail_once(monkeypatch, type(repo), "upsert")
    assert _post_ignoring_crash(c, admin) is None
    assert repo.get(_expected_slugs()[0]) is None or len(c.get("/api/artifacts", headers=admin).json()["data"]) == 1

    body = c.post(ENDPOINT, headers=admin).json()
    assert sorted(body["imported"] + body["skipped"]) == _expected_slugs()
    assert body["conflicts"] == []
    assert len(c.get("/api/artifacts", headers=admin).json()["data"]) == len(_expected_slugs())
    assert len(repo.list()) == len(_expected_slugs())


def test_a_crash_after_a_new_version_is_healed_on_retry(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.repositories import content_system_example_imports_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    _changed(monkeypatch, "runbook")
    repo = content_system_example_imports_repo()
    _fail_once(monkeypatch, type(repo), "upsert")
    assert _post_ignoring_crash(c, admin) is None
    assert repo.get("runbook")["imported_version_number"] == 1

    body = c.post(ENDPOINT, headers=admin).json()
    assert body["conflicts"] == []
    assert repo.get("runbook")["imported_version_number"] == 2
    again = c.post(ENDPOINT, headers=admin).json()
    assert again["updated"] == [] and again["conflicts"] == []


def test_a_second_admin_can_update_the_first_admins_example(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    admin_two = _second_admin()
    _changed(monkeypatch, "runbook")

    r = c.post(ENDPOINT, headers=admin_two)
    assert r.status_code == 200, r.text
    assert r.json()["updated"] == ["runbook"]
    assert _row("runbook")["imported_version_number"] == 2


def test_a_later_version_behind_a_pinned_head_is_a_conflict(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    artifact_id = _row("runbook")["artifact_id"]
    c.post(
        f"/api/artifacts/{artifact_id}/versions",
        json={"html": "<h1>Edited</h1>", "base_version": 1},
        headers=admin,
    )
    pinned = c.put(f"/api/artifacts/{artifact_id}/head", json={"mode": "pinned", "number": 1}, headers=admin)
    assert pinned.status_code == 200, pinned.text

    body = c.post(ENDPOINT, headers=admin).json()
    assert body["conflicts"] == ["runbook"] and "runbook" not in body["skipped"]
    _changed(monkeypatch, "runbook")
    assert c.post(ENDPOINT, headers=admin).json()["conflicts"] == ["runbook"]


def test_a_publish_racing_the_update_conflicts_only_that_example(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.artifacts.errors import BaseNotHead
    from src.artifacts.service import ArtifactsService

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    import app.api.content_system_examples as api
    from src.content_systems.examples import shipped_examples

    changed = [
        dataclasses.replace(e, html=e.html + "\n") if e.slug in ("runbook", "data-report") else e
        for e in shipped_examples()
    ]
    monkeypatch.setattr(api, "shipped_examples", lambda: changed)
    original = ArtifactsService.submit_version

    def racing(self, **kwargs):
        if kwargs["artifact_id"] == _row("runbook")["artifact_id"]:
            raise BaseNotHead("raced", extra={"head_version": 2})
        return original(self, **kwargs)

    monkeypatch.setattr(ArtifactsService, "submit_version", racing)
    body = c.post(ENDPOINT, headers=admin).json()
    assert body["conflicts"] == ["runbook"]
    assert body["updated"] == ["data-report"]


def test_an_unrelated_artifact_with_the_slug_keyword_does_not_block_the_import(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    other = c.post(
        "/api/artifacts",
        json={"html": "<h1>Mine</h1><p>Unrelated.</p>", "keywords": ["agnes-example:runbook"]},
        headers=admin,
    )
    assert other.status_code == 201, other.text
    other_id = other.json()["id"]

    body = c.post(ENDPOINT, headers=admin).json()
    assert "runbook" in body["imported"] and body["conflicts"] == []
    assert _row("runbook")["artifact_id"] != other_id
    assert c.get(f"/api/artifacts/{other_id}", headers=admin).json()["head_version"] == 1


def test_content_changed_in_place_under_the_recorded_version_is_a_conflict(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    import sqlalchemy as sa

    from src.db_pg import get_engine

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)
    artifact_id = _row("runbook")["artifact_id"]
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET html_sha256 = 'edited' WHERE artifact_id = :id AND number = 1"),
            {"id": artifact_id},
        )

    body = c.post(ENDPOINT, headers=admin).json()
    assert body["conflicts"] == ["runbook"] and "runbook" not in body["skipped"]


def test_a_crash_then_an_editor_version_is_a_conflict_not_a_duplicate(state_backend, seeded_app_both, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.repositories import content_system_example_imports_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    repo = content_system_example_imports_repo()
    original = type(repo).upsert

    def fail_runbook(self, example_slug, *args, **kwargs):
        if example_slug == "runbook":
            raise RuntimeError("injected")
        return original(self, example_slug, *args, **kwargs)

    monkeypatch.setattr(type(repo), "upsert", fail_runbook)
    assert _post_ignoring_crash(c, admin) is None
    monkeypatch.setattr(type(repo), "upsert", original)
    assert repo.get("runbook") is None
    import hashlib

    from src.content_systems.examples import shipped_examples

    runbook = next(e for e in shipped_examples() if e.slug == "runbook")
    (runbook_id,) = repo.find_live_artifacts_by_keyword(
        "agnes-example:runbook", hashlib.sha256(runbook.html.encode("utf-8")).hexdigest()
    )
    edited = c.post(
        f"/api/artifacts/{runbook_id}/versions",
        json={"html": "<h1>Edited runbook</h1>", "base_version": 1},
        headers=admin,
    )
    assert edited.status_code == 201, edited.text
    before = len(c.get("/api/artifacts", headers=admin).json()["data"])

    body = c.post(ENDPOINT, headers=admin).json()
    assert "runbook" in body["conflicts"] and "runbook" not in body["imported"]
    assert len(c.get("/api/artifacts", headers=admin).json()["data"]) == before + len(body["imported"])


def test_an_unchanged_orphan_is_adopted_even_when_an_edited_candidate_comes_first(
    state_backend, seeded_app_both, monkeypatch
):
    _skip_unless_pg(state_backend)
    import hashlib

    from src.content_systems.examples import shipped_examples
    from src.repositories import content_system_example_imports_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    repo = content_system_example_imports_repo()
    original = type(repo).upsert

    def fail_runbook(self, example_slug, *args, **kwargs):
        if example_slug == "runbook":
            raise RuntimeError("injected")
        return original(self, example_slug, *args, **kwargs)

    monkeypatch.setattr(type(repo), "upsert", fail_runbook)
    assert _post_ignoring_crash(c, admin) is None
    monkeypatch.setattr(type(repo), "upsert", original)
    runbook = next(e for e in shipped_examples() if e.slug == "runbook")
    twin = c.post(
        "/api/artifacts",
        json={"html": runbook.html, "keywords": ["agnes-example", "agnes-example:runbook"]},
        headers=admin,
    )
    assert twin.status_code == 201, twin.text
    sha = hashlib.sha256(runbook.html.encode("utf-8")).hexdigest()
    candidates = repo.find_live_artifacts_by_keyword("agnes-example:runbook", sha)
    assert len(candidates) == 2
    edited = c.post(
        f"/api/artifacts/{candidates[0]}/versions",
        json={"html": "<h1>Edited runbook</h1>", "base_version": 1},
        headers=admin,
    )
    assert edited.status_code == 201, edited.text
    before = len(c.get("/api/artifacts", headers=admin).json()["data"])

    body = c.post(ENDPOINT, headers=admin).json()
    assert "runbook" not in body["conflicts"] and "runbook" not in body["imported"]
    assert repo.get("runbook")["artifact_id"] == candidates[1]
    assert len(c.get("/api/artifacts", headers=admin).json()["data"]) == before + len(body["imported"])
