from __future__ import annotations

import sys
from pathlib import Path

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
    overlay.write_text("graph:\n  enabled: true\n  source_anchors: true\nsharepoint:\n  read_model: document\n")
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
    from src.db_pg import get_engine

    import sqlalchemy as sa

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
    from src.db_pg import get_engine

    import sqlalchemy as sa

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
        "corporate_memory_v2:\n  enabled: true\nartifacts:\n  enabled: true\n"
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
        rows = conn.execute(
            sa.text("SELECT result FROM audit_log WHERE action = 'graph.records.remove'")
        ).scalars().all()
    assert "error.switch_on" in rows and "error.agent_credential" in rows
    assert None in rows
