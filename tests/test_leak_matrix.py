"""The leak sweep is exercised against a REAL app, including a known-bad state.

A sweep that has only ever been run against a correctly-configured instance
proves nothing: it would report "clean" just as loudly if its probes were
hitting 404s. So this suite seeds three personas against the real API and
asserts both directions — a correctly-scoped persona yields no findings, and
a persona that reaches MORE than it declared is reported as a LEAK.

Only the urllib transport in ``Client`` is not covered here (the probes are
driven through an ASGI-backed client with the same ``.call`` shape); that
part is exercised by running the script against a live host.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from src.db import get_system_db

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


@pytest.fixture(autouse=True)
def _keboola_instance(monkeypatch):
    fake_cfg = {
        "data_source": {
            "type": "keboola",
            "keboola": {
                "stack_url": "https://connection.keboola.com",
                "project_id": "1234",
                "token_env": "KEBOOLA_STORAGE_TOKEN",
            },
        },
    }
    monkeypatch.setattr("app.instance_config.load_instance_config", lambda *_a, **_kw: fake_cfg, raising=False)
    from app.instance_config import reset_cache

    reset_cache()
    yield
    reset_cache()


class AsgiClient:
    """``Client``-shaped adapter over the in-process app.

    Same ``.call(method, path, token, body) -> (status, body)`` contract the
    sweep functions consume, so the probes under test are the real ones.
    """

    def __init__(self, app):
        self._app = app

    def call(self, method: str, path: str, token, body=None):
        async def _run():
            transport = httpx.ASGITransport(app=self._app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                resp = await c.request(method, path, json=body, headers=headers)
                try:
                    return resp.status_code, resp.json()
                except ValueError:
                    return resp.status_code, resp.text

        return asyncio.run(_run())


@pytest.fixture
def matrix_env(e2e_env, mock_extract_factory, shared_app):
    """Two registered tables. ``analyst`` reaches t1 through a data package;
    ``outsider`` belongs to no group and reaches nothing."""
    from src.db import SYSTEM_ADMIN_GROUP
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    conn = get_system_db()
    UserRepository(conn).create(id="admin1", email="admin@test.com", name="Admin")
    UserRepository(conn).create(id="analyst1", email="analyst@test.com", name="Analyst")
    UserRepository(conn).create(id="outsider1", email="outsider@elsewhere.com", name="Outsider")
    admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
    UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="system_seed")
    conn.close()

    app = shared_app
    client = TestClient(app)
    admin_token = create_access_token("admin1", "admin@test.com")

    for name in ("t1", "t2"):
        r = client.post(
            "/api/admin/register-table",
            json={"name": name, "source_type": "keboola", "query_mode": "local", "description": name},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert r.status_code == 201, r.text

    mock_extract_factory(
        "keboola",
        [
            {"name": "t1", "data": [{"id": "1", "region": "eu"}]},
            {"name": "t2", "data": [{"id": "1", "region": "secret"}]},
        ],
    )
    from src.orchestrator import SyncOrchestrator

    SyncOrchestrator(analytics_db_path=e2e_env["analytics_db"]).rebuild()

    conn = get_system_db()
    t1_id = TableRegistryRepository(conn).get_by_name("t1")["id"]
    grant_table_via_package(conn, t1_id, "analyst1", group_name="leak-matrix-pkg")
    conn.close()

    return {
        "app": app,
        "t1_id": t1_id,
        "analyst_token": create_access_token("analyst1", "analyst@test.com"),
        "outsider_token": create_access_token("outsider1", "outsider@elsewhere.com"),
    }


def _persona(name, token, *, expect_tables=(), expect_collections=()):
    from leak_matrix import Persona

    return Persona(
        name=name,
        token=token,
        expect_tables=list(expect_tables),
        expect_collections=list(expect_collections),
    )


def test_correctly_scoped_personas_produce_no_findings(matrix_env):
    """The clean direction: an analyst declaring exactly the table they hold
    through a package, and an outsider declaring nothing, both come back
    with no leak and no wrongly-denied finding."""
    from leak_matrix import GAP, cross_check, sweep_persona

    client = AsgiClient(matrix_env["app"])
    analyst = _persona("analyst", matrix_env["analyst_token"], expect_tables=[matrix_env["t1_id"]])
    outsider = _persona("outsider", matrix_env["outsider_token"])

    findings = []
    for p in (analyst, outsider):
        sweep_persona(client, p, [], findings)
        cross_check(client, p, findings)

    real = [f for f in findings if f.severity != GAP]
    assert real == [], [f.line() for f in real]
    assert matrix_env["t1_id"] in analyst.queryable
    assert outsider.queryable == []


def test_a_persona_reaching_more_than_declared_is_reported(matrix_env):
    """The known-bad direction — the one that proves the sweep is not just
    printing 'clean'. The analyst genuinely holds t1, but declares nothing,
    so both the catalog probe and the query probe must fire."""
    from leak_matrix import LEAK, sweep_persona

    client = AsgiClient(matrix_env["app"])
    understated = _persona("analyst-understated", matrix_env["analyst_token"], expect_tables=[])

    findings = []
    sweep_persona(client, understated, [], findings)

    leaks = [f for f in findings if f.severity == LEAK]
    assert leaks, "a persona reaching an undeclared table must be reported"
    assert any(f.surface == "POST /api/query" and f.resource == matrix_env["t1_id"] for f in leaks), (
        "the enforcement probe (query), not just the catalog listing, must catch it"
    )


def test_an_expected_table_that_is_unreachable_is_reported(matrix_env):
    """The opposite mistake, which a leak-only sweep would stay silent about:
    a persona declaring a table they cannot actually reach. Reported as
    WRONGLY-DENIED so a broken grant is visible, not mistaken for safety."""
    from leak_matrix import WRONGLY_DENIED, sweep_persona

    client = AsgiClient(matrix_env["app"])
    overstated = _persona("outsider-overstated", matrix_env["outsider_token"], expect_tables=[matrix_env["t1_id"]])

    findings = []
    sweep_persona(client, overstated, [], findings)

    assert [f for f in findings if f.severity == WRONGLY_DENIED], (
        "a declared-but-unreachable table must surface as a finding"
    )


def test_a_persona_without_a_credential_is_a_reported_gap(matrix_env):
    """A missing credential must never render as an empty, clean-looking
    row — the whole point of the GAP severity."""
    from leak_matrix import GAP, sweep_persona

    client = AsgiClient(matrix_env["app"])
    p = _persona("no-token", None, expect_tables=["whatever"])

    findings = []
    sweep_persona(client, p, [], findings)

    assert [f for f in findings if f.severity == GAP], "an unswept persona must be reported, not silently skipped"


def test_render_states_plainly_that_gaps_are_not_a_clean_result(matrix_env):
    from leak_matrix import GAP, render, sweep_persona

    client = AsgiClient(matrix_env["app"])
    p = _persona("no-token", None)
    findings = []
    sweep_persona(client, p, [], findings)
    text = render([p], findings)

    assert "NOT SWEPT" in text
    assert "not a clean result" in text
    assert any(f.severity == GAP for f in findings)


@pytest.fixture
def file_env(matrix_env, tmp_path):
    from src.repositories import corpus_files_repo, file_corpora_repo, resource_grants_repo, user_groups_repo

    corpus_id = file_corpora_repo().create(name="Leak Docs", slug="leak-docs", description=None, created_by="analyst1")
    readers = user_groups_repo().create(name="Leak Docs readers", description="t", created_by="t")
    resource_grants_repo().create(readers["id"], "collection", corpus_id, "t", "required")
    blob = tmp_path / "file_corpora" / corpus_id / "leak-note.txt"
    blob.parent.mkdir(parents=True)
    blob.write_text("a note about the leak matrix", encoding="utf-8")
    corpus_files_repo().add(
        corpus_id=corpus_id,
        filename="leak-note.txt",
        sha256="0" * 64,
        file_type=".txt",
        size_bytes=blob.stat().st_size,
        storage_path=str(blob),
        path="docs/leak-note.txt",
    )
    return {**matrix_env, "admin_token": create_access_token("admin1", "admin@test.com")}


def _file_personas(env, *, analyst_expects):
    from leak_matrix import Persona

    return (
        Persona("analyst", env["analyst_token"], expect_files=list(analyst_expects)),
        Persona("outsider", env["outsider_token"]),
    )


def _run_file_sweep(env, personas):
    from leak_matrix import discover_files, sweep_files

    client = AsgiClient(env["app"])
    findings = []
    inventory = discover_files(
        client, env["admin_token"], [{"key": "docs/leak-note.txt", "filename": "leak-note.txt"}], findings
    )
    for p in personas:
        sweep_files(client, p, inventory, findings)
    return findings


def test_file_probes_are_clean_when_the_declared_files_match(file_env):
    from leak_matrix import GAP

    analyst, outsider = _file_personas(file_env, analyst_expects=["docs/leak-note.txt"])
    findings = _run_file_sweep(file_env, [analyst, outsider])

    real = [f for f in findings if f.severity != GAP]
    assert real == [], [f.line() for f in real]
    assert analyst.saw_files == ["docs/leak-note.txt"]
    assert analyst.listed_files == ["docs/leak-note.txt"]
    assert outsider.saw_files == [] and outsider.listed_files == []


def test_a_file_reached_but_not_declared_is_reported_on_every_file_surface(file_env):
    from leak_matrix import LEAK

    analyst, outsider = _file_personas(file_env, analyst_expects=[])
    findings = _run_file_sweep(file_env, [analyst, outsider])

    surfaces = {f.surface for f in findings if f.severity == LEAK and f.persona == "analyst"}
    assert "GET /api/collections/{id}/files/{file_id}/preview" in surfaces
    assert "GET /api/collections/{id}/files" in surfaces


def test_a_declared_file_that_is_unreachable_is_reported(file_env):
    from leak_matrix import WRONGLY_DENIED

    analyst, outsider = _file_personas(file_env, analyst_expects=[])
    outsider.expect_files = ["docs/leak-note.txt"]
    findings = _run_file_sweep(file_env, [analyst, outsider])

    assert any(f.severity == WRONGLY_DENIED and f.persona == "outsider" for f in findings)


def test_expectations_are_selected_by_mode():
    from leak_matrix import by_mode

    expectation = {"collection": ["a"], "document": []}
    assert by_mode(expectation, "collection") == ["a"]
    assert by_mode(expectation, "document") == []
    assert by_mode(expectation, None) is None
    assert by_mode(["a"], "document") == ["a"]


class _Stub:
    def __init__(self, search_body=None, *, type_map=None):
        self.search_body = search_body or {}
        self.type_map = type_map if type_map is not None else {"types": [], "total": 0}
        self.searched = []

    def call(self, method, path, token, body=None):
        if path == "/api/graph/type-map":
            return 200, self.type_map
        if path == "/api/graph/search":
            self.searched.append(body)
            return 200, self.search_body
        return 404, {}


def _target(**extra):
    return [{"id": "f_target", "name": "acme", "visible_to": ["reader"], **extra}]


def _sweep_stub(stub, fact_subjects):
    from leak_matrix import Persona, sweep_persona

    p = Persona(name="reader", token="t")
    findings = []
    sweep_persona(stub, p, [], findings, fact_subjects=fact_subjects)
    return p, findings


@pytest.mark.parametrize(
    ("limit_applied", "expected"),
    [(True, "GAP"), (False, "WRONGLY-DENIED")],
)
def test_a_missing_name_hit_is_a_gap_only_when_the_page_was_capped(limit_applied, expected):
    stub = _Stub({"subjects": [{"id": "f_other"}], "limit_applied": limit_applied})
    _, findings = _sweep_stub(stub, _target())

    search = [f for f in findings if f.surface == "POST /api/graph/search"]
    assert [f.severity for f in search] == [expected], [f.line() for f in findings]


def test_a_declared_subject_type_narrows_the_search():
    stub = _Stub({"subjects": [{"id": "f_target"}]})
    _sweep_stub(stub, _target(type="client"))

    assert stub.searched[0].get("type") == "client"


@pytest.mark.parametrize("type_map", [{"types": []}, {"types": [], "total": True}, {"types": [], "total": -1}])
def test_a_type_map_without_a_usable_total_is_a_gap(type_map):
    from leak_matrix import GAP

    p, findings = _sweep_stub(_Stub(type_map=type_map), [])

    assert [f for f in findings if f.severity == GAP and f.surface == "GET /api/graph/type-map"]
    assert p.visible_fact_total is None
    assert "GET /api/graph/type-map" not in p.probed


def test_a_zero_total_is_a_real_answer():
    from leak_matrix import GAP

    p, findings = _sweep_stub(_Stub(type_map={"types": [], "total": 0}), [])

    assert not [f for f in findings if f.severity == GAP and "/api/graph" in f.surface]
    assert p.visible_fact_total == 0


def test_fail_on_gap_turns_a_gap_only_run_into_a_nonzero_exit(tmp_path, monkeypatch):
    import json

    import leak_matrix as lm

    cfg = {
        "base_url": "https://x",
        "fact_subjects": [{"id": "f_target", "name": "acme", "visible_to": []}],
        "personas": [{"name": "reader", "token": "t"}],
    }
    path = tmp_path / "c.json"
    path.write_text(json.dumps(cfg))

    class Off:
        def call(self, method, path_, token, body=None):
            if path_.startswith("/api/graph"):
                return 404, {}
            if path_ == "/api/v2/catalog":
                return 200, {"tables": []}
            if path_ == "/api/collections":
                return 200, {"items": []}
            return 200, {}

    monkeypatch.setattr(lm, "Client", lambda *a, **k: Off())

    monkeypatch.setattr(sys, "argv", ["leak_matrix.py", "--config", str(path), "--fail-on-leak"])
    assert lm.main() == 0
    monkeypatch.setattr(sys, "argv", ["leak_matrix.py", "--config", str(path), "--fail-on-gap"])
    assert lm.main() == 1


@pytest.mark.parametrize("name", ["leak-matrix.example.yaml", "leak-matrix.sharepoint.example.yaml"])
def test_the_example_configs_satisfy_the_validation_main_applies(name):
    from leak_matrix import load_config

    cfg = load_config(str(Path(__file__).resolve().parents[1] / "config" / name))
    assert cfg.get("base_url")
    assert cfg.get("personas")
    for raw in cfg["personas"]:
        assert raw.get("name")
    for entry in cfg.get("fact_subjects") or []:
        assert isinstance(entry, dict) and entry.get("id")


def test_a_search_hit_counts_only_rows_that_hold_the_whole_phrase_or_the_named_file():
    from leak_matrix import _hit_count

    body = {
        "results": [
            {"type": "plugin", "text": "bonus pool"},
            {"type": "chunk", "text": "a bonus only"},
            {"type": "chunk", "text": "The Bonus   Pool is 2.3 million"},
            {"type": "chunk", "text": "unrelated", "filename": "unique.md"},
        ]
    }
    assert _hit_count(body, "bonus pool") == 1
    assert _hit_count(body, "bonus pool", "unique.md") == 2
    assert _hit_count(body, "") == 0
