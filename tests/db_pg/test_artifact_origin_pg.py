from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifact_original_dates_pg import _artifacts_env  # noqa: F401

pytestmark = [pytest.mark.pg_only, pytest.mark.usefixtures("_artifacts_env")]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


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


def _artifact(c, tok: dict, title: str = "Plan") -> str:
    response = c.post("/api/artifacts", json={"markdown": f"# {title}"}, headers=tok)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _agent_artifact(c, tok: dict, monkeypatch, title: str = "Agent plan") -> str:
    from src.artifacts.service import ArtifactsService

    monkeypatch.setattr(ArtifactsService, "_agent_id", lambda self, actor: "agt_origin")
    return _artifact(c, tok, title)


def _set_origin(artifact_id: str, origin: str) -> None:
    _sql("UPDATE artifacts SET origin = :o WHERE id = :a", o=origin, a=artifact_id)


def _listed(c, tok: dict, **params) -> list[str]:
    response = c.get("/api/artifacts", params={"view": "mine", **params}, headers=tok)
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


def _origin(artifact_id: str) -> str:
    return _sql("SELECT origin FROM artifacts WHERE id = :a", a=artifact_id)[0]["origin"]


def test_a_new_artifact_gets_person_or_agent_whatever_the_switch_says(state_backend, seeded_app_both, monkeypatch):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch, on=False)
    assert _origin(_artifact(c, tok)) == "person"
    assert _origin(_agent_artifact(c, tok, monkeypatch)) == "agent"


def test_the_migration_backfill_marks_agent_rows(state_backend, seeded_app_both, monkeypatch):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    made = _artifact(c, tok)
    _sql("UPDATE artifacts SET created_by_agent_id = 'agt_old', origin = 'person' WHERE id = :a", a=made)
    _sql("UPDATE artifacts SET origin = 'agent' WHERE created_by_agent_id IS NOT NULL")
    assert _origin(made) == "agent"


def test_the_filter_narrows_list_and_facets_and_counts_ignore_their_own_selection(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    person = _artifact(c, tok, "Person")
    imported = _artifact(c, tok, "Imported")
    _set_origin(imported, "confluence")

    assert _listed(c, tok, origin="confluence") == [imported]
    assert person in _listed(c, tok, origin="person") and imported not in _listed(c, tok, origin="person")

    narrowed = c.get("/api/artifacts/facets", params={"view": "mine", "origin": "confluence"}, headers=tok).json()
    assert narrowed["total"] == 1
    counts = {o["origin"]: o["count"] for o in narrowed["origins"]}
    assert counts["confluence"] == 1 and counts["person"] >= 1


def test_the_filter_narrows_lexical_candidates_and_honours_access(state_backend, seeded_app_both, monkeypatch):
    from src.repositories import artifacts_repo

    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    mine = _artifact(c, tok, "Zebra mine")
    _set_origin(mine, "confluence")
    other = _artifact(c, tok, "Zebra other")
    hidden = _artifact(c, tok, "Zebra hidden")
    _set_origin(hidden, "confluence")
    _sql("UPDATE artifacts SET owner_user_id = 'admin1', visibility = 'private' WHERE id = :a", a=hidden)
    _sql("DELETE FROM resource_grants WHERE resource_type = 'artifact' AND resource_id = :a", a=hidden)

    found = artifacts_repo().lexical_candidates("analyst1", q="Zebra", origin="confluence", include_everyone=True)
    ids = {r["id"] for r in found}
    assert mine in ids and other not in ids and hidden not in ids

    facets = c.get("/api/artifacts/facets", params={"view": "mine"}, headers=tok).json()
    assert {o["origin"]: o["count"] for o in facets["origins"]}["confluence"] == 1


def test_an_explicit_origin_answers_404_while_the_switch_is_off(state_backend, seeded_app_both, monkeypatch):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch, on=False)
    _artifact(c, tok)
    for path in ("/api/artifacts", "/api/artifacts/facets"):
        refused = c.get(path, params={"origin": "agent"}, headers=tok)
        assert refused.status_code == 404, refused.text
        assert refused.json()["detail"]["error"] == "confluence_import_disabled"
    assert c.get("/api/artifacts", headers=tok).status_code == 200
    assert "origins" not in c.get("/api/artifacts/facets", headers=tok).json()


def test_a_person_archive_has_no_origin_key_and_a_non_person_origin_survives_a_round_trip(
    state_backend, seeded_app_both, monkeypatch
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    plain = _export(c, tok, _artifact(c, tok))
    assert b'"origin"' not in zipfile.ZipFile(io.BytesIO(plain)).read(".agnes/manifest.json")
    assert "origin" not in _manifest(plain)["required_capabilities"]

    source = _artifact(c, tok, "Imported")
    _set_origin(source, "confluence")
    archive = _export(c, tok, source)
    manifest = _manifest(archive)
    assert manifest["artifact"]["origin"] == "confluence"
    assert "origin" in manifest["required_capabilities"]
    assert _origin(_import_now(c, tok, archive)) == "confluence"


def test_an_archive_with_an_origin_is_refused_while_the_switch_is_off(state_backend, seeded_app_both, monkeypatch):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    source = _artifact(c, tok)
    _set_origin(source, "notion")
    archive = _export(c, tok, source)
    _switches(monkeypatch, False)
    refused = _post_zip(c, tok, archive)
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "unsupported_content", refused.text
    assert "origin" in refused.text


def test_an_undeclared_origin_makes_the_archive_invalid(state_backend, seeded_app_both, monkeypatch):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    archive = _export(c, tok, _artifact(c, tok))

    def edit(manifest: dict) -> None:
        manifest["artifact"]["origin"] = "confluence"

    refused = _post_zip(c, tok, _rewrite(archive, edit))
    assert refused.status_code == 422 and refused.json()["detail"]["error"] == "archive_invalid", refused.text
