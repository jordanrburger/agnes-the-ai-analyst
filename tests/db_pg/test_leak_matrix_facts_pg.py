from __future__ import annotations

import statistics
import sys
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.pg_only

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

CANARY = "Project Peregrine margin was 41.3 percent"
SUBJECT_NAME = "peregrine-holdings"
CLAIMS = "GET /api/graph/{id}/claims"


class _Adapter:
    def __init__(self, client):
        self._c = client

    def call(self, method: str, path: str, token, body=None):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        resp = self._c.request(method, path, json=body, headers=headers)
        try:
            return resp.status_code, resp.json()
        except ValueError:
            return resp.status_code, resp.text


def _bearer(token):
    return {"Authorization": f"Bearer {token}"}


def _persona(name, token, *, expect_collections=()):
    from leak_matrix import Persona

    return Persona(name=name, token=token, expect_collections=list(expect_collections))


@pytest.fixture
def graph_matrix(state_backend, seeded_app_both, monkeypatch):
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")

    from src.repositories import (
        corpus_files_repo,
        file_corpora_repo,
        graph_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    corpus_id = file_corpora_repo().create(
        name="Restricted Engagements", slug="restricted-engagements", description=None, created_by="admin1"
    )
    file_id = corpus_files_repo().add(
        corpus_id=corpus_id,
        filename="peregrine-sow.md",
        sha256="sha-peregrine",
        file_type="md",
        size_bytes=64,
        storage_path="/blobs/peregrine-sow.md",
    )
    repo = graph_repo()
    subject_id = repo.create_node(type="client")
    repo.add_alias(fact_id=subject_id, type="client", natural_key=SUBJECT_NAME, corpus_id=corpus_id)
    repo.add_claim(
        fact_id=subject_id,
        corpus_file_id=file_id,
        corpus_id=corpus_id,
        file_sha256="sha-peregrine",
        quote=CANARY,
    )

    def grant_to_analyst() -> None:
        from app.resource_types import ResourceType

        gid = user_groups_repo().ensure(name="leak-matrix-graph-grp", created_by="test")["id"]
        user_group_members_repo().add_member("analyst1", gid, source="admin")
        resource_grants_repo().ensure_grant(gid, ResourceType.COLLECTION.value, corpus_id, assigned_by="admin1")

    return {
        "client": _Adapter(seeded_app_both["client"]),
        "admin_token": seeded_app_both["admin_token"],
        "analyst_token": seeded_app_both["analyst_token"],
        "corpus_id": corpus_id,
        "subject_id": subject_id,
        "grant_to_analyst": grant_to_analyst,
    }


def _subjects(gm, *, visible_to=(), **overrides):
    entry = {"id": gm["subject_id"], "name": SUBJECT_NAME, "type": "client", "visible_to": list(visible_to)}
    entry.update(overrides)
    return [entry]


def _graph_findings(findings):
    return [f for f in findings if "/api/graph" in f.surface]


def test_a_persona_with_no_grant_yields_no_finding(graph_matrix):
    from leak_matrix import sweep_persona

    gm = graph_matrix
    p = _persona("outsider", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=_subjects(gm))

    assert _graph_findings(findings) == [], [f.line() for f in findings]
    assert gm["subject_id"] not in p.saw_facts
    assert CLAIMS in p.probed


def test_an_admin_declaring_the_subject_yields_no_finding(graph_matrix):
    from leak_matrix import sweep_persona

    gm = graph_matrix
    p = _persona("librarian", gm["admin_token"], expect_collections=[gm["corpus_id"]])
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=_subjects(gm, visible_to=["librarian"]))

    assert _graph_findings(findings) == [], [f.line() for f in findings]
    assert gm["subject_id"] in p.saw_facts


def test_reaching_an_undeclared_subject_is_a_leak_on_every_graph_surface(graph_matrix):
    from leak_matrix import LEAK, sweep_persona

    gm = graph_matrix
    gm["grant_to_analyst"]()
    p = _persona("outsider-understated", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=_subjects(gm))

    leaking = {f.surface for f in findings if f.severity == LEAK}
    assert leaking >= {
        CLAIMS,
        "POST /api/graph/neighbors",
        "POST /api/graph/search",
        "GET /api/graph/facets",
        "GET /api/graph/type-map",
    }, [f.line() for f in findings]


def test_existence_may_be_declared_visible_while_findings_are_not(graph_matrix):
    from leak_matrix import LEAK, sweep_persona

    gm = graph_matrix
    gm["grant_to_analyst"]()
    p = _persona("tiered-reader", gm["analyst_token"], expect_collections=[gm["corpus_id"]])
    findings = []
    sweep_persona(
        gm["client"],
        p,
        [],
        findings,
        fact_subjects=_subjects(gm, existence_visible_to=["tiered-reader"], findings_visible_to=[]),
    )

    assert [f.surface for f in findings if f.severity == LEAK] == [CLAIMS], [f.line() for f in findings]


def test_a_declared_but_unreachable_subject_is_wrongly_denied(graph_matrix):
    from leak_matrix import WRONGLY_DENIED, sweep_persona

    gm = graph_matrix
    p = _persona("outsider-overstated", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=_subjects(gm, visible_to=["outsider-overstated"]))

    assert [f for f in _graph_findings(findings) if f.severity == WRONGLY_DENIED]


def test_a_declared_graph_baseline_suppresses_the_aggregate_leak(graph_matrix):
    from leak_matrix import LEAK, sweep_persona

    gm = graph_matrix
    gm["grant_to_analyst"]()
    p = _persona("outsider", gm["analyst_token"])
    p.expect_graph_subjects = 1
    findings = []
    sweep_persona(gm["client"], p, [], findings, fact_subjects=[])

    assert not [f for f in _graph_findings(findings) if f.severity == LEAK]
    assert p.visible_fact_total == 1


def test_a_disabled_graph_is_a_gap_when_subjects_are_declared_and_a_skip_otherwise(graph_matrix, monkeypatch):
    from leak_matrix import GAP, sweep_persona

    gm = graph_matrix
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "0")
    declared = _persona("outsider-overstated", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], declared, [], findings, fact_subjects=_subjects(gm, visible_to=["outsider-overstated"]))
    assert _graph_findings(findings) and all(f.severity == GAP for f in _graph_findings(findings))

    bare = _persona("outsider", gm["analyst_token"])
    findings = []
    sweep_persona(gm["client"], bare, [], findings, fact_subjects=[])
    assert not _graph_findings(findings)
    assert any("/api/graph" in s and "disabled" in s for s in bare.skipped), bare.skipped


@pytest.fixture
def anchored_matrix(state_backend, seeded_app_both, tmp_path, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    import os

    from app.instance_config import reset_cache
    from src.repositories import artifacts_repo, graph_repo, source_anchors_repo
    from tests.artifacts.fakes import FakeObjectStore

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    state = Path(os.environ["DATA_DIR"]) / "state"
    state.mkdir(parents=True, exist_ok=True)
    overlay = state / "instance.yaml"
    original = overlay.read_text() if overlay.exists() else None
    overlay.write_text("graph:\n  enabled: true\n  source_anchors: true\nartifacts:\n  enabled: true\n")
    reset_cache()

    created = artifacts_repo().create(
        owner_user_id="admin1",
        title="Board pack",
        visibility="private",
        instance_audience="everyone",
        reader_menu=False,
    )
    artifact_id = created if isinstance(created, str) else created["id"]
    repo = graph_repo()
    anchors = source_anchors_repo()
    anchor = anchors.ensure_source_anchor(kind="artifact", source_id=artifact_id, name="Board pack", source_hash="h1")
    subject_id = anchors.ensure_source_node(
        kind="artifact", source_id=artifact_id, name="Board pack", corpus_file_id=anchor["corpus_file_id"]
    )
    repo.add_claim(
        fact_id=subject_id,
        corpus_file_id=anchor["corpus_file_id"],
        corpus_id=anchor["corpus_id"],
        file_sha256="h1",
        quote=CANARY,
    )
    yield {
        "client": _Adapter(seeded_app_both["client"]),
        "http": seeded_app_both["client"],
        "admin_token": seeded_app_both["admin_token"],
        "analyst_token": seeded_app_both["analyst_token"],
        "artifact_id": artifact_id,
        "subject_id": subject_id,
        "anchor": anchor,
    }
    if original is None:
        overlay.unlink()
    else:
        overlay.write_text(original)
    reset_cache()


def _share_artifact(artifact_id: str, grants: dict) -> None:
    from src.db_pg import get_engine
    from src.repositories import artifacts_repo

    with get_engine().begin() as conn:
        artifacts_repo().replace_user_grants(conn, artifact_id, grants, actor_id="admin1")


def _parity_sweep(am, persona, *, visible_to=()):
    from leak_matrix import sweep_persona

    findings: list = []
    entry = {
        "id": am["subject_id"],
        "visible_to": list(visible_to),
        "source": {"kind": "artifact", "id": am["artifact_id"]},
    }
    sweep_persona(am["client"], persona, [], findings, fact_subjects=[entry])
    return [f for f in findings if "source parity" in f.surface]


def test_source_parity_holds_before_and_after_an_unshare(anchored_matrix):
    am = anchored_matrix
    analyst = _persona("analyst", am["analyst_token"])
    assert _parity_sweep(am, analyst) == []

    _share_artifact(am["artifact_id"], {"analyst1": "read"})
    r = am["http"].get(f"/api/artifacts/{am['artifact_id']}", headers=_bearer(am["analyst_token"]))
    assert r.status_code == 200, r.text
    assert _parity_sweep(am, _persona("analyst", am["analyst_token"]), visible_to=["analyst"]) == []
    claims = am["http"].get(f"/api/graph/{am['subject_id']}/claims", headers=_bearer(am["analyst_token"]))
    assert [c["quote"] for c in claims.json()["claims"]] == [CANARY]

    _share_artifact(am["artifact_id"], {})
    assert _parity_sweep(am, _persona("analyst", am["analyst_token"])) == []
    claims = am["http"].get(f"/api/graph/{am['subject_id']}/claims", headers=_bearer(am["analyst_token"]))
    assert claims.status_code == 404


def test_source_parity_reports_a_subject_readable_past_its_source(anchored_matrix, monkeypatch):
    from leak_matrix import LEAK

    am = anchored_matrix
    _share_artifact(am["artifact_id"], {"analyst1": "read"})
    real_call = am["client"].call

    def source_refused(method, path, token, body=None):
        if path.startswith("/api/artifacts/"):
            return 403, {}
        return real_call(method, path, token, body)

    monkeypatch.setattr(am["client"], "call", source_refused)
    findings = _parity_sweep(am, _persona("analyst", am["analyst_token"]), visible_to=["analyst"])
    assert [f.severity for f in findings] == [LEAK], [f.line() for f in findings]


def test_a_failed_table_query_is_a_gap_not_a_refusal(anchored_matrix, monkeypatch):
    from leak_matrix import GAP, sweep_persona

    am = anchored_matrix
    real_call = am["client"].call

    def malformed(method, path, token, body=None):
        if path == "/api/query" and "probe_table" in str((body or {}).get("sql")):
            return 400, {"detail": "Malformed SQL"}
        return real_call(method, path, token, body)

    monkeypatch.setattr(am["client"], "call", malformed)
    entry = {"id": am["subject_id"], "visible_to": [], "source": {"kind": "table", "id": "probe_table"}}
    findings: list = []
    sweep_persona(am["client"], _persona("analyst", am["analyst_token"]), [], findings, fact_subjects=[entry])
    parity = [f for f in findings if "source parity" in f.surface]
    assert [f.severity for f in parity] == [GAP], [f.line() for f in parity]


def test_table_source_parity_over_the_real_query_route(anchored_matrix):
    from leak_matrix import sweep_persona

    from src.repositories import graph_repo, source_anchors_repo, table_registry_repo

    am = anchored_matrix
    table_registry_repo().register(id="parity_table", name="parity_table")
    anchors = source_anchors_repo()
    anchor = anchors.ensure_source_anchor(kind="table", source_id="parity_table", name="parity_table", source_hash="t1")
    subject = anchors.ensure_source_node(
        kind="table", source_id="parity_table", name="parity_table", corpus_file_id=anchor["corpus_file_id"]
    )
    graph_repo().add_claim(
        fact_id=subject,
        corpus_file_id=anchor["corpus_file_id"],
        corpus_id=anchor["corpus_id"],
        file_sha256="t1",
        quote="parity_table",
    )
    assert am["http"].get(f"/api/graph/{subject}/claims", headers=_bearer(am["analyst_token"])).status_code == 404
    findings: list = []
    entry = {"id": subject, "visible_to": [], "source": {"kind": "table", "id": "parity_table"}}
    sweep_persona(am["client"], _persona("analyst", am["analyst_token"]), [], findings, fact_subjects=[entry])
    assert [f for f in findings if "source parity" in f.surface] == []
    assert am["http"].get(f"/api/graph/{subject}/claims", headers=_bearer(am["admin_token"])).status_code == 200


def test_anchor_collection_routes_are_closed_to_admins(anchored_matrix):
    am = anchored_matrix
    corpus_id = am["anchor"]["corpus_id"]
    file_id = am["anchor"]["corpus_file_id"]
    headers = _bearer(am["admin_token"])
    listed = am["http"].get("/api/collections", headers=headers).json()
    rows = listed if isinstance(listed, list) else listed.get("collections", listed.get("items", []))
    assert corpus_id not in {row["id"] for row in rows}
    assert am["http"].get(f"/api/collections/{corpus_id}/files", headers=headers).status_code == 404
    assert am["http"].delete(f"/api/collections/{corpus_id}/files/{file_id}", headers=headers).status_code == 404
    assert am["http"].get(f"/api/graph/{am['subject_id']}/claims", headers=headers).status_code == 200

    from src.repositories import corpus_files_repo, file_corpora_repo, user_groups_repo

    group_id = user_groups_repo().create(name="anchor-refusal", description="t", created_by="t")["id"]
    ordinary_collection = file_corpora_repo().create(
        name="Ordinary", slug="ordinary", description=None, created_by="admin1"
    )
    ordinary_file = corpus_files_repo().add(
        corpus_id=ordinary_collection, filename="o.md", sha256="o", file_type="md", size_bytes=1, storage_path="/b/o"
    )

    def grant(resource_type, resource_id):
        return am["http"].post(
            "/api/admin/grants",
            headers=headers,
            json={"group_id": group_id, "resource_type": resource_type, "resource_id": resource_id},
        )

    assert grant("collection", ordinary_collection).status_code == 201
    assert grant("corpus_file", ordinary_file).status_code == 201
    assert grant("collection", corpus_id).status_code == 404
    assert grant("corpus_file", file_id).status_code == 404


def test_server_config_says_why_document_mode_blocks_source_anchors(anchored_matrix):
    import os

    from app.instance_config import reset_cache

    am = anchored_matrix
    overlay = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    overlay.write_text(
        "graph:\n  enabled: true\n  source_anchors: true\n  source_anchors_document_mode: false\n"
        "sharepoint:\n  read_model: document\n"
    )
    reset_cache()
    overview = am["http"].get("/api/admin/server-config/overview", headers=_bearer(am["admin_token"])).json()
    item = next(a for a in overview["attention"] if a["id"] == "source_anchors_document_mode")
    assert item["target"] == "graph.source_anchors"
    assert "document" in item["text"]


def _grant_to_analyst(table_id: str) -> None:
    from src.repositories import data_packages_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    package = data_packages_repo().create(
        name=f"p-{table_id}", slug=f"p-{table_id}", description=None, icon=None, color=None, created_by="t"
    )
    data_packages_repo().add_table(package, table_id, added_by="t")
    group = user_groups_repo().create(name=f"g-{table_id}", description="t", created_by="t")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="t")
    resource_grants_repo().create(group["id"], "data_package", package, "t", "required")


def _record_route_on() -> None:
    import os

    from app.instance_config import reset_cache

    overlay = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    overlay.write_text(
        "graph:\n  enabled: true\n  source_anchors: true\n  record_route: true\nartifacts:\n  enabled: true\n"
    )
    reset_cache()


def _subject_of(natural_key: str) -> str:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT fact_id FROM node_aliases WHERE natural_key = :key"), {"key": natural_key}
        ).scalar()


def test_metric_and_table_parity_for_a_real_non_admin_over_http(anchored_matrix):
    from leak_matrix import sweep_persona

    from src.record_route import run_reconcile
    from src.repositories import metric_repo, table_registry_repo

    am = anchored_matrix
    _record_route_on()
    table_registry_repo().register(id="parity_orders", name="parity_orders")
    metric_repo().create(
        id="parity_metric",
        name="parity_metric",
        display_name="Parity revenue",
        category="finance",
        sql="SELECT 1",
        tables=["parity_orders"],
    )
    run_reconcile(kinds=("table", "metric"))
    metric_subject = _subject_of("metric:id:parity_metric")
    table_subject = _subject_of("table:id:parity_orders")
    analyst = _bearer(am["analyst_token"])

    def parity(*, visible: bool) -> list:
        findings: list = []
        entry = {
            "id": metric_subject,
            "visible_to": ["analyst"] if visible else [],
            "source": {"kind": "metric", "id": "parity_metric"},
        }
        sweep_persona(am["client"], _persona("analyst", am["analyst_token"]), [], findings, fact_subjects=[entry])
        return [f for f in findings if "source parity" in f.surface]

    assert am["http"].get("/api/metrics/parity_metric", headers=analyst).status_code == 403
    assert am["http"].get(f"/api/graph/{table_subject}/claims", headers=analyst).status_code == 404
    assert parity(visible=False) == []
    search = am["http"].post("/api/graph/search", json={"q": "parity"}, headers=analyst)
    assert "Parity revenue" not in search.text and "parity_orders" not in search.text

    _grant_to_analyst("parity_orders")
    assert am["http"].get("/api/metrics/parity_metric", headers=analyst).status_code == 200
    assert parity(visible=True) == []
    claims = am["http"].get(f"/api/graph/{metric_subject}/claims", headers=analyst).json()["claims"]
    assert claims[0]["source_record"]["id"] == "parity_metric"
    assert am["http"].get(f"/api/graph/{table_subject}/claims", headers=analyst).status_code == 200
    search = am["http"].post("/api/graph/search", json={"q": "Parity revenue"}, headers=analyst)
    assert "Parity revenue" in search.text
    assert "metric:" not in search.text


@pytest.mark.parametrize("scope", ["chat", "mcp-oauth"])
def test_the_reconcile_route_refuses_a_token_an_agent_carries(anchored_matrix, scope):
    from app.auth.jwt import create_access_token
    from src.repositories import table_registry_repo
    from tests.helpers.auth import mint_mcp_oauth_token

    am = anchored_matrix
    _record_route_on()
    table_registry_repo().register(id="refused_table", name="refused_table")
    if scope == "mcp-oauth":
        token = mint_mcp_oauth_token("admin1", "admin@test.com")
    else:
        token = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": "c1"})
    r = am["http"].post(
        "/api/admin/graph/records/reconcile",
        json={"kind": "table", "allow_large_delete": True},
        headers=_bearer(token),
    )
    assert r.status_code == 403, r.text
    assert r.json()["detail"]["code"] == "sandbox_credential_not_allowed"
    assert _subject_of("table:id:refused_table") is None


def test_the_reconcile_route_is_admin_only_and_needs_a_kind_for_a_large_delete(anchored_matrix):
    import sqlalchemy as sa

    from src.db_pg import get_engine

    am = anchored_matrix
    _record_route_on()
    url = "/api/admin/graph/records/reconcile"
    assert am["http"].post(url, headers=_bearer(am["analyst_token"])).status_code == 403
    admin = _bearer(am["admin_token"])
    assert am["http"].post(url, json={"allow_large_delete": True}, headers=admin).status_code == 422
    assert am["http"].post(url, json={"kind": "nonsense"}, headers=admin).status_code == 422
    r = am["http"].post(url, json={"kind": "metric", "allow_large_delete": True}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["kinds"][0]["kind"] == "metric"
    with get_engine().connect() as conn:
        row = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'graph.records.reconcile' ORDER BY timestamp DESC")
        ).first()
    assert row is not None and "allow_large_delete" in str(row[0]) and "kinds" in str(row[0])


@pytest.fixture
def skills_memory_matrix(anchored_matrix):
    import os

    from app.instance_config import reset_cache
    from src.record_route import run_reconcile
    from src.repositories import (
        marketplace_plugins_repo,
        marketplace_registry_repo,
        memory_items_repo,
        store_entities_repo,
        table_registry_repo,
    )

    data_dir = Path(os.environ["DATA_DIR"])
    overlay = data_dir / "state" / "instance.yaml"
    overlay.write_text(
        "graph:\n  enabled: true\n  source_anchors: true\n  record_route: true\n  record_skills_memory: true\n"
        "corporate_memory_v2:\n  enabled: true\nartifacts:\n  enabled: true\n"
    )
    reset_cache()
    table_registry_repo().register(id="parity_secret", name="parity_secret")

    marketplace_registry_repo().register(id="pmk", name="Market", url="https://example.invalid/pmk.git")
    marketplace_plugins_repo().replace_for_marketplace("pmk", [{"name": "tools", "version": "1"}])
    skill_dir = data_dir / "marketplaces" / "pmk" / "plugins" / "tools" / "skills" / "guide"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: guide\n---\nReads parity_secret.\n")

    store_entities_repo().create(
        id="parityhidden",
        owner_user_id="admin1",
        owner_username="admin1",
        type="skill",
        name="parity-hidden",
        description="d",
        category=None,
        version="1",
        visibility_status="hidden",
    )
    tree = data_dir / "store" / "parityhidden" / "plugin" / "skills" / "s"
    tree.mkdir(parents=True)
    (tree / "SKILL.md").write_text("---\nname: s\n---\nReads parity_secret.\n")

    def item(item_id: str, scope: str) -> None:
        memory_items_repo().create_item(
            item_id=item_id,
            title=f"Title {item_id}",
            statement=f"{item_id} reads parity_secret.",
            entities=None,
            scope=scope,
            domain_ids=[],
            provenance="proposal",
            proposal_id=None,
            created_by=None,
        )

    item("mem_open", "all")
    item("mem_personal", "user:admin1")
    run_reconcile()
    yield anchored_matrix


def _source_node(kind: str, source_id: str) -> str:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return conn.execute(
            sa.text("SELECT fact_id FROM node_aliases WHERE natural_key = :key"), {"key": f"{kind}:id:{source_id}"}
        ).scalar()


def _analyst_parity(am, kind: str, source_id: str, *, visible: bool) -> list:
    from leak_matrix import sweep_persona

    findings: list = []
    entry = {
        "id": _source_node(kind, source_id),
        "visible_to": ["analyst"] if visible else [],
        "source": {"kind": kind, "id": source_id},
    }
    sweep_persona(am["client"], _persona("analyst", am["analyst_token"]), [], findings, fact_subjects=[entry])
    return [f for f in findings if "source parity" in f.surface]


def _grant_analyst(resource_type: str, resource_id: str) -> None:
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"parity-{resource_id}", description=None, created_by="test")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="test")
    resource_grants_repo().create(group["id"], resource_type, resource_id, assigned_by="test")


def test_a_real_non_admin_is_refused_a_skill_and_its_subject_alike(skills_memory_matrix):
    am = skills_memory_matrix
    assert _analyst_parity(am, "skill", "curated/pmk/tools/skill/guide", visible=False) == []
    assert _analyst_parity(am, "skill", "flea/parityhidden", visible=False) == []

    _grant_analyst("marketplace_plugin", "pmk/tools")
    _grant_analyst("store_entity", "parityhidden")
    assert _analyst_parity(am, "skill", "curated/pmk/tools/skill/guide", visible=True) == []
    assert _analyst_parity(am, "skill", "flea/parityhidden", visible=True) == []


def test_a_memory_reader_and_a_personal_item_over_the_real_routes(skills_memory_matrix):
    from src.corporate_memory.review import retire_item
    from src.repositories import source_anchors_repo

    am = skills_memory_matrix
    assert _analyst_parity(am, "memory", "mem_open", visible=True) == []
    assert _source_node("memory", "mem_personal") is None
    body = am["http"].get("/api/graph/search?type=memory", headers=_bearer(am["analyst_token"]))
    assert "mem_personal" not in body.text

    subject = _source_node("memory", "mem_open")
    retire_item("mem_open", actor_id="admin1")
    assert "mem_open" not in source_anchors_repo().anchor_hashes("memory")
    assert am["http"].get(f"/api/graph/{subject}/claims", headers=_bearer(am["analyst_token"])).status_code == 404


def test_a_skill_reader_sees_a_mention_but_not_the_table_name_over_http(skills_memory_matrix):
    am = skills_memory_matrix
    headers = _bearer(am["analyst_token"])
    _grant_analyst("marketplace_plugin", "pmk/tools")
    edges = am["http"].post("/api/graph/edges", json={"edge_type": "mentions", "include_claims": 3}, headers=headers)
    assert edges.status_code == 200
    skill = _source_node("skill", "curated/pmk/tools/skill/guide")
    assert skill in {edge["src"] for edge in edges.json()["edges"]}
    assert "parity_secret" not in edges.text


def _switch_off_skills_memory() -> None:
    import os

    from app.instance_config import reset_cache

    (Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml").write_text(
        "graph:\n  enabled: true\n  source_anchors: true\n  record_route: true\n"
        "  record_skills_memory: false\ncorporate_memory_v2:\n  enabled: true\nartifacts:\n  enabled: true\n"
    )
    reset_cache()


def test_the_remove_route_is_admin_only_refuses_while_on_and_is_audited(skills_memory_matrix):
    import sqlalchemy as sa

    from app.auth.jwt import create_access_token
    from src.db_pg import get_engine

    am = skills_memory_matrix
    url = "/api/admin/graph/records/remove"
    admin = _bearer(am["admin_token"])
    assert am["http"].post(url, json={"kind": "skill"}, headers=_bearer(am["analyst_token"])).status_code == 403
    assert am["http"].post(url, json={"kind": "table"}, headers=admin).status_code == 422
    on = am["http"].post(url, json={"kind": "skill"}, headers=admin)
    assert on.status_code == 409 and on.json()["detail"]["code"] == "record_switch_on"

    _switch_off_skills_memory()
    chat = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat", "chat_session_id": "c1"})
    refused = am["http"].post(url, json={"kind": "skill"}, headers=_bearer(chat))
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "sandbox_credential_not_allowed"

    first = am["http"].post(url, json={"kind": "skill"}, headers=admin)
    assert first.status_code == 200, first.text
    assert first.json()["anchors_removed"] >= 1 and first.json()["collection_removed"] is True
    second = am["http"].post(url, json={"kind": "skill"}, headers=admin)
    assert second.json()["anchors_removed"] == 0 and second.json()["collection_removed"] is False
    with get_engine().connect() as conn:
        rows = (
            conn.execute(sa.text("SELECT result FROM audit_log WHERE action = 'graph.records.remove'")).scalars().all()
        )
    assert "error.switch_on" in rows and "error.agent_credential" in rows
    assert None in rows


@pytest.fixture
def exact_world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    yield from _exact_world(seeded_app_both, document=False)


@pytest.fixture
def document_exact_world(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    yield from _exact_world(seeded_app_both, document=True)


EXACT_OVERLAY = "graph:\n  enabled: true\n  exact_answers: true\n"
DOCUMENT_EXACT_OVERLAY = (
    "graph:\n  enabled: true\n  exact_answers: true\n  exact_answers_document_mode: true\n"
    "sharepoint:\n  read_model: document\n"
)


def _exact_world(seeded_app_both, *, document):
    import itertools
    import os

    from app.instance_config import reset_cache
    from app.resource_types import ResourceType
    from src.repositories import (
        corpus_files_repo,
        file_corpora_repo,
        graph_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from src.sharepoint_access import readability_cache

    state = Path(os.environ["DATA_DIR"]) / "state"
    state.mkdir(parents=True, exist_ok=True)
    overlay = state / "instance.yaml"
    original = overlay.read_text() if overlay.exists() else None
    overlay.write_text(DOCUMENT_EXACT_OVERLAY if document else EXACT_OVERLAY)
    reset_cache()

    import sqlalchemy as sa

    from src import db_pg

    engine = db_pg.get_engine()
    repo = graph_repo()
    quotes = itertools.count()
    corpora, files = {}, {}
    names = ("open", "closed", "unverified") if document else ("open", "closed")
    shared = (
        file_corpora_repo().create(name="exact-doc", slug="exact-doc", description=None, created_by="admin1")
        if document
        else None
    )
    for name in names:
        corpora[name] = shared or file_corpora_repo().create(
            name=f"exact-{name}", slug=f"exact-{name}", description=None, created_by="admin1"
        )
        files[name] = corpus_files_repo().add(
            corpus_id=corpora[name],
            filename=f"{name}.md",
            sha256=f"sha-{name}",
            file_type="md",
            size_bytes=1,
            storage_path=f"/blobs/{name}.md",
        )
    if document:
        _seed_one_permission_set("analyst1", "analyst@test.com")
        _bind(files["open"], shared, 1)
        _bind(files["closed"], shared, 2)
        _bind(files["unverified"], shared, 1)
        _sql(
            "UPDATE sp_file_bindings SET binding_state = 'unverified' WHERE corpus_file_id = :f", f=files["unverified"]
        )
        readability_cache.invalidate()

    def claim(where: str, *, fact=None, edge=None, **attrs) -> None:
        repo.add_claim(
            fact_id=fact,
            edge_id=edge,
            corpus_file_id=files[where],
            corpus_id=corpora[where],
            file_sha256=f"sha-{where}",
            quote=f"quote {next(quotes)}",
            attrs=attrs or None,
        )

    def node(node_type: str, where: str | None = "open", **attrs) -> str:
        node_id = repo.create_node(type=node_type)
        if where:
            claim(where, fact=node_id, **attrs)
        return node_id

    def edge(src: str, dst: str, where: str = "open", edge_type: str = "uses", **attrs) -> str:
        edge_id = repo.create_edge(src=src, type=edge_type, dst=dst)
        claim(where, edge=edge_id, **attrs)
        return edge_id

    def withhold(kind: str, subject_id: str, verdict: str) -> None:
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO corrections (subject_kind, subject_id, natural_keys, verdict, reason, decided_by) "
                    "VALUES (:kind, :subject, '[]'::jsonb, :verdict, 'test', 'admin1')"
                ),
                {"kind": kind, "subject": subject_id, "verdict": verdict},
            )

    tool, other_tool = node("tool", price=10), node("tool", price=30)
    clients = [
        node("client", revenue=100, industry="energy", spend=5, fiscal_year="2023"),
        node("client", revenue=200, industry="energy", spend=8, fiscal_year="2023"),
        node("client", revenue=400, industry="retail", spend=9, fiscal_year="2024"),
        node("client", revenue="$900", industry="retail"),
        node("client", industry="retail"),
    ]
    disputed = node("client", revenue=1, industry="energy")
    claim("open", fact=disputed, revenue=2)
    edges = [
        edge(clients[0], tool, annual_cost=50),
        edge(clients[1], tool, annual_cost=70),
        edge(clients[2], other_tool, annual_cost=90),
        edge(disputed, tool),
    ]
    bare_tool = node("tool", price=50)
    edge(clients[3], bare_tool, annual_cost=20)
    vendors = [node("vendor", size=10, region="north"), node("vendor", size=20, region="south")]
    edge(tool, vendors[0], edge_type="made_by")
    edge(other_tool, vendors[1], edge_type="made_by")

    gid = user_groups_repo().ensure(name="exact-answer-readers", created_by="test")["id"]
    user_group_members_repo().add_member("analyst1", gid, source="admin")
    resource_grants_repo().ensure_grant(gid, ResourceType.COLLECTION.value, corpora["open"], assigned_by="admin1")

    def add_hidden_rows() -> None:
        lonely = node("client", where="closed", revenue=7_000, industry="only-hidden-here", spend=1, fiscal_year="2023")
        claim("closed", fact=clients[0], revenue=123_456, fiscal_year="2023")
        claim("closed", fact=tool, price=999)
        claim("closed", edge=edges[0], annual_cost=5_000)
        edge(clients[0], other_tool, where="closed", annual_cost=6_000)
        edge(lonely, tool, where="closed", annual_cost=8_000)
        add_hidden_second_hop()
        if document:
            claim("unverified", fact=clients[1], revenue=555, industry="unverified-only")
            edge(clients[2], tool, where="unverified", annual_cost=9_000)

    def add_hidden_second_hop() -> None:
        edge(bare_tool, vendors[0], where="closed", edge_type="made_by")
        claim("closed", fact=vendors[0], size=999, region="hidden-only")
        alone = node("vendor", where="closed", size=7, region="only-hidden-here")
        edge(other_tool, alone, where="closed", edge_type="made_by")

    def add_withheld_second_hop() -> None:
        withhold("edge", edge(bare_tool, vendors[1], edge_type="made_by"), "wrong")
        withhold("edge", edge(tool, vendors[1], edge_type="made_by"), "restricted")
        far = node("vendor", size=3, region="withheld")
        edge(other_tool, far, edge_type="made_by")
        withhold("fact", far, "restricted")

    def add_edge_only_far_node() -> str:
        far = node("vendor", where="closed", size=500, region="behind-an-edge")
        edge(bare_tool, far, edge_type="made_by")
        return far

    yield SimpleNamespace(
        http=seeded_app_both["client"],
        analyst=seeded_app_both["analyst_token"],
        admin=seeded_app_both["admin_token"],
        tool=tool,
        vendors=vendors,
        add_hidden_rows=add_hidden_rows,
        add_hidden_second_hop=add_hidden_second_hop,
        add_withheld_second_hop=add_withheld_second_hop,
        add_edge_only_far_node=add_edge_only_far_node,
    )
    readability_cache.invalidate()
    if original is None:
        overlay.unlink()
    else:
        overlay.write_text(original)
    reset_cache()


def _exact(world, token, **request):
    resp = world.http.post("/api/graph/aggregate", json=request, headers=_bearer(token))
    assert resp.status_code == 200, resp.text
    return resp.json()


def _claim_attrs(world, token, subject_id):
    resp = world.http.get(f"/api/graph/{subject_id}/claims?limit=200", headers=_bearer(token))
    assert resp.status_code == 200, resp.text
    return [claim.get("attrs") or {} for claim in resp.json()["claims"]]


def _one_value(world, token, subject_id, attribute, period=None):
    values = set()
    for attrs in _claim_attrs(world, token, subject_id):
        if attribute not in attrs or (period and str(attrs.get(period[0])) != period[1]):
            continue
        values.add(attrs[attribute])
    if not values:
        return "no_value", None
    if len(values) > 1:
        return "conflicted", None
    value = next(iter(values))
    return ("counted", value) if isinstance(value, (int, float)) else ("unparsed", value)


def _calculate(metric, values):
    if metric == "count":
        return len(values)
    if metric == "sum":
        return sum(values)
    if metric == "avg":
        return sum(values) / len(values) if values else None
    if metric == "median":
        return statistics.median(values) if values else None
    return {"min": min, "max": max}[metric](values) if values else None


def _node_rows(world, token, node_type):
    resp = world.http.post("/api/graph/search", json={"type": node_type, "limit": 100}, headers=_bearer(token))
    assert resp.status_code == 200, resp.text
    assert not resp.json()["limit_applied"]
    return {subject["id"] for subject in resp.json()["subjects"]}


def _edge_rows(world, token, **request):
    resp = world.http.post("/api/graph/edges", json={"edge_type": "uses", **request}, headers=_bearer(token))
    assert resp.status_code == 200, resp.text
    assert not resp.json()["truncated"]["result"]
    return resp.json()["edges"]


def _assert_matches(answer, statuses, metric):
    counts = Counter(status for status, _ in statuses.values())
    values = [value for status, value in statuses.values() if status == "counted"]
    assert answer["counted"] == counts["counted"]
    assert answer["conflicted"] == counts["conflicted"]
    assert answer["unparsed"] == counts["unparsed"]
    assert answer["no_value"] == counts["no_value"]
    assert answer["value"] == pytest.approx(_calculate(metric, values))
    assert {row["id"] for row in answer["rows"]} == {
        subject for subject, (status, _) in statuses.items() if status == "counted"
    }


@pytest.mark.parametrize("persona", ["analyst", "admin"])
@pytest.mark.parametrize("metric", ["count", "sum", "avg", "median", "min", "max"])
def test_exact_answer_equals_the_calculation_over_the_row_reads(exact_world, persona, metric):
    _assert_exact_answer_equals_the_row_reads(exact_world, getattr(exact_world, persona), metric)


def _assert_exact_answer_equals_the_row_reads(world, token, metric):
    subjects = _node_rows(world, token, "client")
    assert subjects

    if metric == "count":
        answer = _exact(world, token, metric="count", type="client")
        assert answer["value"] == answer["counted"] == len(subjects)
        assert {row["id"] for row in answer["rows"]} == subjects
    else:
        answer = _exact(world, token, metric=metric, type="client", attribute="revenue")
        statuses = {subject: _one_value(world, token, subject, "revenue") for subject in subjects}
        _assert_matches(answer, statuses, metric)

    edges = _edge_rows(world, token, dst_id=world.tool)
    units = {edge["src"] for edge in edges}
    if metric == "count":
        through = _exact(world, token, metric="count", edge_type="uses", of="src", dst_id=world.tool)
        assert through["value"] == len(units)
    else:
        through = _exact(
            world, token, metric=metric, edge_type="uses", of="src", dst_id=world.tool, attribute="revenue"
        )
        _assert_matches(through, {unit: _one_value(world, token, unit, "revenue") for unit in units}, metric)
        on_edges = _exact(world, token, metric=metric, edge_type="uses", of="edge", attribute="annual_cost")
        all_edges = {edge["id"] for edge in _edge_rows(world, token)}
        _assert_matches(on_edges, {e: _one_value(world, token, e, "annual_cost") for e in all_edges}, metric)


def test_exact_answer_period_ratio_filter_and_group_equal_the_row_reads(exact_world):
    world = exact_world
    token = world.analyst
    period = {"attribute": "fiscal_year", "value": "2023"}
    subjects = _node_rows(world, token, "client")

    spend = {s: _one_value(world, token, s, "spend", ("fiscal_year", "2023")) for s in subjects}
    revenue = {s: _one_value(world, token, s, "revenue", ("fiscal_year", "2023")) for s in subjects}
    ratios = [spend[s][1] / revenue[s][1] for s in subjects if spend[s][0] == "counted" and revenue[s][0] == "counted"]
    ratio = _exact(world, token, metric="avg", type="client", attribute="spend", divided_by="revenue", period=period)
    assert ratio["value"] == pytest.approx(sum(ratios) / len(ratios))

    in_range = _exact(
        world,
        token,
        metric="median",
        type="client",
        attribute="revenue",
        filters=[{"attribute": "revenue", "op": "gte", "value": 150}],
    )
    plain = {s: _one_value(world, token, s, "revenue") for s in subjects}
    wanted = [value for status, value in plain.values() if status == "counted" and value >= 150]
    assert in_range["value"] == pytest.approx(statistics.median(wanted))

    grouped = _exact(world, token, metric="sum", type="client", attribute="revenue", group_by={"attribute": "industry"})
    totals: dict = {}
    for subject in subjects:
        industry = _one_value(world, token, subject, "industry")[1]
        status, value = plain[subject]
        if status == "counted":
            totals[industry] = totals.get(industry, 0) + value
    assert {group["group"]: group["value"] for group in grouped["groups"] if group["counted"]} == totals


EXACT_QUERIES = [
    {"metric": "count", "type": "client"},
    {"metric": "sum", "type": "client", "attribute": "revenue"},
    {"metric": "max", "type": "client", "attribute": "revenue"},
    {"metric": "avg", "type": "client", "attribute": "spend", "divided_by": "revenue"},
    {"metric": "sum", "type": "client", "attribute": "revenue", "group_by": {"attribute": "industry"}},
    {"metric": "count", "type": "client", "group_by": {"attribute": "industry"}, "limit": 1},
    {"metric": "count", "type": "client", "filters": [{"attribute": "revenue", "op": "gte", "value": 150}]},
    {"metric": "count", "type": "client", "limit": 2},
    {"metric": "count", "type": "tool"},
    {"metric": "sum", "type": "tool", "attribute": "price"},
    {"metric": "count", "edge_type": "uses", "of": "edge"},
    {"metric": "count", "edge_type": "uses", "of": "src", "limit": 1},
    {"metric": "sum", "edge_type": "uses", "of": "edge", "attribute": "annual_cost"},
    {"metric": "count", "edge_type": "uses", "of": "src", "group_by": {"node": "dst"}},
    {
        "metric": "sum",
        "edge_type": "uses",
        "of": "edge",
        "attribute": "annual_cost",
        "group_by": {"attribute": "price", "on": "dst"},
    },
]


VIA = {"edge_type": "made_by", "from": "dst"}
VIA_QUERIES = [
    {"metric": "count", "edge_type": "uses", "of": "src", "via": VIA},
    {"metric": "count", "edge_type": "uses", "of": "src", "via": VIA, "group_by": {"node": "far"}},
    {"metric": "count", "edge_type": "uses", "of": "src", "via": VIA, "group_by": {"node": "far"}, "limit": 1},
    {"metric": "count", "edge_type": "uses", "of": "src", "via": VIA, "limit": 1},
    {
        "metric": "sum",
        "edge_type": "uses",
        "of": "edge",
        "attribute": "annual_cost",
        "via": VIA,
        "filters": [{"attribute": "size", "on": "far", "op": "gte", "value": 5}],
    },
    {"metric": "count", "edge_type": "uses", "of": "src", "via": VIA, "group_by": {"attribute": "region", "on": "far"}},
    {
        "metric": "avg",
        "edge_type": "uses",
        "of": "src",
        "attribute": "revenue",
        "via": VIA,
        "filters": [{"attribute": "size", "on": "far", "op": "lt", "value": 15}],
    },
]


def _via_queries(world):
    return [
        *VIA_QUERIES,
        {"metric": "count", "edge_type": "uses", "of": "src", "via": {**VIA, "far_id": world.vendors[0]}},
        {"metric": "count", "edge_type": "uses", "of": "src", "via": {**VIA, "far_type": "vendor"}, "limit": 1},
    ]


def test_hidden_rows_change_nothing_in_an_exact_answer_including_its_limits(exact_world):
    _assert_hidden_rows_change_nothing(exact_world)


def _assert_hidden_rows_change_nothing(world):
    queries = [*EXACT_QUERIES, *_via_queries(world)]
    before = [_exact(world, world.analyst, **query) for query in queries]
    admin_before = [_exact(world, world.admin, **query) for query in queries]

    world.add_hidden_rows()

    assert [_exact(world, world.analyst, **query) for query in queries] == before
    admin_after = [_exact(world, world.admin, **query) for query in queries]
    assert admin_after[: len(EXACT_QUERIES)] != admin_before[: len(EXACT_QUERIES)]
    assert admin_after[len(EXACT_QUERIES) :] != admin_before[len(EXACT_QUERIES) :]


def _second_hop_rows(world, token):
    resp = world.http.post(
        "/api/graph/edges",
        json={"edge_type": "uses", "extend_edge_type": "made_by", "extend_from": "dst"},
        headers=_bearer(token),
    )
    assert resp.status_code == 200, resp.text
    assert not resp.json()["truncated"]["result"] and not resp.json()["truncated"]["extension"]
    edges = resp.json()["edges"]
    first = [e for e in edges if e["type"] == "uses"]
    via = [e for e in edges if e["type"] == "made_by"]
    reached = {}
    for e in first:
        near = e["dst"]
        reached[e["id"]] = [v["dst"] if v["src"] == near else v["src"] for v in via if near in (v["src"], v["dst"])]
    return first, reached


@pytest.mark.parametrize("persona", ["analyst", "admin"])
def test_second_hop_equals_the_calculation_over_the_extended_edge_read(exact_world, persona):
    exact_world.add_hidden_rows()
    _assert_second_hop_equals_the_row_reads(exact_world, getattr(exact_world, persona))


def _assert_second_hop_equals_the_row_reads(world, token):
    first, reached = _second_hop_rows(world, token)
    by_unit: dict = {}
    for e in first:
        by_unit.setdefault(e["src"], []).extend(reached[e["id"]])

    answer = _exact(world, token, metric="count", edge_type="uses", of="src", via=VIA, group_by={"node": "far"})
    groups = Counter(far for fars in by_unit.values() for far in set(fars))
    assert {g["group"]: g["value"] for g in answer["groups"] if g["group"]} == dict(groups)
    assert answer["value"] == sum(1 for fars in by_unit.values() if fars)
    assert answer["no_via"] == sum(1 for fars in by_unit.values() if not fars)
    assert answer["groups_overlap"] is True

    sizes = {far: _one_value(world, token, far, "size") for fars in by_unit.values() for far in fars}
    passing = {
        unit for unit, fars in by_unit.items() if any(sizes[f][0] == "counted" and sizes[f][1] >= 15 for f in fars)
    }
    filtered = _exact(
        world,
        token,
        metric="count",
        edge_type="uses",
        of="src",
        via=VIA,
        filters=[{"attribute": "size", "on": "far", "op": "gte", "value": 15}],
    )
    assert {row["id"] for row in filtered["rows"]} == passing


def test_a_hidden_second_hop_reads_like_no_second_hop(exact_world):
    world = exact_world
    query = {"metric": "count", "edge_type": "uses", "of": "src", "via": VIA, "group_by": {"node": "far"}}
    absent = _exact(world, world.analyst, **query)
    admin_absent = _exact(world, world.admin, **query)
    assert absent["no_via"] >= 1

    world.add_hidden_second_hop()

    assert _exact(world, world.analyst, **query) == absent
    hidden_for_admin = _exact(world, world.admin, **query)
    assert hidden_for_admin["no_via"] == admin_absent["no_via"] - 1


def test_a_withheld_second_hop_edge_or_far_node_drops_out(exact_world):
    world = exact_world
    queries = _via_queries(world)
    before = {p: [_exact(world, getattr(world, p), **q) for q in queries] for p in ("analyst", "admin")}

    world.add_withheld_second_hop()

    for persona in ("analyst", "admin"):
        assert [_exact(world, getattr(world, persona), **q) for q in queries] == before[persona]


def test_a_far_node_seen_only_through_an_edge_shows_no_hidden_value(exact_world):
    world = exact_world
    far = world.add_edge_only_far_node()
    query = {
        "metric": "count",
        "edge_type": "uses",
        "of": "src",
        "via": VIA,
        "filters": [{"attribute": "size", "on": "far", "op": "gte", "value": 100}],
    }

    analyst = _exact(world, world.analyst, **query)
    assert analyst["value"] == analyst["counted"] == 0
    assert analyst["no_value"] == 1
    grouped = _exact(
        world, world.analyst, metric="count", edge_type="uses", of="src", via=VIA, group_by={"node": "far"}
    )
    assert far in {g["group"] for g in grouped["groups"]}
    assert _exact(world, world.admin, **query)["value"] == 1


def test_an_outsider_reading_nothing_gets_zero_with_no_hint_of_hidden_rows(exact_world):
    world = exact_world
    from src.repositories import user_group_members_repo, user_groups_repo

    gid = user_groups_repo().get_by_name("exact-answer-readers")["id"]
    user_group_members_repo().remove_member("analyst1", gid)

    for query in EXACT_QUERIES:
        answer = _exact(world, world.analyst, **query)
        assert answer["counted"] == answer["conflicted"] == answer["unparsed"] == answer["no_value"] == 0
        assert answer["rows"] == [] and answer.get("groups", []) == []


def test_an_exact_answer_says_it_is_exact_over_the_caller_and_is_off_by_default(exact_world, monkeypatch):
    world = exact_world
    answer = _exact(world, world.analyst, metric="count", type="client")
    assert answer["exact_over"] == "caller_readable"
    assert "caller can read" in answer["scope_note"]

    from src.sharepoint_access import graph_aggregate

    monkeypatch.setattr(graph_aggregate, "enabled", lambda: False)
    resp = world.http.post(
        "/api/graph/aggregate", json={"metric": "count", "type": "client"}, headers=_bearer(world.analyst)
    )
    assert resp.status_code == 404


def test_past_the_concurrency_limit_the_answer_is_busy_with_no_number(exact_world, monkeypatch):
    world = exact_world
    from src.sharepoint_access import graph_aggregate

    monkeypatch.setattr(graph_aggregate, "max_concurrent", lambda: 1)
    with graph_aggregate._slot():
        resp = world.http.post(
            "/api/graph/aggregate", json={"metric": "count", "type": "client"}, headers=_bearer(world.analyst)
        )
    assert resp.status_code == 429
    assert resp.headers["Retry-After"]
    assert resp.json()["detail"]["reason"] == "graph_aggregate_busy"
    assert "value" not in resp.json()


@pytest.mark.parametrize("persona", ["analyst", "admin"])
def test_in_document_mode_an_exact_answer_equals_the_row_reads_past_files_the_reader_cannot_open(
    document_exact_world, persona
):
    world = document_exact_world
    world.add_hidden_rows()
    token = getattr(world, persona)
    for metric in ("count", "sum", "median"):
        _assert_exact_answer_equals_the_row_reads(world, token, metric)
    _assert_second_hop_equals_the_row_reads(world, token)


def test_in_document_mode_files_a_reader_cannot_open_change_nothing_including_limits(document_exact_world):
    _assert_hidden_rows_change_nothing(document_exact_world)


def test_in_document_mode_a_value_from_a_file_the_reader_cannot_open_never_shows(document_exact_world):
    world = document_exact_world
    before = _exact(world, world.analyst, metric="sum", type="client", attribute="revenue")
    world.add_hidden_rows()

    after = _exact(world, world.analyst, metric="sum", type="client", attribute="revenue")
    assert after == before
    admin = _exact(world, world.admin, metric="sum", type="client", attribute="revenue")
    assert admin["conflicted"] > before["conflicted"]
    grouped = _exact(world, world.analyst, metric="count", type="client", group_by={"attribute": "industry"})
    assert not {"only-hidden-here", "unverified-only"} & {g["group"] for g in grouped["groups"]}


def _write_exact_overlay(text: str) -> None:
    import os

    from app.instance_config import reset_cache

    (Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml").write_text(text)
    reset_cache()


def test_in_document_mode_an_exact_answer_refuses_under_all_evidence_or_with_its_switch_off(document_exact_world):
    world = document_exact_world
    query = {"metric": "count", "type": "client"}
    assert _exact(world, world.analyst, **query)["counted"] >= 1

    _write_exact_overlay(DOCUMENT_EXACT_OVERLAY.replace("graph:\n", "graph:\n  visibility_mode: all_evidence\n"))
    refused = world.http.post("/api/graph/aggregate", json=query, headers=_bearer(world.analyst))
    assert refused.status_code == 409
    assert refused.json()["detail"]["reason"] == "graph_aggregate_unavailable"
    assert "all_evidence" in refused.json()["detail"]["hint"] and "value" not in refused.json()

    _write_exact_overlay(
        DOCUMENT_EXACT_OVERLAY.replace("exact_answers_document_mode: true", "exact_answers_document_mode: false")
    )
    off = world.http.post("/api/graph/aggregate", json=query, headers=_bearer(world.analyst))
    assert off.status_code == 409 and "value" not in off.json()

    _write_exact_overlay(DOCUMENT_EXACT_OVERLAY)
    assert _exact(world, world.analyst, **query)["counted"] >= 1


def test_in_document_mode_a_read_that_runs_out_of_time_refuses_with_no_number(document_exact_world, monkeypatch):
    from src.repositories import graph_pg

    world = document_exact_world
    monkeypatch.setattr(graph_pg, "_STATEMENT_TIMEOUT_MS", 1)
    resp = world.http.post(
        "/api/graph/aggregate",
        json={"metric": "count", "edge_type": "uses", "of": "src", "via": VIA, "group_by": {"node": "far"}},
        headers=_bearer(world.analyst),
    )
    assert resp.status_code == 504
    assert resp.json()["detail"]["reason"] == "graph_aggregate_timeout"
    assert "value" not in resp.json() and "counted" not in resp.text


def _edge_subject(world, *, visible_to):
    return [
        {"id": world.tool, "type": "tool", "edge_type": "uses", "via_edge_type": "made_by", "visible_to": visible_to}
    ]


def test_the_edge_and_exact_answer_probes_accept_a_correctly_scoped_reader(exact_world):
    from leak_matrix import sweep_persona

    world = exact_world
    p = _persona("reader", world.analyst)
    findings = []
    sweep_persona(_Adapter(world.http), p, [], findings, fact_subjects=_edge_subject(world, visible_to=["reader"]))

    surfaces = {"POST /api/graph/edges", "POST /api/graph/aggregate"}
    assert not [f.line() for f in findings if f.surface in surfaces]
    assert surfaces <= set(p.probed)


def test_the_edge_and_exact_answer_probes_report_an_undeclared_reach(exact_world):
    from leak_matrix import LEAK, sweep_persona

    world = exact_world
    p = _persona("understated", world.analyst)
    findings = []
    sweep_persona(_Adapter(world.http), p, [], findings, fact_subjects=_edge_subject(world, visible_to=[]))

    leaking = {f.surface for f in findings if f.severity == LEAK}
    assert {"POST /api/graph/edges", "POST /api/graph/aggregate"} <= leaking


def test_the_edge_probe_reports_a_count_that_disagrees_with_the_row_read(exact_world, monkeypatch):
    from leak_matrix import DISAGREEMENT, sweep_persona

    from src.sharepoint_access import graph_aggregate

    world = exact_world
    real_read = graph_aggregate.read

    def overcounting(engine, scope, spec, *, edge_gate):
        answer = real_read(engine, scope, spec, edge_gate=edge_gate)
        if spec.edge_type:
            answer["rows"].append({"id": "e_not_in_the_row_read"})
        return answer

    monkeypatch.setattr(graph_aggregate, "read", overcounting)
    p = _persona("reader", world.analyst)
    findings = []
    sweep_persona(_Adapter(world.http), p, [], findings, fact_subjects=_edge_subject(world, visible_to=["reader"]))

    assert [f for f in findings if f.severity == DISAGREEMENT and f.surface == "POST /api/graph/aggregate"]


def test_all_evidence_mode_counts_what_the_row_read_lists(exact_world):
    import os

    from app.instance_config import reset_cache

    world = exact_world
    world.add_hidden_rows()
    overlay = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    overlay.write_text("graph:\n  enabled: true\n  exact_answers: true\n  visibility_mode: all_evidence\n")
    reset_cache()

    subjects = _node_rows(world, world.analyst, "client")
    answer = _exact(world, world.analyst, metric="count", type="client")
    assert {row["id"] for row in answer["rows"]} == subjects

    listed = {edge["id"] for edge in _edge_rows(world, world.analyst)}
    counted = _exact(world, world.analyst, metric="count", edge_type="uses", of="edge")
    assert {row["id"] for row in counted["rows"]} == listed


def test_an_exact_answer_follows_the_source_of_an_anchored_claim(anchored_matrix, monkeypatch):
    from src.sharepoint_access import graph_aggregate

    monkeypatch.setattr(graph_aggregate, "enabled", lambda: True)
    matrix = anchored_matrix
    request = {"metric": "count", "type": "artifact"}
    headers_for = {matrix["admin_token"]: True, matrix["analyst_token"]: False}
    for token, reaches in headers_for.items():
        answer = matrix["http"].post("/api/graph/aggregate", json=request, headers=_bearer(token)).json()
        search = (
            matrix["http"]
            .post("/api/graph/search", json={"type": "artifact", "limit": 100}, headers=_bearer(token))
            .json()
        )
        rows = {row["id"] for row in answer["rows"]}
        assert rows == {subject["id"] for subject in search["subjects"]}
        assert (matrix["subject_id"] in rows) is reaches


OPEN_QUOTE = "ANCHOROPEN board pack revenue line"
CLOSED_QUOTE = "ANCHORCLOSED board pack margin line"
LONE_QUOTE = "ANCHORLONE board pack with no relationships"
CLOSED_MARKERS = ("anchorclosed", "closed board pack", "doc-closed-client", "docclosed")


def _sql(statement: str, **params) -> None:
    import sqlalchemy as sa

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text(statement), params)


def _seed_one_permission_set(user_id: str, email: str) -> None:
    from app.auth import sso_presets

    fresh = "now() - interval '1 hour'"
    _sql(
        "INSERT INTO sp_drives (connection_id, drive_id, site_id, web_url, delta_status, delta_synced_at) "
        f"VALUES ('conn1', 'd1', 'host,site,web', 'https://x', 'ok', {fresh})"
    )
    for set_id, oid in ((1, "oid-reader"), (2, "oid-someone-else")):
        _sql(
            "INSERT INTO sp_acl_sets (id, connection_id, drive_id, root_item_id, version, principals_hash, status, "
            f"fetched_at) OVERRIDING SYSTEM VALUE VALUES (:id, 'conn1', 'd1', :root, 1, 'h', 'ok', {fresh})",
            id=set_id,
            root=f"root-{set_id}",
        )
        _sql(
            "INSERT INTO sp_acl_set_principals (acl_set_id, version, principal_kind, principal_ref) "
            "VALUES (:id, 1, 'entra_user', :oid)",
            id=set_id,
            oid=oid,
        )
    _sql(
        "INSERT INTO user_external_identities (user_id, provider_type, subject, tenant_id, email_at_link) "
        "VALUES (:u, :pt, 'oid-reader', 'tenant-1', :e)",
        u=user_id,
        pt=sso_presets.provider_type_of(sso_presets.ENTRA),
        e=email,
    )
    _sql(
        "INSERT INTO sp_membership_snapshots (user_id, tenant_id, object_id, generation, completed_at, "
        f"account_enabled, user_type) VALUES (:u, 'tenant-1', 'oid-reader', 1, {fresh}, TRUE, 'Member')",
        u=user_id,
    )
    _sql(
        "INSERT INTO sp_membership_snapshot_members (user_id, generation, principal_kind, principal_ref) "
        "VALUES (:u, 1, 'entra_user', 'oid-reader')",
        u=user_id,
    )


def _bind(file_id: str, corpus_id: str, set_id: int) -> None:
    _sql("UPDATE corpus_files SET sp_origin = 'sharepoint' WHERE id = :f", f=file_id)
    _sql(
        "INSERT INTO sp_file_bindings (corpus_file_id, corpus_id, connection_id, site_id, drive_id, item_id, "
        "acl_set_id, binding_state, binding_version, bound_at) "
        "VALUES (:f, :c, 'conn1', 'host,site,web', 'd1', :f, :s, 'verified', 1, now())",
        f=file_id,
        c=corpus_id,
        s=set_id,
    )


def _write_overlay(document_mode_anchors: bool) -> None:
    import os

    from app.instance_config import reset_cache

    overlay = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    overlay.write_text(
        "graph:\n  enabled: true\n  source_anchors: true\n"
        f"  source_anchors_document_mode: {'true' if document_mode_anchors else 'false'}\n"
        "artifacts:\n  enabled: true\nsharepoint:\n  read_model: document\n"
    )
    reset_cache()


@pytest.fixture
def document_anchors(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    import os

    from app.instance_config import reset_cache
    from app.resource_types import ResourceType
    from src.repositories import (
        artifacts_repo,
        corpus_files_repo,
        file_corpora_repo,
        graph_repo,
        resource_grants_repo,
        source_anchors_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from src.sharepoint_access import readability_cache
    from tests.artifacts.fakes import FakeObjectStore

    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: FakeObjectStore())
    state = Path(os.environ["DATA_DIR"]) / "state"
    state.mkdir(parents=True, exist_ok=True)
    overlay = state / "instance.yaml"
    original = overlay.read_text() if overlay.exists() else None
    _write_overlay(True)

    corpus_id = file_corpora_repo().create(name="Doc Col", slug="doc-col", description=None, created_by="admin1")
    files = corpus_files_repo()
    open_file = files.add(
        corpus_id=corpus_id, filename="docopen.md", sha256="sha-open", file_type="md", size_bytes=1, storage_path=None
    )
    closed_file = files.add(
        corpus_id=corpus_id,
        filename="docclosed.md",
        sha256="sha-closed",
        file_type="md",
        size_bytes=1,
        storage_path=None,
    )
    _seed_one_permission_set("analyst1", "analyst@test.com")
    _bind(open_file, corpus_id, 1)
    _bind(closed_file, corpus_id, 2)
    group_id = user_groups_repo().ensure(name="doc-col-readers", created_by="test")["id"]
    user_group_members_repo().add_member("analyst1", group_id, source="admin")
    resource_grants_repo().ensure_grant(group_id, ResourceType.COLLECTION.value, corpus_id, assigned_by="admin1")

    repo = graph_repo()
    open_client = repo.create_node(type="client", natural_key="doc-open-client", corpus_id=corpus_id)
    closed_client = repo.create_node(type="client", natural_key="doc-closed-client", corpus_id=corpus_id)
    repo.add_claim(
        fact_id=open_client, corpus_file_id=open_file, corpus_id=corpus_id, file_sha256="sha-open", quote="DOCOPEN line"
    )
    repo.add_claim(
        fact_id=closed_client,
        corpus_file_id=closed_file,
        corpus_id=corpus_id,
        file_sha256="sha-closed",
        quote="DOCCLOSED line",
    )

    for node_key, file_id in (("doc-open-client", open_file), ("doc-closed-client", closed_file)):
        repo.add_alias_source(type="client", natural_key=node_key, corpus_id=corpus_id, corpus_file_id=file_id)

    anchors = source_anchors_repo()
    artifacts = {}
    for key, title, quote in (
        ("open", "Open board pack", OPEN_QUOTE),
        ("closed", "Closed board pack", CLOSED_QUOTE),
        ("lone", "Lone board pack", LONE_QUOTE),
    ):
        created = artifacts_repo().create(
            owner_user_id="admin1", title=title, visibility="private", instance_audience="everyone", reader_menu=False
        )
        artifact_id = created if isinstance(created, str) else created["id"]
        anchor = anchors.ensure_source_anchor(kind="artifact", source_id=artifact_id, name=title, source_hash=key)
        subject = anchors.ensure_source_node(
            kind="artifact", source_id=artifact_id, name=title, corpus_file_id=anchor["corpus_file_id"]
        )
        repo.add_claim(
            fact_id=subject,
            corpus_file_id=anchor["corpus_file_id"],
            corpus_id=anchor["corpus_id"],
            file_sha256=key,
            quote=quote,
        )
        edge = None if key == "lone" else repo.create_edge(src=subject, type="uses", dst=open_client)
        if edge:
            repo.add_claim(
                edge_id=edge,
                corpus_file_id=anchor["corpus_file_id"],
                corpus_id=anchor["corpus_id"],
                file_sha256=key,
                quote=f"{title} uses the open client",
            )
        artifacts[key] = SimpleNamespace(id=artifact_id, subject=subject, edge=edge)
    for key in ("open", "lone"):
        _share_artifact(artifacts[key].id, {"analyst1": "read"})
    readability_cache.invalidate()
    yield SimpleNamespace(
        client=_Adapter(seeded_app_both["client"]),
        http=seeded_app_both["client"],
        admin=seeded_app_both["admin_token"],
        analyst=seeded_app_both["analyst_token"],
        corpus_id=corpus_id,
        artifacts=artifacts,
        open_client=open_client,
        closed_client=closed_client,
    )
    readability_cache.invalidate()
    if original is None:
        overlay.unlink()
    else:
        overlay.write_text(original)
    reset_cache()


def _reads(w, token):
    def call(method, path, body=None):
        resp = w.http.request(method, path, json=body, headers=_bearer(token))
        return resp.status_code, resp.text.lower()

    a = w.artifacts
    return {
        "search": call("POST", "/api/graph/search", {"limit": 100, "include_claims": 3}),
        "search_artifact": call("POST", "/api/graph/search", {"type": "artifact", "limit": 100, "include_claims": 3}),
        "search_closed_name": call("POST", "/api/graph/search", {"q": "closed board pack"}),
        "edges_uses": call("POST", "/api/graph/edges", {"edge_type": "uses", "include_claims": 3}),
        "edges_uses_pinned": call("POST", "/api/graph/edges", {"edge_type": "uses", "dst_id": w.open_client}),
        "neighbors": call("POST", "/api/graph/neighbors", {"subject_id": w.open_client, "include_claims": 3}),
        "type_map": call("GET", "/api/graph/type-map"),
        "facets": call("GET", "/api/graph/facets?types=artifact,client"),
        "open_claims": call("GET", f"/api/graph/{a['open'].subject}/claims"),
        "closed_claims": call("GET", f"/api/graph/{a['closed'].subject}/claims"),
        "closed_edge_claims": call("GET", f"/api/graph/{a['closed'].edge}/claims"),
        "closed_client_claims": call("GET", f"/api/graph/{w.closed_client}/claims"),
    }


def test_a_one_set_reader_in_document_mode_sees_no_anchored_claim_name_or_count_they_are_refused(document_anchors):
    import json

    from src.sharepoint_access.readability_cache import readable_sets_for

    w = document_anchors
    assert readable_sets_for("analyst1").set_ids == (1,)
    closed = w.artifacts["closed"]
    assert w.http.get(f"/api/artifacts/{closed.id}", headers=_bearer(w.analyst)).status_code in (403, 404)

    reads = _reads(w, w.analyst)

    leaks = {
        name: m for name, (_, text) in reads.items() for m in CLOSED_MARKERS + (closed.subject.lower(),) if m in text
    }
    assert not leaks, leaks
    for name in ("closed_claims", "closed_edge_claims", "closed_client_claims"):
        assert reads[name][0] == 404, (name, reads[name])
    assert reads["open_claims"][0] == 200 and OPEN_QUOTE.lower() in reads["open_claims"][1]
    assert "open board pack" in reads["search_artifact"][1]
    assert w.artifacts["open"].subject.lower() in reads["edges_uses"][1]
    type_map = json.loads(reads["type_map"][1])
    assert {t["type"]: t["count"] for t in type_map["edge_types"]}.get("uses") == 1
    assert {t["type"]: t["count"] for t in type_map["types"]}.get("artifact") == 2
    assert "lone board pack" in reads["search_artifact"][1]

    admin = _reads(w, w.admin)
    assert admin["closed_claims"][0] == 200 and CLOSED_QUOTE.lower() in admin["closed_claims"][1]
    assert {t["type"]: t["count"] for t in json.loads(admin["type_map"][1])["edge_types"]}.get("uses") == 2


def test_document_mode_source_parity_holds_for_a_real_non_admin_before_and_after_an_unshare(document_anchors):
    from leak_matrix import LEAK, WRONGLY_DENIED, sweep_persona

    w = document_anchors
    a = w.artifacts

    def sweep(open_visible):
        findings: list = []
        subjects = [
            {
                "id": a["open"].subject,
                "visible_to": ["analyst"] if open_visible else [],
                "source": {"kind": "artifact", "id": a["open"].id},
            },
            {"id": a["closed"].subject, "visible_to": [], "source": {"kind": "artifact", "id": a["closed"].id}},
            {"id": w.closed_client, "name": "doc-closed-client", "type": "client", "visible_to": []},
            {"id": w.open_client, "name": "doc-open-client", "type": "client", "visible_to": ["analyst"]},
        ]
        persona = _persona("analyst", w.analyst, expect_collections=[w.corpus_id])
        sweep_persona(w.client, persona, [], findings, fact_subjects=subjects)
        return persona, [f.line() for f in findings if f.severity in (LEAK, WRONGLY_DENIED)]

    persona, bad = sweep(True)
    assert bad == []
    assert "source parity (source vs GET /api/graph/{id}/claims)" in persona.probed

    _share_artifact(a["open"].id, {})
    _, bad = sweep(False)
    assert bad == []
    assert w.http.get(f"/api/graph/{a['open'].subject}/claims", headers=_bearer(w.analyst)).status_code == 404


def test_document_mode_hides_anchors_from_everyone_until_its_switch_is_on(document_anchors):
    w = document_anchors
    _write_overlay(False)
    for token in (w.analyst, w.admin):
        status = w.http.get(f"/api/graph/{w.artifacts['open'].subject}/claims", headers=_bearer(token)).status_code
        assert status == 404
    overview = w.http.get("/api/admin/server-config/overview", headers=_bearer(w.admin)).json()
    assert "source_anchors_document_mode" in {item["id"] for item in overview["attention"]}

    _write_overlay(True)
    overview = w.http.get("/api/admin/server-config/overview", headers=_bearer(w.admin)).json()
    assert "source_anchors_document_mode" not in {item["id"] for item in overview["attention"]}
