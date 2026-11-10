from __future__ import annotations

import dataclasses

import pytest
import sqlalchemy as sa

from src.repositories.graph_pg import SubjectNotFound
from tests.db_pg.test_sharepoint_predicate_pg import pg_env, store  # noqa: F401

ALL_COLLECTIONS = {"col_a", "col_b", "col_empty", "col_up"}


def _scope(monkeypatch, user_id: str, mode: str):
    from src.repositories import users_repo
    from src.sharepoint_access import read_model
    from src.sharepoint_access.scope import read_scope_for_user

    if users_repo().get_by_id(user_id) is None:
        users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    monkeypatch.setattr(read_model, "current", lambda: mode)
    return dataclasses.replace(read_scope_for_user(users_repo().get_by_id(user_id)), known_readable=ALL_COLLECTIONS)


def _corpus_of(file_id: str) -> str:
    return "col_b" if file_id == "f_group" else "col_a"


def _evidence(repo, *, fact_id=None, edge_id=None, file_id: str, aliases=()) -> None:
    repo.add_claim(
        fact_id=fact_id,
        edge_id=edge_id,
        corpus_file_id=file_id,
        corpus_id=_corpus_of(file_id),
        file_sha256="sha",
        quote=f"quote {fact_id or edge_id} {file_id}",
    )
    for type_, natural_key in aliases:
        repo.add_alias_source(
            type=type_, natural_key=natural_key, corpus_id=_corpus_of(file_id), corpus_file_id=file_id
        )


@pytest.fixture
def graph(store):
    from src.repositories import graph_repo

    repo = graph_repo()
    orvantis = repo.create_node(type="client", natural_key="client:orvantis")
    for key in ("client:orvantis-secret", "client:kelvenna", "client:legacy"):
        repo.add_alias(fact_id=orvantis, type="client", natural_key=key)
    brenmoor = repo.create_node(type="client", natural_key="client:brenmoor")
    _evidence(repo, fact_id=orvantis, file_id="f_direct", aliases=[("client", "client:orvantis")])
    _evidence(
        repo,
        fact_id=orvantis,
        file_id="f_group",
        aliases=[("client", "client:orvantis"), ("client", "client:orvantis-secret")],
    )
    _evidence(repo, fact_id=orvantis, file_id="f_tenant", aliases=[("client", "client:kelvenna")])
    repo.add_alias_source(type="client", natural_key="client:legacy", corpus_id="col_a")
    _evidence(repo, fact_id=brenmoor, file_id="f_group", aliases=[("client", "client:brenmoor")])
    edge = repo.create_edge(src=orvantis, type="acquired", dst=brenmoor)
    _evidence(repo, edge_id=edge, file_id="f_group")
    repo.upsert_correction(
        subject_kind="fact",
        subject_id=brenmoor,
        natural_keys={"aliases": ["client:brenmoor"]},
        verdict="revealed",
        reason="test",
        decided_by="admin",
    )
    return SimpleGraph(repo=repo, orvantis=orvantis, brenmoor=brenmoor)


@dataclasses.dataclass
class SimpleGraph:
    repo: object
    orvantis: str
    brenmoor: str


def _aliases(g, scope, q: str) -> dict[str, list[str]]:
    return {s["id"]: s["aliases"] for s in g.repo.search(scope, q=q)["subjects"]}


def _facet_labels(g, scope, q: str | None = None) -> set[str]:
    out = g.repo.facet_top_values_for_collections(scope, sorted(ALL_COLLECTIONS), types=["client"], q=q)
    return {row["label"] for row in out["client"]}


def test_document_mode_names_come_only_from_readable_documents(graph, monkeypatch):
    scope = _scope(monkeypatch, "u_direct", "document")

    assert _aliases(graph, scope, "orvantis") == {graph.orvantis: ["client:orvantis"]}
    assert _aliases(graph, scope, "secret") == {}
    assert _aliases(graph, scope, "legacy") == {}
    assert _facet_labels(graph, scope) == {"client:orvantis"}
    assert _facet_labels(graph, scope, q="secret") == set()
    assert _facet_labels(graph, scope, q="brenm") == set()
    membership = graph.repo.facet_membership_for_collections(scope, ["col_a", "col_b"], [graph.orvantis])
    assert "client:orvantis-secret" not in str(membership)


def test_a_revealed_sharepoint_only_entity_does_not_exist_for_a_reader_who_cannot_open_its_documents(
    graph, monkeypatch
):
    scope = _scope(monkeypatch, "u_direct", "document")

    with pytest.raises(SubjectNotFound):
        graph.repo.claims(scope, graph.brenmoor)
    assert graph.repo.edges(scope, edge_type="acquired")["edges"] == []

    member = _scope(monkeypatch, "u_member", "document")
    assert [e["dst"] for e in graph.repo.edges(member, edge_type="acquired")["edges"]] == [graph.brenmoor]


def test_an_alias_only_a_deleted_document_carried_disappears_while_its_entity_stays(graph, monkeypatch):
    member = _scope(monkeypatch, "u_member", "document")
    assert "client:kelvenna" in _aliases(graph, member, "orvantis")[graph.orvantis]

    graph.repo.delete_claims_for_file("f_tenant")

    assert "client:kelvenna" not in _aliases(graph, member, "orvantis")[graph.orvantis]
    assert _aliases(graph, member, "kelvenna") == {}


def test_collection_mode_keeps_collection_provenance(graph, monkeypatch):
    scope = _scope(monkeypatch, "u_direct", "collection")

    assert set(_aliases(graph, scope, "orvantis")[graph.orvantis]) == {
        "client:orvantis",
        "client:orvantis-secret",
        "client:kelvenna",
        "client:legacy",
    }


def test_rebuild_attributes_an_alias_only_when_the_collection_established_one_alias(store):
    from src.db_pg import get_engine
    from src.repositories import graph_alias_provenance_repo, graph_repo

    repo = graph_repo()
    solo = repo.create_node(type="client", natural_key="client:solo", corpus_id="col_a")
    repo.add_claim(
        fact_id=solo, corpus_file_id="f_direct", corpus_id="col_a", file_sha256="s", quote="solo in f_direct"
    )
    twin = repo.create_node(type="client", natural_key="client:twin-1", corpus_id="col_a")
    repo.add_alias(fact_id=twin, type="client", natural_key="client:twin-2", corpus_id="col_a")
    repo.add_claim(fact_id=twin, corpus_file_id="f_site_group", corpus_id="col_a", file_sha256="s", quote="twin")
    half = repo.create_node(type="client", natural_key="client:half-sourced", corpus_id="col_a")
    repo.add_alias(fact_id=half, type="client", natural_key="client:half-unsourced")
    repo.add_claim(fact_id=half, corpus_file_id="f_direct", corpus_id="col_a", file_sha256="s", quote="half")

    dry = graph_alias_provenance_repo().rebuild(["col_a"], dry_run=True)
    result = graph_alias_provenance_repo().rebuild(["col_a"])

    assert (dry["rows_written"], dry["unresolved"]) == (1, 2)
    assert (result["rows_written"], result["unresolved"]) == (1, 2)
    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT natural_key, corpus_file_id FROM node_alias_file_sources")).all()
    assert [tuple(r) for r in rows] == [("client:solo", "f_direct")]


def test_a_name_without_a_document_needs_evidence_still_in_its_collection(store, monkeypatch):
    from src.repositories import graph_repo

    repo = graph_repo()
    node = repo.create_node(type="client", natural_key="client:uploaded-name", corpus_id="col_up")
    repo.add_claim(fact_id=node, corpus_file_id="f_upload", corpus_id="col_up", file_sha256="s", quote="upload")
    repo.add_claim(fact_id=node, corpus_file_id="f_direct", corpus_id="col_a", file_sha256="s", quote="direct")
    scope = _scope(monkeypatch, "u_direct", "document")
    assert {s["id"]: s["aliases"] for s in repo.search(scope, q="uploaded")["subjects"]} == {
        node: ["client:uploaded-name"]
    }

    repo.delete_claims_for_file("f_upload")

    assert [s["aliases"] for s in repo.search(scope)["subjects"] if s["id"] == node] == [[]]


def test_a_merge_does_not_widen_what_a_document_model_reader_sees(store, monkeypatch):
    from src.repositories import graph_merge_repo, graph_repo

    repo = graph_repo()
    canonical = repo.create_node(type="client", natural_key="client:orvantis")
    merged = repo.create_node(type="client", natural_key="client:orvantis-holdings")
    partner = repo.create_node(type="client", natural_key="client:brenmoor")
    _evidence(repo, fact_id=canonical, file_id="f_direct", aliases=[("client", "client:orvantis")])
    _evidence(repo, fact_id=merged, file_id="f_tenant", aliases=[("client", "client:orvantis-holdings")])
    edge = repo.create_edge(src=merged, type="acquired", dst=partner)
    _evidence(
        repo,
        edge_id=edge,
        file_id="f_tenant",
        aliases=[("client", "client:orvantis-holdings"), ("client", "client:brenmoor")],
    )
    direct = _scope(monkeypatch, "u_direct", "document")
    member = _scope(monkeypatch, "u_member", "document")
    outsider = _scope(monkeypatch, "u_none", "document")

    def names(scope, q="orvantis"):
        return sorted(alias for s in repo.search(scope, q=q)["subjects"] for alias in s["aliases"])

    def quotes(scope, node_id):
        return [c["quote"] for c in repo.claims(scope, node_id)["claims"]]

    assert names(direct) == ["client:orvantis"]
    assert names(member) == ["client:orvantis-holdings"]
    direct_quotes = quotes(direct, canonical)
    member_quotes = quotes(member, merged)

    merge = graph_merge_repo().merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin")

    assert names(direct) == ["client:orvantis"]
    assert names(direct, q="holdings") == []
    assert names(direct, q="brenmoor") == []
    assert quotes(direct, canonical) == direct_quotes
    assert repo.neighbors(direct, canonical)["edges"] == []
    assert repo.edges(direct, edge_type="acquired")["edges"] == []
    assert _facet_labels(SimpleGraph(repo=repo, orvantis=canonical, brenmoor=partner), direct) == {"client:orvantis"}

    assert names(member) == ["client:orvantis-holdings"]
    assert quotes(member, canonical) == member_quotes
    assert [e["dst"] for e in repo.edges(member, edge_type="acquired")["edges"]] == [partner]
    assert "client:orvantis" not in _facet_labels(SimpleGraph(repo=repo, orvantis=canonical, brenmoor=partner), member)

    assert names(outsider) == []
    with pytest.raises(SubjectNotFound):
        repo.claims(outsider, canonical)

    restored = graph_merge_repo().undo(merge["merge_id"], undone_by="admin")["restored_node_id"]

    assert quotes(direct, canonical) == direct_quotes
    assert quotes(member, restored) == member_quotes
    assert names(member) == ["client:orvantis-holdings"]
