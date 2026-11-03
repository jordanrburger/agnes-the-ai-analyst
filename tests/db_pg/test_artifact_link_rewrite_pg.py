from __future__ import annotations

import io
import json
import zipfile
from urllib.parse import quote

import pytest

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifact_import_pg import _auth, _export, _import_now, _knowledge, _pg

pytestmark = pytest.mark.pg_only

UNKNOWN = "ap_" + "e" * 32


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


def _zip(data: bytes) -> tuple[zipfile.ZipFile, dict]:
    zf = zipfile.ZipFile(io.BytesIO(data))
    return zf, json.loads(zf.read(".agnes/manifest.json"))


def _paths(manifest: dict) -> dict[str, str]:
    return {p["page_id"]: p["path"] for p in manifest["projections"] if p["kind"] != "readme"}


def _linked_artifact(c, tok) -> dict:
    aid = c.post("/api/artifacts", json={"markdown": "# Plan\n\nstart", "title": "Plan"}, headers=tok).json()["id"]
    ids = {}
    for key, title, body in (
        ("one", "Same", "# Same\n\nback to [home](agnes-page:home)"),
        ("two", "Same", "# Same again"),
        ("old", "Old", "# Old\n\nsee [one](agnes-page:{one})"),
    ):
        made = c.post(f"/api/artifacts/{aid}/pages", json={"title": title, "markdown": body}, headers=tok)
        assert made.status_code == 201, made.text
        ids[key] = made.json()["id"]
    assert c.delete(f"/api/artifacts/{aid}/pages/{ids['old']}", headers=tok).status_code == 204
    old_body = f"# Old\n\nsee [one](agnes-page:{ids['one']})"
    ids["old"] = c.post(
        f"/api/artifacts/{aid}/pages", json={"title": "Old", "markdown": old_body}, headers=tok
    ).json()["id"]
    assert c.delete(f"/api/artifacts/{aid}/pages/{ids['old']}", headers=tok).status_code == 204
    home = (
        "# Plan\n\n"
        f"[one](agnes-page:{ids['one']}) and [two](agnes-page:{ids['two']}) and [old](agnes-page:{ids['old']}) "
        f"and [gone](agnes-page:{UNKNOWN}) and [by ref][r] and [again][r]\n\n"
        f"Inline `[x](agnes-page:{ids['one']})` stays.\n\n"
        f"```\n[y](agnes-page:{ids['two']})\n```\n\n"
        f"Plain agnes-page:{ids['one']} text.\n\n"
        f"[r]: agnes-page:{ids['two']}\n"
    )
    v2 = c.post(f"/api/artifacts/{aid}/versions", json={"markdown": home, "base_version": 1}, headers=tok)
    assert v2.status_code == 201, v2.text
    return {"id": aid, "home": home, **ids}


def test_reading_files_link_to_their_siblings_and_the_history_stays_exact(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _linked_artifact(c, tok)
    zf, manifest = _zip(_export(c, tok, made["id"]))

    assert manifest["link_rewrite"] == "projections"
    paths = _paths(manifest)
    one, two = (quote(paths[made[k]]) for k in ("one", "two"))
    assert {one, two} == {"Same.md", "Same%202.md"}
    home = zf.read("Home.md").decode()
    assert f"[one]({one}) and [two]({two})" in home
    assert f"[old](agnes-page:{made['old']})" in home and f"[gone](agnes-page:{UNKNOWN})" in home
    assert f"[r]: {two}\n" in home
    assert f"`[x](agnes-page:{made['one']})`" in home
    assert f"```\n[y](agnes-page:{made['two']})\n```" in home
    assert f"Plain agnes-page:{made['one']} text." in home
    assert "[home](Home.md)" in zf.read(paths[made["one"]]).decode()
    trashed = zf.read(paths[made["old"]]).decode()
    assert paths[made["old"]].startswith(".agnes/trash/") and f"[one](../../{one})" in trashed

    readme = zf.read("README.md").decode()
    assert "Links left as written" in readme and UNKNOWN in readme and made["old"] in readme

    sources = [r for r in manifest["revisions"] if r["page_id"] == "home" and r["files"]["source"]]
    history = zf.read(sources[-1]["files"]["source"]["path"]).decode()
    assert history == made["home"] and f"agnes-page:{made['one']}" in history


def test_an_html_only_home_is_linked_by_its_html_name(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"html": "<h1>Hand made</h1>", "title": "Plain"}, headers=tok).json()["id"]
    body = "# Back\n\n[home](agnes-page:home)"
    assert c.post(f"/api/artifacts/{aid}/pages", json={"title": "Back", "markdown": body}, headers=tok).status_code == 201
    zf, _ = _zip(_export(c, tok, aid))
    assert "Home.html" in zf.namelist() and "[home](Home.html)" in zf.read("Back.md").decode()


def test_export_then_import_then_export_gives_the_same_reading_files(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    made = _linked_artifact(c, owner)
    first, first_manifest = _zip(_export(c, owner, made["id"]))
    copy = _import_now(c, importer, _export(c, owner, made["id"]))
    second, second_manifest = _zip(_export(c, importer, copy))

    reading = sorted(n for n in first.namelist() if not n.startswith(".agnes/") and n != "README.md")
    assert reading == sorted(n for n in second.namelist() if not n.startswith(".agnes/") and n != "README.md")
    for name in reading:
        assert first.read(name) == second.read(name), name
    assert sorted(_paths(first_manifest).values()) == sorted(_paths(second_manifest).values())
    assert second_manifest["link_rewrite"] == "projections"
    assert "[one](Same" in second.read("Home.md").decode()


def test_with_the_switch_off_nothing_is_rewritten(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _linked_artifact(c, tok)
    _knowledge(monkeypatch, False)
    from src.artifacts import transfer_export
    from src.artifacts.service import service
    from src.repositories import artifacts_repo

    result = transfer_export.build_export(
        repo=artifacts_repo(),
        store=service().store,
        artifact_id=made["id"],
        base_url="https://agnes.example",
        agnes_version="test",
        readable=lambda _row: True,
    )
    try:
        zf = zipfile.ZipFile(result.path)
        assert result.manifest.link_rewrite == "none"
        assert zf.read("Home.md").decode() == made["home"]
    finally:
        transfer_export.remove_export(result.path, result.lock)


def test_the_reader_export_and_agent_reads_resolve_page_links(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _linked_artifact(c, tok)

    read = c.get(f"/api/artifacts/{made['id']}/content", headers=tok)
    assert read.status_code == 200, read.text
    body = read.json()
    assert body["content"] == made["home"]
    by_target = {item["target"]: item for item in body["links"]}
    assert by_target[made["one"]]["status"] == "resolved" and by_target[made["one"]]["resolved_page_id"] == made["one"]
    assert by_target[made["old"]]["status"] == "trashed" and by_target[made["old"]]["url"] is None
    assert by_target[UNKNOWN] == {"target": UNKNOWN, "resolved_page_id": None, "url": None, "status": "unknown"}

    page = c.get(f"/api/artifacts/{made['id']}/pages/{made['one']}/content", headers=tok).json()
    assert page["content"].endswith("(agnes-page:home)") and page["links"][0]["resolved_page_id"] == "home"


def test_the_link_list_is_absent_with_the_switch_off(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _linked_artifact(c, tok)
    _knowledge(monkeypatch, False)
    body = c.get(f"/api/artifacts/{made['id']}/content", headers=tok).json()
    assert body["content"] == made["home"] and "links" not in body


def test_a_reader_cannot_tell_a_trashed_page_from_an_unknown_one(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _linked_artifact(c, tok)
    from tests.db_pg.test_artifact_export_pg import _reader_token

    reader = _auth(_reader_token())
    shared = c.put(
        f"/api/sharing/artifact/{made['id']}", json={"users": [{"email": "reader1@test.com", "level": "read"}]}, headers=tok
    )
    assert shared.status_code == 200, shared.text
    body = c.get(f"/api/artifacts/{made['id']}/content", headers=reader).json()
    by_target = {item["target"]: item for item in body["links"]}
    hidden = {"resolved_page_id": None, "url": None, "status": "unknown"}
    assert by_target[made["old"]] == {"target": made["old"], **hidden}
    assert by_target[UNKNOWN] == {"target": UNKNOWN, **hidden}
    assert by_target[made["one"]]["status"] == "resolved"


def test_identical_pages_keep_their_names_across_an_import(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=owner).json()["id"]
    ids = [
        c.post(f"/api/artifacts/{aid}/pages", json={"title": "Same", "markdown": "# Same"}, headers=owner).json()["id"]
        for _ in range(2)
    ]
    home = f"# Plan\n\n[A](agnes-page:{ids[0]}) [B](agnes-page:{ids[1]})\n"
    assert c.post(f"/api/artifacts/{aid}/versions", json={"markdown": home, "base_version": 1}, headers=owner).status_code == 201
    first, _ = _zip(_export(c, owner, aid))
    copy = _import_now(c, importer, _export(c, owner, aid))
    second, _ = _zip(_export(c, importer, copy))
    assert first.read("Home.md") == second.read("Home.md")


def test_names_survive_two_import_hops(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=owner).json()["id"]
    ids = [
        c.post(f"/api/artifacts/{aid}/pages", json={"title": "Same", "markdown": "# Same"}, headers=owner).json()["id"]
        for _ in range(2)
    ]
    home = f"# Plan\n\n[A](agnes-page:{ids[0]}) [B](agnes-page:{ids[1]})\n"
    assert c.post(f"/api/artifacts/{aid}/versions", json={"markdown": home, "base_version": 1}, headers=owner).status_code == 201
    first, _ = _zip(_export(c, owner, aid))
    hop1 = _import_now(c, importer, _export(c, owner, aid))
    hop2 = _import_now(c, importer, _export(c, importer, hop1))
    third, _ = _zip(_export(c, importer, hop2))
    assert first.read("Home.md") == third.read("Home.md")


def test_readme_gives_distinct_reasons_and_oversized_text_is_left(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=tok).json()["id"]
    body = "[x](agnes-page&#58;home)\n"
    assert c.post(f"/api/artifacts/{aid}/pages", json={"title": "Odd", "markdown": body}, headers=tok).status_code == 201
    zf, _ = _zip(_export(c, tok, aid))
    assert "agnes-page:home (unsupported syntax)" in zf.read("README.md").decode()
    assert zf.read("Odd.md").decode() == body

    import app.instance_config as config

    real = config.artifacts_limits
    monkeypatch.setattr(config, "artifacts_limits", lambda: {**real(), "max_link_rewrite_bytes": 5})
    big, _ = _zip(_export(c, tok, aid))
    assert "agnes-page:* (too large)" in big.read("README.md").decode()
