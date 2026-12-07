from __future__ import annotations

from unittest.mock import patch

import pytest
import sqlalchemy as sa

from src.facts.match_keys import identity_from_mapping
from tests.db_pg.test_graph_ingest_pg import _seed_chunk, _seed_collection, _seed_corpus_file, _seed_source_mapping

pytestmark = pytest.mark.pg_only

CORPUS_A = "col_a"
CORPUS_B = "col_b"
CORPUS_C = "col_c"
IDENTITY = identity_from_mapping(
    {"product": {"sku": True}, "supplier": {"former_name": "alias"}, "person": {"name": "person_name"}}
)


@pytest.fixture
def pg_env(tmp_path, monkeypatch, pg_engine_at_head):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine_at_head)
    _seed_collection(collection_id=CORPUS_A)
    _seed_collection(collection_id=CORPUS_B)
    _seed_collection(collection_id=CORPUS_C)
    return pg_engine_at_head


@pytest.fixture
def graph(pg_env):
    from src.repositories import graph_repo

    return graph_repo()


@pytest.fixture
def merges(pg_env):
    from src.repositories import graph_merge_repo

    return graph_merge_repo()


def _switches(*on: str):
    from app.switches import switch_value

    managed = {"graph_write_time_resolution", "graph_auto_reconcile", "graph_merge_tools", "graph_word_order_key"}
    return patch(
        "app.switches.switch_value",
        side_effect=lambda name: name in on if name in managed else switch_value(name),
    )


@pytest.fixture
def resolving():
    with (
        _switches("graph_write_time_resolution"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        yield


@pytest.fixture
def reconciling():
    with (
        _switches("graph_write_time_resolution", "graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        yield


def _doc(doc_id: str, text: str, corpus: str = CORPUS_A) -> str:
    file_id = f"cf_{doc_id}"
    _seed_corpus_file(corpus_id=corpus, file_id=file_id)
    _seed_chunk(corpus_id=corpus, file_id=file_id, text=text)
    _seed_source_mapping(corpus_id=corpus, file_id=file_id, source_doc_id=doc_id)
    return doc_id


def _node(node_id: str, doc: str, quote: str, **attrs) -> dict:
    return {"id": node_id, "type": node_id.split(":")[0], "attrs": attrs, "evidence": [{"doc_id": doc, "quote": quote}]}


def _mode(mode: str):
    return patch("src.sharepoint_access.scope._visibility_mode", return_value=mode)


@pytest.fixture
def all_evidence():
    with _mode("all_evidence"):
        yield


def _owners(pg_env) -> dict[str, str]:
    with pg_env.connect() as conn:
        return dict(conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases")).all())


def test_a_legal_form_variant_joins_the_existing_node_and_off_keeps_it_apart(pg_env, graph):
    one = _doc("d1", "Rowanby Alloys Ltd ships aluminium.")
    two = _doc("d2", "Rowanby Alloys Limited raised prices.")
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", one, "Rowanby Alloys Ltd ships aluminium.")])
    with _switches():
        graph.ingest_batch(
            nodes=[_node("supplier:rowanby-alloys-limited", two, "Rowanby Alloys Limited raised prices.")]
        )
    owners = _owners(pg_env)
    assert owners["supplier:rowanby-alloys-ltd"] != owners["supplier:rowanby-alloys-limited"]

    three = _doc("d3", "Rowanby Alloys Co opened a plant.")
    with (
        _switches("graph_write_time_resolution"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", one, "Rowanby Alloys Ltd ships aluminium.")])
        graph.ingest_batch(
            nodes=[_node("supplier:rowanby-alloys-limited", two, "Rowanby Alloys Limited raised prices.")]
        )
        report = graph.ingest_batch(
            nodes=[_node("supplier:rowanby-alloys-co", three, "Rowanby Alloys Co opened a plant.")]
        )
    owners = _owners(pg_env)
    assert report["resolution"]["not_attached"] == {"several_candidates": 1}
    assert owners["supplier:rowanby-alloys-co"] not in {
        owners["supplier:rowanby-alloys-ltd"],
        owners["supplier:rowanby-alloys-limited"],
    }


def test_attach_and_identifier_rules_join_names_in_one_collection(pg_env, graph, resolving):
    a = _doc("d1", "Rowanby Alloys Ltd ships aluminium. The Orchard Pack (SKU OMTP-6952106) is new.")
    b = _doc("d2", "Rowanby Alloys Limited raised prices. OMTP-6952106 | USD 640 |")
    graph.ingest_batch(
        nodes=[
            _node("supplier:rowanby-alloys-ltd", a, "Rowanby Alloys Ltd ships aluminium."),
            _node("product:orchard-pack", a, "The Orchard Pack (SKU OMTP-6952106) is new.", sku="OMTP-6952106"),
        ]
    )
    report = graph.ingest_batch(
        nodes=[
            _node("supplier:rowanby-alloys-limited", b, "Rowanby Alloys Limited raised prices."),
            _node("product:omtp-6952106", b, "OMTP-6952106 | USD 640 |"),
        ]
    )
    owners = _owners(pg_env)
    assert owners["supplier:rowanby-alloys-ltd"] == owners["supplier:rowanby-alloys-limited"]
    assert owners["product:orchard-pack"] == owners["product:omtp-6952106"]
    assert report["resolution"]["attached"] == {"strict_name": 1, "identifier": 1}
    assert report["subjects_created"] == 0
    assert graph.collection_stats_consistency_check(CORPUS_A)["consistent"]


def test_a_name_from_another_collection_joins_under_any_evidence(pg_env, graph, resolving):
    a = _doc("d1", "Rowanby Alloys Ltd ships aluminium.", corpus=CORPUS_A)
    b = _doc("d2", "Rowanby Alloys Limited raised prices.", corpus=CORPUS_B)
    with _mode("any_evidence"):
        graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", a, "Rowanby Alloys Ltd ships aluminium.")])
        report = graph.ingest_batch(
            nodes=[_node("supplier:rowanby-alloys-limited", b, "Rowanby Alloys Limited raised prices.")]
        )
    owners = _owners(pg_env)
    assert owners["supplier:rowanby-alloys-ltd"] == owners["supplier:rowanby-alloys-limited"]
    assert report["resolution"]["attached"] == {"strict_name": 1}
    assert report["resolution"]["not_attached"] == {}


def test_a_name_from_another_collection_never_joins_under_all_evidence_and_is_proposed(
    pg_env, graph, resolving, all_evidence
):
    a = _doc("d1", "Rowanby Alloys Ltd ships aluminium.", corpus=CORPUS_A)
    b = _doc("d2", "Rowanby Alloys Limited raised prices.", corpus=CORPUS_B)
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", a, "Rowanby Alloys Ltd ships aluminium.")])
    report = graph.ingest_batch(
        nodes=[_node("supplier:rowanby-alloys-limited", b, "Rowanby Alloys Limited raised prices.")]
    )
    owners = _owners(pg_env)
    assert owners["supplier:rowanby-alloys-ltd"] != owners["supplier:rowanby-alloys-limited"]
    assert report["resolution"]["not_attached"] == {"different_collection": 1}
    assert [i["reason"] for i in report["review_items"] if i.get("auto")] == ["strict_name:different_collection"]
    with pg_env.connect() as conn:
        corpora = (
            conn.execute(
                sa.text("SELECT DISTINCT corpus_id FROM claims WHERE fact_id = :id"),
                {"id": owners["supplier:rowanby-alloys-limited"]},
            )
            .scalars()
            .all()
        )
    assert corpora == [CORPUS_B]


def test_a_reviewed_merge_survives_re_extraction_and_the_orphan_sweep(pg_env, graph, merges, resolving):
    quote_a = "Northwind signed the deal."
    quote_b = "NW Trading renewed in spring."
    doc = _doc("d1", f"{quote_a} {quote_b}")
    graph.ingest_batch(nodes=[_node("client:northwind", doc, quote_a), _node("client:nw-trading", doc, quote_b)])
    owners = _owners(pg_env)
    merges.merge_nodes(
        canonical_id=owners["client:northwind"], merged_id=owners["client:nw-trading"], merged_by="admin1"
    )

    graph.ingest_batch(full_documents=[doc], nodes=[], orphan_sweep_grace_seconds=0)
    assert _owners(pg_env) == {}

    graph.ingest_batch(
        full_documents=[doc],
        nodes=[_node("client:northwind", doc, quote_a), _node("client:nw-trading", doc, quote_b)],
        orphan_sweep_grace_seconds=0,
    )
    owners = _owners(pg_env)
    assert owners["client:northwind"] == owners["client:nw-trading"]


def test_undo_keeps_names_apart_across_the_whole_cluster(pg_env, graph, merges, resolving):
    text = "Rowanby Alloys Ltd ships. Rowanby Alloys Limited sells. Rowanby Alloys Co opened."
    doc = _doc("d1", text)
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", doc, "Rowanby Alloys Ltd ships.")])
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-limited", doc, "Rowanby Alloys Limited sells.")])
    owners = _owners(pg_env)
    assert owners["supplier:rowanby-alloys-ltd"] == owners["supplier:rowanby-alloys-limited"]

    fact_id = owners["supplier:rowanby-alloys-ltd"]
    with pg_env.connect() as conn:
        claim = conn.execute(
            sa.text("SELECT id FROM claims WHERE fact_id = :id AND quote = 'Rowanby Alloys Limited sells.'"),
            {"id": fact_id},
        ).scalar()
    with _switches("graph_merge_tools"):
        merges.separate(
            node_id=fact_id, separated_by="admin1", aliases=["supplier:rowanby-alloys-limited"], claim_ids=[claim]
        )
    report = graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-co", doc, "Rowanby Alloys Co opened.")])
    owners = _owners(pg_env)
    assert owners["supplier:rowanby-alloys-ltd"] != owners["supplier:rowanby-alloys-limited"]
    assert owners["supplier:rowanby-alloys-co"] not in {
        owners["supplier:rowanby-alloys-ltd"],
        owners["supplier:rowanby-alloys-limited"],
    }
    assert report["resolution"]["not_attached"] == {"several_candidates": 1}


def test_an_initial_attaches_only_while_one_person_matches(pg_env, graph, resolving):
    doc = _doc("d1", "Quinn Nakamura leads. Q. Nakamura reviewed. Qiana Nakamura joined.")
    graph.ingest_batch(nodes=[_node("person:quinn-nakamura", doc, "Quinn Nakamura leads.", name="Quinn Nakamura")])
    first = graph.ingest_batch(nodes=[_node("person:q-nakamura", doc, "Q. Nakamura reviewed.", name="Q. Nakamura")])
    owners = _owners(pg_env)
    assert owners["person:q-nakamura"] == owners["person:quinn-nakamura"]
    assert first["resolution"]["attached"] == {"person_initial": 1}

    later = graph.ingest_batch(
        nodes=[_node("person:qiana-nakamura", doc, "Qiana Nakamura joined.", name="Qiana Nakamura")]
    )
    owners = _owners(pg_env)
    assert owners["person:qiana-nakamura"] != owners["person:quinn-nakamura"]
    assert [i["reason"] for i in later["review_items"] if i.get("auto")] == ["person_initial_ambiguous"]
    with pg_env.connect() as conn:
        rule = conn.execute(
            sa.text(
                "SELECT rule FROM node_match_keys WHERE natural_key = 'person:q-nakamura' AND key_kind = 'person_initial'"
            )
        ).scalar()
    assert rule == "person_initial_ambiguous"


def test_reconcile_merges_existing_nodes_once_an_identifier_links_them(pg_env, graph, reconciling):
    doc = _doc("d1", "Orchard Pack | USD 600 | OMTP-6952106 | USD 640 | The Orchard Pack (SKU OMTP-6952106) is new.")
    graph.ingest_batch(nodes=[_node("product:orchard-pack", doc, "Orchard Pack | USD 600 |")])
    graph.ingest_batch(nodes=[_node("product:omtp-6952106", doc, "OMTP-6952106 | USD 640 |")])
    owners = _owners(pg_env)
    assert owners["product:orchard-pack"] != owners["product:omtp-6952106"]

    report = graph.ingest_batch(
        nodes=[_node("product:orchard-pack", doc, "The Orchard Pack (SKU OMTP-6952106) is new.", sku="OMTP-6952106")]
    )
    owners = _owners(pg_env)
    assert owners["product:orchard-pack"] == owners["product:omtp-6952106"]
    assert report["resolution"]["merged"] == {"identifier": 1}
    assert graph.collection_stats_consistency_check(CORPUS_A)["consistent"]
    with pg_env.connect() as conn:
        applied_by = conn.execute(sa.text("SELECT applied_by FROM graph_merge_log")).scalar()
        actor = conn.execute(
            sa.text("SELECT user_id FROM audit_log WHERE action = 'graph.merge' ORDER BY timestamp DESC LIMIT 1")
        ).scalar()
    assert applied_by == actor == "system:graph-resolver:identifier"


def test_a_reviewed_merge_across_collections_survives_re_extraction_only_within_its_collections(
    pg_env, graph, merges, resolving, all_evidence
):
    quote_a = "Northwind signed the deal."
    quote_b = "NW Trading renewed in spring."
    a = _doc("d1", quote_a, corpus=CORPUS_A)
    b = _doc("d2", quote_b, corpus=CORPUS_B)
    graph.ingest_batch(nodes=[_node("client:northwind", a, quote_a)])
    graph.ingest_batch(nodes=[_node("client:nw-trading", b, quote_b)])
    owners = _owners(pg_env)
    merges.merge_nodes(
        canonical_id=owners["client:northwind"],
        merged_id=owners["client:nw-trading"],
        merged_by="admin1",
        allow_disjoint=True,
    )
    graph.ingest_batch(full_documents=[a, b], nodes=[], orphan_sweep_grace_seconds=0)
    assert _owners(pg_env) == {}

    graph.ingest_batch(full_documents=[a], nodes=[_node("client:northwind", a, quote_a)])
    report = graph.ingest_batch(full_documents=[b], nodes=[_node("client:nw-trading", b, quote_b)])
    owners = _owners(pg_env)
    assert owners["client:northwind"] == owners["client:nw-trading"]
    assert report["resolution"]["attached"] == {"reviewed_merge": 1}

    c = _doc("d3", "Northwind Ltd opened an office.", corpus=CORPUS_C)
    outside = graph.ingest_batch(nodes=[_node("client:northwind-ltd", c, "Northwind Ltd opened an office.")])
    assert _owners(pg_env)["client:northwind-ltd"] != owners["client:northwind"]
    assert outside["resolution"]["not_attached"] == {"different_collection": 1}


def test_deleting_a_document_forgets_its_names_but_re_extraction_keeps_them(pg_env, graph, merges, resolving):
    text = "Rowanby Alloys Ltd ships. Rowanby Alloys Limited sells."
    doc = _doc("d1", text)
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", doc, "Rowanby Alloys Ltd ships.")])
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-limited", doc, "Rowanby Alloys Limited sells.")])
    fact_id = _owners(pg_env)["supplier:rowanby-alloys-ltd"]
    with pg_env.connect() as conn:
        claim = conn.execute(
            sa.text("SELECT id FROM claims WHERE fact_id = :id AND quote = 'Rowanby Alloys Limited sells.'"),
            {"id": fact_id},
        ).scalar()
    merges.separate(
        node_id=fact_id, separated_by="admin1", aliases=["supplier:rowanby-alloys-limited"], claim_ids=[claim]
    )

    def stored() -> tuple[int, int]:
        with pg_env.connect() as conn:
            keys = conn.execute(sa.text("SELECT COUNT(*) FROM node_match_keys")).scalar()
            apart = conn.execute(sa.text("SELECT COUNT(*) FROM graph_keep_apart")).scalar()
        return keys, apart

    graph.ingest_batch(full_documents=[doc], nodes=[], orphan_sweep_grace_seconds=0)
    keys, apart = stored()
    assert keys > 0 and apart == 2

    with pg_env.begin() as conn:
        conn.execute(sa.text("DELETE FROM corpus_files WHERE id = 'cf_d1'"))
    assert stored() == (0, 0)


def test_attach_never_repoints_an_alias_another_ingest_just_wrote(pg_env, graph):
    from src.repositories import graph_resolution_pg

    doc = _doc("d1", "Rowanby Alloys Ltd ships. Rowanby Alloys Limited sells.")
    graph.ingest_batch(
        nodes=[
            _node("supplier:rowanby-alloys-ltd", doc, "Rowanby Alloys Ltd ships."),
            _node("supplier:rowanby-alloys-limited", doc, "Rowanby Alloys Limited sells."),
        ]
    )
    owners = _owners(pg_env)
    found = graph_resolution_pg.Resolution(fact_id=owners["supplier:rowanby-alloys-ltd"], rule="strict_name")
    with pg_env.begin() as conn:
        result = graph_resolution_pg.attach_alias(conn, found, "supplier", "supplier:rowanby-alloys-limited")
    assert result["fact_id"] == owners["supplier:rowanby-alloys-limited"]
    assert result["attached_by"] is None
    assert _owners(pg_env) == owners


def test_reconcile_over_its_cap_with_refused_merges_keeps_collection_stats_consistent(pg_env, graph):
    lines = {
        name: f"{sku} {name.title()} Pack | USD 600 |"
        for name, sku in (("alpha", "AP-1"), ("beta", "BP-2"), ("gamma", "GP-3"))
    }
    doc = _doc("d1", " ".join([*lines.values(), "Gamma price list GP-3 | USD 640 |", "Alpha AP-1 BP-2 GP-3 specs."]))
    first = []
    for name, sku in (("alpha", "AP-1"), ("beta", "BP-2"), ("gamma", "GP-3")):
        same = name != "gamma"
        first.append(_node(f"product:{name}-pack", doc, lines[name], list_price_usd=600))
        sku_quote = lines[name] if same else "Gamma price list GP-3 | USD 640 |"
        first.append(_node(f"product:{sku.lower()}", doc, sku_quote, list_price_usd=640))
    with (
        _switches("graph_write_time_resolution"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        graph.ingest_batch(nodes=first)
    with (
        _switches("graph_write_time_resolution", "graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
        patch("src.repositories.graph_resolution_pg.MAX_AUTO_MERGES_PER_BATCH", 2),
    ):
        report = graph.ingest_batch(
            nodes=[
                _node(f"product:{name}-pack", doc, "Alpha AP-1 BP-2 GP-3 specs.", sku=sku)
                for name, sku in (("alpha", "AP-1"), ("beta", "BP-2"), ("gamma", "GP-3"))
            ]
        )
    res = report["resolution"]
    assert res["merges_over_cap"] == 1
    assert res["merges_refused"] >= 1
    assert sum(res["merged"].values()) + res["merges_refused"] == 2
    assert {i["reason"].split(":")[-1] for i in report["review_items"] if i.get("auto")} >= {"over_cap"}
    assert graph.collection_stats_consistency_check(CORPUS_A)["consistent"]


@pytest.mark.parametrize("mode", ["any_evidence", "all_evidence"])
def test_reconcile_crosses_collections_only_under_any_evidence(pg_env, graph, mode):
    name = _doc("d1", "Orchard Pack | USD 600 | The Orchard Pack (SKU OMTP-6952106) is new.", corpus=CORPUS_A)
    sku = _doc("d2", "OMTP-6952106 | USD 640 |", corpus=CORPUS_B)
    with (
        _switches("graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
        _mode(mode),
    ):
        graph.ingest_batch(nodes=[_node("product:orchard-pack", name, "Orchard Pack | USD 600 |")])
        graph.ingest_batch(nodes=[_node("product:omtp-6952106", sku, "OMTP-6952106 | USD 640 |")])
        report = graph.ingest_batch(
            nodes=[
                _node("product:orchard-pack", name, "The Orchard Pack (SKU OMTP-6952106) is new.", sku="OMTP-6952106")
            ]
        )
    merged = len(set(_owners(pg_env).values())) == 1
    reasons = [i["reason"] for i in report["review_items"] if i.get("auto")]
    if mode == "any_evidence":
        assert merged and report["resolution"]["merged"] == {"identifier": 1}
        assert reasons == []
    else:
        assert not merged and report["resolution"]["merged"] == {}
        assert reasons == ["identifier:different_collection"]


def test_reconcile_works_without_write_time_attach(pg_env, graph):
    doc = _doc("d1", "Orchard Pack | USD 600 | OMTP-6952106 | USD 640 | The Orchard Pack (SKU OMTP-6952106) is new.")
    with (
        _switches("graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        graph.ingest_batch(nodes=[_node("product:orchard-pack", doc, "Orchard Pack | USD 600 |")])
        graph.ingest_batch(nodes=[_node("product:omtp-6952106", doc, "OMTP-6952106 | USD 640 |")])
        assert len(set(_owners(pg_env).values())) == 2
        report = graph.ingest_batch(
            nodes=[
                _node("product:orchard-pack", doc, "The Orchard Pack (SKU OMTP-6952106) is new.", sku="OMTP-6952106")
            ]
        )
    assert len(set(_owners(pg_env).values())) == 1
    assert report["resolution"]["attached"] == {}
    assert report["resolution"]["merged"] == {"identifier": 1}


def _fact_ids(order: str):
    from types import SimpleNamespace

    counter = iter(range(1, 10_000))

    def token_hex(_n: int = 8) -> str:
        step = next(counter)
        return f"{step if order == 'ascending' else 0xFFFFFFFF - step:016x}"

    return patch("src.repositories.graph_pg.secrets", SimpleNamespace(token_hex=token_hex))


def _reconciling_only():
    return (
        _switches("graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    )


def test_a_legal_form_pair_merges_although_its_names_differ_but_other_attribute_conflicts_still_refuse(pg_env, graph):
    quote = "Foxglove Fasteners GmbH and Bramble Bolts Ltd supply bolts."
    doc = _doc("d1", quote)
    switches, identity = _reconciling_only()
    with switches, identity:
        report = graph.ingest_batch(
            nodes=[
                _node("supplier:foxglove-fasteners", doc, quote, name="Foxglove Fasteners"),
                _node("supplier:foxglove-fasteners-gmbh", doc, quote, name="Foxglove Fasteners GmbH"),
                _node("supplier:bramble-bolts", doc, quote, country="DE"),
                _node("supplier:bramble-bolts-ltd", doc, quote, country="AT"),
            ]
        )
    owners = _owners(pg_env)
    fox = owners["supplier:foxglove-fasteners"]
    assert owners["supplier:foxglove-fasteners-gmbh"] == fox
    assert owners["supplier:bramble-bolts"] != owners["supplier:bramble-bolts-ltd"]
    assert report["resolution"]["merged"] == {"strict_name": 1}
    assert report["resolution"]["merges_refused"] == 1
    with pg_env.connect() as conn:
        names = conn.execute(sa.text("SELECT attrs->>'name' FROM claims WHERE fact_id = :id"), {"id": fox}).scalars()
        assert list(names) == ["Foxglove Fasteners"]


def test_a_canonical_that_nests_with_no_one_still_lets_the_compatible_pair_merge(pg_env, graph, all_evidence):
    ops = _doc("d1", "Bracken Foams ships foam.", corpus=CORPUS_A)
    everyone = _doc("d2", "Bracken Foams GmbH is a supplier.", corpus=CORPUS_B)
    finance = _doc("d3", "Bracken Foams GmbH invoiced. Bracken Foams Gesellschaft was paid.", corpus=CORPUS_C)
    switches, identity = _reconciling_only()
    with switches, identity, _fact_ids("descending"):
        report = graph.ingest_batch(
            nodes=[
                _node("supplier:bracken-foams", ops, "Bracken Foams ships foam."),
                {
                    "id": "supplier:bracken-foams-gmbh",
                    "type": "supplier",
                    "attrs": {},
                    "evidence": [
                        {"doc_id": everyone, "quote": "Bracken Foams GmbH is a supplier."},
                        {"doc_id": finance, "quote": "Bracken Foams GmbH invoiced."},
                    ],
                },
                _node("supplier:bracken-foams-gesellschaft", finance, "Bracken Foams Gesellschaft was paid."),
            ]
        )
    owners = _owners(pg_env)
    assert owners["supplier:bracken-foams-gmbh"] == owners["supplier:bracken-foams-gesellschaft"]
    assert owners["supplier:bracken-foams"] != owners["supplier:bracken-foams-gmbh"]
    with pg_env.connect() as conn:
        merges = conn.execute(sa.text("SELECT COUNT(*) FROM graph_merge_log WHERE kind = 'merge'")).scalar()
    assert merges == 1
    assert report["resolution"]["merges_refused"] == 0


@pytest.mark.parametrize("order", ["ascending", "descending"])
def test_the_same_input_gives_the_same_merges_whatever_order_fact_ids_take(pg_env, graph, all_evidence, order):
    x = _doc("d1", "Alder Ltd ships. Alder signed.", corpus=CORPUS_A)
    y = _doc("d2", "Alder renewed. Alder Limited paid.", corpus=CORPUS_B)
    switches, identity = _reconciling_only()
    with switches, identity, _fact_ids(order):
        report = graph.ingest_batch(
            nodes=[
                _node("supplier:alder-ltd", x, "Alder Ltd ships."),
                {
                    "id": "supplier:alder",
                    "type": "supplier",
                    "attrs": {},
                    "evidence": [{"doc_id": x, "quote": "Alder signed."}, {"doc_id": y, "quote": "Alder renewed."}],
                },
                _node("supplier:alder-limited", y, "Alder Limited paid."),
            ]
        )
    owners = _owners(pg_env)
    assert owners["supplier:alder"] == owners["supplier:alder-limited"]
    assert owners["supplier:alder-ltd"] != owners["supplier:alder"]
    assert report["resolution"]["merged"] == {"strict_name": 1}


def test_evidence_the_gate_rejects_leaves_no_keys_behind(pg_env, graph, resolving):
    doc = _doc("d1", "OMTP-6952106 | USD 640 |")
    report = graph.ingest_batch(
        nodes=[_node("product:orchard-pack", doc, "The Orchard Pack is not in this document.", sku="OMTP-6952106")]
    )
    assert report["claims_written"] == 0
    with pg_env.connect() as conn:
        keys = conn.execute(sa.text("SELECT COUNT(*) FROM node_match_keys")).scalar()
    assert keys == 0
    later = graph.ingest_batch(nodes=[_node("product:omtp-6952106", doc, "OMTP-6952106 | USD 640 |")])
    owners = _owners(pg_env)
    assert owners["product:omtp-6952106"] != owners["product:orchard-pack"]
    assert later["resolution"]["attached"] == {}


def test_an_attach_whose_evidence_is_all_rejected_is_undone(pg_env, graph, resolving):
    doc = _doc("d1", "Rowanby Alloys Ltd ships aluminium.")
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", doc, "Rowanby Alloys Ltd ships aluminium.")])
    report = graph.ingest_batch(
        nodes=[_node("supplier:rowanby-alloys-limited", doc, "Rowanby Alloys Limited is not in this document.")]
    )
    assert report["resolution"]["attached"] == {"strict_name": 1}
    assert report["resolution"]["attaches_dropped"] == 1
    assert set(_owners(pg_env)) == {"supplier:rowanby-alloys-ltd"}


def test_readers_of_one_collection_see_only_their_evidence_on_a_node_merged_across_collections(
    state_backend, seeded_app_both, monkeypatch
):
    if state_backend != "pg":
        pytest.skip("PG-only")
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    from app.auth.jwt import create_access_token
    from app.resource_types import ResourceType
    from src.repositories import (
        corpus_files_repo,
        file_corpora_repo,
        graph_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    sides = {
        "x": ("analyst1", "Rowanby Alloys Ltd booked revenue of 100.", "Xavier Hale leads Rowanby."),
        "y": ("yreader", "Rowanby Alloys Limited margin was 41.3 percent.", "Yolanda Price advises Rowanby."),
    }
    users_repo().create(id="yreader", email="yreader@test.com", name="Y Reader")
    corpora = {}
    for side, (user, *texts) in sides.items():
        corpus = file_corpora_repo().create(name=side, slug=f"side-{side}", description=None, created_by="admin1")
        file_id = corpus_files_repo().add(
            corpus_id=corpus,
            filename=f"{side}.md",
            sha256=f"sha-{side}",
            file_type="md",
            size_bytes=64,
            storage_path=f"/blobs/{side}.md",
        )
        _seed_chunk(corpus_id=corpus, file_id=file_id, text=" ".join(texts))
        _seed_source_mapping(corpus_id=corpus, file_id=file_id, source_doc_id=f"doc-{side}")
        with graph_repo()._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE corpus_files SET processing_status = 'indexed' WHERE id = :id"), {"id": file_id}
            )
        group = user_groups_repo().ensure(name=f"side-{side}", created_by="test")["id"]
        user_group_members_repo().add_member(user, group, source="admin")
        resource_grants_repo().ensure_grant(group, ResourceType.COLLECTION.value, corpus, assigned_by="admin1")
        corpora[side] = corpus

    batches = {
        "x": ("supplier:rowanby-alloys-ltd", {"revenue": 100}, "person:xavier-hale", "leads"),
        "y": ("supplier:rowanby-alloys-limited", {"margin_pct": 41.3}, "person:yolanda-price", "advises"),
    }
    repo = graph_repo()
    with (
        _switches("graph_write_time_resolution", "graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
        _mode("any_evidence"),
    ):
        for side, (supplier, attrs, person, edge) in batches.items():
            _, fact, link = sides[side]
            doc = f"doc-{side}"
            repo.ingest_batch(
                nodes=[
                    {"id": supplier, "type": "supplier", "attrs": attrs, "evidence": [{"doc_id": doc, "quote": fact}]},
                    {"id": person, "type": "person", "attrs": {}, "evidence": [{"doc_id": doc, "quote": link}]},
                ],
                edges=[{"src": person, "dst": supplier, "type": edge, "evidence": [{"doc_id": doc, "quote": link}]}],
            )
    with repo._engine.connect() as conn:
        owners = dict(conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases")).all())
    node = owners["supplier:rowanby-alloys-ltd"]
    assert owners["supplier:rowanby-alloys-limited"] == node

    client = seeded_app_both["client"]
    reads = [
        ("GET", "/api/graph/type-map", None),
        ("POST", "/api/graph/search", {"type": "supplier", "include_claims": 3}),
        ("POST", "/api/graph/search", {"q": "rowanby", "include_claims": 3}),
        ("GET", f"/api/graph/{node}/claims", None),
        ("POST", "/api/graph/neighbors", {"subject_id": node, "include_claims": 3}),
        ("POST", "/api/graph/edges", {"edge_type": "leads", "include_claims": 3}),
        ("POST", "/api/graph/edges", {"edge_type": "advises", "include_claims": 3}),
        ("POST", "/api/graph/aggregate", {"metric": "sum", "type": "supplier", "attribute": "revenue"}),
        ("POST", "/api/graph/aggregate", {"metric": "sum", "type": "supplier", "attribute": "margin_pct"}),
        ("POST", "/api/graph/aggregate", {"metric": "count", "edge_type": "advises", "dst_id": node}),
        ("POST", "/api/graph/aggregate", {"metric": "count", "edge_type": "leads", "dst_id": node}),
    ]
    markers = {
        "x": ["revenue of 100", "rowanby-alloys-ltd", "Xavier", "leads", corpora["x"]],
        "y": ["41.3", "rowanby-alloys-limited", "Yolanda", "advises", corpora["y"]],
    }
    with patch("src.sharepoint_access.graph_aggregate.enabled", return_value=True):
        for side, other in (("x", "y"), ("y", "x")):
            user = sides[side][0]
            headers = {"Authorization": f"Bearer {create_access_token(user, f'{user}@test.com')}"}
            bodies = []
            for method, path, body in reads:
                resp = client.request(method, path, json=body, headers=headers)
                assert resp.status_code == 200, (side, path, resp.text)
                bodies.append(resp.text)
            seen = "\n".join(bodies)
            assert [m for m in markers[other] if m in seen] == [], side
            assert all(m in seen for m in markers[side]), side


def test_the_plan_lists_rule_matches_and_write_keys_records_them(pg_env, graph, tmp_path):
    import json

    from scripts.facts_resolution_plan import main as plan_main

    doc = _doc("d1", "Rowanby Alloys Ltd ships. Rowanby Alloys Limited sells. OMTP-6952106 | USD 640 |")
    with _switches():
        graph.ingest_batch(
            nodes=[
                _node("supplier:rowanby-alloys-ltd", doc, "Rowanby Alloys Ltd ships."),
                _node("supplier:rowanby-alloys-limited", doc, "Rowanby Alloys Limited sells."),
                _node("product:omtp-6952106", doc, "OMTP-6952106 | USD 640 |", sku="OMTP-6952106"),
            ]
        )
    out = tmp_path / "plan.json"
    dsn = str(pg_env.url.render_as_string(hide_password=False))
    code = plan_main(["--dsn", dsn, "--out", str(out), "--identity", "product.sku=true", "--write-keys"])

    plan = json.loads(out.read_text())
    assert code == 0
    assert plan["totals"] == {"merges": 1, "nodes_to_remove": 1, "disjoint": 0}
    assert plan["merges"][0]["rules"] == ["strict_name"]
    assert _owners(pg_env)["supplier:rowanby-alloys-ltd"] != _owners(pg_env)["supplier:rowanby-alloys-limited"]
    with pg_env.connect() as conn:
        keys = conn.execute(sa.text("SELECT COUNT(DISTINCT natural_key) FROM node_match_keys")).scalar()
    assert keys == 3


def test_reconcile_joins_a_name_whose_words_turn_around_unless_identifiers_differ(pg_env, graph):
    doc = _doc(
        "d1",
        "Grade-B Ripstop Polyester is used. Ripstop Polyester Grade-B costs more. "
        "Halden Rain Shell has SKU HRS-1. Rain Shell Halden has SKU RSH-2.",
    )
    with (
        _switches("graph_auto_reconcile", "graph_word_order_key"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        graph.ingest_batch(
            nodes=[
                _node("material:grade-b-ripstop-polyester", doc, "Grade-B Ripstop Polyester is used."),
                _node("product:halden-rain-shell", doc, "Halden Rain Shell has SKU HRS-1.", sku="HRS-1"),
            ]
        )
        report = graph.ingest_batch(
            nodes=[
                _node("material:ripstop-polyester-grade-b", doc, "Ripstop Polyester Grade-B costs more."),
                _node("product:rain-shell-halden", doc, "Rain Shell Halden has SKU RSH-2.", sku="RSH-2"),
            ]
        )
    owners = _owners(pg_env)
    assert owners["material:grade-b-ripstop-polyester"] == owners["material:ripstop-polyester-grade-b"]
    assert owners["product:halden-rain-shell"] != owners["product:rain-shell-halden"]
    assert report["resolution"]["merged"] == {"word_order": 1}
    assert report["resolution"]["proposed"] == 1


def test_reconcile_keeps_related_rotations_apart_and_joins_a_code_to_its_own_product(pg_env, graph):
    text = "Alpine Lake Tent replaces Lake Tent Alpine. Lake Tent Alpine has SKU LTA-100. LTA-100 ships."
    doc = _doc("d1", text)
    with (
        _switches("graph_write_time_resolution", "graph_auto_reconcile", "graph_word_order_key"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        report = graph.ingest_batch(
            nodes=[
                _node("product:alpine-lake-tent", doc, "Alpine Lake Tent replaces Lake Tent Alpine."),
                _node("product:lake-tent-alpine", doc, "Lake Tent Alpine has SKU LTA-100.", sku="LTA-100"),
                _node("product:lta-100", doc, "LTA-100 ships."),
            ],
            edges=[
                {
                    "src": "product:alpine-lake-tent",
                    "dst": "product:lake-tent-alpine",
                    "type": "replaces",
                    "evidence": [{"doc_id": doc, "quote": "Alpine Lake Tent replaces Lake Tent Alpine."}],
                },
                {"src": ["product:lta-100"], "dst": "product:lake-tent-alpine"},
            ],
        )
    owners = _owners(pg_env)
    assert owners["product:lta-100"] == owners["product:lake-tent-alpine"]
    assert owners["product:alpine-lake-tent"] != owners["product:lake-tent-alpine"]
    assert report["resolution"]["proposed"] == 1


def test_values_of_two_different_identifiers_never_join(pg_env, graph):
    identity = identity_from_mapping({"product": {"sku": True, "serial_number": True}})
    one = _doc("d1", "The Orchard Pack has SKU 42.")
    two = _doc("d2", "The Marine Kit has serial number 42.")
    with (
        _switches("graph_write_time_resolution"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=identity),
    ):
        graph.ingest_batch(nodes=[_node("product:orchard-pack", one, "The Orchard Pack has SKU 42.", sku="42")])
        report = graph.ingest_batch(
            nodes=[_node("product:marine-kit", two, "The Marine Kit has serial number 42.", serial_number="42")]
        )
    owners = _owners(pg_env)
    assert owners["product:orchard-pack"] != owners["product:marine-kit"]
    assert report["resolution"]["attached"] == {}


def test_a_name_match_with_a_different_identifier_goes_to_review(pg_env, graph):
    identity = identity_from_mapping({"supplier": {"registration_id": True}})
    one = _doc("d1", "Acme Ltd is registered as REG-001.")
    two = _doc("d2", "Acme Inc is registered as REG-002.")
    with (
        _switches("graph_write_time_resolution"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=identity),
    ):
        graph.ingest_batch(
            nodes=[_node("supplier:acme-ltd", one, "Acme Ltd is registered as REG-001.", registration_id="REG-001")]
        )
        report = graph.ingest_batch(
            nodes=[_node("supplier:acme-inc", two, "Acme Inc is registered as REG-002.", registration_id="REG-002")]
        )
    owners = _owners(pg_env)
    assert owners["supplier:acme-ltd"] != owners["supplier:acme-inc"]
    assert report["resolution"]["not_attached"] == {"identifier_conflict": 1}
    assert report["resolution"]["proposed"] == 1


def test_a_rejected_row_for_a_known_name_adds_no_identifier_key(pg_env, graph, resolving):
    doc = _doc("d1", "The Orchard Pack ships in spring.")
    graph.ingest_batch(nodes=[_node("product:orchard-pack", doc, "The Orchard Pack ships in spring.")])
    rejected = graph.ingest_batch(
        nodes=[_node("product:orchard-pack", doc, "Orchard Pack OMTP-1 is not here.", sku="OMTP-1")]
    )
    assert rejected["claims_written"] == 0
    same_batch = graph.ingest_batch(
        nodes=[
            _node("product:orchard-pack", doc, "The Orchard Pack ships in spring.", sku="VALID-1"),
            _node("product:orchard-pack", doc, "Orchard Pack BAD-123 is not here.", sku="BAD-123"),
        ]
    )
    assert [r["reason"] for r in same_batch["claims_rejected"]] == ["verbatim_gate_failed"]
    other = _doc("d2", "OMTP-1 | USD 9 | BAD-123 | USD 4 |")
    graph.ingest_batch(
        nodes=[
            _node("product:omtp-1", other, "OMTP-1 | USD 9 |", sku="OMTP-1"),
            _node("product:bad-123", other, "BAD-123 | USD 4 |", sku="BAD-123"),
        ]
    )
    owners = _owners(pg_env)
    assert owners["product:omtp-1"] != owners["product:orchard-pack"]
    assert owners["product:bad-123"] != owners["product:orchard-pack"]


def test_a_keep_apart_recorded_after_planning_stops_the_planned_merge(pg_env, graph):
    from src.repositories import graph_resolution_pg as resolution

    doc = _doc("d1", "Rowanby Alloys Ltd ships. Rowanby Alloys Limited sells.")
    original = resolution._apply_reconcile

    def separated_before_apply(entries, proposals):
        with pg_env.begin() as conn:
            resolution.record_keep_apart(
                conn,
                "supplier",
                ["supplier:rowanby-alloys-ltd"],
                ["supplier:rowanby-alloys-limited"],
                created_by="admin1",
                merge_log_id=None,
            )
        return original(entries, proposals)

    with (
        _switches("graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
        patch.object(resolution, "_apply_reconcile", side_effect=separated_before_apply),
    ):
        report = graph.ingest_batch(
            nodes=[
                _node("supplier:rowanby-alloys-ltd", doc, "Rowanby Alloys Ltd ships."),
                _node("supplier:rowanby-alloys-limited", doc, "Rowanby Alloys Limited sells."),
            ]
        )
    owners = _owners(pg_env)
    assert owners["supplier:rowanby-alloys-ltd"] != owners["supplier:rowanby-alloys-limited"]
    assert report["resolution"]["merges_refused"] == 1


def test_a_merge_made_before_the_upgrade_survives_re_extraction_after_the_key_backfill(pg_env, graph, merges, tmp_path):
    from scripts.facts_resolution_plan import main as plan_main

    quote_a = "Northwind signed the deal."
    quote_b = "NW Trading renewed in spring."
    doc = _doc("d1", f"{quote_a} {quote_b}")
    graph.ingest_batch(nodes=[_node("client:northwind", doc, quote_a), _node("client:nw-trading", doc, quote_b)])
    owners = _owners(pg_env)
    merges.merge_nodes(
        canonical_id=owners["client:northwind"], merged_id=owners["client:nw-trading"], merged_by="admin1"
    )
    with pg_env.begin() as conn:
        conn.execute(sa.text("DELETE FROM node_match_keys"))
        conn.execute(sa.text("DELETE FROM node_match_key_sources"))

    dsn = str(pg_env.url.render_as_string(hide_password=False))
    assert plan_main(["--dsn", dsn, "--out", str(tmp_path / "plan.json"), "--write-keys"]) == 0

    with (
        _switches("graph_write_time_resolution"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        graph.ingest_batch(full_documents=[doc], nodes=[], orphan_sweep_grace_seconds=0)
        graph.ingest_batch(
            full_documents=[doc],
            nodes=[_node("client:northwind", doc, quote_a), _node("client:nw-trading", doc, quote_b)],
            orphan_sweep_grace_seconds=0,
        )
    owners = _owners(pg_env)
    assert owners["client:northwind"] == owners["client:nw-trading"]


def test_deleting_a_document_then_sweeping_forgets_its_keep_apart(pg_env, graph, merges, resolving):
    from src.repositories import corpus_files_repo

    doc = _doc("d1", "Rowanby Alloys Ltd ships. Rowanby Alloys Limited sells.")
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", doc, "Rowanby Alloys Ltd ships.")])
    graph.ingest_batch(nodes=[_node("supplier:rowanby-alloys-limited", doc, "Rowanby Alloys Limited sells.")])
    fact_id = _owners(pg_env)["supplier:rowanby-alloys-ltd"]
    with pg_env.connect() as conn:
        claim = conn.execute(
            sa.text("SELECT id FROM claims WHERE fact_id = :id AND quote = 'Rowanby Alloys Limited sells.'"),
            {"id": fact_id},
        ).scalar()
    merges.separate(
        node_id=fact_id, separated_by="admin1", aliases=["supplier:rowanby-alloys-limited"], claim_ids=[claim]
    )

    corpus_files_repo().delete("cf_d1")
    graph.sweep_orphans(grace_seconds=0)
    with pg_env.connect() as conn:
        left = conn.execute(
            sa.text("SELECT (SELECT COUNT(*) FROM node_aliases) + (SELECT COUNT(*) FROM graph_keep_apart)")
        ).scalar()
    assert left == 0


def test_rebuild_keys_replaces_stale_fragment_keys_and_keeps_a_reviewed_merge_key(pg_env, graph, tmp_path):
    from scripts.facts_resolution_plan import main as plan_main

    doc = _doc("d1", "Zürich GmbH ships.")
    graph.ingest_batch(nodes=[_node("supplier:zürich-gmbh", doc, "Zürich GmbH ships.")])
    natural_key = "supplier:zürich-gmbh"
    with pg_env.begin() as conn:
        for kind, value, rule, collections in [
            ("name", "z-rich", "strict_name", None),
            ("words", "gmbh-z-rich", "word_order", None),
            ("merge", "m1", "reviewed_merge", [CORPUS_A]),
        ]:
            conn.execute(
                sa.text(
                    "INSERT INTO node_match_keys (type, key_kind, key_value, natural_key, rule, automatic, collections) "
                    "VALUES ('supplier', :kind, :value, :nk, :rule, true, :collections)"
                ),
                {"kind": kind, "value": value, "nk": natural_key, "rule": rule, "collections": collections},
            )
        conn.execute(
            sa.text(
                "INSERT INTO node_match_keys (type, key_kind, key_value, natural_key, rule, automatic) "
                "VALUES ('supplier', 'name', 'g-st', 'supplier:gäst-ltd', 'strict_name', true)"
            )
        )
    dsn = str(pg_env.url.render_as_string(hide_password=False))
    out = str(tmp_path / "plan.json")

    def stored() -> set[tuple[str, str]]:
        with pg_env.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT key_kind, key_value FROM node_match_keys WHERE natural_key = :nk"), {"nk": natural_key}
            )
            return set(rows.all())

    assert plan_main(["--dsn", dsn, "--out", out, "--write-keys"]) == 0
    assert ("name", "z-rich") in stored()
    assert plan_main(["--dsn", dsn, "--out", out, "--rebuild-keys"]) == 0
    assert stored() == {("name", "zurich"), ("merge", "m1")}
    with pg_env.connect() as conn:
        assert not conn.execute(
            sa.text("SELECT 1 FROM node_match_keys WHERE natural_key = 'supplier:gäst-ltd'")
        ).first()


def test_names_that_differ_only_in_accents_join_on_a_resolving_ingest(pg_env, graph, resolving):
    one = _doc("d1", "Dvořák Alloys Ltd ships aluminium.")
    two = _doc("d2", "Dvorak Alloys Limited raised prices.")
    graph.ingest_batch(nodes=[_node("supplier:dvořák-alloys-ltd", one, "Dvořák Alloys Ltd ships aluminium.")])
    report = graph.ingest_batch(
        nodes=[_node("supplier:dvorak-alloys-limited", two, "Dvorak Alloys Limited raised prices.")]
    )
    owners = _owners(pg_env)
    assert owners["supplier:dvořák-alloys-ltd"] == owners["supplier:dvorak-alloys-limited"]
    assert report["resolution"]["attached"] == {"strict_name": 1}
