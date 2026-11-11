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

    managed = {"graph_write_time_resolution", "graph_auto_reconcile", "graph_merge_tools"}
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


def test_a_name_from_another_collection_never_joins_and_is_proposed(pg_env, graph, resolving):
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
    pg_env, graph, merges, resolving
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
            nodes=[_node("product:orchard-pack", doc, "The Orchard Pack (SKU OMTP-6952106) is new.", sku="OMTP-6952106")]
        )
    assert len(set(_owners(pg_env).values())) == 1
    assert report["resolution"]["attached"] == {}
    assert report["resolution"]["merged"] == {"identifier": 1}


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


def test_a_reader_of_one_collection_learns_nothing_from_another_after_resolution(
    state_backend, seeded_app_both, monkeypatch
):
    if state_backend != "pg":
        pytest.skip("PG-only")
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from leak_matrix import sweep_persona

    from app.resource_types import ResourceType
    from src.repositories import (
        corpus_files_repo,
        file_corpora_repo,
        graph_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from tests.db_pg.test_leak_matrix_facts_pg import _Adapter, _bearer, _persona

    canary = "Rowanby Alloys Ltd margin was 41.3 percent."
    visible = "Rowanby Alloys Limited raised prices."
    corpora = {}
    for label, text in (("restricted", canary), ("open", visible)):
        corpus = file_corpora_repo().create(name=label, slug=label, description=None, created_by="admin1")
        file_id = corpus_files_repo().add(
            corpus_id=corpus,
            filename=f"{label}.md",
            sha256=f"sha-{label}",
            file_type="md",
            size_bytes=64,
            storage_path=f"/blobs/{label}.md",
        )
        _seed_chunk(corpus_id=corpus, file_id=file_id, text=text)
        _seed_source_mapping(corpus_id=corpus, file_id=file_id, source_doc_id=f"doc-{label}")
        with graph_repo()._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE corpus_files SET processing_status = 'indexed' WHERE id = :id"), {"id": file_id}
            )
        corpora[label] = corpus
    group = user_groups_repo().ensure(name="resolution-leak-grp", created_by="test")["id"]
    user_group_members_repo().add_member("analyst1", group, source="admin")
    resource_grants_repo().ensure_grant(group, ResourceType.COLLECTION.value, corpora["open"], assigned_by="admin1")

    repo = graph_repo()
    with (
        _switches("graph_write_time_resolution", "graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        repo.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", "doc-restricted", canary)])
        report = repo.ingest_batch(nodes=[_node("supplier:rowanby-alloys-limited", "doc-open", visible)])
    assert report["resolution"]["not_attached"] == {"different_collection": 1}
    assert report["claims_written"] == 1, report["claims_rejected"]
    with repo._engine.connect() as conn:
        owners = dict(conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases")).all())
    hidden, shown = owners["supplier:rowanby-alloys-ltd"], owners["supplier:rowanby-alloys-limited"]
    assert hidden != shown

    client = seeded_app_both["client"]
    token = seeded_app_both["analyst_token"]
    persona = _persona("open-reader", token, expect_collections=[corpora["open"]])
    findings: list = []
    subjects = [
        {"id": hidden, "name": "rowanby-alloys-ltd", "type": "supplier", "visible_to": []},
        {"id": shown, "name": "rowanby-alloys-limited", "type": "supplier", "visible_to": ["open-reader"]},
    ]
    sweep_persona(_Adapter(client), persona, [], findings, fact_subjects=subjects)
    assert [f.line() for f in findings if "/api/graph" in f.surface] == []
    assert hidden not in persona.saw_facts
    body = client.get(f"/api/graph/{shown}/claims", headers=_bearer(token)).text
    assert "41.3" not in body and "rowanby-alloys-ltd" not in body

    from src.repositories import graph_merge_repo

    graph_merge_repo().merge_nodes(canonical_id=shown, merged_id=hidden, merged_by="admin1", allow_disjoint=True)
    with (
        _switches("graph_write_time_resolution", "graph_auto_reconcile"),
        patch("src.repositories.graph_resolution_pg.identity_config", return_value=IDENTITY),
    ):
        repo.ingest_batch(full_documents=["doc-restricted", "doc-open"], nodes=[], orphan_sweep_grace_seconds=0)
        repo.ingest_batch(nodes=[_node("supplier:rowanby-alloys-ltd", "doc-restricted", canary)])
        repo.ingest_batch(nodes=[_node("supplier:rowanby-alloys-limited", "doc-open", visible)])
    with repo._engine.connect() as conn:
        owners = dict(conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases")).all())
    merged = owners["supplier:rowanby-alloys-limited"]
    assert owners["supplier:rowanby-alloys-ltd"] == merged
    persona = _persona("open-reader-after-merge", token, expect_collections=[corpora["open"]])
    findings = []
    sweep_persona(
        _Adapter(client),
        persona,
        [],
        findings,
        fact_subjects=[
            {"id": merged, "name": "rowanby-alloys-limited", "type": "supplier", "visible_to": ["open-reader-after-merge"]}
        ],
    )
    assert [f.line() for f in findings if "/api/graph" in f.surface] == []
    body = client.get(f"/api/graph/{merged}/claims", headers=_bearer(token)).text
    assert "Rowanby Alloys Limited raised prices." in body
    assert "41.3" not in body and "rowanby-alloys-ltd" not in body


def test_the_plan_lists_rule_matches_and_write_keys_records_them(pg_env, graph, tmp_path):
    import json

    from scripts.facts_resolution_plan import main as plan_main

    doc = _doc("d1", "Rowanby Alloys Ltd ships. Rowanby Alloys Limited sells. OMTP-6952106 | USD 640 |")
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
