from __future__ import annotations

import dataclasses

import pytest
import sqlalchemy as sa

from tests.db_pg.test_graph_audience import pg_env  # noqa: F401
from tests.db_pg.test_sharepoint_predicate_pg import KNOWN_READABLE, _reader, store  # noqa: F401

pytestmark = pytest.mark.pg_only

READERS = [
    ("u_direct", KNOWN_READABLE),
    ("u_member", KNOWN_READABLE),
    ("u_member", KNOWN_READABLE - {"col_b"}),
    ("u_guest", KNOWN_READABLE),
    ("u_none", KNOWN_READABLE),
]


def _graph() -> dict[str, str]:
    from src.repositories import graph_repo

    repo = graph_repo()
    corpus = {"f_group": "col_b", "f_upload": "col_up"}
    n = {
        name: repo.create_node(type=kind)
        for name, kind in [
            ("a", "client"),
            ("b", "client"),
            ("c", "industry"),
            ("d", "client"),
            ("e", "doc_type"),
            ("withheld", "client"),
            ("revealed", "client"),
            ("endpoint_only", "client"),
            ("audience", "client"),
        ]
    }

    def claim(file_id: str, *, audience: str | None = None, **subject: str) -> None:
        repo.add_claim(
            corpus_file_id=file_id,
            corpus_id=corpus.get(file_id, "col_a"),
            file_sha256="s",
            quote=f"{file_id} {subject} {audience}",
            audience=audience,
            **subject,
        )

    for name, files in [
        ("a", ["f_direct", "f_tenant"]),
        ("b", ["f_group"]),
        ("c", ["f_upload"]),
        ("d", ["f_site_group", "f_direct"]),
        ("e", ["f_unverified"]),
        ("withheld", ["f_direct"]),
        ("revealed", ["f_group"]),
        ("endpoint_only", ["f_unverified"]),
    ]:
        for file_id in files:
            claim(file_id, fact_id=n[name])
    claim("f_direct", fact_id=n["audience"], audience="board")
    e = {}
    for name, src, dst, files in [
        ("direct", "a", "b", ["f_direct"]),
        ("group", "b", "c", ["f_group"]),
        ("upload", "c", "d", ["f_upload"]),
        ("unverified", "d", "e", ["f_unverified"]),
        ("withheld", "a", "d", ["f_direct"]),
        ("into_withheld", "a", "withheld", ["f_direct"]),
        ("revealed", "d", "a", ["f_group"]),
        ("revealed_unreadable", "e", "a", ["f_unverified"]),
        ("to_endpoint", "endpoint_only", "a", ["f_direct"]),
    ]:
        e[name] = repo.create_edge(src=n[src], type=f"t_{name}", dst=n[dst])
        for file_id in files:
            claim(file_id, edge_id=e[name])
    for kind, subject, verdict in [
        ("edge", e["withheld"], "wrong"),
        ("fact", n["withheld"], "restricted"),
        ("edge", e["revealed"], "revealed"),
        ("edge", e["revealed_unreadable"], "revealed"),
        ("fact", n["revealed"], "revealed"),
    ]:
        repo.upsert_correction(
            subject_kind=kind, subject_id=subject, natural_keys=None, verdict=verdict, reason="t", decided_by="t"
        )
    for name, node in n.items():
        repo.add_alias(fact_id=node, type="client", natural_key=f"{name}-alias", corpus_id="col_a")
    return {**{f"n_{k}": v for k, v in n.items()}, **{f"e_{k}": v for k, v in e.items()}}


def _ids(scope, cte, select) -> set:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return {tuple(r) for r in conn.execute(sa.text(f"WITH {cte} {select}"), cte.params)}


@pytest.mark.parametrize("rollups", [True, False], ids=["rollups", "no_rollups"])
def test_set_based_reads_admit_exactly_what_the_checked_gate_admits(store, monkeypatch, rollups):  # noqa: F811
    from src.repositories import graph_repo
    from src.sharepoint_access.scope import ReadScope

    graph = _graph()
    repo = graph_repo()
    if rollups:
        repo.rebuild_collection_stats()
    seen: dict[tuple[str, int], set] = {}
    for index, (user_id, known) in enumerate(READERS):
        scope = dataclasses.replace(_reader(user_id, "document", monkeypatch), known_readable=known)
        assert scope.counts_set_based
        old_edges = _ids(
            scope,
            repo._visible_edges_for_corpus_cte(scope, all_collections=True),
            "SELECT subject_id FROM edge_visible",
        )
        new_edges = _ids(scope, scope.visible_edges_cte(), "SELECT subject_id FROM edge_visible")
        assert new_edges == old_edges
        select = "SELECT subject_id, is_revealed FROM visible"
        old_nodes = _ids(scope, repo._visible_nodes_for_corpus_cte(scope, all_collections=True), select)
        assert _ids(scope, scope.visible_nodes_cte(), select) == old_nodes
        seen[(user_id, index)] = {e for (e,) in new_edges} | {node for node, _ in old_nodes}

        new_counts = (repo.count_visible_nodes_by_type(scope), repo.count_visible_edges_by_type(scope))
        new_facets = [repo.facet_values(scope, types=["client", "industry"], limit_per_type=k) for k in (1, 50)]
        with monkeypatch.context() as m:
            m.setattr(ReadScope, "counts_set_based", property(lambda _s: False))
            assert (repo.count_visible_nodes_by_type(scope), repo.count_visible_edges_by_type(scope)) == new_counts
            assert [
                repo.facet_values(scope, types=["client", "industry"], limit_per_type=k) for k in (1, 50)
            ] == new_facets

    direct = seen[("u_direct", 0)]
    assert {graph["e_direct"], graph["n_a"], graph["n_endpoint_only"]} <= direct
    assert not {graph["e_group"], graph["e_withheld"], graph["n_withheld"], graph["n_audience"]} & direct
    assert graph["e_revealed"] in seen[("u_member", 2)] and graph["e_group"] not in seen[("u_member", 2)]
    assert graph["e_revealed_unreadable"] not in set().union(*seen.values())
    assert seen[("u_none", 4)] <= {graph["e_upload"], graph["n_c"], graph["n_d"]}
