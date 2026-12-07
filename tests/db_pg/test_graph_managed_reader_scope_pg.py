from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.sharepoint_access.scope import read_scope_for_user
from tests.db_pg.test_exhaustive_snapshot_pg import _add, _collection

pytestmark = pytest.mark.pg_only

ALICE = {"id": "alice", "email": "alice@example.org"}
BOB = {"id": "bob", "email": "bob@example.org"}
CAROL = {"id": "carol", "email": "carol@example.org"}


@pytest.fixture
def world(pg_engine_at_head, monkeypatch, tmp_path):
    from src import db_pg, repositories

    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    db_pg.dispose()
    db_pg.get_engine()
    users = repositories.users_repo()
    users.create("owner", "owner@example.org", "Owner")
    users.create("alice", "alice@example.org", "Alice")
    users.create("bob", "bob@example.org", "Bob")
    users.create("carol", "carol@example.org", "Carol")
    managed = _collection(repositories, "managed-wiki", owner="owner")
    repositories.source_connections_repo().create(id="wiki", name="wiki", source_type="test", config={})
    access = repositories.document_reader_access_repo()
    assert access.reserve_collection("wiki", managed)
    alice_file, alice_blob = _add(repositories, managed, "alice-doc")
    bob_file, bob_blob = _add(repositories, managed, "bob-doc")
    group = repositories.user_groups_repo().create("Wiki readers")
    for member in ("alice", "bob", "carol"):
        repositories.user_group_members_repo().add_member(member, group["id"], "admin", "owner")
    repositories.resource_grants_repo().create(group["id"], "collection", managed)
    now = datetime.now(UTC)
    for user, file_id, blob in (("alice", alice_file, alice_blob), ("bob", bob_file, bob_blob)):
        assert access.bind("wiki", user, managed, f"{user}-subject")
        refresh = access.begin_refresh("wiki", user, f"{user}-subject")
        assert access.publish(refresh, {file_id: blob.sha256}, None, verified_at=now, lifetime=timedelta(hours=1))

    graph = repositories.graph_repo()
    nodes = {}
    for key in ("alpha", "beta", "gamma"):
        nodes[key] = graph.create_node(type="client", natural_key=f"client:{key}", corpus_id=managed)

    def claim(subject, file_id, blob, quote, names, attrs=None, edge=False):
        target = {"edge_id" if edge else "fact_id": subject}
        graph.add_claim(
            **target, corpus_file_id=file_id, corpus_id=managed, file_sha256=blob.sha256, quote=quote, attrs=attrs
        )
        for name in names:
            graph.add_alias_source(
                type="client", natural_key=f"client:{name}", corpus_id=managed, corpus_file_id=file_id
            )

    claim(nodes["alpha"], alice_file, alice_blob, "alpha quote", ["alpha"], {"industry": "aerospace"})
    claim(nodes["beta"], bob_file, bob_blob, "beta quote", ["beta"], {"industry": "banking"})
    claim(nodes["gamma"], alice_file, alice_blob, "gamma from alice", ["gamma"])
    claim(nodes["gamma"], bob_file, bob_blob, "gamma from bob", ["gamma"])
    graph.add_alias(fact_id=nodes["gamma"], type="client", natural_key="client:gamma-codename")
    graph.add_alias_source(
        type="client", natural_key="client:gamma-codename", corpus_id=managed, corpus_file_id=alice_file
    )
    edge = graph.create_edge(src=nodes["alpha"], type="works_with", dst=nodes["gamma"])
    claim(edge, alice_file, alice_blob, "alpha works with gamma", ["alpha", "gamma"], edge=True)
    return {"graph": graph, "nodes": nodes, "edge": edge, "managed": managed, "alice_file": alice_file}


def _labels(subjects):
    return sorted(alias for subject in subjects for alias in subject["aliases"])


def _view(world, user):
    from src.sharepoint_access import graph_aggregate

    graph, nodes = world["graph"], world["nodes"]
    scope = read_scope_for_user(user)
    from src.repositories.graph_pg import SubjectNotFound

    try:
        neighbors = graph.neighbors(scope, nodes["gamma"])
    except SubjectNotFound:
        neighbors = {"nodes": [], "edges": []}
    try:
        gamma_quotes = sorted(c["quote"] for c in graph.claims(scope, nodes["gamma"])["claims"])
    except SubjectNotFound:
        gamma_quotes = "not_found"
    edges = graph.edges(scope, edge_type="works_with")
    grouped = graph.aggregate(
        scope, graph_aggregate.parse_spec({"metric": "count", "type": "client", "group_by": {"attribute": "industry"}})
    )
    managed = world["managed"]
    summary = graph.collection_graph_summary(scope, managed)
    file_summary = graph.file_graph_summary(scope, world["alice_file"], corpus_id=managed)
    return {
        "search": _labels(graph.search(scope, type="client")["subjects"]),
        "facets": sorted(
            (f["label"], f["document_count"]) for f in graph.facet_values(scope, types=["client"])["client"]
        ),
        "nodes_by_type": graph.count_visible_nodes_by_type(scope),
        "edges_by_type": graph.count_visible_edges_by_type(scope),
        "gamma_quotes": gamma_quotes,
        "gamma_neighbors": _labels(neighbors["nodes"]),
        "gamma_edges": len(neighbors["edges"]),
        "works_with": len(edges["edges"]),
        "collection_count": graph.count_visible_nodes_for_collections(scope, [world["managed"]])[world["managed"]],
        "industries": sorted((g["group"] or "", g["value"]) for g in grouped["groups"]),
        "collection_summary": sorted(fact["display_name"] for fact in summary["facts"]),
        "alice_file_summary": (file_summary["total_nodes"], file_summary["total_edges"]),
    }


EXPECTED = {
    "alice": {
        "search": ["client:alpha", "client:gamma", "client:gamma-codename"],
        "facets": [("client:alpha", 1), ("client:gamma", 1)],
        "nodes_by_type": {"client": 2},
        "edges_by_type": {"works_with": 1},
        "gamma_quotes": ["gamma from alice"],
        "gamma_neighbors": ["client:alpha", "client:gamma", "client:gamma-codename"],
        "gamma_edges": 1,
        "works_with": 1,
        "collection_count": 2,
        "industries": [("", 1), ("aerospace", 1)],
        "collection_summary": ["client:alpha", "client:gamma"],
        "alice_file_summary": (2, 1),
    },
    "bob": {
        "search": ["client:beta", "client:gamma"],
        "facets": [("client:beta", 1), ("client:gamma", 1)],
        "nodes_by_type": {"client": 2},
        "edges_by_type": {},
        "gamma_quotes": ["gamma from bob"],
        "gamma_neighbors": ["client:gamma"],
        "gamma_edges": 0,
        "works_with": 0,
        "collection_count": 2,
        "industries": [("", 1), ("banking", 1)],
        "collection_summary": ["client:beta", "client:gamma"],
        "alice_file_summary": (0, 0),
    },
    "carol": {
        "search": [],
        "facets": [],
        "nodes_by_type": {},
        "edges_by_type": {},
        "gamma_quotes": "not_found",
        "gamma_neighbors": [],
        "gamma_edges": 0,
        "works_with": 0,
        "collection_count": 0,
        "industries": [],
        "collection_summary": [],
        "alice_file_summary": (0, 0),
    },
}


@pytest.mark.parametrize("mode", ["collection", "document"])
@pytest.mark.parametrize("user", [ALICE, BOB, CAROL], ids=lambda user: user["id"])
def test_a_managed_reader_sees_only_the_graph_of_documents_they_can_open(world, user, mode, monkeypatch):
    from src.sharepoint_access import read_model

    monkeypatch.setattr(read_model, "current", lambda: mode)
    if mode == "collection":
        assert _view(world, user) == EXPECTED[user["id"]]
    else:
        found = world["graph"].search(read_scope_for_user(user), type="client")["subjects"]
        assert _labels(found) == EXPECTED[user["id"]]["search"]
