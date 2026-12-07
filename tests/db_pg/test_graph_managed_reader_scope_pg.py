from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.repositories.graph_pg import SubjectNotFound
from src.sharepoint_access import graph_aggregate, read_model
from src.sharepoint_access.scope import read_scope_for_user
from tests.db_pg.test_exhaustive_snapshot_pg import _add, _collection, factory  # noqa: F401

pytestmark = pytest.mark.pg_only

READERS = [{"id": name, "email": f"{name}@example.org"} for name in ("alice", "bob", "carol")]


@pytest.fixture
def world(factory):  # noqa: F811
    for reader in READERS:
        factory.users_repo().create(reader["id"], reader["email"], reader["id"].title())
    managed = _collection(factory, "managed-wiki", owner="other")
    factory.source_connections_repo().create(id="wiki", name="wiki", source_type="test", config={})
    access = factory.document_reader_access_repo()
    assert access.reserve_collection("wiki", managed)
    files = {user: _add(factory, managed, f"{user}-doc") for user in ("alice", "bob")}
    group = factory.user_groups_repo().create("Wiki readers")
    for reader in READERS:
        factory.user_group_members_repo().add_member(reader["id"], group["id"], "admin", "other")
    factory.resource_grants_repo().create(group["id"], "collection", managed)
    now = datetime.now(UTC)
    for user, (file_id, blob) in files.items():
        assert access.bind("wiki", user, managed, f"{user}-subject")
        refresh = access.begin_refresh("wiki", user, f"{user}-subject")
        assert access.publish(refresh, {file_id: blob.sha256}, None, verified_at=now, lifetime=timedelta(hours=1))

    graph = factory.graph_repo()
    nodes = {
        key: graph.create_node(type="client", natural_key=f"client:{key}", corpus_id=managed)
        for key in ("alpha", "beta", "gamma")
    }

    def claim(subject, user, quote, names, attrs=None, edge=False):
        file_id, blob = files[user]
        graph.add_claim(
            **{"edge_id" if edge else "fact_id": subject},
            corpus_file_id=file_id,
            corpus_id=managed,
            file_sha256=blob.sha256,
            quote=quote,
            attrs=attrs,
        )
        for name in names:
            graph.add_alias_source(
                type="client", natural_key=f"client:{name}", corpus_id=managed, corpus_file_id=file_id
            )

    claim(nodes["alpha"], "alice", "alpha quote", ["alpha"], {"industry": "aerospace"})
    claim(nodes["beta"], "bob", "beta quote", ["beta"], {"industry": "banking"})
    claim(nodes["gamma"], "alice", "gamma from alice", ["gamma"])
    claim(nodes["gamma"], "bob", "gamma from bob", ["gamma"])
    graph.add_alias(fact_id=nodes["gamma"], type="client", natural_key="client:gamma-codename")
    claim(nodes["gamma"], "alice", "also called gamma-codename", ["gamma-codename"])
    edge = graph.create_edge(src=nodes["alpha"], type="works_with", dst=nodes["gamma"])
    claim(edge, "alice", "alpha works with gamma", ["alpha", "gamma"], edge=True)
    return {"graph": graph, "gamma": nodes["gamma"], "managed": managed, "alice_file": files["alice"][0]}


def _labels(subjects):
    return sorted(alias for subject in subjects for alias in subject["aliases"])


def _view(world, user):
    graph, gamma, managed = world["graph"], world["gamma"], world["managed"]
    scope = read_scope_for_user(user)
    try:
        neighbors = graph.neighbors(scope, gamma)
        gamma_quotes = sorted(c["quote"] for c in graph.claims(scope, gamma)["claims"])
    except SubjectNotFound:
        neighbors, gamma_quotes = {"nodes": [], "edges": []}, "not_found"
    grouped = graph.aggregate(
        scope, graph_aggregate.parse_spec({"metric": "count", "type": "client", "group_by": {"attribute": "industry"}})
    )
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
        "works_with": len(graph.edges(scope, edge_type="works_with")["edges"]),
        "collection_count": graph.count_visible_nodes_for_collections(scope, [managed])[managed],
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
        "gamma_quotes": ["also called gamma-codename", "gamma from alice"],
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


@pytest.mark.parametrize("user", READERS, ids=lambda user: user["id"])
def test_a_managed_reader_sees_only_the_graph_of_documents_they_can_open(world, user):
    assert _view(world, user) == EXPECTED[user["id"]]


@pytest.mark.parametrize("user", READERS, ids=lambda user: user["id"])
def test_per_document_sharepoint_mode_names_a_managed_entity_only_from_documents_the_reader_can_open(
    world, user, monkeypatch
):
    monkeypatch.setattr(read_model, "current", lambda: "document")
    found = world["graph"].search(read_scope_for_user(user), type="client")["subjects"]
    assert _labels(found) == EXPECTED[user["id"]]["search"]
