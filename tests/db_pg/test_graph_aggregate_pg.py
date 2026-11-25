from __future__ import annotations

import itertools
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from src.sharepoint_access.graph_aggregate import AggregateSpec, AttributeRef, GroupBy, Period, RangeFilter, Via
from src.sharepoint_access.scope import ReadScope

pytestmark = pytest.mark.pg_only

COL_A = "col_a"
COL_B = "col_b"


def _scope(*collections: str) -> ReadScope:
    return ReadScope(
        principal=None, reader=None, sp_enforced=False, bypass=False, known_readable=frozenset(collections)
    )


@pytest.fixture
def repo(tmp_path, monkeypatch, pg_engine_at_head):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories.graph_pg import GraphPgRepository

    return GraphPgRepository(db_pg.get_engine())


@pytest.fixture
def seed(repo, pg_engine_at_head):
    from src.repositories import corpus_files_repo

    files: dict[str, str] = {}
    quotes = itertools.count()
    with pg_engine_at_head.begin() as conn:
        for corpus in (COL_A, COL_B):
            conn.execute(
                sa.text(
                    "INSERT INTO file_corpora (id, name, slug, created_by) VALUES (:id, :id, :id, 'fixture') "
                    "ON CONFLICT DO NOTHING"
                ),
                {"id": corpus},
            )
    for corpus in (COL_A, COL_B):
        files[corpus] = corpus_files_repo().add(
            corpus_id=corpus,
            filename=f"{corpus}.md",
            sha256=f"sha-{corpus}",
            file_type="md",
            size_bytes=1,
            storage_path=f"/blobs/{corpus}.md",
        )

    def node(node_type: str, corpus: str | None = COL_A, **attrs) -> str:
        node_id = repo.create_node(type=node_type)
        if corpus:
            claim(corpus, node_id, **attrs)
        return node_id

    def claim(corpus: str, node_id: str, document_status: str | None = None, **attrs) -> None:
        repo.add_claim(
            fact_id=node_id,
            corpus_file_id=files[corpus],
            corpus_id=corpus,
            file_sha256=f"sha-{corpus}",
            quote=f"q{next(quotes)}",
            attrs=attrs or None,
            document_status=document_status,
        )

    def edge(
        src: str, dst: str, edge_type: str = "uses", corpus: str = COL_A, document_status: str | None = None, **attrs
    ) -> str:
        edge_id = repo.create_edge(src=src, type=edge_type, dst=dst)
        repo.add_claim(
            edge_id=edge_id,
            corpus_file_id=files[corpus],
            corpus_id=corpus,
            file_sha256=f"sha-{corpus}",
            quote=f"q{next(quotes)}",
            attrs=attrs or None,
            document_status=document_status,
        )
        return edge_id

    return SimpleNamespace(node=node, claim=claim, edge=edge)


def test_two_documents_that_disagree_leave_the_fact_out_as_conflicted(repo, seed):
    agreed = seed.node("client", revenue=100)
    seed.claim(COL_B, agreed, revenue=100.0)
    seed.node("client", revenue=300)
    disputed = seed.node("client", revenue=500)
    seed.claim(COL_B, disputed, revenue=700)

    answer = repo.aggregate(_scope(COL_A, COL_B), AggregateSpec(metric="sum", node_type="client", attribute="revenue"))

    assert answer["value"] == 400
    assert (answer["counted"], answer["conflicted"], answer["unparsed"]) == (2, 1, 0)
    assert disputed not in {row["id"] for row in answer["rows"]}


def test_a_named_period_filters_first_and_takes_one_value_per_fact(repo, seed):
    both_years = seed.node("client", ratio=5, fiscal_year="2023")
    seed.claim(COL_A, both_years, ratio=9, fiscal_year="2024")
    seed.node("client", ratio=7, fiscal_year="2023")
    seed.node("client", ratio=11, fiscal_year="FY23")

    answer = repo.aggregate(
        _scope(COL_A),
        AggregateSpec(metric="avg", node_type="client", attribute="ratio", period=Period("fiscal_year", "2023")),
    )

    assert answer["value"] == 6
    assert (answer["counted"], answer["conflicted"], answer["no_value"]) == (2, 0, 1)


def test_no_period_named_makes_a_fact_with_two_periods_conflicted(repo, seed):
    both_years = seed.node("client", ratio=5, fiscal_year="2023")
    seed.claim(COL_A, both_years, ratio=9, fiscal_year="2024")
    seed.node("client", ratio=7, fiscal_year="2023")

    answer = repo.aggregate(_scope(COL_A), AggregateSpec(metric="avg", node_type="client", attribute="ratio"))

    assert answer["value"] == 7
    assert (answer["counted"], answer["conflicted"]) == (1, 1)


@pytest.mark.parametrize("text", ["$90,000", "90,000", "90k", "1e5", " 90 ", "NaN"])
def test_values_that_are_not_plain_numbers_are_counted_as_unparsed(repo, seed, text):
    seed.node("client", cost=text)
    seed.node("client", cost="90000")
    seed.node("client", cost=10000)

    answer = repo.aggregate(_scope(COL_A), AggregateSpec(metric="sum", node_type="client", attribute="cost"))

    assert answer["value"] == 100000
    assert (answer["counted"], answer["unparsed"]) == (2, 1)


@pytest.mark.parametrize(
    "metric,expected", [("count", 4), ("sum", 21), ("avg", 5.25), ("median", 4), ("min", 1), ("max", 12)]
)
def test_every_metric_over_one_type(repo, seed, metric, expected):
    for value in (1, 3, 5, 11):
        seed.node("client", revenue=value + (1 if value == 11 else 0))

    spec = AggregateSpec(metric=metric, node_type="client", attribute=None if metric == "count" else "revenue")
    assert repo.aggregate(_scope(COL_A), spec)["value"] == expected


def test_range_filter_and_group_by_carry_their_own_counts(repo, seed):
    seed.node("client", revenue=100, industry="energy")
    seed.node("client", revenue=200, industry="energy")
    seed.node("client", revenue=50, industry="energy")
    seed.node("client", revenue=300, industry="retail")
    seed.node("client", revenue="$400", industry="retail")

    answer = repo.aggregate(
        _scope(COL_A),
        AggregateSpec(
            metric="sum",
            node_type="client",
            attribute="revenue",
            filters=(RangeFilter(AttributeRef("revenue"), "gte", 100),),
            group_by=GroupBy(attribute=AttributeRef("industry")),
        ),
    )

    groups = {group["group"]: group for group in answer["groups"]}
    assert groups["energy"]["value"] == 300
    assert groups["retail"]["value"] == 300
    assert groups["retail"]["unparsed"] == 1
    assert answer["value"] == 600
    assert answer["group_count"] == 2


def test_one_hop_counts_units_and_aggregates_an_endpoint_attribute(repo, seed):
    tool = seed.node("tool")
    other = seed.node("tool")
    first = seed.node("client", employees=10)
    second = seed.node("client", employees=20)
    seed.edge(first, tool, annual_cost=5)
    seed.edge(second, tool, annual_cost=7)
    seed.edge(first, other, annual_cost=9)

    base = {"edge_type": "uses", "src_type": "client", "dst_type": "tool"}
    scope = _scope(COL_A)
    assert repo.aggregate(scope, AggregateSpec(metric="count", of="edge", **base))["value"] == 3
    assert repo.aggregate(scope, AggregateSpec(metric="count", of="src", **base))["value"] == 2
    assert (
        repo.aggregate(scope, AggregateSpec(metric="avg", of="src", attribute="employees", dst_id=tool, **base))[
            "value"
        ]
        == 15
    )
    assert repo.aggregate(scope, AggregateSpec(metric="sum", of="edge", attribute="annual_cost", **base))["value"] == 21
    grouped = repo.aggregate(
        scope,
        AggregateSpec(metric="sum", of="edge", attribute="annual_cost", group_by=GroupBy(node="dst"), **base),
    )
    assert {group["group"]: group["value"] for group in grouped["groups"]} == {tool: 12, other: 9}


def test_rows_page_in_a_stable_order_to_the_same_total(repo, seed):
    expected = sorted(seed.node("client", revenue=index) for index in range(7))
    seen: list[str] = []
    after = None
    while True:
        answer = repo.aggregate(
            _scope(COL_A),
            AggregateSpec(metric="sum", node_type="client", attribute="revenue", limit=3, rows_after=after),
        )
        assert answer["value"] == 21
        seen.extend(row["id"] for row in answer["rows"])
        after = answer["next_rows_after"]
        if after is None:
            break
    assert seen == expected


def test_a_ratio_takes_both_values_from_the_named_period(repo, seed):
    first = seed.node("client", spend=10, revenue=100, fiscal_year="2023")
    seed.claim(COL_A, first, spend=90, revenue=100, fiscal_year="2024")
    seed.node("client", spend=30, revenue=100, fiscal_year="2023")
    seed.node("client", spend=30, revenue=0, fiscal_year="2023")

    answer = repo.aggregate(
        _scope(COL_A),
        AggregateSpec(
            metric="avg",
            node_type="client",
            attribute="spend",
            divided_by="revenue",
            period=Period("fiscal_year", "2023"),
        ),
    )

    assert answer["value"] == 0.2
    assert (answer["counted"], answer["unparsed"]) == (2, 1)


def test_a_node_visible_only_through_an_edge_counts_like_it_does_in_search(repo, seed):
    endpoint_only = seed.node("tool", corpus=None)
    client = seed.node("client")
    seed.edge(client, endpoint_only)
    hidden = seed.node("tool", corpus=COL_B)
    seed.edge(seed.node("client", corpus=COL_B), hidden, corpus=COL_B)

    scope = _scope(COL_A)
    answer = repo.aggregate(scope, AggregateSpec(metric="count", node_type="tool"))

    assert {row["id"] for row in answer["rows"]} == {endpoint_only}
    assert {subject["id"] for subject in repo.search(scope, type="tool")["subjects"]} == {endpoint_only}


def test_withheld_and_revealed_subjects_follow_the_row_reads(repo, seed, pg_engine_at_head):
    shown = seed.node("client", corpus=COL_A, revenue=1)
    withheld = seed.node("client", corpus=COL_A, revenue=2)
    revealed = seed.node("client", corpus=COL_B, revenue=4)
    with pg_engine_at_head.begin() as conn:
        for subject, verdict in ((withheld, "wrong"), (revealed, "revealed")):
            conn.execute(
                sa.text(
                    "INSERT INTO corrections (subject_kind, subject_id, natural_keys, verdict, reason, decided_by) "
                    "VALUES ('fact', :subject, '[]'::jsonb, :verdict, 'test', 'fixture')"
                ),
                {"subject": subject, "verdict": verdict},
            )

    scope = _scope(COL_A)
    answer = repo.aggregate(scope, AggregateSpec(metric="sum", node_type="client", attribute="revenue"))
    rows = {subject["id"] for subject in repo.search(scope, type="client")["subjects"]}

    assert {row["id"] for row in answer["rows"]} == rows == {shown, revealed}
    assert answer["value"] == 5


def test_a_subject_seen_only_through_an_edge_counts_but_shows_no_hidden_value(repo, seed):
    through_edge = seed.node("client", corpus=COL_B, revenue=500)
    readable = seed.node("client", corpus=COL_A, revenue=100)
    tool = seed.node("tool")
    seed.edge(through_edge, tool, corpus=COL_A)
    seed.edge(readable, tool, corpus=COL_A)

    reader = _scope(COL_A)
    count = repo.aggregate(reader, AggregateSpec(metric="count", node_type="client"))
    assert {row["id"] for row in count["rows"]} == {through_edge, readable}

    total = repo.aggregate(reader, AggregateSpec(metric="sum", node_type="client", attribute="revenue"))
    assert (total["value"], total["counted"], total["no_value"]) == (100, 1, 1)
    through = repo.aggregate(
        reader, AggregateSpec(metric="sum", edge_type="uses", of="src", attribute="revenue", dst_id=tool)
    )
    assert (through["value"], through["counted"], through["no_value"]) == (100, 1, 1)
    assert (
        repo.aggregate(_scope(COL_A, COL_B), AggregateSpec(metric="sum", node_type="client", attribute="revenue"))[
            "value"
        ]
        == 600
    )


def test_a_subject_whose_only_readable_edge_is_withheld_stays_hidden(repo, seed, pg_engine_at_head):
    hidden = seed.node("client", corpus=COL_B, revenue=500)
    tool = seed.node("tool")
    withheld_edge = seed.edge(hidden, tool, corpus=COL_A)
    with pg_engine_at_head.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corrections (subject_kind, subject_id, natural_keys, verdict, reason, decided_by) "
                "VALUES ('edge', :subject, '[]'::jsonb, 'wrong', 'test', 'fixture')"
            ),
            {"subject": withheld_edge},
        )

    reader = _scope(COL_A)
    answer = repo.aggregate(reader, AggregateSpec(metric="sum", node_type="client", attribute="revenue"))
    assert (answer["counted"], answer["no_value"], answer["rows"]) == (0, 0, [])
    assert repo.search(reader, type="client")["subjects"] == []


def test_a_missing_group_and_an_empty_group_both_survive_paging(repo, seed):
    seed.node("client", label="")
    seed.node("client", label="retail")
    seed.node("client", revenue=1)

    seen, after = [], None
    for _ in range(4):
        answer = repo.aggregate(
            _scope(COL_A),
            AggregateSpec(
                metric="count",
                node_type="client",
                group_by=GroupBy(attribute=AttributeRef("label")),
                limit=1,
                groups_after=after,
            ),
        )
        seen.extend(group["group"] for group in answer["groups"])
        after = answer["next_groups_after"]
        if after is None:
            break
    assert seen == [None, "", "retail"]
    assert answer["group_count"] == 3


def test_rows_of_one_unit_in_a_missing_and_an_empty_group_both_survive_paging(repo, seed):
    tool = seed.node("tool", label="")
    other = seed.node("tool")
    client = seed.node("client")
    seed.edge(client, tool)
    seed.edge(client, other)

    seen, after = [], None
    for _ in range(4):
        answer = repo.aggregate(
            _scope(COL_A),
            AggregateSpec(
                metric="count",
                edge_type="uses",
                of="src",
                group_by=GroupBy(attribute=AttributeRef("label", "dst")),
                limit=1,
                rows_after=after,
            ),
        )
        seen.extend((row["id"], row.get("group")) for row in answer["rows"])
        after = answer["next_rows_after"]
        if after is None:
            break
    assert seen == [(client, None), (client, "")]


def _second_hop_world(seed):
    industry = seed.node("industry")
    tools = [seed.node("tool") for _ in range(3)]
    clients = [seed.node("client", revenue=revenue) for revenue in (40, 60, 80, 120)]
    for client in clients:
        seed.edge(client, industry, "in_industry")
    seed.edge(clients[0], tools[0], "uses_technology")
    seed.edge(clients[1], tools[0], "uses_technology")
    seed.edge(clients[1], tools[1], "uses_technology")
    seed.edge(clients[2], tools[2], "uses_technology")
    offering = seed.node("offering")
    engagements = []
    for client, price in zip(clients, (10, 20, 30, 40)):
        engagement = seed.node("engagement", price=price, outcome="lost")
        seed.edge(engagement, offering, "delivers")
        seed.edge(engagement, client, "for_client")
        engagements.append(engagement)
    return SimpleNamespace(industry=industry, tools=tools, clients=clients, offering=offering, engagements=engagements)


def _via_spec(world, **overrides):
    base = {
        "metric": "count",
        "edge_type": "delivers",
        "dst_id": world.offering,
        "of": "src",
        "via": Via("for_client", "src"),
    }
    return AggregateSpec(**{**base, **overrides})


def test_a_second_hop_filters_on_the_far_node(repo, seed):
    world = _second_hop_world(seed)
    in_range = (
        RangeFilter(AttributeRef("revenue", "far"), "gte", 50),
        RangeFilter(AttributeRef("revenue", "far"), "lt", 100),
    )

    answer = repo.aggregate(_scope(COL_A), _via_spec(world, metric="median", attribute="price", filters=in_range))

    assert (answer["value"], answer["counted"], answer["no_via"]) == (25, 2, 0)
    assert {row["id"] for row in answer["rows"]} == set(world.engagements[1:3])


def test_a_second_hop_groups_by_the_far_node_and_says_groups_overlap(repo, seed):
    world = _second_hop_world(seed)

    answer = repo.aggregate(
        _scope(COL_A),
        AggregateSpec(
            metric="count",
            edge_type="in_industry",
            dst_id=world.industry,
            of="src",
            via=Via("uses_technology", "src"),
            group_by=GroupBy(node="far"),
        ),
    )

    groups = {group["group"]: group["value"] for group in answer["groups"]}
    assert groups == {world.tools[0]: 2, world.tools[1]: 1, world.tools[2]: 1, None: 0}
    assert (answer["value"], answer["no_via"], answer["groups_overlap"]) == (3, 1, True)


def test_a_far_id_pins_the_second_hop_from_the_first_hops_dst(repo, seed):
    world = _second_hop_world(seed)
    elsewhere = seed.node("industry")
    seed.edge(world.clients[3], elsewhere, "in_industry")
    pursuits = []
    for client, outcome in zip(world.clients, ("lost", "won", "lost", "lost")):
        pursuit = seed.node("pursuit", outcome=outcome)
        seed.edge(pursuit, client, "pursuit_for")
        pursuits.append(pursuit)
    seed.edge(seed.node("pursuit", outcome="lost"), seed.node("client"), "pursuit_for")

    answer = repo.aggregate(
        _scope(COL_A),
        AggregateSpec(
            metric="count",
            edge_type="pursuit_for",
            of="src",
            via=Via("in_industry", "dst", far_id=world.industry),
            filters=(RangeFilter(AttributeRef("outcome", "src"), "eq", "lost"),),
        ),
    )

    assert {row["id"] for row in answer["rows"]} == {pursuits[0], pursuits[2], pursuits[3]}
    assert (answer["value"], answer["no_via"]) == (3, 0)


def test_a_unit_with_no_second_hop_is_counted_as_no_via(repo, seed):
    world = _second_hop_world(seed)
    lonely = seed.node("engagement", price=99)
    seed.edge(lonely, world.offering, "delivers")

    answer = repo.aggregate(_scope(COL_A), _via_spec(world, metric="sum", attribute="price"))

    assert (answer["value"], answer["counted"], answer["no_via"]) == (100, 4, 1)
    assert "no second relationship this caller can read" in answer["scope_note"]


def test_a_unit_with_two_far_nodes_counts_once_if_either_passes(repo, seed):
    world = _second_hop_world(seed)
    seed.edge(world.engagements[0], world.clients[3], "for_client")

    answer = repo.aggregate(
        _scope(COL_A),
        _via_spec(world, filters=(RangeFilter(AttributeRef("revenue", "far"), "gt", 100),)),
    )

    assert {row["id"] for row in answer["rows"]} == {world.engagements[0], world.engagements[3]}
    assert answer["value"] == 2


def test_a_self_loop_and_a_same_type_via_do_not_double_count(repo, seed):
    a, b, c = (seed.node("person") for _ in range(3))
    seed.edge(a, b, "knows")
    seed.edge(b, c, "knows")
    seed.edge(c, c, "knows")

    answer = repo.aggregate(
        _scope(COL_A),
        AggregateSpec(
            metric="count", edge_type="knows", of="edge", via=Via("knows", "dst"), group_by=GroupBy(node="far")
        ),
    )

    assert answer["value"] == 3
    assert {group["group"]: group["value"] for group in answer["groups"]} == {b: 1, c: 2}


@pytest.mark.parametrize("metric", ["sum", "avg", "median", "min", "max"])
def test_a_first_hop_value_is_not_multiplied_by_its_via_rows(repo, seed, metric):
    world = _second_hop_world(seed)
    for client in world.clients[:2]:
        for _ in range(3):
            seed.edge(world.engagements[0], client, "for_client")

    scope = _scope(COL_A)
    plain = repo.aggregate(scope, _via_spec(world, metric=metric, attribute="price", via=None))
    hopped = repo.aggregate(scope, _via_spec(world, metric=metric, attribute="price"))

    assert hopped["value"] == plain["value"]
    assert hopped["counted"] == plain["counted"] == 4


def test_via_is_rejected_where_it_has_no_meaning(repo, seed):
    with pytest.raises(ValueError, match="already pins"):
        repo.aggregate(
            _scope(COL_A),
            AggregateSpec(metric="count", edge_type="uses", of="edge", dst_id="f_tool", via=Via("uses", "dst")),
        )
    with pytest.raises(ValueError, match="edge_type"):
        repo.aggregate(_scope(COL_A), AggregateSpec(metric="count", node_type="client", via=Via("uses")))
    with pytest.raises(ValueError, match="`on`"):
        repo.aggregate(
            _scope(COL_A),
            AggregateSpec(
                metric="count",
                edge_type="uses",
                of="edge",
                filters=(RangeFilter(AttributeRef("revenue", "far"), "gt", 1),),
            ),
        )


def test_row_attributes_show_the_value_and_leave_the_number_alone(repo, seed):
    world = _second_hop_world(seed)
    seed.claim(COL_B, world.engagements[0], reason="hidden")
    plain = repo.aggregate(_scope(COL_A), _via_spec(world, metric="sum", attribute="price"))

    shown = repo.aggregate(
        _scope(COL_A), _via_spec(world, metric="sum", attribute="price", row_attributes=("outcome", "reason"))
    )

    assert {k: v for k, v in shown.items() if k != "rows"} == {k: v for k, v in plain.items() if k != "rows"}
    assert [row["attributes"] for row in shown["rows"]] == [{"outcome": "lost"}] * 4


def test_a_conflicted_row_attribute_says_so(repo, seed):
    world = _second_hop_world(seed)
    seed.claim(COL_A, world.engagements[0], outcome="won")

    answer = repo.aggregate(_scope(COL_A), _via_spec(world, row_attributes=("outcome",)))

    attributes = {row["id"]: row["attributes"] for row in answer["rows"]}
    assert attributes[world.engagements[0]] == {"outcome": {"conflicted": True}}
    assert attributes[world.engagements[1]] == {"outcome": "lost"}


def test_a_final_value_wins_and_a_draft_only_value_is_left_out_unless_asked(repo, seed, monkeypatch):
    monkeypatch.setattr("src.graph_document_status.enabled", lambda: True)
    seed.node("product", price=100)
    mixed = seed.node("product", price=200)
    seed.claim(COL_A, mixed, document_status="DRAFT, not approved", price=999)
    draft_only = seed.node("product", corpus=None)
    seed.claim(COL_A, draft_only, document_status="Draft", price=50)
    spec = AggregateSpec(metric="sum", node_type="product", attribute="price")

    left_out = repo.aggregate(_scope(COL_A), spec)
    included = repo.aggregate(_scope(COL_A), AggregateSpec(**{**spec.__dict__, "include_provisional": True}))

    assert (left_out["value"], left_out["counted"], left_out["provisional"]) == (300, 2, 1)
    assert (included["value"], included["counted"], included["provisional"]) == (350, 3, 1)
    assert [row["id"] for row in included["rows"] if row.get("provisional")] == [draft_only]
    counted = repo.aggregate(_scope(COL_A), AggregateSpec(metric="count", node_type="product"))
    assert (counted["value"], counted["provisional"]) == (2, 1)
    client = seed.node("client", name="Acme")
    seed.edge(client, seed.node("tool", name="A"))
    seed.edge(client, seed.node("tool", name="B"), document_status="draft")
    sources = repo.aggregate(_scope(COL_A), AggregateSpec(metric="count", edge_type="uses", of="src"))
    assert (sources["value"], sources["provisional"]) == (1, 0)


def test_draft_only_far_values_and_second_hops_are_provisional_and_row_attributes_agree(repo, seed, monkeypatch):
    monkeypatch.setattr("src.graph_document_status.enabled", lambda: True)
    world = _second_hop_world(seed)
    draft_client = seed.node("client", corpus=None)
    seed.claim(COL_A, draft_client, document_status="Draft", revenue=70)
    seed.edge(world.engagements[3], draft_client, "for_client")
    seed.claim(COL_A, world.engagements[1], document_status="draft", outcome="won")
    seed.claim(COL_A, world.engagements[1], price="20")
    seed.claim(COL_A, world.engagements[2], won=True)
    seed.claim(COL_A, world.engagements[2], won="true")
    drafted_hop = seed.node("engagement", price=50, outcome="lost")
    seed.edge(drafted_hop, world.offering, "delivers")
    seed.edge(drafted_hop, seed.node("client", revenue=75), "for_client", document_status="draft")
    seed.edge(world.engagements[1], seed.node("client", revenue=75), "for_client", document_status="draft")
    in_range = (
        RangeFilter(AttributeRef("revenue", "far"), "gte", 50),
        RangeFilter(AttributeRef("revenue", "far"), "lt", 100),
    )
    spec = _via_spec(world, filters=in_range, row_attributes=("outcome", "price", "won"))

    left_out = repo.aggregate(_scope(COL_A), spec)
    included = repo.aggregate(_scope(COL_A), AggregateSpec(**{**spec.__dict__, "include_provisional": True}))

    assert (left_out["value"], left_out["counted"], left_out["provisional"]) == (2, 2, 2)
    assert {row["id"]: row["attributes"] for row in left_out["rows"]} == {
        world.engagements[1]: {"outcome": "lost", "price": 20},
        world.engagements[2]: {"outcome": "lost", "price": 30, "won": {"conflicted": True}},
    }
    assert (included["value"], included["provisional"]) == (4, 2)
    assert sorted(row["id"] for row in included["rows"] if row.get("provisional")) == sorted(
        [world.engagements[3], drafted_hop]
    )
