from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only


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


def _switches(monkeypatch, tree: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: (
            True if name == "artifact_knowledge_spaces" else tree if name == "confluence_import" else real(name)
        ),
    )


def _sql(sql: str, **params):
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        result = conn.execute(sa.text(sql), params)
        return [dict(r) for r in result.mappings()] if result.returns_rows else []


def _artifact(c, tok: dict) -> str:
    response = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _page(c, tok: dict, artifact_id: str, title: str, parent: str | None = None) -> str:
    body = {"title": title, "markdown": f"# {title}"}
    if parent is not None:
        body["parent_page_id"] = parent
    response = c.post(f"/api/artifacts/{artifact_id}/pages", json=body, headers=tok)
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _move(c, tok: dict, artifact_id: str, page: str, parent: str | None, position: int | None = None):
    return c.post(
        f"/api/artifacts/{artifact_id}/pages/{page}/move",
        json={"parent_page_id": parent, "position": position},
        headers=tok,
    )


def _parent(page_id: str) -> str | None:
    return _sql("SELECT parent_page_id FROM artifact_pages WHERE id = :p", p=page_id)[0]["parent_page_id"]


def _titles(c, tok: dict, artifact_id: str) -> list[str]:
    response = c.get(f"/api/artifacts/{artifact_id}/pages", headers=tok)
    assert response.status_code == 200, response.text
    return [p["title"] for p in response.json()["data"] if p["kind"] == "page"]


def _error(response) -> str:
    return response.json()["detail"]["error"]


def _setup(state_backend, seeded_app_both, monkeypatch, tree: bool = True):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _switches(monkeypatch, tree)
    return seeded_app_both["client"], _auth(seeded_app_both["analyst_token"])


def test_move_refuses_a_cycle_depth_thirty_one_and_another_artifact(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    a = _artifact(c, tok)
    chain = [_page(c, tok, a, "L1")]
    for level in range(2, 31):
        chain.append(_page(c, tok, a, f"L{level}", chain[-1]))
    too_deep = c.post(
        f"/api/artifacts/{a}/pages",
        json={"title": "L31", "markdown": "# L31", "parent_page_id": chain[-1]},
        headers=tok,
    )
    assert too_deep.status_code == 422 and _error(too_deep) == "page_tree_too_deep"

    loose = _page(c, tok, a, "Loose")
    refused = _move(c, tok, a, loose, chain[-1])
    assert refused.status_code == 422 and _error(refused) == "page_tree_too_deep"
    assert _move(c, tok, a, loose, chain[-2]).status_code == 200

    under_descendant = _move(c, tok, a, chain[0], chain[2])
    assert under_descendant.status_code == 422 and _error(under_descendant) == "page_tree_cycle"
    under_itself = _move(c, tok, a, chain[0], chain[0])
    assert under_itself.status_code == 422 and _error(under_itself) == "page_tree_cycle"

    other = _artifact(c, tok)
    foreign = _page(c, tok, other, "Foreign")
    assert _move(c, tok, a, loose, foreign).status_code == 404
    assert _parent(loose) == chain[-2]


def test_trash_promotes_children_and_restore_goes_under_a_live_kept_parent_or_to_the_top(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    a = _artifact(c, tok)
    parent = _page(c, tok, a, "Parent")
    first = _page(c, tok, a, "First", parent)
    second = _page(c, tok, a, "Second", parent)
    grandchild = _page(c, tok, a, "Grandchild", first)

    assert c.delete(f"/api/artifacts/{a}/pages/{parent}", headers=tok).status_code == 204
    assert _parent(first) is None and _parent(second) is None and _parent(grandchild) == first
    for page in (first, second, grandchild):
        assert c.get(f"/api/artifacts/{a}/pages/{page}", headers=tok).status_code == 200
    assert _parent(parent) is None
    assert c.post(f"/api/artifacts/{a}/pages/{parent}/restore", headers=tok).status_code == 204
    assert _parent(parent) is None and _parent(first) is None

    kept = _page(c, tok, a, "Kept")
    child = _page(c, tok, a, "Child", kept)
    assert c.delete(f"/api/artifacts/{a}/pages/{child}", headers=tok).status_code == 204
    assert _parent(child) == kept
    assert c.post(f"/api/artifacts/{a}/pages/{child}/restore", headers=tok).status_code == 204
    assert _parent(child) == kept

    assert c.delete(f"/api/artifacts/{a}/pages/{child}", headers=tok).status_code == 204
    assert c.delete(f"/api/artifacts/{a}/pages/{kept}", headers=tok).status_code == 204
    assert c.post(f"/api/artifacts/{a}/pages/{child}/restore", headers=tok).status_code == 204
    assert _parent(child) is None
    assert c.get(f"/api/artifacts/{a}/pages/{child}", headers=tok).status_code == 200


def test_the_flat_position_order_is_unchanged_by_a_move_and_the_switch_off_list_shows_it(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    a = _artifact(c, tok)
    for title in ("X", "Y", "Z"):
        _page(c, tok, a, title)
    z = next(r["id"] for r in _sql("SELECT id FROM artifact_pages WHERE artifact_id = :a AND title = 'Z'", a=a))
    moved = _move(c, tok, a, z, None, 0)
    assert moved.status_code == 200 and moved.json()["parent_page_id"] is None
    assert _titles(c, tok, a) == ["Z", "X", "Y"]
    assert {r["position"] for r in _sql("SELECT position FROM artifact_pages WHERE artifact_id = :a", a=a)} == {0}
    _switches(monkeypatch, False)
    assert _titles(c, tok, a) == ["X", "Y", "Z"]


def test_a_pending_child_stays_consistent_when_its_parent_is_moved_or_trashed(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    a = _artifact(c, tok)
    chain = [_page(c, tok, a, "L1")]
    for level in range(2, 30):
        chain.append(_page(c, tok, a, f"L{level}", chain[-1]))
    holder = _page(c, tok, a, "Holder")
    _sql(
        "INSERT INTO artifact_pages (id, artifact_id, title, parent_page_id) VALUES ('ap_pending', :a, 'Pending', :p)",
        a=a,
        p=holder,
    )
    refused = _move(c, tok, a, holder, chain[-1])
    assert refused.status_code == 422 and _error(refused) == "page_tree_too_deep"
    assert _move(c, tok, a, holder, chain[-2]).status_code == 200
    assert _parent("ap_pending") == holder

    assert c.delete(f"/api/artifacts/{a}/pages/{holder}", headers=tok).status_code == 204
    assert _parent("ap_pending") == chain[-2]


def test_with_the_switch_off_move_and_create_with_a_parent_answer_404_and_write_nothing(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch, tree=False)
    a = _artifact(c, tok)
    top = _page(c, tok, a, "Top")
    other = _page(c, tok, a, "Other")
    moved = _move(c, tok, a, other, top)
    assert moved.status_code == 404 and _error(moved) == "confluence_import_disabled"
    created = c.post(
        f"/api/artifacts/{a}/pages", json={"title": "Child", "markdown": "# Child", "parent_page_id": top}, headers=tok
    )
    assert created.status_code == 404 and _error(created) == "confluence_import_disabled"
    assert _parent(other) is None
    assert _sql("SELECT count(*) AS n FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=a)[0]["n"] == 2


def _post_zip(c, tok: dict, data: bytes):
    return c.post("/api/artifacts/imports", content=data, headers={**tok, "Content-Type": "application/zip"})


def _import_now(c, tok: dict, data: bytes) -> str:
    from src.artifacts.transfer_import import run_import

    accepted = _post_zip(c, tok, data)
    assert accepted.status_code == 202, accepted.text
    artifact_id = accepted.json()["artifact_id"]
    assert run_import(artifact_id)["status"] == "complete"
    return artifact_id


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


def _tree_source(c, tok: dict) -> dict[str, str]:
    a = _artifact(c, tok)
    top = _page(c, tok, a, "Top")
    first = _page(c, tok, a, "First", top)
    second = _page(c, tok, a, "Second", top)
    deep = _page(c, tok, a, "Deep", first)
    assert _move(c, tok, a, second, top, 0).status_code == 200
    return {"artifact": a, "Top": top, "First": first, "Second": second, "Deep": deep}


def test_a_zip_round_trip_keeps_the_tree_on_new_local_ids(state_backend, seeded_app_both, monkeypatch, _artifacts_env):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    source = _tree_source(c, tok)
    archive = _export(c, tok, source["artifact"])
    manifest = _manifest(archive)
    assert "page_tree" in manifest["required_capabilities"]
    parents = {p["id"]: p.get("parent_id") for p in manifest["pages"]}
    assert parents[source["First"]] == source["Top"] and parents[source["Deep"]] == source["First"]

    imported = _import_now(c, tok, archive)
    rows = {
        r["title"]: r
        for r in _sql(
            "SELECT id, title, parent_page_id FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=imported
        )
    }
    assert rows["Top"]["id"] != source["Top"] and rows["Top"]["parent_page_id"] is None
    assert rows["First"]["parent_page_id"] == rows["Top"]["id"]
    assert rows["Second"]["parent_page_id"] == rows["Top"]["id"]
    assert rows["Deep"]["parent_page_id"] == rows["First"]["id"]
    assert _titles(c, tok, imported) == ["Top", "Second", "First", "Deep"]


def test_an_archive_with_no_tree_carries_no_new_key_and_no_capability(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    a = _artifact(c, tok)
    _page(c, tok, a, "One")
    _page(c, tok, a, "Two")
    archive = _export(c, tok, a)
    raw = zipfile.ZipFile(io.BytesIO(archive)).read(".agnes/manifest.json")
    assert b"parent_id" not in raw
    assert "page_tree" not in _manifest(archive)["required_capabilities"]


@pytest.mark.parametrize("flavor", ["no_revision", "cycle", "undeclared"])
def test_an_archive_with_a_bad_tree_is_refused_and_writes_nothing(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env, flavor
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    source = _tree_source(c, tok)
    archive = _export(c, tok, source["artifact"])
    before = _sql("SELECT count(*) AS n FROM artifacts")[0]["n"]

    def edit(manifest: dict) -> None:
        pages = {p["id"]: p for p in manifest["pages"]}
        if flavor == "no_revision":
            manifest["pages"].append({"id": "ghost", "title": "Ghost", "position": 9, "trashed": False})
            pages[source["First"]]["parent_id"] = "ghost"
        elif flavor == "cycle":
            pages[source["Top"]]["parent_id"] = source["Deep"]
        else:
            manifest["required_capabilities"] = [x for x in manifest["required_capabilities"] if x != "page_tree"]

    refused = _post_zip(c, tok, _rewrite(archive, edit))
    assert refused.status_code == 422 and _error(refused) == "archive_invalid", refused.text
    assert _sql("SELECT count(*) AS n FROM artifacts")[0]["n"] == before


def test_importing_an_archive_that_needs_the_page_tree_is_refused_while_the_switch_is_off(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch)
    archive = _export(c, tok, _tree_source(c, tok)["artifact"])
    _switches(monkeypatch, False)
    refused = _post_zip(c, tok, archive)
    assert refused.status_code == 422 and _error(refused) == "unsupported_content", refused.text
    assert "page_tree" in refused.text


def test_a_long_trashed_chain_validates_and_a_cycle_is_still_refused():
    from src.artifacts import page_tree

    ids = [f"p{n}" for n in range(10000)]
    links = {ids[n]: ids[n - 1] for n in range(1, len(ids))}
    trashed = {page: True for page in ids}
    assert page_tree.check_archive_links(links, trashed, set(ids), "home") is None
    links[ids[0]] = ids[-1]
    assert "cycle" in page_tree.check_archive_links(links, trashed, set(ids), "home")


def test_an_explicit_home_parent_with_the_switch_off_answers_404(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    c, tok = _setup(state_backend, seeded_app_both, monkeypatch, tree=False)
    a = _artifact(c, tok)
    created = c.post(
        f"/api/artifacts/{a}/pages", json={"title": "Top", "markdown": "# Top", "parent_page_id": "home"}, headers=tok
    )
    assert created.status_code == 404 and _error(created) == "confluence_import_disabled"
