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


def _route_cli(monkeypatch, tmp_path, client, headers):
    import cli.commands.artifact as artifact_mod

    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "agnes-config"))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    monkeypatch.setattr(artifact_mod, "api_get", lambda path, **kw: client.get(path, headers=headers, **kw))
    monkeypatch.setattr(artifact_mod, "api_get_stream", _stream_to(client, headers))


def _stream_to(client, headers):
    import contextlib

    @contextlib.contextmanager
    def stream(path, *, timeout=30.0, **kw):
        with client.stream("GET", path, headers=headers, **kw) as response:
            yield response

    return stream


def _archive(response) -> tuple[zipfile.ZipFile, dict]:
    assert response.status_code == 200, response.text
    zf = zipfile.ZipFile(io.BytesIO(response.content))
    return zf, json.loads(zf.read(".agnes/manifest.json"))


def _home(manifest: dict) -> list[dict]:
    return [r for r in manifest["revisions"] if r["page_id"] == "home"]


def _sub_pages(manifest: dict) -> list[dict]:
    return [p for p in manifest["pages"] if p["id"] != "home"]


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
    r = c.get(f"/api/artifacts/{aid}/archive", headers=tok)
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
    assert c.get(f"/api/artifacts/{aid}/archive", headers=reader).status_code in (403, 404)
    assert c.get(f"/api/artifacts/{aid}/archive", headers=_auth(seeded_app_both["admin_token"])).status_code == 200


def test_export_carries_the_whole_history_and_every_byte_matches(
    state_backend, seeded_app_both, monkeypatch, fake_store, pg_engine
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _rich_artifact(c, tok, pg_engine)
    zf, manifest = _archive(c.get(f"/api/artifacts/{made['id']}/archive", headers=tok))

    assert [v["number"] for v in _home(manifest)] == [1, 3]
    home_page = next(p for p in manifest["pages"] if p["id"] == "home")
    assert (home_page["displayed_revision"], home_page["latest_revision"], home_page["head_mode"]) == (3, 3, "latest")
    assert manifest["schema"] == 3 and manifest["scope"] == "history" and manifest["link_rewrite"] == "projections"
    assert manifest["required_capabilities"] == [] and manifest["assets"] == []
    assert manifest["complete"] is False and "unavailable_reference:base_version:home:v3:2" in manifest["omissions"]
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
    for entry in _home(manifest):
        row = rows[entry["number"]]
        html = zf.read(entry["files"]["html"]["path"])
        assert entry["files"]["html"]["path"] == f".agnes/history/home/v{entry['number']:06d}/index.html"
        assert html == fake_store.objects[row.html_key]
        assert hashlib.sha256(html).hexdigest() == entry["files"]["html"]["sha256"] == row.html_sha256
        assert entry["source_type"] == row.source_type
        if row.source_key:
            assert zf.read(entry["files"]["source"]["path"]) == fake_store.objects[row.source_key]
    assert {p["id"]: p["trashed"] for p in _sub_pages(manifest)} == {
        made["page_id"]: False,
        made["trashed_page_id"]: True,
    }
    assert sorted(cm["origin"] for cm in manifest["comments"]) == ["comment", "form"]
    commented = next(cm for cm in manifest["comments"] if cm["origin"] == "comment")
    assert commented["author_name"] == "Analyst" and [r["body"] for r in commented["replies"]] == ["Agreed"]
    assert commented["target"] == {"page_id": "home", "revision": 3, "selector": None}
    assert [d["decided_by_name"] for d in manifest["decisions"]] == ["CEO"]
    assert manifest["decisions"][0]["target"] == {"page_id": "home", "revision": 3}
    assert [link["target_id"] for link in manifest["links"]] == [made["other"]]
    assert (
        len(_home(manifest)),
        len(_sub_pages(manifest)),
        len(manifest["comments"]),
        len(manifest["decisions"]),
    ) == (
        2,
        2,
        2,
        1,
    )
    assert manifest["pages"][0]["id"] == "home"
    paths = {p["path"]: p for p in manifest["projections"]}
    assert set(paths) == {"README.md", "Comments.md", "Decisions.md", "Home.md", "Appendix.md", ".agnes/trash/Old.md"}
    assert {p["kind"] for p in paths.values()} == {"readme", "comments", "decisions", "page", "trash"}
    for projection in manifest["projections"]:
        assert hashlib.sha256(zf.read(projection["path"])).hexdigest() == projection["sha256"]
    assert zf.read("Home.md") == zf.read(".agnes/history/home/v000003/source.md")
    assert set(zf.namelist()) == {".agnes/manifest.json", *paths} | {
        f
        for entry in manifest["revisions"]
        for f in (ref["path"] for ref in entry["files"].values() if ref)
    }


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
    zf, manifest = _archive(c.get(f"/api/artifacts/{aid}/archive", headers=tok))
    blob = zf.read(".agnes/manifest.json").decode()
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
    r = c.get(f"/api/artifacts/{aid}/archive", headers=tok)
    assert r.status_code == 409 and r.json()["detail"]["error"] == "export_incomplete"
    assert created and not any(os.path.exists(p) for p in created)


def test_the_export_budget_is_per_person_not_per_artifact(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts.service import _utc_hour, service

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    first = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    second = c.post("/api/artifacts", json={"markdown": "# Two"}, headers=tok).json()["id"]
    c.post(f"/api/artifacts/{first}/versions", json={"markdown": "# One b", "base_version": 1}, headers=tok)
    assert c.get(f"/api/artifacts/{first}/archive", headers=tok).status_code == 200
    assert c.get(f"/api/artifacts/{second}/archive", headers=tok).status_code == 200
    repo = service().repo
    assert repo.read_counter("transfer", "analyst1", _utc_hour()) == 2
    assert repo.read_counter("exports", f"{first}:analyst1", _utc_hour()) == 0


def test_the_export_is_audited_once_without_content(state_backend, seeded_app_both, monkeypatch, pg_engine):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Audited body text"}, headers=tok).json()["id"]
    assert c.get(f"/api/artifacts/{aid}/archive", headers=tok).status_code == 200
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
    from cli.main import app
    from tests._cli import CliRunner

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _route_cli(monkeypatch, tmp_path, c, tok)
    aid = c.post("/api/artifacts", json={"markdown": "# CLI"}, headers=tok).json()["id"]
    target = tmp_path / "out.zip"
    result = CliRunner().invoke(app, ["artifact", "export", aid, "-o", str(target)])
    assert result.exit_code == 0, result.output
    assert "1 versions" in result.output and target.exists()
    assert validate_archive(target, LIMITS).counts()["versions"] == 1
    again = CliRunner().invoke(app, ["artifact", "export", aid, "-o", str(target)])
    assert again.exit_code == 1 and "already exists" in again.output


def _track_temp_files(monkeypatch) -> list[str]:
    created: list[str] = []
    real_mkstemp = tempfile.mkstemp

    def tracking(*args, **kwargs):
        fd, path = real_mkstemp(*args, **kwargs)
        created.append(path)
        return fd, path

    monkeypatch.setattr("src.artifacts.transfer_export.tempfile.mkstemp", tracking)
    return created


def test_a_range_request_still_gets_the_file_and_leaves_nothing_behind(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    created = _track_temp_files(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    r = c.get(f"/api/artifacts/{aid}/archive", headers={**tok, "Range": "bytes=999999999999-"})
    assert r.status_code == 200 and zipfile.ZipFile(io.BytesIO(r.content)).testzip() is None
    assert created and not any(os.path.exists(p) for p in created)


def test_stale_temp_exports_are_swept_but_fresh_ones_stay(state_backend, seeded_app_both, monkeypatch, tmp_path):
    _pg(state_backend)
    _knowledge(monkeypatch)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    stale, fresh = tmp_path / "agnes-export-stale.zip", tmp_path / "agnes-export-fresh.zip"
    stale.write_bytes(b"old")
    fresh.write_bytes(b"new")
    os.utime(stale, (1, 1))
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    assert c.get(f"/api/artifacts/{aid}/archive", headers=tok).status_code == 200
    assert not stale.exists() and fresh.exists()


def test_a_version_published_by_an_agent_is_named_after_the_agent(
    state_backend, seeded_app_both, monkeypatch, pg_engine
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.repositories import agents_repo

    agents_repo().create(id="agent-r1", owner_user_id="analyst1", name="Researcher", slug="researcher")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# Two", "base_version": 1}, headers=tok)
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET author_agent_id = 'agent-r1' WHERE artifact_id = :id AND number = 2"),
            {"id": aid},
        )
    _, manifest = _archive(c.get(f"/api/artifacts/{aid}/archive", headers=tok))
    assert [v["author_name"] for v in _home(manifest)] == ["Analyst", "Researcher"]


def test_email_addresses_never_reach_a_name_field(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id="alice1", email="alice@example.com", name="Alice <alice@example.com>")
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    c.put(
        f"/api/sharing/artifact/{aid}",
        json={"users": [{"email": "alice@example.com", "level": "contribute"}]},
        headers=tok,
    )
    alice = _auth(create_access_token("alice1", "alice@example.com"))
    assert c.post(f"/api/artifacts/{aid}/comments", json={"body": "hello"}, headers=alice).status_code == 201
    made = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={"title": "Go", "outcome": "accepted", "decided_by_name": "bob@corp.com"},
        headers=tok,
    )
    assert made.status_code == 201, made.text
    zf, manifest = _archive(c.get(f"/api/artifacts/{aid}/archive", headers=tok))
    assert manifest["comments"][0]["author_name"] == "Alice"
    assert manifest["decisions"][0]["decided_by_name"] is None
    assert "@" not in zf.read(".agnes/manifest.json").decode()


def test_names_and_related_links_are_read_inside_the_snapshot(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_export
    from src.artifacts.service import service

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=tok).json()["id"]
    assert c.post(f"/api/artifacts/{aid}/related", json={"target": other}, headers=tok).status_code == 201

    def refuse(*args, **kwargs):
        raise AssertionError("a name was looked up outside the snapshot")

    monkeypatch.setattr("src.repositories.users_repo", refuse)
    kept = transfer_export.snapshot(service().repo, aid, manifest_budget=1 << 20, readable=lambda row: True)
    hidden = transfer_export.snapshot(service().repo, aid, manifest_budget=1 << 20, readable=lambda row: False)
    assert kept["user_names"] == {"analyst1": "Analyst"} and [r["id"] for r in kept["related"]] == [other]
    assert hidden["related"] == []


def test_a_page_without_a_live_version_is_exported_and_the_gap_is_declared(
    state_backend, seeded_app_both, monkeypatch, pg_engine
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Empty", "markdown": "# P"}, headers=tok).json()
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_page_versions WHERE page_id = :p"), {"p": page["id"]})
    _, manifest = _archive(c.get(f"/api/artifacts/{aid}/archive", headers=tok))
    assert [(p["id"], p["displayed_revision"], p["projection"]) for p in _sub_pages(manifest)] == [
        (page["id"], None, None)
    ]
    assert [r for r in manifest["revisions"] if r["page_id"] == page["id"]] == []
    assert manifest["complete"] is False
    assert any(o.startswith("unavailable_reference:page_head_version") for o in manifest["omissions"])


def test_the_manifest_carries_the_fields_a_byte_exact_importer_needs(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    import base64

    from PIL import Image

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "P", "markdown": "# P"}, headers=tok).json()
    assert c.delete(f"/api/artifacts/{aid}/pages/{page['id']}", headers=tok).status_code == 204
    picture = io.BytesIO()
    Image.new("RGB", (1200, 630), (10, 20, 30)).save(picture, "PNG")
    image = "data:image/png;base64," + base64.b64encode(picture.getvalue()).decode()
    assert c.put(f"/api/artifacts/{aid}/cover", json={"image": image}, headers=tok).status_code == 200
    zf, manifest = _archive(c.get(f"/api/artifacts/{aid}/archive", headers=tok))
    art = manifest["artifact"]
    assert art["created_at"] and art["cover_sha256"] == art["cover"]["sha256"]
    assert hashlib.sha256(zf.read(art["cover"]["path"])).hexdigest() == art["cover_sha256"]
    exported_page = _sub_pages(manifest)[0]
    assert exported_page["trashed"] is True and exported_page["trashed_at"] and exported_page["latest_revision"] == 1
    assert art["cover"]["path"].startswith(".agnes/cover.")
    assert {"queries_metrics", "actions", "expires_at", "data_mode", "certified_usage"} <= set(manifest["excluded"])


def test_metadata_over_its_own_budget_fails_early_as_export_too_large(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app import instance_config

    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_transfer_manifest_bytes", 4096)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    for _ in range(3):
        assert c.post(f"/api/artifacts/{aid}/comments", json={"body": "x" * 3000}, headers=tok).status_code == 201
    r = c.get(f"/api/artifacts/{aid}/archive", headers=tok)
    assert r.status_code == 413 and r.json()["detail"]["error"] == "export_too_large"


def test_a_version_larger_than_a_lowered_html_limit_still_exports(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app import instance_config

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    html = "<p>" + "x" * 5000 + "</p>"
    aid = c.post("/api/artifacts", json={"html": html, "title": "Big"}, headers=tok).json()["id"]
    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_html_bytes", 1000)
    response = c.get(f"/api/artifacts/{aid}/archive", headers=tok)
    zf, manifest = _archive(response)
    assert zf.testzip() is None
    entry = _home(manifest)[0]
    assert zf.read(entry["files"]["html"]["path"]) == html.encode()
    assert len(html) > 1000


def test_an_explicit_export_file_cap_is_kept(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_export
    from src.artifacts.errors import TooLarge
    from src.artifacts.service import service
    from src.repositories import artifacts_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"html": "<p>" + "x" * 5000 + "</p>", "title": "Big"}, headers=tok).json()["id"]
    with pytest.raises(TooLarge):
        transfer_export.build_export(
            repo=artifacts_repo(),
            store=service().store,
            artifact_id=aid,
            base_url="https://agnes.example",
            agnes_version="test",
            readable=lambda _row: True,
            limits=TransferLimits(max_transfer_bytes=200 << 20, max_file_bytes=1000),
        )

class _FailingDownload:
    status_code = 200

    def iter_bytes(self, size):
        yield b"PK" * 10
        raise OSError("no space left on device")


class _GarbageDownload:
    status_code = 200

    def iter_bytes(self, size):
        yield b"not a zip at all"


@pytest.mark.parametrize("failure", ["disk_full", "too_big", "not_a_zip"])
def test_the_cli_leaves_no_partial_file_behind_whatever_goes_wrong(
    state_backend, seeded_app_both, monkeypatch, tmp_path, failure
):
    _pg(state_backend)
    import contextlib

    import cli.commands.artifact as artifact_mod
    from cli.main import app
    from tests._cli import CliRunner

    if failure == "too_big":
        monkeypatch.setattr(artifact_mod, "_EXPORT_READ_LIMIT", 4)
    response = _FailingDownload() if failure == "disk_full" else _GarbageDownload()

    @contextlib.contextmanager
    def stream(path, *, timeout=30.0, **kw):
        yield response

    _route_cli(monkeypatch, tmp_path, seeded_app_both["client"], _auth(seeded_app_both["analyst_token"]))
    monkeypatch.setattr(artifact_mod, "api_get_stream", stream)
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    result = CliRunner().invoke(app, ["artifact", "export", "someid", "-o", str(download_dir / "out.zip")])
    assert result.exit_code != 0
    assert list(download_dir.iterdir()) == []


@pytest.mark.parametrize("force", [False, True])
def test_the_cli_never_clobbers_a_file_that_appears_during_the_download(
    state_backend, seeded_app_both, monkeypatch, tmp_path, force
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from cli.main import app
    from src.artifacts import transfer
    from tests._cli import CliRunner

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _route_cli(monkeypatch, tmp_path, c, tok)
    aid = c.post("/api/artifacts", json={"markdown": "# CLI"}, headers=tok).json()["id"]
    download_dir = tmp_path / "downloads"
    download_dir.mkdir()
    target = download_dir / "out.zip"
    real_validate = transfer.validate_archive

    def rival_appears(path, limits):
        target.write_bytes(b"someone else's file")
        return real_validate(path, limits)

    monkeypatch.setattr(transfer, "validate_archive", rival_appears)
    args = ["artifact", "export", aid, "-o", str(target)] + (["--force"] if force else [])
    result = CliRunner().invoke(app, args)
    if force:
        assert result.exit_code == 0 and zipfile.is_zipfile(target)
    else:
        assert result.exit_code == 1 and target.read_bytes() == b"someone else's file"
    assert [p.name for p in download_dir.iterdir()] == ["out.zip"]


def test_names_and_related_links_count_against_the_metadata_budget(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_export
    from src.artifacts.service import service

    seen: list[dict] = []

    class Recording(transfer_export._Budget):
        def add(self, row):
            seen.append(row)
            super().add(row)

    monkeypatch.setattr(transfer_export, "_Budget", Recording)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=tok).json()["id"]
    assert c.post(f"/api/artifacts/{aid}/related", json={"target": other}, headers=tok).status_code == 201
    transfer_export.snapshot(service().repo, aid, manifest_budget=1 << 20, readable=lambda row: True)
    assert {"name": "Analyst"} in seen
    assert {"id": other, "title": "Other", "kind": "related"} in seen


def test_unexported_columns_do_not_count_against_the_metadata_budget(
    state_backend, seeded_app_both, monkeypatch, pg_engine
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from app import instance_config

    monkeypatch.setitem(instance_config._ARTIFACTS_LIMIT_DEFAULTS, "max_transfer_manifest_bytes", 4096)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    findings = json.dumps([{"note": "x" * 100_000}])
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_versions SET code_review_findings = CAST(:f AS jsonb) WHERE artifact_id = :id"),
            {"f": findings, "id": aid},
        )
    assert c.get(f"/api/artifacts/{aid}/archive", headers=tok).status_code == 200


def test_related_links_over_the_cap_are_declared_as_an_omission(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.artifacts import transfer_export

    monkeypatch.setattr(transfer_export, "MAX_RELATED", 1)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    for _ in range(2):
        other = c.post("/api/artifacts", json={"markdown": "# Other"}, headers=tok).json()["id"]
        assert c.post(f"/api/artifacts/{aid}/related", json={"target": other}, headers=tok).status_code == 201
    _, manifest = _archive(c.get(f"/api/artifacts/{aid}/archive", headers=tok))
    assert len(manifest["links"]) == 1
    assert "related_links_truncated:1" in manifest["omissions"] and manifest["complete"] is False


def test_reading_files_follow_the_pinned_revision_and_have_safe_unique_names(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One\n\nfirst"}, headers=tok).json()["id"]
    assert (
        c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# One\n\nsecond", "base_version": 1}, headers=tok)
    ).status_code == 201
    assert c.put(f"/api/artifacts/{aid}/head", json={"mode": "pinned", "number": 1}, headers=tok).status_code == 200
    for title in ("Same", "Same", "Q3/Q4 \U0001f680 plan", "CON", "Home", "README"):
        made = c.post(f"/api/artifacts/{aid}/pages", json={"title": title, "markdown": f"# {title}"}, headers=tok)
        assert made.status_code == 201, made.text
    zf, manifest = _archive(c.get(f"/api/artifacts/{aid}/archive", headers=tok))
    assert zf.read("Home.md") == zf.read(".agnes/history/home/v000001/source.md")
    assert b"first" in zf.read("Home.md") and b"second" not in zf.read("Home.md")
    root = sorted(n for n in zf.namelist() if "/" not in n)
    assert root == sorted(
        ["Home.md", "README.md", "Same.md", "Same 2.md", "Q3-Q4 \U0001f680 plan.md", "_CON.md", "Home 2.md", "README 2.md"]
    )
    home_page = next(p for p in manifest["pages"] if p["id"] == "home")
    assert (home_page["head_mode"], home_page["displayed_revision"], home_page["latest_revision"]) == ("pinned", 1, 2)
    readme = zf.read("README.md").decode()
    assert "link_rewrite: projections" in readme and "schema" in readme.lower()
    assert len({n.casefold() for n in zf.namelist()}) == len(zf.namelist())


def test_a_home_page_without_markdown_is_projected_as_html(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    created = c.post("/api/artifacts", json={"html": "<h1>Hand made</h1>", "title": "Plain"}, headers=tok)
    assert created.status_code == 201, created.text
    zf, manifest = _archive(c.get(f"/api/artifacts/{created.json()['id']}/archive", headers=tok))
    assert "Home.html" in zf.namelist() and "Home.md" not in zf.namelist()
    assert zf.read("Home.html") == zf.read(".agnes/history/home/v000001/index.html")
    assert "HTML only" in zf.read("README.md").decode()
    assert _home(manifest)[0]["files"]["source"] is None


def test_the_current_scope_carries_only_displayed_revisions_and_no_trash(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _rich_artifact(c, tok, None)
    again = c.post(
        f"/api/artifacts/{made['id']}/pages/{made['page_id']}/versions",
        json={"markdown": "# Appx two", "base_version": 1},
        headers=tok,
    )
    assert again.status_code == 201, again.text
    response = c.get(f"/api/artifacts/{made['id']}/archive", params={"scope": "current"}, headers=tok)
    zf, manifest = _archive(response)
    assert manifest["scope"] == "current" and manifest["complete"] is False
    assert [(r["page_id"], r["number"]) for r in manifest["revisions"]] == [("home", 3), (made["page_id"], 2)]
    assert [p["id"] for p in _sub_pages(manifest)] == [made["page_id"]]
    assert not [n for n in zf.namelist() if n.startswith(".agnes/trash/")]
    assert sorted(p["kind"] for p in manifest["projections"]) == ["comments", "decisions", "page", "page", "readme"]
    assert len(manifest["comments"]) == 2 and len(manifest["decisions"]) == 1
    assert _home(manifest)[0]["base_revision"] is None
    assert not any(o.startswith("unavailable_reference:base_version") for o in manifest["omissions"])


def test_an_unknown_scope_is_refused(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    assert c.get(f"/api/artifacts/{aid}/archive", params={"scope": "everything"}, headers=tok).status_code == 422


def test_the_cli_exports_the_current_scope(state_backend, seeded_app_both, monkeypatch, tmp_path):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from cli.main import app
    from tests._cli import CliRunner

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    _route_cli(monkeypatch, tmp_path, c, tok)
    aid = c.post("/api/artifacts", json={"markdown": "# CLI"}, headers=tok).json()["id"]
    target = tmp_path / "now.zip"
    result = CliRunner().invoke(app, ["artifact", "export", aid, "-o", str(target), "--scope", "current", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["scope"] == "current"
    assert validate_archive(target, LIMITS).scope == "current"
    refused = CliRunner().invoke(app, ["artifact", "export", aid, "-o", str(tmp_path / "x.zip"), "--scope", "all"])
    assert refused.exit_code == 2


def test_discussion_keeps_its_original_revision_when_the_archive_does_not_hold_it(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# One"}, headers=tok).json()["id"]
    assert c.post(f"/api/artifacts/{aid}/versions", json={"markdown": "# Two", "base_version": 1}, headers=tok).status_code == 201
    thread = c.post(f"/api/artifacts/{aid}/comments", json={"body": "about one", "version": 1}, headers=tok).json()
    decision = c.post(
        f"/api/artifacts/{aid}/decisions",
        json={"title": "Go", "outcome": "accepted", "version_number": 1},
        headers=tok,
    ).json()
    _, manifest = _archive(c.get(f"/api/artifacts/{aid}/archive", params={"scope": "current"}, headers=tok))
    assert manifest["comments"][0]["target"]["revision"] == 1
    assert manifest["decisions"][0]["target"] == {"page_id": "home", "revision": 1}
    assert f"unavailable_reference:comment_version:{thread['id']}:1" in manifest["omissions"]
    assert f"unavailable_reference:decision_version:{decision['id']}:1" in manifest["omissions"]
    _, history = _archive(c.get(f"/api/artifacts/{aid}/archive", headers=tok))
    assert history["comments"][0]["target"]["revision"] == 1
    assert not any("comment_version" in o for o in history["omissions"])


def test_space_relationships_are_exported_as_external_references(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    from src.repositories import artifact_spaces_repo

    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    space = c.post("/api/artifacts", json={"markdown": "# Space", "title": "Hub"}, headers=tok).json()["id"]
    member = c.post("/api/artifacts", json={"markdown": "# Member", "title": "Leaf"}, headers=tok).json()["id"]
    repo = artifact_spaces_repo()
    repo.enable(space, "analyst1")
    repo.put_member(space, member, position=None, created_by="analyst1")
    _, hub = _archive(c.get(f"/api/artifacts/{space}/archive", headers=tok))
    assert [(link["kind"], link["target_id"], link["title"]) for link in hub["links"]] == [
        ("space_member", member, "Leaf")
    ]
    _, leaf = _archive(c.get(f"/api/artifacts/{member}/archive", headers=tok))
    assert [(link["kind"], link["target_id"]) for link in leaf["links"]] == [("space_member_of", space)]
    assert "space_membership" not in leaf["excluded"]
