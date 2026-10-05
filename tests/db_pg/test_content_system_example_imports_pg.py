from __future__ import annotations

import dataclasses
import threading

import pytest

from tests.artifacts.fakes import FakeObjectStore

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


def test_first_import_publishes_nine_type_examples_and_the_showcase(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])

    r = c.post(ENDPOINT, headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert sorted(body["imported"]) == _expected_slugs()
    assert len(body["imported"]) == 10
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
    assert len(listed["data"]) == 10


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
        if r.status_code != 200:
            errors.append(r.text)
        else:
            results.append(r.json())

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, errors
    imported = sorted(slug for body in results for slug in body["imported"])
    assert imported == _expected_slugs()
    assert len(c.get("/api/artifacts", headers=admin).json()["data"]) == 10


def test_import_writes_audit_rows(state_backend, seeded_app_both):
    _skip_unless_pg(state_backend)
    from src.repositories import audit_repo

    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    c.post(ENDPOINT, headers=admin)

    created, _ = audit_repo().query(action="artifact.create", limit=500)
    assert len(created) == 10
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
    from app.api.content_system_examples import example_artifact_for, missing_example_slugs
    from src.repositories import artifacts_repo
    c, admin = seeded_app_both["client"], _auth(seeded_app_both["admin_token"])
    assert sorted(missing_example_slugs()) == _expected_slugs()
    c.post(ENDPOINT, headers=admin)
    assert missing_example_slugs() == []
    artifact_id = _row("runbook")["artifact_id"]
    analyst = {"id": "analyst1", "email": "analyst@test.com"}
    assert example_artifact_for("runbook", analyst) == artifact_id
    assert example_artifact_for("no-such-example", analyst) is None
    artifacts_repo().update_settings(artifact_id, instance_audience="shared")
    assert example_artifact_for("runbook", analyst) is None
    assert example_artifact_for("runbook", {"id": "admin1", "email": "admin@test.com"}) == artifact_id
