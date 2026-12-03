from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]


def _home_id(artifact_id: str) -> str:
    return "ap_" + hashlib.md5(f"home:{artifact_id}".encode()).hexdigest()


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


def _knowledge(monkeypatch, on: bool) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: on if name == "artifact_knowledge_spaces" else real(name)
    )


def _sql(sql: str, **params):
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        result = conn.execute(sa.text(sql), params)
        return [dict(r) for r in result.mappings()] if result.returns_rows else []


def _aliases(artifact_id: str) -> dict[str, str]:
    rows = _sql("SELECT alias, page_id FROM artifact_page_aliases WHERE artifact_id = :a", a=artifact_id)
    return {r["alias"]: r["page_id"] for r in rows}


def _post(c, tok: dict, data: bytes):
    return c.post("/api/artifacts/imports", content=data, headers={**tok, "Content-Type": "application/zip"})


def _import_now(c, tok: dict, data: bytes) -> str:
    from src.artifacts.transfer_import import run_import

    accepted = _post(c, tok, data)
    assert accepted.status_code == 202, accepted.text
    artifact_id = accepted.json()["artifact_id"]
    assert run_import(artifact_id)["status"] == "complete"
    return artifact_id


def _export(c, tok: dict, artifact_id: str) -> bytes:
    response = c.get(f"/api/artifacts/{artifact_id}/archive", headers=tok)
    assert response.status_code == 200, response.text
    return response.content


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


def _manifest(data: bytes) -> dict:
    return json.loads(zipfile.ZipFile(io.BytesIO(data)).read(".agnes/manifest.json"))


def _linked_source(c, tok: dict) -> dict:
    aid = c.post("/api/artifacts", json={"markdown": "# Plan"}, headers=tok).json()["id"]
    page = c.post(f"/api/artifacts/{aid}/pages", json={"title": "Appendix", "markdown": "# Appx"}, headers=tok).json()
    links = f"[a](agnes-page:{page['id']}) [h](agnes-page:{_home_id(aid)})"
    v = c.post(
        f"/api/artifacts/{aid}/versions", json={"markdown": f"# Plan\n\n{links}", "base_version": 1}, headers=tok
    )
    assert v.status_code == 201, v.text
    return {"id": aid, "page": page["id"]}


def _page_status(c, tok: dict, artifact_id: str, ref: str) -> tuple[int, dict]:
    response = c.get(f"/api/artifacts/{artifact_id}/pages/{ref}", headers=tok)
    return response.status_code, (response.json() if response.status_code == 200 else {})


def test_links_written_against_the_first_generation_resolve_after_two_import_cycles(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from src.artifacts.pages import resolve_page

    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    a = _linked_source(c, tok)
    first = _export(c, tok, a["id"])
    assert _manifest(first)["pages"][0]["aliases"] == [_home_id(a["id"])]

    b = _import_now(c, tok, first)
    page_b = next(p for p in _sql("SELECT id FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=b))["id"]
    assert page_b != a["page"]
    second = _export(c, tok, b)
    manifest_b = _manifest(second)
    assert set(manifest_b["pages"][0]["aliases"]) == {_home_id(a["id"]), _home_id(b)}
    assert [p["aliases"] for p in manifest_b["pages"] if p["id"] == page_b] == [[a["page"]]]

    cid = _import_now(c, tok, second)
    page_c = _only_page(cid)
    for ref in (a["page"], page_b, page_c):
        assert resolve_page(cid, ref).canonical_id == page_c
        status, body = _page_status(c, tok, cid, ref)
        assert status == 200 and body["id"] == page_c
    for ref in (_home_id(a["id"]), _home_id(b), _home_id(cid), "home"):
        assert resolve_page(cid, ref).is_home
    assert set(_aliases(cid)) == {a["page"], page_b, _home_id(a["id"]), _home_id(b)}


def test_an_interrupted_import_keeps_each_alias_exactly_once_after_the_retry(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from src.artifacts.transfer_import import run_import

    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    a = _linked_source(c, tok)
    archive = _export(c, tok, a["id"])
    new = _post(c, tok, archive).json()["artifact_id"]
    real_put = _artifacts_env.put_bytes

    def interrupted(key, data, md5):
        if "/pages/" in key:
            raise SystemExit("worker killed")
        real_put(key, data, md5)

    monkeypatch.setattr(_artifacts_env, "put_bytes", interrupted)
    with pytest.raises(SystemExit):
        run_import(new)
    monkeypatch.setattr(_artifacts_env, "put_bytes", real_put)
    page = _sql("SELECT id FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=new)[0]["id"]
    assert _aliases(new) == {a["page"]: page, _home_id(a["id"]): _home_id(new)}
    _sql("UPDATE artifacts SET import_lease_until = now() - interval '1 minute' WHERE id = :a", a=new)
    assert run_import(new)["status"] == "complete"
    assert _aliases(new) == {a["page"]: page, _home_id(a["id"]): _home_id(new)}


def test_a_lost_response_retry_of_an_archive_with_aliases_creates_them_once(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from src.artifacts.transfer_import import run_import

    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, _linked_source(c, tok)["id"])
    first, lost = _post(c, tok, archive), _post(c, tok, archive)
    assert first.json()["artifact_id"] == lost.json()["artifact_id"]
    new = first.json()["artifact_id"]
    assert run_import(new)["status"] == "complete"
    assert run_import(new)["status"] in {"complete", "skipped"}
    assert _post(c, tok, archive).status_code == 200
    assert len(_aliases(new)) == 2


@pytest.mark.parametrize("flavor", ["page_id", "twice", "malformed", "home"])
def test_an_archive_whose_aliases_collide_or_are_malformed_is_refused_and_writes_nothing(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env, flavor
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, _linked_source(c, tok)["id"])
    before = _sql("SELECT count(*) AS n FROM artifacts")[0]["n"]

    def edit(manifest: dict) -> None:
        home, page = manifest["pages"][0], manifest["pages"][1]
        if flavor == "page_id":
            home["aliases"].append(page["id"])
        elif flavor == "twice":
            extra = "ap_" + "e" * 32
            home["aliases"].append(extra)
            page["aliases"] = [extra]
        elif flavor == "malformed":
            page["aliases"] = ["ap_nothex"]
        else:
            page["aliases"] = ["home"]

    refused = _post(c, tok, _rewrite(archive, edit))
    assert refused.status_code == 422, refused.text
    assert "archive_invalid" in refused.text and "aliases" in refused.text
    assert _sql("SELECT count(*) AS n FROM artifacts")[0]["n"] == before


def test_an_archive_without_the_aliases_field_still_imports_with_no_alias_rows(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    a = _linked_source(c, tok)
    archive = _export(c, tok, a["id"])

    def strip(manifest: dict) -> None:
        for page in manifest["pages"]:
            page.pop("aliases")

    new = _import_now(c, tok, _rewrite(archive, strip))
    assert list(_aliases(new)) == [a["page"]]


def test_switch_off_and_a_reader_without_access_never_resolve_an_alias(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    c = seeded_app_both["client"]
    owner, analyst = _auth(seeded_app_both["admin_token"]), _auth(seeded_app_both["analyst_token"])
    a = _linked_source(c, analyst)
    new = _import_now(c, owner, _export(c, analyst, a["id"]))
    assert _page_status(c, owner, new, a["page"])[0] == 200
    assert _page_status(c, analyst, new, a["page"])[0] == _page_status(c, analyst, new, "home")[0]
    assert _page_status(c, analyst, new, a["page"])[0] in {403, 404}
    _knowledge(monkeypatch, False)
    assert _page_status(c, owner, new, a["page"])[0] == 404
    assert _page_status(c, owner, new, _home_id(a["id"]))[0] == 404


def test_deleting_an_artifact_with_aliases_removes_them(state_backend, seeded_app_both, monkeypatch, _artifacts_env):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    new = _import_now(c, tok, _export(c, tok, _linked_source(c, tok)["id"]))
    assert _aliases(new)
    assert c.delete(f"/api/artifacts/{new}", headers=tok).status_code == 204
    assert c.delete(f"/api/artifacts/{new}/purge", headers=tok).status_code == 204
    assert _aliases(new) == {}
    assert _sql("SELECT count(*) AS n FROM artifacts WHERE id = :a", a=new)[0]["n"] == 0


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_the_downgrade_refuses_while_alias_rows_exist_and_runs_without_them(pg_engine):
    from alembic import command

    engine = pg_engine
    command.upgrade(_cfg(str(engine.url)), "heads")
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u1', 'a@example.com') ON CONFLICT DO NOTHING"))
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, visibility, instance_audience, "
                "reader_menu) VALUES ('art1', 'art1', 'u1', 't', 'instance', 'shared', true)"
            )
        )
        conn.execute(
            sa.text("INSERT INTO artifact_page_aliases (artifact_id, alias, page_id) VALUES ('art1', :alias, :home)"),
            {"alias": "ap_" + "a" * 32, "home": _home_id("art1")},
        )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO artifact_page_aliases (artifact_id, alias, page_id) VALUES ('art1', 'home', :home)"),
            {"home": _home_id("art1")},
        )
    cfg = _cfg(str(engine.url))
    with pytest.raises(Exception, match="refusing to drop artifact_page_aliases"):
        command.downgrade(cfg, "0482_artifact_home_page")
    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM artifact_page_aliases"))
    command.downgrade(cfg, "0482_artifact_home_page")
    assert "artifact_page_aliases" not in sa.inspect(engine).get_table_names()
    command.upgrade(cfg, "heads")


def _only_page(artifact_id: str) -> str:
    return _sql("SELECT id FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=artifact_id)[0]["id"]


def test_aliases_and_page_ids_never_collide_in_either_insertion_order(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from src.db_pg import get_engine
    from src.repositories import artifact_pages_repo
    from src.repositories.artifact_pages_pg import AliasCollision

    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    a = _linked_source(c, tok)
    repo = artifact_pages_repo()
    other = "ap_" + "a" * 32
    with get_engine().begin() as conn:
        repo.add_aliases(conn, a["id"], a["page"], [other])
    with pytest.raises(AliasCollision), get_engine().begin() as conn:
        repo.create(a["id"], "Clash", page_id=other, conn=conn)
    with pytest.raises(AliasCollision), get_engine().begin() as conn:
        repo.add_aliases(conn, a["id"], a["page"], [_home_id(a["id"])])
    second = c.post(f"/api/artifacts/{a['id']}/pages", json={"title": "Two", "markdown": "# T"}, headers=tok).json()
    with pytest.raises(AliasCollision), get_engine().begin() as conn:
        repo.add_aliases(conn, a["id"], a["page"], [second["id"]])


def test_working_copies_and_the_space_map_accept_an_alias_or_an_old_home_id(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from src.artifacts.working_copies import normalize_page_id

    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    a = _linked_source(c, tok)
    new = _import_now(c, tok, _export(c, tok, a["id"]))
    assert normalize_page_id(a["page"], new) == _only_page(new)
    assert normalize_page_id(_home_id(a["id"]), new) is None
    assert normalize_page_id("home", new) is None
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, **kw: (
            True
            if name in {"artifact_knowledge_spaces", "artifact_space_map", "artifact_space_reader"}
            else real(name, **kw)
        ),
    )
    from src.repositories import artifact_spaces_repo

    artifact_spaces_repo().enable(new, "analyst1")
    share = _sql("SELECT share_id FROM artifacts WHERE id = :a", a=new)[0]["share_id"]
    ok = c.get(
        f"/api/artifacts/{new}/space-map",
        params={"focus_path": share, "current_path": share, "current_page_id": a["page"]},
        headers=tok,
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    current = [n for n in body["nodes"] if n.get("current")]
    assert body["current_url"] and any(n.get("id") == body["current_id"] for n in current)
    gone = c.get(
        f"/api/artifacts/{new}/space-map",
        params={"focus_path": share, "current_path": share, "current_page_id": "ap_" + "9" * 32},
        headers=tok,
    )
    assert gone.status_code == 404


def test_256_aliases_import_and_re_export_and_257_are_refused(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    archive = _export(c, tok, _linked_source(c, tok)["id"])

    def many(count: int):
        def edit(manifest: dict) -> None:
            manifest["pages"][0]["aliases"] = [f"ap_{i:032x}" for i in range(count)]
            manifest["pages"][1]["aliases"] = [f"ap_{i:032x}" for i in range(1000, 1000 + count)]

        return edit

    assert _post(c, tok, _rewrite(archive, many(256))).status_code == 422
    new = _import_now(c, tok, _rewrite(archive, many(255)))
    again = _manifest(_export(c, tok, new))
    assert len(again["pages"][0]["aliases"]) == 256
    assert len(again["pages"][1]["aliases"]) == 256


def test_a_legacy_page_id_replays_without_becoming_an_alias(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    a = _linked_source(c, tok)
    source = _sql("SELECT id FROM artifact_pages WHERE artifact_id = :a AND kind = 'page'", a=a["id"])[0]["id"]
    archive = _export(c, tok, a["id"])
    legacy = "legacy_page_1"
    raw = zipfile.ZipFile(io.BytesIO(archive))
    files = {i.filename: raw.read(i.filename) for i in raw.infolist()}
    manifest = json.loads(files[".agnes/manifest.json"])
    manifest["pages"][1]["id"] = legacy
    manifest["pages"][1]["aliases"] = []
    for revision in manifest["revisions"]:
        if revision["page_id"] == source:
            revision["page_id"] = legacy
            for ref in revision["files"].values():
                if isinstance(ref, dict) and ref.get("path", "").startswith(f".agnes/history/{source}/"):
                    new_path = ref["path"].replace(f"/{source}/", f"/{legacy}/")
                    files[new_path] = files.pop(ref["path"])
                    ref["path"] = new_path
    for link in manifest.get("projections") or []:
        if link.get("page_id") == source:
            link["page_id"] = legacy
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr(".agnes/manifest.json", json.dumps(manifest))
        for name, payload in files.items():
            if name != ".agnes/manifest.json":
                target.writestr(name, payload)
    response = _post(c, tok, out.getvalue())
    assert response.status_code == 202, response.text
    from src.artifacts.transfer_import import run_import

    new = response.json()["artifact_id"]
    assert run_import(new)["status"] == "complete"
    assert _aliases(new) == {_home_id(a["id"]): _home_id(new)}


def _waits_on_a_lock(engine, seconds=10.0) -> bool:
    import time

    give_up = time.monotonic() + seconds
    while time.monotonic() < give_up:
        with engine.connect() as conn:
            if conn.execute(
                sa.text("SELECT 1 FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND datname = current_database()")
            ).first():
                return True
        time.sleep(0.05)
    return False


def test_concurrent_alias_and_page_creation_with_the_same_id_cannot_both_commit(
    state_backend, seeded_app_both, monkeypatch, _artifacts_env
):
    if state_backend != "pg":
        pytest.skip("Artifacts tables are Postgres-only (A3 ratchet)")
    _knowledge(monkeypatch, True)
    from concurrent.futures import ThreadPoolExecutor

    from src.db_pg import get_engine
    from src.repositories import artifact_pages_repo
    from src.repositories.artifact_pages_pg import AliasCollision

    c = seeded_app_both["client"]
    tok = _auth(seeded_app_both["analyst_token"])
    a = _linked_source(c, tok)
    repo = artifact_pages_repo()
    clash = "ap_" + "b" * 32

    def create() -> str:
        try:
            with get_engine().begin() as conn:
                repo.create(a["id"], "Clash", page_id=clash, conn=conn)
            return "created"
        except AliasCollision:
            return "refused"

    pool = ThreadPoolExecutor(1)
    try:
        with get_engine().begin() as holder:
            repo.add_aliases(holder, a["id"], a["page"], [clash])
            future = pool.submit(create)
            assert _waits_on_a_lock(get_engine()) and not future.done()
        result = future.result(timeout=20)
    finally:
        pool.shutdown(wait=True)
    assert result == "refused"
    assert _aliases(a["id"]) == {clash: a["page"]}
