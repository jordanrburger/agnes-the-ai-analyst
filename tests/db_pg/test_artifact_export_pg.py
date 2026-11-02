from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import zipfile

import pytest
import sqlalchemy as sa

from src.artifacts.transfer import TransferLimits, validate_archive
from tests.artifacts.fakes import FakeObjectStore

pytestmark = pytest.mark.pg_only

LIMITS = TransferLimits(max_transfer_bytes=64 << 20, max_file_bytes=32 << 20)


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
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _pg(state_backend) -> None:
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")


def _knowledge(monkeypatch, on: bool = True) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: on if name == "artifact_knowledge_spaces" else real(name)
    )


def _reader_token() -> str:
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="reader1", email="reader1@test.com", name="Reader")
    return create_access_token("reader1", "reader1@test.com")


def _archive(response) -> tuple[zipfile.ZipFile, dict]:
    assert response.status_code == 200, response.text
    zf = zipfile.ZipFile(io.BytesIO(response.content))
    return zf, json.loads(zf.read("manifest.json"))


def _rich_artifact(c, tok, pg_engine) -> dict:
    created = c.post("/api/artifacts", json={"markdown": "# Plan\n\nBody *one*.", "title": "Plan"}, headers=tok)
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    v2 = c.post(
        f"/api/artifacts/{aid}/versions",
        json={"html": "<h1>Plan</h1><p>two</p>", "markdown_source": "# Plan\n\ntwo", "base_version": 1, "note": "n2"},
        headers=tok,
    )
    assert v2.status_code == 201, v2.text
    v3 = c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# Plan\n\nthree", "base_version": 2}, headers=tok)
    assert v3.status_code == 201, v3.text
    assert c.delete(f"/api/artifacts/{aid}/versions/2", headers=tok).status_code == 204
    thread = c.post(f"/api/artifacts/{aid}/comments", json={"body": "A remark", "version": 3}, headers=tok).json()
    assert (
        c.post(
            f"/api/artifacts/{aid}/comments/{thread['id']}/replies", json={"body": "Agreed"}, headers=tok
        ).status_code
        == 201
    )
    from src.repositories import artifact_comments_repo

    artifact_comments_repo().create_thread(
        artifact_id=aid, version_number=3, selector=None, body="form answer", author_user_id="analyst1", origin="form"
    )
    decision = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={"title": "Go", "outcome": "accepted", "decided_by_name": "CEO", "version_number": 3},
        headers=tok,
    )
    assert decision.status_code == 201, decision.text
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Appendix", "markdown": "# Appx"}, headers=tok)
    assert page.status_code == 201, page.text
    trashed = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Old", "markdown": "# Old"}, headers=tok).json()
    assert c.delete(f"/api/artifacts/{aid}/pages/{trashed['id']}", headers=tok).status_code == 204
    other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=tok).json()
    assert c.post(f"/api/artifacts/{aid}/related", json={"target": other["id"]}, headers=tok).status_code == 201
    return {"id": aid, "page_id": page.json()["id"], "trashed_page_id": trashed["id"], "other": other["id"]}


def test_export_is_refused_while_the_switch_is_off(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch, False)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Q3"}, headers=tok).json()["id"]
    r = c.get(f"/api/artifacts/{aid}/export", headers=tok)
    assert r.status_code == 404 and r.json()["detail"]["error"] == "artifact_knowledge_spaces_disabled"


def test_a_reader_cannot_export_but_an_admin_can(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, owner = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Q3"}, headers=owner).json()["id"]
    reader = _auth(_reader_token())
    shared = c.put(
        f"/api/sharing/artifact/{aid}", json={"users": [{"email": "reader1@test.com", "level": "read"}]}, headers=owner
    )
    assert shared.status_code == 200, shared.text
    assert c.get(f"/api/artifacts/{aid}/export", headers=reader).status_code in (403, 404)
    assert c.get(f"/api/artifacts/{aid}/export", headers=_auth(seeded_app_both["admin_token"])).status_code == 200


def test_export_carries_the_whole_history_and_every_byte_matches(
    state_backend, seeded_app_both, monkeypatch, fake_store, pg_engine
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _rich_artifact(c, tok, pg_engine)
    zf, manifest = _archive(c.get(f"/api/artifacts/{made['id']}/export", headers=tok))

    assert [v["number"] for v in manifest["versions"]] == [1, 3]
    assert manifest["artifact"]["head_version"] == 3 and manifest["complete"] is True
    with pg_engine.connect() as conn:
        rows = {
            r.number: r
            for r in conn.execute(
                sa.text(
                    "SELECT number, html_key, source_key, source_type, html_sha256 FROM artifact_versions WHERE artifact_id = :id"
                ),
                {"id": made["id"]},
            )
        }
    for entry in manifest["versions"]:
        row = rows[entry["number"]]
        html = zf.read(entry["files"]["html"]["path"])
        assert html == fake_store.objects[row.html_key]
        assert hashlib.sha256(html).hexdigest() == entry["files"]["html"]["sha256"] == row.html_sha256
        assert entry["source_type"] == row.source_type
        if row.source_key:
            assert zf.read(entry["files"]["source"]["path"]) == fake_store.objects[row.source_key]
    assert {p["id"]: p["trashed"] for p in manifest["pages"]} == {made["page_id"]: False, made["trashed_page_id"]: True}
    assert sorted(cm["origin"] for cm in manifest["comments"]) == ["comment", "form"]
    commented = next(cm for cm in manifest["comments"] if cm["origin"] == "comment")
    assert commented["author_name"] == "Analyst" and [r["body"] for r in commented["replies"]] == ["Agreed"]
    assert [d["decided_by_name"] for d in manifest["decisions"]] == ["CEO"]
    assert [link["target_id"] for link in manifest["related_links"]] == [made["other"]]
    assert (
        len(manifest["versions"]),
        len(manifest["pages"]),
        len(manifest["comments"]),
        len(manifest["decisions"]),
    ) == (
        2,
        2,
        2,
        1,
    )


def test_export_names_people_but_carries_no_ids_emails_or_secrets(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    reader_token = _reader_token()
    pub = c.post("/api/artifacts", json={"markdown": "# Secret sauce"}, headers=tok).json()
    aid = pub["id"]
    c.put(
        f"/api/sharing/artifact/{aid}",
        json={"users": [{"email": "reader1@test.com", "level": "contribute"}]},
        headers=tok,
    )
    c.post(f"/api/artifacts/{aid}/comments", json={"body": "from reader"}, headers=_auth(reader_token))
    assert (
        c.put(
            f"/api/artifacts/{aid}/visibility", json={"visibility": "public", "password": "hunter2-pass"}, headers=tok
        ).status_code
        == 200
    )
    rotated = c.post(f"/api/artifacts/{aid}/rotate-link", headers=tok)
    assert rotated.status_code == 200, rotated.text
    detail = c.get(f"/api/artifacts/{aid}", headers=tok).json()
    assert detail["share_id"] != aid
    zf, manifest = _archive(c.get(f"/api/artifacts/{aid}/export", headers=tok))
    blob = zf.read("manifest.json").decode()
    for forbidden in (
        "analyst1",
        "reader1",
        "admin1",
        "@test.com",
        "hunter2-pass",
        detail["share_id"],
        "password_hash",
    ):
        assert forbidden not in blob, forbidden
    assert next(cm for cm in manifest["comments"])["author_name"] == "Reader"
    assert "sharing_grants" in manifest["excluded"] and "user_group_agent_ids_and_emails" in manifest["excluded"]


def test_a_missing_blob_fails_the_export_and_leaves_no_partial_file(
    state_backend, seeded_app_both, monkeypatch, fake_store
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# Two", "base_version": 1}, headers=tok)
    missing = next(k for k in fake_store.objects if k.endswith("/v2/index.html"))
    del fake_store.objects[missing]
    created: list[str] = []
    real_mkstemp = tempfile.mkstemp

    def tracking(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        created.append(path)
        return fd, path

    monkeypatch.setattr("src.artifacts.transfer_export.tempfile.mkstemp", tracking)
    r = c.get(f"/api/artifacts/{aid}/export", headers=tok)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "export_incomplete"
    assert created and not any(os.path.exists(p) for p in created)


def test_one_zip_costs_one_unit_of_the_export_counter(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.service import _utc_hour, service

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# Two", "base_version": 1}, headers=tok)
    assert c.get(f"/api/artifacts/{aid}/export", headers=tok).status_code == 200
    assert service().repo.read_counter("exports", f"{aid}:analyst1", _utc_hour()) == 1


def test_the_export_is_audited_once_without_content(state_backend, seeded_app_both, monkeypatch, pg_engine):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Audited body text"}, headers=tok).json()["id"]
    assert c.get(f"/api/artifacts/{aid}/export", headers=tok).status_code == 200
    with pg_engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'artifact.exported' AND resource = :id"), {"id": aid}
        ).all()
    assert len(rows) == 1
    params = rows[0].params if isinstance(rows[0].params, dict) else json.loads(rows[0].params)
    assert params["versions"] == 1 and "Audited body text" not in json.dumps(params)


def test_the_cli_writes_a_verified_zip_and_reports_its_counts(state_backend, seeded_app_both, monkeypatch, tmp_path):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    monkeypatch.setattr(artifact_mod, "api_get", lambda path, **kw: c.get(path, headers=tok, **kw))
    aid = c.post("/api/artifacts", json={"markdown": "# CLI"}, headers=tok).json()["id"]
    target = tmp_path / "out.zip"
    result = CliRunner().invoke(app, ["artifact", "export", aid, "-o", str(target)])
    assert result.exit_code == 0, result.output
    assert "1 versions" in result.output and target.exists()
    assert validate_archive(target, LIMITS).counts()["versions"] == 1
    again = CliRunner().invoke(app, ["artifact", "export", aid, "-o", str(target)])
    assert again.exit_code == 1 and "already exists" in again.output
