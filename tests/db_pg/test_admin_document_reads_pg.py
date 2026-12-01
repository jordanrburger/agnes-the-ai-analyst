from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.sharepoint_access.scope import ReadScope, read_scope_for_request, read_scope_for_user
from tests.db_pg import test_source_anchors_pg as anchor_tests
from tests.db_pg.test_record_route_pg import _node, _sweep, _table
from tests.db_pg.test_record_skills_memory_pg import ON, _grant_plugin, _plugin
from tests.db_pg.test_source_anchors_pg import OWNER, _document_collection, _engine, _evidence, _write_config

pytestmark = pytest.mark.pg_only

repo = anchor_tests.repo

ADMIN = "admin1"
LIBRARY_PAGE_API = "/api/library/page"
ALL_EVIDENCE = "  visibility_mode: all_evidence\n"


def _admin(**extra) -> dict:
    return {"id": ADMIN, "email": "admin@test.com", "is_admin": True, **extra}


def _skill_anchor(node: str) -> dict:
    with _engine().connect() as conn:
        row = conn.execute(
            sa.text("SELECT corpus_file_id, corpus_id, file_sha256 FROM claims WHERE fact_id = :node"), {"node": node}
        ).one()
    return {"corpus_file_id": row[0], "corpus_id": row[1], "file_sha256": row[2]}


def _graph_with_a_refusing_kind() -> dict:
    from src.repositories import graph_repo

    _write_config(True, extra=ON)
    _table("gold_orders")
    _sweep()
    source = _plugin()
    _sweep()
    skill_node = _node("skill", source)
    assert skill_node
    repo = graph_repo()
    corpus_id, file_id = _document_collection(ADMIN)
    document_only = repo.create_node(type="client", natural_key="client:northwind", corpus_id=corpus_id)
    mixed = repo.create_node(type="client", natural_key="client:contoso", corpus_id=corpus_id)
    for node in (document_only, mixed):
        repo.add_claim(fact_id=node, corpus_file_id=file_id, corpus_id=corpus_id, file_sha256="doc-sha", quote="doc")
    repo.add_claim(fact_id=mixed, quote="named by a skill", **_skill_anchor(skill_node))
    return {
        "repo": repo,
        "corpus_id": corpus_id,
        "document_only": document_only,
        "mixed": mixed,
        "skill_node": skill_node,
    }


def _library_page(client, token: str, monkeypatch) -> tuple[str, dict]:
    from src.repositories.graph_pg import GraphPgRepository

    calls = {"approx": 0, "exact": 0}
    approx = GraphPgRepository.approximate_counts_for_collections
    exact = GraphPgRepository.count_visible_nodes_for_collections

    def _approx(self, corpus_ids):
        calls["approx"] += 1
        return approx(self, corpus_ids)

    def _exact(self, scope, corpus_ids):
        calls["exact"] += 1
        return exact(self, scope, corpus_ids)

    monkeypatch.setattr(GraphPgRepository, "approximate_counts_for_collections", _approx)
    monkeypatch.setattr(GraphPgRepository, "count_visible_nodes_for_collections", _exact)
    response = client.get(LIBRARY_PAGE_API, headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200, response.text
    assert "anchor_" not in response.text
    return response.text, calls


def test_library_counts_stay_on_the_rollup_when_a_kind_refuses(seeded_app_both, state_backend, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    graph = _graph_with_a_refusing_kind()

    scope = read_scope_for_user(_admin())
    assert scope.reads_all_collections is True
    assert scope.unrestricted is False
    exact = graph["repo"].count_visible_nodes_for_collections(scope, [graph["corpus_id"]])
    assert exact == {graph["corpus_id"]: 2}

    page, calls = _library_page(seeded_app_both["client"], seeded_app_both["admin_token"], monkeypatch)
    assert "2 facts" in page
    assert calls == {"approx": 1, "exact": 0}


def test_under_all_evidence_a_library_count_leaves_out_a_subject_a_refusing_kind_hides(
    seeded_app_both, state_backend, monkeypatch
):
    if state_backend != "pg":
        pytest.skip("PG-only")
    _graph_with_a_refusing_kind()
    _write_config(True, extra=ALL_EVIDENCE + ON)

    page, calls = _library_page(seeded_app_both["client"], seeded_app_both["admin_token"], monkeypatch)
    assert "1 fact" in page and "2 facts" not in page
    assert calls == {"approx": 0, "exact": 1}


def test_a_narrowed_or_ordinary_admin_keeps_the_checked_counts(seeded_app_both, state_backend, super_admin_on):
    if state_backend != "pg":
        pytest.skip("PG-only")
    _graph_with_a_refusing_kind()

    assert read_scope_for_user(_admin()).document_evidence_open is True
    assert read_scope_for_request(_admin(credential_surface="stack")).document_evidence_open is False

    super_admin_on(["someone-else@test.com"])
    assert read_scope_for_user(_admin()).document_evidence_open is False


def _corrected(repo, kind: str, subject_id: str, verdict: str) -> None:
    repo.upsert_correction(
        subject_kind=kind, subject_id=subject_id, natural_keys=None, verdict=verdict, reason="t", decided_by="t"
    )


def _doc_claim(repo, graph: dict, **subject) -> None:
    repo.add_claim(
        corpus_file_id=graph["file_id"],
        corpus_id=graph["corpus_id"],
        file_sha256="doc-sha",
        quote=str(subject),
        **subject,
    )


def _anchor_claim(repo, evidence: dict, **subject) -> None:
    repo.add_claim(
        corpus_file_id=evidence["corpus_file_id"],
        corpus_id=evidence["corpus_id"],
        file_sha256=evidence["sha256"],
        quote=f"{evidence['node']} {subject}",
        **subject,
    )


@pytest.fixture
def split_graph(repo):
    _write_config(True, extra=ON)
    _plugin("tools", skill="secret-skill")
    _plugin("other", skill="revealed-skill")
    _plugin("granted", skill="granted-skill")
    _grant_plugin(ADMIN, "granted")
    refused = _evidence(repo, "skill", "curated/mk/tools/skill/secret-skill", name="secret-skill", quote="secret-skill")
    revealed = _evidence(
        repo, "skill", "curated/mk/other/skill/revealed-skill", name="revealed-skill", quote="revealed-skill"
    )
    granted = _evidence(
        repo, "skill", "curated/mk/granted/skill/granted-skill", name="granted-skill", quote="granted-skill"
    )
    table = _evidence(repo, "table", "gold_orders")
    corpus_id, file_id = _document_collection(ADMIN)
    graph = {
        "corpus_id": corpus_id,
        "file_id": file_id,
        "refused": refused,
        "revealed": revealed,
        "granted": granted,
        "table": table,
    }
    nodes = {
        name: repo.create_node(type="client", natural_key=f"client:{name}", corpus_id=corpus_id)
        for name in ("document_only", "mixed", "endpoint_only", "withheld")
    }
    _doc_claim(repo, graph, fact_id=nodes["document_only"])
    _doc_claim(repo, graph, fact_id=nodes["mixed"])
    _anchor_claim(repo, refused, fact_id=nodes["mixed"])
    _anchor_claim(repo, refused, fact_id=nodes["endpoint_only"])
    _doc_claim(repo, graph, fact_id=nodes["withheld"])
    _corrected(repo, "fact", nodes["withheld"], "wrong")
    _corrected(repo, "fact", revealed["node"], "revealed")

    edges = {
        "document": repo.create_edge(src=nodes["document_only"], type="uses", dst=nodes["endpoint_only"]),
        "mixed": repo.create_edge(src=nodes["document_only"], type="partner", dst=nodes["mixed"]),
        "refused": repo.create_edge(src=refused["node"], type="mentions", dst=nodes["document_only"]),
        "revealed": repo.create_edge(src=revealed["node"], type="mentions", dst=nodes["mixed"]),
        "granted": repo.create_edge(src=granted["node"], type="mentions", dst=nodes["document_only"]),
        "table": repo.create_edge(src=table["node"], type="feeds", dst=nodes["document_only"]),
        "withheld": repo.create_edge(src=nodes["document_only"], type="sold_to", dst=nodes["mixed"]),
    }
    _doc_claim(repo, graph, edge_id=edges["document"])
    _doc_claim(repo, graph, edge_id=edges["mixed"])
    _anchor_claim(repo, refused, edge_id=edges["mixed"])
    _anchor_claim(repo, refused, edge_id=edges["refused"])
    _anchor_claim(repo, revealed, edge_id=edges["revealed"])
    _anchor_claim(repo, granted, edge_id=edges["granted"])
    _doc_claim(repo, graph, edge_id=edges["withheld"])
    _corrected(repo, "edge", edges["revealed"], "revealed")
    _corrected(repo, "edge", edges["withheld"], "wrong")
    return {**graph, "nodes": nodes, "edges": edges}


def _visible_rows(repo, scope, cte, select: str, **params) -> list[tuple]:
    with _engine().connect() as conn:
        return sorted(tuple(row) for row in conn.execute(sa.text(f"WITH {cte} {select}"), {**cte.params, **params}))


def _node_rows(repo, scope, corpus_id: str | None = None) -> list[tuple]:
    if corpus_id is None:
        cte = repo._visible_nodes_for_corpus_cte(scope, all_collections=True)
        return _visible_rows(repo, scope, cte, "SELECT subject_id, is_revealed FROM visible")
    cte = repo._visible_nodes_for_corpus_cte(scope)
    return _visible_rows(repo, scope, cte, "SELECT subject_id, is_revealed FROM visible", corpus_id=corpus_id)


def _edge_rows(repo, scope, corpus_id: str | None = None) -> list[tuple]:
    if corpus_id is None:
        cte = repo._visible_edges_for_corpus_cte(scope, all_collections=True)
        return _visible_rows(repo, scope, cte, "SELECT subject_id FROM edge_visible")
    cte = repo._visible_edges_for_corpus_cte(scope)
    return _visible_rows(repo, scope, cte, "SELECT subject_id FROM edge_visible", corpus_id=corpus_id)


def _pinned_edge_rows(repo, scope, edge_type: str) -> list[tuple]:
    from src.sharepoint_access.scope import Sql

    pin = Sql("SELECT e.id FROM edges e WHERE e.type = :pin_type", {"pin_type": edge_type})
    cte = repo._visible_edges_for_corpus_cte(scope, all_collections=True, materialized=True, pin=pin)
    return _visible_rows(repo, scope, cte, "SELECT subject_id FROM edge_visible")


def _both_ways(monkeypatch, read):
    split = read(read_scope_for_user(_admin()))
    with monkeypatch.context() as patched:
        patched.setattr(ReadScope, "partly_open", property(lambda self: False))
        checked = read(read_scope_for_user(_admin()))
    return split, checked


def test_the_split_sees_exactly_what_the_checked_path_sees(repo, split_graph, monkeypatch):
    graph = split_graph
    nodes, edges = graph["nodes"], graph["edges"]
    scope = read_scope_for_user(_admin())
    assert scope.partly_open is True
    assert scope.anchors.reads.all_collections == {"anchor_table"}

    expected_nodes = {
        nodes["document_only"],
        nodes["mixed"],
        nodes["endpoint_only"],
        graph["revealed"]["node"],
        graph["granted"]["node"],
        graph["table"]["node"],
    }
    split_nodes = _node_rows(repo, scope)
    assert {row[0] for row in split_nodes} == expected_nodes
    assert len(split_nodes) == len(expected_nodes)
    assert {row[0] for row in split_nodes if row[1]} == {graph["revealed"]["node"]}

    expected_edges = {edges["document"], edges["mixed"], edges["revealed"], edges["granted"]}
    split_edges = _edge_rows(repo, scope)
    assert {row[0] for row in split_edges} == expected_edges
    assert len(split_edges) == len(expected_edges)

    for corpus_id in (None, graph["corpus_id"], "anchor_skill", "anchor_table"):
        for read in (_node_rows, _edge_rows):
            split, checked = _both_ways(monkeypatch, lambda s, read=read, c=corpus_id: read(repo, s, c))
            assert split == checked, (read.__name__, corpus_id)

    for edge_type in ("mentions", "partner", "uses"):
        split, checked = _both_ways(monkeypatch, lambda s, t=edge_type: _pinned_edge_rows(repo, s, t))
        assert split == checked, edge_type
    assert {row[0] for row in _pinned_edge_rows(repo, scope, "mentions")} == {edges["revealed"], edges["granted"]}

    assert graph["refused"]["node"] not in {row[0] for row in _node_rows(repo, scope, "anchor_skill")}
    assert edges["refused"] not in {row[0] for row in _edge_rows(repo, scope, "anchor_skill")}


def test_the_split_agrees_while_the_rollups_are_empty(repo, split_graph, monkeypatch):
    with _engine().begin() as conn:
        conn.execute(sa.text("DELETE FROM graph_collection_stats"))
    for corpus_id in (None, split_graph["corpus_id"], "anchor_skill"):
        for read in (_node_rows, _edge_rows):
            split, checked = _both_ways(monkeypatch, lambda s, read=read, c=corpus_id: read(repo, s, c))
            assert split == checked


def test_type_maps_facets_and_summaries_show_nothing_of_the_refusing_kind(repo, split_graph, monkeypatch):
    graph = split_graph
    scope = read_scope_for_user(_admin())

    for read in (
        lambda s: repo.count_visible_nodes_by_type(s),
        lambda s: repo.count_visible_edges_by_type(s),
        lambda s: repo.facet_values(s, types=["client", "skill"]),
    ):
        split, checked = _both_ways(monkeypatch, read)
        assert split == checked

    assert repo.count_visible_nodes_by_type(scope)["skill"] == 2
    assert repo.count_visible_edges_by_type(scope)["mentions"] == 2
    facets = str(repo.facet_values(scope, types=["client", "skill"]))
    assert "secret-skill" not in facets
    assert "granted-skill" in facets

    assert scope.rollups_answer_for(graph["corpus_id"]) is True
    assert scope.rollups_answer_for("anchor_table") is True
    assert scope.rollups_answer_for("anchor_skill") is False
    summary = repo.collection_graph_summary(scope, graph["corpus_id"], limit=20)
    assert summary["type_counts"] == {"client": 3}
    assert "secret-skill" not in str(summary)

    anchored = repo.collection_graph_summary(scope, "anchor_skill", limit=20)
    assert "secret-skill" not in str(anchored)
    assert anchored["type_counts"].get("skill", 0) == 2


def test_an_admin_keeps_every_audience_variant_while_a_kind_refuses(repo, split_graph):
    graph = split_graph
    node = repo.create_node(type="client", natural_key="client:tiered", corpus_id=graph["corpus_id"])
    for audience in ("partners", "staff"):
        repo.add_claim(
            fact_id=node,
            corpus_file_id=graph["file_id"],
            corpus_id=graph["corpus_id"],
            file_sha256="doc-sha",
            quote=f"for {audience}",
            audience=audience,
        )
    scope = read_scope_for_user(_admin())
    assert scope.unrestricted is False
    assert len(repo.claims(scope, node)["claims"]) == 2


def test_a_narrowed_or_ordinary_admin_gains_no_reach_from_the_split(repo, split_graph, super_admin_on):
    graph = split_graph
    other_id, other_file = _document_collection(OWNER)
    other = repo.create_node(type="client", natural_key="client:private", corpus_id=other_id)
    repo.add_claim(fact_id=other, corpus_file_id=other_file, corpus_id=other_id, file_sha256="doc-sha", quote="private")

    def checks(scope) -> None:
        assert scope.reads_all_collections is False
        assert scope.partly_open is False
        assert scope.rollups_answer_for(other_id) is False
        assert other not in {row[0] for row in _node_rows(repo, scope)}
        assert graph["refused"]["node"] not in {row[0] for row in _node_rows(repo, scope)}
        assert "secret-skill" not in str(repo.facet_values(scope, types=["client", "skill"]))
        assert (
            "skill" not in repo.count_visible_nodes_by_type(scope)
            or repo.count_visible_nodes_by_type(scope)["skill"] <= 2
        )

    checks(read_scope_for_request(_admin(credential_surface="stack")))
    super_admin_on(["someone-else@test.com"])
    checks(read_scope_for_user(_admin()))


def test_access_grant_picker_and_overview_exclude_managed_files_even_for_bound_admin(seeded_app_both):
    from datetime import timedelta

    from src import repositories
    from tests.db_pg.test_exhaustive_snapshot_pg import _add, _collection

    client = seeded_app_both["client"]
    headers = {"Authorization": f"Bearer {seeded_app_both['admin_token']}"}
    ordinary = _collection(repositories, "ordinary-document-grant", owner=ADMIN)
    managed = _collection(repositories, "managed-document-grant", owner=ADMIN)
    connection_id = "managed-grant-test"
    repositories.source_connections_repo().create(id=connection_id, name=connection_id, source_type="test", config={})
    access = repositories.document_reader_access_repo()
    assert access.reserve_collection(connection_id, managed)
    ordinary_id, _ = _add(repositories, ordinary, "report-z-ordinary")
    managed_id, blob = _add(repositories, managed, "report-a-managed")
    group = repositories.user_groups_repo().create("Document grant targets")
    grants = repositories.resource_grants_repo()
    grants.create(group["id"], "corpus_file", ordinary_id)
    grants.create(group["id"], "corpus_file", managed_id)

    catalog = f"/api/collections/{managed}/files"
    picker = "/api/admin/access/resources/corpus_file/search"

    def check_grant_views():
        results = client.get(picker, params={"q": "report", "limit": 1}, headers=headers)
        assert results.status_code == 200, results.text
        assert [row["resource_id"] for row in results.json()] == [ordinary_id]
        overview = client.get("/api/admin/access-overview", headers=headers)
        assert overview.status_code == 200, overview.text
        payload = overview.json()
        projections = {row["type_key"]: row["blocks"] for row in payload["resources"]}
        file_blocks = {block["id"]: block["items"] for block in projections["corpus_file"]}
        assert [(item["resource_id"], item["name"]) for item in file_blocks[ordinary]] == [
            (ordinary_id, "report-z-ordinary.md")
        ]
        assert managed not in file_blocks
        collections = {item["resource_id"]: item for block in projections["collection"] for item in block["items"]}
        assert collections[ordinary]["file_count"] == 1 and collections[managed]["file_count"] == 0
        assert {grant["resource_id"] for grant in payload["grants"] if grant["group_id"] == group["id"]} == {
            ordinary_id,
            managed_id,
        }
        assert "report-a-managed.md" not in overview.text

    checked = client.get(catalog, headers=headers)
    assert checked.status_code == 200 and checked.json()["files"] == []
    check_grant_views()
    assert access.bind(connection_id, ADMIN, managed, "admin-reader")
    refresh = access.begin_refresh(connection_id, ADMIN, "admin-reader")
    assert access.publish(
        refresh, {managed_id: blob.sha256}, None, verified_at=refresh.started_at, lifetime=timedelta(minutes=5)
    )
    authorized = client.get(catalog, headers=headers)
    assert authorized.status_code == 200, authorized.text
    assert [row["file_id"] for row in authorized.json()["files"]] == [managed_id]
    check_grant_views()
