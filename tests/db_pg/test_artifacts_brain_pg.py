from __future__ import annotations

import types

import pytest
import yaml

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
OWNER = "analyst1"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("artifact app-state is Postgres-only (A3 ratchet)")
    from app.auth.jwt import create_access_token
    from app.instance_config import reset_cache
    from app.secrets import _state_dir
    from src.repositories import users_repo

    path = _state_dir() / "instance.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    overlay = (yaml.safe_load(path.read_text()) or {}) if path.exists() else {}
    overlay.setdefault("corporate_memory_v2", {})["enabled"] = True
    overlay.setdefault("artifacts", {})["object_store"] = {"backend": "local"}
    path.write_text(yaml.safe_dump(overlay))
    path.chmod(0o600)
    reset_cache()
    users_repo().create(id="editor1", email="editor@test.com", name="Editor")
    yield types.SimpleNamespace(
        client=seeded_app_both["client"],
        owner={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"},
        admin={"Authorization": f"Bearer {seeded_app_both['admin_token']}"},
        editor={"Authorization": f"Bearer {create_access_token('editor1', 'editor@test.com')}"},
    )
    reset_cache()


def _draft(world, title: str = "Pricing", summary: str | None = "How the product is priced.") -> str:
    from src.repositories import artifacts_repo

    created = world.client.post(
        "/api/artifacts", json={"markdown": f"# {title}\n\nbody\n", "title": title}, headers=world.owner
    )
    assert created.status_code == 201, created.text
    artifact_id = created.json()["id"]
    if summary:
        artifacts_repo().set_version_summary(artifact_id, 1, summary=summary)
    return artifact_id


def _patch(world, artifact_id: str, headers=None, **body):
    return world.client.patch(f"/api/artifacts/{artifact_id}", json=body, headers=headers or world.owner)


def _row(artifact_id: str) -> dict:
    from src.repositories import artifacts_repo

    return artifacts_repo().get(artifact_id)


def test_final_with_brain_adds(world):
    artifact_id = _draft(world)
    response = _patch(world, artifact_id, status="final", brain=True)
    assert response.status_code == 200, response.text
    assert response.json()["brain"]["result"] == "added"
    assert _row(artifact_id)["brain_state"] == "added"


def test_final_without_brain_choice_leaves_null(world):
    artifact_id = _draft(world)
    response = _patch(world, artifact_id, status="final")
    assert response.status_code == 200, response.text
    assert _row(artifact_id)["brain_state"] is None


def test_editor_gets_owner_only(world):
    artifact_id = _draft(world)
    shared = world.client.put(
        f"/api/sharing/artifact/{artifact_id}",
        json={"users": [{"email": "editor@test.com", "level": "manage"}]},
        headers=world.owner,
    )
    assert shared.status_code == 200, shared.text
    response = _patch(world, artifact_id, headers=world.editor, status="final", brain=True)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "final"
    assert response.json()["brain"]["result"] == "owner_only"
    assert _row(artifact_id)["brain_state"] is None


def test_refinal_is_unchanged(world):
    artifact_id = _draft(world)
    _patch(world, artifact_id, status="final", brain=True)
    before = _row(artifact_id)["brain_changed_at"]
    response = _patch(world, artifact_id, status="final", brain=True)
    assert response.status_code == 200, response.text
    assert response.json()["brain"]["result"] == "unchanged"
    assert _row(artifact_id)["brain_changed_at"] == before


def test_reopen_and_trash_clear(world):
    artifact_id = _draft(world)
    _patch(world, artifact_id, status="final", brain=True)
    assert _patch(world, artifact_id, status="draft").status_code == 200
    assert _row(artifact_id)["brain_state"] is None
    _patch(world, artifact_id, status="final", brain=True)
    assert _row(artifact_id)["brain_state"] == "added"
    assert world.client.delete(f"/api/artifacts/{artifact_id}", headers=world.owner).status_code == 204
    assert world.client.post(f"/api/artifacts/{artifact_id}/restore", headers=world.owner).status_code == 200
    assert _row(artifact_id)["brain_state"] is None


def test_brain_on_draft_refused(world):
    artifact_id = _draft(world)
    response = _patch(world, artifact_id, brain=True)
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "brain_requires_final"


def test_no_summary_added_with_hint(world):
    artifact_id = _draft(world, summary=None)
    response = _patch(world, artifact_id, status="final", brain=True)
    assert response.status_code == 200, response.text
    brain = response.json()["brain"]
    assert brain["result"] == "added"
    assert brain["description"] is None
    assert "--description" in brain["message"]


def test_backfill_adds_in_batches(world):
    ids = [_draft(world, title=f"Report {n}") for n in range(3)]
    ids.append(_draft(world, title="No summary", summary=None))
    for artifact_id in ids:
        assert _patch(world, artifact_id, status="final").status_code == 200

    def backfill(**body):
        response = world.client.post("/api/admin/brain-artifacts/backfill", json=body, headers=world.admin)
        assert response.status_code == 200, response.text
        return response.json()

    preview = backfill(limit=2, dry_run=True)
    assert len(preview["added"]) == 2
    assert all(_row(i)["brain_state"] is None for i in ids)

    first = backfill(limit=2)
    assert len(first["added"]) == 2
    assert first["remaining"] == 1
    assert [row["id"] for row in first["skipped_no_description"]] == [ids[3]]
    assert first["skipped_no_description_total"] == 1
    assert first["failed"] == []

    second = backfill(limit=2)
    assert len(second["added"]) == 1
    assert second["remaining"] == 0
    assert [row["id"] for row in second["skipped_no_description"]] == [ids[3]]
    assert _row(ids[0])["brain_changed_by"] == "backfill"
    assert _row(ids[3])["brain_state"] is None
    assert world.client.post("/api/admin/brain-artifacts/backfill", json={}, headers=world.owner).status_code == 403


def test_backfill_skips_a_decision_made_after_selection(world):
    from src.artifacts.service import service

    artifact_id = _draft(world)
    _patch(world, artifact_id, status="final", brain=False)
    result = service().set_brain(actor={"id": "admin1"}, artifact_id=artifact_id, added=True, backfill=True)
    assert result.result == "skipped"
    assert _row(artifact_id)["brain_state"] == "declined"


def test_empty_brain_description_clears_the_summary(world):
    artifact_id = _draft(world)
    _patch(world, artifact_id, status="final", brain=True, brain_description="")
    assert _row(artifact_id)["brain_state"] == "added"
    from src.repositories import artifacts_repo

    assert artifacts_repo().brain_description(artifact_id) is None
