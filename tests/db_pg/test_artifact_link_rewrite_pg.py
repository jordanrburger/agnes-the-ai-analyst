from __future__ import annotations

import io
import json
import zipfile
from urllib.parse import quote

import pytest

from tests.artifacts.fakes import FakeObjectStore
from tests.db_pg.test_artifact_import_pg import _auth, _export, _import_now, _knowledge, _pg, _refused, _rewrite, _sql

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


def test_the_page_map_drops_trashed_pages_and_marks_a_page_no_link_reaches(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _linked_artifact(c, tok)
    body = f"# Lone\n\n[one](agnes-page:{made['one']})"
    lone = c.post(f"/api/artifacts/{made['id']}/pages", json={"title": "Lone", "markdown": body}, headers=tok)
    assert lone.status_code == 201, lone.text
    from src.artifacts.pages import home_page_id
    from src.artifacts.revision_links import page_graph
    from src.repositories import artifact_pages_repo

    graph = page_graph(made["id"], artifact_pages_repo().list(made["id"]))
    home, alone = home_page_id(made["id"]), lone.json()["id"]
    assert graph["home"] == home
    assert set(graph["edges"]) == {(home, made["one"]), (home, made["two"]), (made["one"], home), (alone, made["one"])}
    assert graph["unreachable"] == [alone]
    assert graph["complete"] is True
    from src.repositories import artifact_revision_links_repo

    repo = artifact_revision_links_repo()
    revision = next(row for row in artifact_pages_repo().list(made["id"]) if row["id"] == made["one"])["head_version"]
    import sqlalchemy as sa

    key = {"page": made["one"], "revision": int(revision)}
    with repo.engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_revision_links WHERE page_id = :page AND revision = :revision"), key)
        conn.execute(
            sa.text(
                "UPDATE artifact_revision_link_scans SET unreadable = true, done = true "
                "WHERE page_id = :page AND revision = :revision"
            ),
            key,
        )
    assert page_graph(made["id"], artifact_pages_repo().list(made["id"]))["complete"] is False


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


class _Ids:
    def __init__(self, hexes):
        self.hexes = list(hexes)

    def next(self):
        import types

        return types.SimpleNamespace(hex=self.hexes.pop(0))


def _force_ids(monkeypatch, creation, hop1, hop2):
    import sys
    import types
    import uuid as real

    queues = {"create": _Ids(creation), "hops": [_Ids(hop1), _Ids(hop2)]}
    monkeypatch.setattr("src.artifacts.pages.uuid4", lambda: queues["create"].next())

    def shim():
        if sys._getframe(1).f_code.co_name == "pages" and queues["hops"] and queues["hops"][0].hexes:
            return queues["hops"][0].next()
        return real.uuid4()

    proxy = types.SimpleNamespace(**{k: getattr(real, k) for k in dir(real) if not k.startswith("__")})
    proxy.uuid4 = shim
    monkeypatch.setattr("src.artifacts.transfer_import.uuid", proxy)
    return queues


def test_names_survive_two_import_hops(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    queues = _force_ids(
        monkeypatch, ["a" * 32, "b" * 32], ["f" * 32, "0" * 32], ["e" * 32, "1" * 32]
    )
    aid = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=owner).json()["id"]
    ids = [
        c.post(f"/api/artifacts/{aid}/pages", json={"title": "Same", "markdown": "# Same"}, headers=owner).json()["id"]
        for _ in range(2)
    ]
    assert ids == ["ap_" + "a" * 32, "ap_" + "b" * 32]
    home = f"# Plan\n\n[A](agnes-page:{ids[0]}) [B](agnes-page:{ids[1]})\n"
    assert c.post(f"/api/artifacts/{aid}/versions", json={"markdown": home, "base_version": 1}, headers=owner).status_code == 201
    first, _ = _zip(_export(c, owner, aid))
    hop1 = _import_now(c, importer, _export(c, owner, aid))
    queues["hops"].pop(0)
    hop2 = _import_now(c, importer, _export(c, importer, hop1))
    third, manifest = _zip(_export(c, importer, hop2))
    assert {p["id"] for p in manifest["pages"] if p["id"] != "home"} == {"ap_" + "e" * 32, "ap_" + "1" * 32}
    assert first.read("Home.md") == third.read("Home.md")


def test_readme_gives_distinct_reasons(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=tok).json()["id"]
    body = "[x](agnes-page&#58;home)\n"
    assert c.post(f"/api/artifacts/{aid}/pages", json={"title": "Odd", "markdown": body}, headers=tok).status_code == 201
    zf, _ = _zip(_export(c, tok, aid))
    assert "agnes-page:home (unsupported syntax)" in zf.read("README.md").decode()
    assert zf.read("Odd.md").decode() == body


def test_the_size_limit_holds_at_the_byte_boundary_in_zip_and_agent_reads(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=tok).json()["id"]
    body = "[h](agnes-page:home)\n"
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Lim", "markdown": body}, headers=tok).json()["id"]

    import app.instance_config as config

    real = config.artifacts_limits
    size = len(body.encode())

    def limit(value):
        monkeypatch.setattr(config, "artifacts_limits", lambda: {**real(), "max_link_rewrite_bytes": value})

    limit(size)
    zf, _ = _zip(_export(c, tok, aid))
    assert zf.read("Lim.md").decode() == "[h](Home.md)\n" and "too large" not in zf.read("README.md").decode()
    read = c.get(f"/api/artifacts/{aid}/pages/{page}/content", headers=tok).json()
    assert read["links"][0]["status"] == "resolved" and read.get("links_omitted") is None

    limit(size - 1)
    big, _ = _zip(_export(c, tok, aid))
    assert big.read("Lim.md").decode() == body and "agnes-page:* (too large)" in big.read("README.md").decode()
    read = c.get(f"/api/artifacts/{aid}/pages/{page}/content", headers=tok).json()
    assert read["links_omitted"] == "too_large" and not read.get("links")
    assert read["content"] == body


def _discussed(c, tok) -> dict:
    made = _linked_artifact(c, tok)
    body = f"<script>alert(1)</script> [evil](http://e.example) *bold* see agnes-page:{made['one']} and agnes-page:{made['old']}"
    thread = c.post(f"/api/artifacts/{made['id']}/comments", json={"body": body, "version": 2}, headers=tok)
    assert thread.status_code == 201, thread.text
    reply = c.post(f"/api/artifacts/{made['id']}/comments/{thread.json()['id']}/replies", json={"body": "Agreed"}, headers=tok)
    assert reply.status_code == 201, reply.text
    decision = c.post(
        f"/api/artifacts/{made['id']}/decisions",
        json={"title": "Go <b>now</b>", "outcome": "accepted", "decided_by_name": "CEO", "statement": "Ship it", "version_number": 2},
        headers=tok,
    )
    assert decision.status_code == 201, decision.text
    return made


def test_comments_and_decisions_are_written_escaped_and_linked(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _discussed(c, tok)
    zf, manifest = _zip(_export(c, tok, made["id"]))
    comments = zf.read("Comments.md").decode()
    decisions = zf.read("Decisions.md").decode()
    assert "<script>" not in comments and "\\<script\\>" in comments
    assert "[evil](http" not in comments and "\\[evil\\]" in comments
    assert "](Same" in comments and f"agnes-page:{made['old']}" in comments.replace("\\", "")
    assert "Agreed" in comments and "## Plan" in comments and "### Revision 2" in comments
    assert "<b>" not in decisions and "Outcome: accepted" in decisions and "CEO" in decisions and "Ship it" in decisions
    kinds = {p["path"]: p["kind"] for p in manifest["projections"]}
    assert kinds["Comments.md"] == "comments" and kinds["Decisions.md"] == "decisions"
    readme = zf.read("README.md").decode()
    assert "`Comments.md`" in readme and "`Decisions.md`" in readme


def test_no_comment_and_decision_files_without_any(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Quiet"}, headers=tok).json()["id"]
    zf, manifest = _zip(_export(c, tok, aid))
    assert "Comments.md" not in zf.namelist() and "Decisions.md" not in zf.namelist()
    assert not {"comments", "decisions"} & {p["kind"] for p in manifest["projections"]}


def test_an_edited_comments_file_is_refused_on_import(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c, tok = seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])
    made = _discussed(c, tok)
    archive = _export(c, tok, made["id"])
    edited = _rewrite(archive, lambda files, manifest: files.__setitem__("Comments.md", files["Comments.md"] + b"x"))
    detail = _refused(c, tok, edited, "edited_projection")
    assert "Comments.md" in detail["paths"]


def test_a_page_titled_comments_gets_another_name_and_the_reports_survive_a_round_trip(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    made = _discussed(c, owner)
    for title in ("Comments", "Decisions"):
        assert c.post(f"/api/artifacts/{made['id']}/pages", json={"title": title, "markdown": f"# {title}"}, headers=owner).status_code == 201
    first, _ = _zip(_export(c, owner, made["id"]))
    names = first.namelist()
    assert "Comments 2.md" in names and "Decisions 2.md" in names and "Comments.md" in names
    assert first.read("Comments 2.md").decode().startswith("# Comments")
    copy = _import_now(c, importer, _export(c, owner, made["id"]))
    second, _ = _zip(_export(c, importer, copy))
    for name in ("Comments.md", "Decisions.md", "Home.md"):
        assert first.read(name) == second.read(name), name


def test_injected_headings_stay_text_and_tied_entries_survive_a_round_trip(state_backend, seeded_app_both, monkeypatch):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=owner).json()["id"]
    threads = []
    for body in ("Forged heading\n===", "Second remark"):
        made = c.post(f"/api/artifacts/{aid}/comments", json={"body": body, "version": 1}, headers=owner)
        assert made.status_code == 201, made.text
        threads.append(made.json()["id"])
    for body in ("Reply B", "Reply A"):
        assert c.post(f"/api/artifacts/{aid}/comments/{threads[1]}/replies", json={"body": body}, headers=owner).status_code == 201
    for title in ("Valid\n\nForged title\n===", "Other"):
        made = c.post(
            f"/api/artifacts/{aid}/decisions",
            json={"title": title, "outcome": "accepted", "decided_by_name": "CEO", "version_number": 1},
            headers=owner,
        )
        assert made.status_code == 201, made.text
    _sql("UPDATE artifact_comment_threads SET created_at = now() WHERE artifact_id = :a", a=aid)
    _sql("UPDATE artifact_comment_replies SET created_at = now() WHERE thread_id IN (SELECT id FROM artifact_comment_threads WHERE artifact_id = :a)", a=aid)
    _sql("UPDATE artifact_decisions SET decided_at = now() WHERE artifact_id = :a", a=aid)

    first, _ = _zip(_export(c, owner, aid))
    for name in ("Comments.md", "Decisions.md"):
        for line in first.read(name).decode().splitlines():
            assert not line.lstrip("> ").startswith(("===", "## Forged", "## Valid\n"))
    assert "\\=\\=\\=" in first.read("Comments.md").decode() and "## Valid Forged title" in first.read("Decisions.md").decode()

    copy = _import_now(c, importer, _export(c, owner, aid))
    second, _ = _zip(_export(c, importer, copy))
    for name in ("Comments.md", "Decisions.md"):
        assert first.read(name) == second.read(name), name


def test_decisions_that_differ_only_in_outcome_keep_their_order_over_two_round_trips(
    state_backend, seeded_app_both, monkeypatch
):
    _pg(state_backend)
    _knowledge(monkeypatch)
    c = seeded_app_both["client"]
    owner, importer = _auth(seeded_app_both["analyst_token"]), _auth(seeded_app_both["admin_token"])
    aid = c.post("/api/artifacts", json={"markdown": "# Plan", "title": "Plan"}, headers=owner).json()["id"]
    for outcome in ("rejected", "accepted"):
        made = c.post(
            f"/api/artifacts/{aid}/decisions",
            json={"title": "Same", "statement": "Same", "outcome": outcome, "decided_by_name": "CEO", "version_number": 1},
            headers=owner,
        )
        assert made.status_code == 201, made.text
    _sql("UPDATE artifact_decisions SET decided_at = now() WHERE artifact_id = :a", a=aid)
    first, _ = _zip(_export(c, owner, aid))
    hop1 = _import_now(c, importer, _export(c, owner, aid))
    second, _ = _zip(_export(c, importer, hop1))
    hop2 = _import_now(c, importer, _export(c, importer, hop1))
    third, _ = _zip(_export(c, importer, hop2))
    assert first.read("Decisions.md") == second.read("Decisions.md") == third.read("Decisions.md")
