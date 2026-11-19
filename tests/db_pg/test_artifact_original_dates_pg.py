from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

ORIGINAL_CREATED = "2020-01-01T00:00:00+00:00"
ORIGINAL_UPDATED = "2020-06-01T00:00:00+00:00"
PAGE_UPDATED = "2020-07-01T00:00:00+00:00"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")
    return store


def _switches(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: True if name == "artifact_knowledge_spaces" else on if name == "confluence_import" else real(name),
    )


def _setup(state_backend, seeded_app_both, monkeypatch, on: bool = True):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _switches(monkeypatch, on)
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def _sql(sql: str, **params):
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        result = conn.execute(sa.text(sql), params)
        return [dict(r) for r in result.mappings()] if result.returns_rows else []


def _artifact(c, tok: dict) -> str:
    response = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _row(c, tok: dict, artifact_id: str) -> dict:
    response = c.get(f"/api/artifacts/{artifact_id}", headers=tok)
    assert response.status_code == 200, response.text
    return response.json()


def _listed(c, tok: dict) -> list[str]:
    response = c.get("/api/artifacts?sort=updated&view=mine", headers=tok)
    assert response.status_code == 200, response.text
    return [r["id"] for r in response.json()["data"]]


def _export(c, tok: dict, artifact_id: str) -> bytes:
    response = c.get(f"/api/artifacts/{artifact_id}/archive", headers=tok)
    assert response.status_code == 200, response.text
    return response.content


def _manifest(data: bytes) -> dict:
    return json.loads(zipfile.ZipFile(io.BytesIO(data)).read(".agnes/manifest.json"))


def _rewrite(data: bytes, edit: Callable[[dict], None]) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(data))
    files = {info.filename: source.read(info.filename) for info in source.infolist()}
    manifest = json.loads(files.pop(".agnes/manifest.json"))
    edit(manifest)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr(".agnes/manifest.json", json.dumps(manifest))
        for name, payload in files.items():
            target.writestr(name, payload)
    return out.getvalue()


def _post_zip(c, tok: dict, data: bytes):
    return c.post("/api/artifacts/imports", content=data, headers={**tok, "Content-Type": "application/zip"})


def _import_now(c, tok: dict, data: bytes) -> str:
    from src.artifacts.transfer_import import run_import

    accepted = _post_zip(c, tok, data)
    assert accepted.status_code == 202, accepted.text
    artifact_id = accepted.json()["artifact_id"]
    assert run_import(artifact_id)["status"] == "complete"
    return artifact_id


def _dated_archive(c, tok: dict) -> bytes:
    source = _artifact(c, tok)
    page = c.post(f"/api/artifacts/{source}/pages", json={"title": "Child", "markdown": "# Child"}, headers=tok).json()[
        "id"
    ]
    archive = _export(c, tok, source)

    def edit(manifest: dict) -> None:
        manifest["required_capabilities"].append("original_dates")
        manifest["artifact"]["original_created_at"] = ORIGINAL_CREATED
        manifest["artifact"]["original_updated_at"] = ORIGINAL_UPDATED
        for entry in manifest["pages"]:
            if entry["id"] == page:
                entry["original_created_at"] = ORIGINAL_CREATED
                entry["original_updated_at"] = PAGE_UPDATED

    return _rewrite(archive, edit)


def test_a_never_imported_artifact_shows_its_content_date_and_a_settings_change_bumps_only_updated_at(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    a = _artifact(c, tok)
    first = _row(c, tok, a)
    assert first["original_updated_at"] is None and first["last_edited_at"] is None
    assert first["effective_created_at"] == first["created_at"]
    assert c.patch(f"/api/artifacts/{a}", json={"comments_open": False}, headers=tok).status_code == 200
    after = _row(c, tok, a)
    assert after["updated_at"] > first["updated_at"]
    assert after["effective_updated_at"] == first["effective_updated_at"]
    _switches(monkeypatch, False)
    assert _row(c, tok, a)["effective_updated_at"] == first["effective_updated_at"]


def test_the_list_orders_and_dates_by_content_edits_not_settings_changes(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    older = _artifact(c, tok)
    newer = _artifact(c, tok)
    listed = c.get("/api/artifacts?sort=updated&view=mine", headers=tok).json()["data"]
    before = next(r for r in listed if r["id"] == older)["effective_updated_at"]

    assert c.patch(f"/api/artifacts/{older}", json={"comments_open": False}, headers=tok).status_code == 200
    listed = c.get("/api/artifacts?sort=updated&view=mine", headers=tok).json()["data"]
    assert [r["id"] for r in listed].index(newer) < [r["id"] for r in listed].index(older)
    assert next(r for r in listed if r["id"] == older)["effective_updated_at"] == before
    assert _row(c, tok, older)["effective_updated_at"] == before

    head = _row(c, tok, older)["head_version"]
    published = c.post(
        f"/api/artifacts/{older}/versions", json={"markdown": "# Plan 2", "base_version": head}, headers=tok
    )
    assert published.status_code == 201, published.text
    assert _listed(c, tok).index(older) < _listed(c, tok).index(newer)


def test_an_imported_artifact_lists_at_its_original_date_only_while_the_switch_is_on(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    archive = _dated_archive(c, tok)
    fresh = _artifact(c, tok)
    imported = _import_now(c, tok, archive)

    on = _row(c, tok, imported)
    assert on["effective_created_at"].startswith("2020-01-01")
    assert on["effective_updated_at"].startswith("2020-07-01")
    assert on["last_edited_at"] is None
    assert _listed(c, tok).index(fresh) < _listed(c, tok).index(imported)

    _switches(monkeypatch, False)
    off = _row(c, tok, imported)
    assert off["effective_updated_at"] == off["updated_at"]
    assert off["effective_created_at"] == off["created_at"]
    assert _listed(c, tok).index(imported) < _listed(c, tok).index(fresh)


def test_only_a_real_publish_moves_an_imported_artifact(state_backend, seeded_app_both, monkeypatch, _artifacts_env):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    imported = _import_now(c, tok, _dated_archive(c, tok))

    assert c.patch(f"/api/artifacts/{imported}", json={"comments_open": False}, headers=tok).status_code == 200
    kept = _row(c, tok, imported)
    assert kept["last_edited_at"] is None and kept["effective_updated_at"].startswith("2020-07-01")

    failed = c.post(f"/api/artifacts/{imported}/versions", json={"markdown": "# Nope", "base_version": 99}, headers=tok)
    assert failed.status_code >= 400
    assert _row(c, tok, imported)["last_edited_at"] is None

    published = c.post(
        f"/api/artifacts/{imported}/versions",
        json={"markdown": "# Real", "base_version": kept["head_version"]},
        headers=tok,
    )
    assert published.status_code == 201, published.text
    moved = _row(c, tok, imported)
    assert moved["last_edited_at"] is not None
    assert moved["effective_updated_at"] == moved["last_edited_at"]
    assert moved["original_updated_at"].startswith("2020-07-01")

    assert c.patch(f"/api/artifacts/{imported}", json={"comments_open": True}, headers=tok).status_code == 200
    assert _row(c, tok, imported)["effective_updated_at"] == moved["last_edited_at"]


def test_a_page_publish_stamps_the_page_and_the_artifact(state_backend, seeded_app_both, monkeypatch, _artifacts_env):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    imported = _import_now(c, tok, _dated_archive(c, tok))
    local = _sql("SELECT id, last_edited_at FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=imported)[
        0
    ]
    assert local["last_edited_at"] is None
    published = c.post(
        f"/api/artifacts/{imported}/pages/{local['id']}/versions",
        json={"markdown": "# Child 2", "base_version": 1},
        headers=tok,
    )
    assert published.status_code == 201, published.text
    stamped = _sql("SELECT last_edited_at, original_updated_at FROM artifact_pages WHERE id = :p", p=local["id"])[0]
    assert stamped["last_edited_at"] is not None and stamped["original_updated_at"] is not None
    assert _row(c, tok, imported)["last_edited_at"] is not None


def test_a_zip_round_trip_keeps_the_originals_and_last_edited_at(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    imported = _import_now(c, tok, _dated_archive(c, tok))
    head = _row(c, tok, imported)["head_version"]
    published = c.post(
        f"/api/artifacts/{imported}/versions", json={"markdown": "# Real", "base_version": head}, headers=tok
    )
    assert published.status_code == 201, published.text
    stamp = _row(c, tok, imported)["last_edited_at"]

    exported = _export(c, tok, imported)
    manifest = _manifest(exported)
    assert "original_dates" in manifest["required_capabilities"]
    assert manifest["artifact"]["original_created_at"].startswith("2020-01-01")
    assert manifest["artifact"]["last_edited_at"] is not None

    row = _row(c, tok, _import_now(c, tok, exported))
    assert row["original_created_at"].startswith("2020-01-01")
    assert row["original_updated_at"].startswith("2020-07-01")
    assert row["last_edited_at"] == stamp


def test_an_archive_without_originals_has_no_new_key_or_capability(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    archive = _export(c, tok, _artifact(c, tok))
    raw = zipfile.ZipFile(io.BytesIO(archive)).read(".agnes/manifest.json")
    assert b"original_" not in raw and b"last_edited_at" not in raw
    assert "original_dates" not in _manifest(archive)["required_capabilities"]


def test_an_archive_with_originals_is_refused_while_the_switch_is_off(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    archive = _dated_archive(c, tok)
    _switches(monkeypatch, False)
    refused = _post_zip(c, tok, archive)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "unsupported_content", refused.text
    assert "original_dates" in refused.text


def test_an_undeclared_original_date_makes_the_archive_invalid(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    archive = _export(c, tok, _artifact(c, tok))

    def edit(manifest: dict) -> None:
        manifest["artifact"]["original_updated_at"] = ORIGINAL_UPDATED

    refused = _post_zip(c, tok, _rewrite(archive, edit))
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "archive_invalid", refused.text
