from __future__ import annotations

import itertools
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.facts.typed_values import Declared
from src.sharepoint_access.graph_aggregate import AggregateSpec, AttributeRef, RangeFilter
from src.sharepoint_access.scope import ReadScope

pytestmark = pytest.mark.pg_only

COL = "col_typed"
NODES = {
    "client": {"revenue": Declared("number"), "employees": Declared("integer")},
    "engagement": {"start_date": Declared("date"), "standards": Declared("text", True)},
}
EDGES = {"uses": {"annual_cost": Declared("number")}}


def _scope() -> ReadScope:
    return ReadScope(principal=None, reader=None, sp_enforced=False, bypass=False, known_readable=frozenset([COL]))


@pytest.fixture
def repo(tmp_path, monkeypatch, pg_engine_at_head):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg, graph_typed_values

    monkeypatch.setattr(graph_typed_values, "enabled", lambda: True)
    monkeypatch.setattr(graph_typed_values, "declarations", lambda: (NODES, EDGES))
    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories.graph_pg import GraphPgRepository

    return GraphPgRepository(db_pg.get_engine())


@pytest.fixture
def seed(repo, pg_engine_at_head):
    from src.repositories import corpus_files_repo

    quotes = itertools.count()
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO file_corpora (id, name, slug, created_by) VALUES (:id, :id, :id, 'fixture') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": COL},
        )
    file_id = corpus_files_repo().add(
        corpus_id=COL, filename="typed.md", sha256="sha-typed", file_type="md", size_bytes=1, storage_path="/b/t.md"
    )

    def claim(**target) -> None:
        attrs = target.pop("attrs")
        repo.add_claim(
            corpus_file_id=file_id,
            corpus_id=COL,
            file_sha256="sha-typed",
            quote=f"q{next(quotes)}",
            attrs=attrs,
            **target,
        )

    def node(node_type: str, **attrs) -> str:
        node_id = repo.create_node(type=node_type)
        claim(fact_id=node_id, attrs=attrs)
        return node_id

    def edge(src: str, dst: str, **attrs) -> str:
        edge_id = repo.create_edge(src=src, type="uses", dst=dst)
        claim(edge_id=edge_id, attrs=attrs)
        return edge_id

    return SimpleNamespace(node=node, edge=edge)


def test_a_declared_number_reads_separators_and_symbols_and_leaves_prose_unparsed(repo, seed):
    plain = seed.node("client", revenue="1,200")
    dollars = seed.node("client", revenue="$1,200")
    seed.node("client", revenue="about a dozen")
    seed.node("client", revenue="900")

    answer = repo.aggregate(
        _scope(),
        AggregateSpec(
            metric="count",
            node_type="client",
            filters=(RangeFilter(AttributeRef("revenue"), "gte", 1200),),
        ),
    )

    assert {row["id"] for row in answer["rows"]} == {plain, dollars}
    assert (answer["counted"], answer["unparsed"]) == (2, 1)
    equal = repo.aggregate(
        _scope(),
        AggregateSpec(metric="count", node_type="client", filters=(RangeFilter(AttributeRef("revenue"), "eq", "1200"),)),
    )
    assert {row["id"] for row in equal["rows"]} == {plain, dollars}


def test_a_sum_over_two_units_gives_each_unit_and_no_single_value(repo, seed):
    seed.node("client", revenue="$1,200")
    seed.node("client", revenue="$300")
    seed.node("client", revenue="EUR 50")
    seed.node("client", revenue="7")

    answer = repo.aggregate(_scope(), AggregateSpec(metric="sum", node_type="client", attribute="revenue"))

    assert answer["value"] is None
    assert {(u["unit"], u["counted"], u["value"]) for u in answer["units"]} == {
        (None, 1, 7),
        ("$", 2, 1500),
        ("EUR", 1, 50),
    }


def test_date_filters_are_strict_and_list_contains_matches_one_array_item(repo, seed):
    on_the_day = seed.node("engagement", start_date="2024-11-18", standards=["ASC 606"])
    after = seed.node("engagement", start_date="November 19, 2024", standards=["asc  606", "ASC 842"])
    seed.node("engagement", start_date="2023-01-01", standards="ASC 606, ASC 842")
    seed.node("engagement", start_date="Q4 2024", standards=["ASC 842"])
    seed.node("engagement", start_date="2019-01-01", standards=["ASC 606"] * 1001)

    later = repo.aggregate(
        _scope(),
        AggregateSpec(
            metric="count",
            node_type="engagement",
            filters=(RangeFilter(AttributeRef("start_date"), "after", "2024-11-18"),),
        ),
    )
    listed = repo.aggregate(
        _scope(),
        AggregateSpec(
            metric="count",
            node_type="engagement",
            filters=(RangeFilter(AttributeRef("standards"), "contains", "ASC 606"),),
        ),
    )

    assert [row["id"] for row in later["rows"]] == [after]
    assert later["unparsed"] == 1
    assert {row["id"] for row in listed["rows"]} == {on_the_day, after}
    assert listed["unparsed"] == 2


def test_search_takes_the_same_filters_and_refuses_an_undeclared_one(repo, seed):
    seed.node("engagement", start_date="2024-11-18", standards=["ASC 606"])
    after = seed.node("engagement", start_date="2024-12-01", standards=["ASC 842"])
    seed.node("engagement", start_date="2025-02-01", standards=["ASC 815"])

    dated = repo.search(
        _scope(), type="engagement", filters={"start_date": {"after": "2024-11-18", "before": "2025-01-01"}}
    )
    listed = repo.search(_scope(), filters={"standards": {"contains": "asc 842"}})

    assert [s["id"] for s in dated["subjects"]] == [after]
    assert [s["id"] for s in listed["subjects"]] == [after]
    with pytest.raises(ValueError, match="list: true"):
        repo.search(_scope(), type="engagement", filters={"start_date": {"contains": "x"}})


def test_an_edge_attribute_filters_by_its_parsed_number(repo, seed):
    client = seed.node("client")
    tool = seed.node("client")
    other = seed.node("client")
    pricey = seed.edge(client, tool, annual_cost="$150,000")
    seed.edge(client, other, annual_cost="$90,000")

    answer = repo.aggregate(
        _scope(),
        AggregateSpec(
            metric="count",
            edge_type="uses",
            of="edge",
            filters=(RangeFilter(AttributeRef("annual_cost", on="edge"), "gte", 100000),),
        ),
    )

    assert [row["id"] for row in answer["rows"]] == [pricey]
