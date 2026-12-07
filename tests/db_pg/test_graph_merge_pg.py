from __future__ import annotations

import csv
import io
import json
from unittest.mock import patch

import pytest
import sqlalchemy as sa

from scripts.facts_merge_plan import main as plan_main
from cli.commands.admin_graph import _flatten_plan
from src.facts.merge_plan import build_plan, parse_anchors, plan_to_csv
from src.sharepoint_access.scope import read_scope_for_user as _scope
from tests.db_pg.test_node_acl_membership_pg import EXPECTED as ACL_EXPECTED
from tests.db_pg.test_node_acl_membership_pg import MAINTAINED as ACL_MAINTAINED
from tests.db_pg.test_graph_read_pg import (
    CORPUS_A,
    CORPUS_B,
    _dict_user,
    _make_group_with_grant,
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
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
    return pg_engine_at_head


@pytest.fixture
def graph(pg_env):
    from src.repositories import graph_repo

    return graph_repo()


@pytest.fixture
def merges(pg_env):
    from src.repositories import graph_merge_repo

    return graph_merge_repo()


def _seed_files(*file_ids: str, corpus: str = CORPUS_A) -> None:
    _seed_uploader(f"uploader-{corpus}")
    _seed_collection(collection_id=corpus, created_by=f"uploader-{corpus}")
    for file_id in file_ids:
        _seed_corpus_file(corpus_id=corpus, file_id=file_id)


def _node(graph, type_: str, slug: str) -> str:
    node_id = graph.create_node(type=type_)
    graph.add_alias(fact_id=node_id, type=type_, natural_key=f"{type_}:{slug}")
    return node_id


def _claim(graph, *, file_id: str, quote: str, fact_id=None, edge_id=None, corpus=CORPUS_A, audience=None) -> str:
    return graph.add_claim(
        fact_id=fact_id,
        edge_id=edge_id,
        corpus_file_id=file_id,
        corpus_id=corpus,
        file_sha256="sha1",
        quote=quote,
        audience=audience,
    )


def _edges(pg_env) -> set[tuple]:
    with pg_env.connect() as conn:
        return {tuple(r) for r in conn.execute(sa.text("SELECT src, type, dst FROM edges")).all()}


def _claim_edge(pg_env, claim_id: str):
    with pg_env.connect() as conn:
        return conn.execute(sa.text("SELECT edge_id FROM claims WHERE id = :id"), {"id": claim_id}).scalar()


def _assert_acl_membership_matches_claims(pg_env) -> None:
    with pg_env.connect() as conn:
        maintained = {tuple(r) for r in conn.execute(sa.text(ACL_MAINTAINED)).all()}
        expected = {tuple(r) for r in conn.execute(sa.text(ACL_EXPECTED)).all()}
    assert maintained == expected
    assert maintained


def _reader(pg_env, user_id: str, collection_id: str) -> dict:
    from src.repositories import users_repo

    users_repo().create(id=user_id, email=f"{user_id}@test.com", name=user_id)
    _make_group_with_grant(pg_env, group_name=f"grp-{user_id}", collection_id=collection_id, member_user_id=user_id)
    return _dict_user(user_id)


def test_merge_keeps_a_merged_nodes_edges_and_their_evidence(pg_env, graph):
    _seed_files("cf_1", "cf_2")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    partner = _node(graph, "engagement", "harbor-review")
    _claim(graph, fact_id=canonical, file_id="cf_1", quote="Northwind Trading is a client.")
    edge = graph.create_edge(src=merged, type="sponsored_by", dst=partner)
    claim = _claim(graph, edge_id=edge, file_id="cf_2", quote="Northwind Trading Co sponsored the harbor review.")

    graph.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")

    assert _edges(pg_env) == {(canonical, "sponsored_by", partner)}
    assert _claim_edge(pg_env, claim) == edge


def test_a_colliding_edge_keeps_both_sets_of_claims(pg_env, graph):
    _seed_files("cf_1", "cf_2")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    partner = _node(graph, "engagement", "harbor-review")
    survivor = graph.create_edge(src=canonical, type="sponsored_by", dst=partner)
    loser = graph.create_edge(src=merged, type="sponsored_by", dst=partner)
    kept = _claim(graph, edge_id=survivor, file_id="cf_1", quote="Northwind sponsored it.")
    shared = "Both spellings sponsored it."
    _claim(graph, edge_id=survivor, file_id="cf_2", quote=shared)
    _claim(graph, edge_id=loser, file_id="cf_2", quote=shared)
    moved = _claim(graph, edge_id=loser, file_id="cf_1", quote="Northwind Trading Co sponsored it.")

    snapshot = graph.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")

    assert _edges(pg_env) == {(canonical, "sponsored_by", partner)}
    assert _claim_edge(pg_env, kept) == survivor
    assert _claim_edge(pg_env, moved) == survivor
    assert snapshot["counts"]["edges_collapsed"] == 1
    assert snapshot["counts"]["edge_claims_moved"] == 1
    assert snapshot["counts"]["edge_claims_already_on_canonical"] == 1
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM claims WHERE edge_id = :id"), {"id": survivor}).scalar() == 3
        membership = conn.execute(
            sa.text("SELECT claims_count FROM edge_collection_membership WHERE edge_id = :id"), {"id": survivor}
        ).scalar()
    assert membership == 3


def test_undo_restores_nodes_aliases_claims_edges_and_corrections(pg_env, graph, merges):
    _seed_files("cf_1", "cf_2")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    partner = _node(graph, "engagement", "harbor-review")
    other = _node(graph, "engagement", "quay-audit")
    third = _node(graph, "client", "northwind-trading-inc")
    _claim(graph, fact_id=canonical, file_id="cf_1", quote="Shared sentence.")
    _claim(graph, fact_id=merged, file_id="cf_1", quote="Shared sentence.")
    own = _claim(graph, fact_id=merged, file_id="cf_2", quote="Only the duplicate says this.")
    moved_edge = graph.create_edge(src=merged, type="sponsored_by", dst=partner)
    moved_claim = _claim(graph, edge_id=moved_edge, file_id="cf_1", quote="It sponsored the harbor review.")
    graph.upsert_correction(
        subject_kind="edge",
        subject_id=moved_edge,
        natural_keys=["client:northwind-trading-co", "sponsored_by", "engagement:harbor-review"],
        verdict="restricted",
        reason="legal",
        decided_by="admin1",
    )
    survivor = graph.create_edge(src=canonical, type="ran", dst=other)
    loser = graph.create_edge(src=merged, type="ran", dst=other)
    _claim(graph, edge_id=survivor, file_id="cf_1", quote="It ran the quay audit.")
    collapsed_claim = _claim(graph, edge_id=loser, file_id="cf_2", quote="The duplicate ran the quay audit.")
    graph.create_edge(src=merged, type="possible_duplicate_of", dst=canonical)
    graph.create_edge(src=third, type="possible_duplicate_of", dst=merged)

    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO node_alias_file_sources (type, natural_key, corpus_file_id) "
                "VALUES ('client', 'client:northwind-trading-co', 'cf_2')"
            )
        )

    snapshot = merges.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")
    assert snapshot["counts"]["proposals_dropped"] == 1
    with pg_env.connect() as conn:
        document_name_owner = conn.execute(
            sa.text(
                "SELECT a.fact_id FROM node_alias_file_sources s "
                "JOIN node_aliases a ON a.type = s.type AND a.natural_key = s.natural_key "
                "WHERE s.corpus_file_id = 'cf_2'"
            )
        ).scalar()
    assert document_name_owner == canonical
    _assert_acl_membership_matches_claims(pg_env)
    with pg_env.connect() as conn:
        keys = conn.execute(
            sa.text("SELECT natural_keys FROM corrections WHERE subject_id = :id"), {"id": moved_edge}
        ).scalar()
    assert keys[0] == "client:northwind-trading"

    result = merges.undo(snapshot["merge_id"], undone_by="admin1")

    restored = result["restored_node_id"]
    assert restored not in (canonical, merged)
    _assert_acl_membership_matches_claims(pg_env)
    assert result["claims_gone"] == 0 and result["edges_gone"] == 0 and result["edge_claims_gone"] == 0
    assert (restored, "sponsored_by", partner) in _edges(pg_env)
    assert (restored, "ran", other) in _edges(pg_env)
    assert (canonical, "ran", other) in _edges(pg_env)
    assert (restored, "possible_duplicate_of", canonical) in _edges(pg_env)
    assert (third, "possible_duplicate_of", restored) in _edges(pg_env)
    assert _claim_edge(pg_env, moved_claim) == moved_edge
    assert _claim_edge(pg_env, collapsed_claim) not in (survivor, None)
    with pg_env.connect() as conn:
        aliases = (
            conn.execute(sa.text("SELECT natural_key FROM node_aliases WHERE fact_id = :id"), {"id": restored})
            .scalars()
            .all()
        )
        node_claims = conn.execute(sa.text("SELECT id, quote FROM claims WHERE fact_id = :id"), {"id": restored}).all()
        keys = conn.execute(
            sa.text("SELECT natural_keys FROM corrections WHERE subject_id = :id"), {"id": moved_edge}
        ).scalar()
    assert aliases == ["client:northwind-trading-co"]
    assert {q for _, q in node_claims} == {"Shared sentence.", "Only the duplicate says this."}
    assert own in {i for i, _ in node_claims}
    assert keys[0] == "client:northwind-trading-co"

    with pytest.raises(Exception, match="already been undone"):
        merges.undo(snapshot["merge_id"], undone_by="admin1")


def test_a_merge_does_not_widen_what_a_reader_sees(pg_env, graph):
    _seed_files("cf_a", corpus=CORPUS_A)
    _seed_files("cf_b", corpus=CORPUS_B)
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    hidden_partner = _node(graph, "engagement", "harbor-review")
    graph.add_alias_source(type="client", natural_key="client:northwind-trading", corpus_id=CORPUS_A)
    graph.add_alias_source(type="client", natural_key="client:northwind-trading-co", corpus_id=CORPUS_B)
    graph.add_alias_source(type="engagement", natural_key="engagement:harbor-review", corpus_id=CORPUS_B)
    _claim(graph, fact_id=canonical, file_id="cf_a", quote="Readable in A.", corpus=CORPUS_A)
    _claim(graph, fact_id=merged, file_id="cf_b", quote="Only readable in B.", corpus=CORPUS_B)
    edge = graph.create_edge(src=merged, type="sponsored_by", dst=hidden_partner)
    _claim(graph, edge_id=edge, file_id="cf_b", quote="B says it sponsored the review.", corpus=CORPUS_B)
    reader_a = _reader(pg_env, "reader-a", CORPUS_A)
    reader_b = _reader(pg_env, "reader-b", CORPUS_B)

    graph.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")

    subject = next(s for s in graph.search(_scope(reader_a), type="client")["subjects"] if s["id"] == canonical)
    assert subject["aliases"] == ["client:northwind-trading"]
    assert [c["quote"] for c in graph.claims(_scope(reader_a), canonical)["claims"]] == ["Readable in A."]
    assert graph.neighbors(_scope(reader_a), canonical)["edges"] == []
    assert graph.search(_scope(reader_a), type="engagement")["subjects"] == []

    subject = next(s for s in graph.search(_scope(reader_b), type="client")["subjects"] if s["id"] == canonical)
    assert subject["aliases"] == ["client:northwind-trading-co"]
    assert [c["quote"] for c in graph.claims(_scope(reader_b), canonical)["claims"]] == ["Only readable in B."]
    assert len(graph.neighbors(_scope(reader_b), canonical)["edges"]) == 1


def test_apply_refuses_disjoint_evidence_unless_the_plan_allows_it(pg_env, graph, merges):
    _seed_files("cf_a", corpus=CORPUS_A)
    _seed_files("cf_b", corpus=CORPUS_B)
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    _claim(graph, fact_id=canonical, file_id="cf_a", quote="In A.", corpus=CORPUS_A)
    _claim(graph, fact_id=merged, file_id="cf_b", quote="In B.", corpus=CORPUS_B)
    entry = {"canonical_id": canonical, "merged_id": merged}

    refused = merges.apply_merges([entry], applied_by="admin1", dry_run=False)
    assert refused["results"][0]["reason"] == "disjoint_evidence"
    assert refused["totals"] == {"merged": 0, "skipped": 0, "refused": 1}

    merged_result = merges.apply_merges([{**entry, "allow_disjoint": True}], applied_by="admin1", dry_run=False)
    assert merged_result["totals"]["merged"] == 1
    assert merged_result["results"][0]["counts"]["disjoint_evidence"] is True


def test_dry_run_writes_nothing_and_a_rerun_skips_what_was_applied(pg_env, graph, merges):
    _seed_files("cf_1", "cf_2")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    partner = _node(graph, "engagement", "harbor-review")
    _claim(graph, fact_id=canonical, file_id="cf_1", quote="One.")
    _claim(graph, fact_id=merged, file_id="cf_2", quote="Two.")
    edge = graph.create_edge(src=merged, type="sponsored_by", dst=partner)
    _claim(graph, edge_id=edge, file_id="cf_2", quote="Three.")
    entry = {"canonical_id": canonical, "merged_id": merged}

    dry = merges.apply_merges([entry], applied_by="admin1", dry_run=True)
    assert dry["results"][0]["status"] == "merged"
    assert dry["results"][0]["counts"]["claims_moved"] == 1
    assert dry["results"][0]["counts"]["edges_moved"] == 1
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM graph_merge_log")).scalar() == 0
        assert conn.execute(sa.text("SELECT COUNT(*) FROM nodes WHERE id = :id"), {"id": merged}).scalar() == 1

    assert merges.apply_merges([entry], applied_by="admin1", dry_run=False)["totals"]["merged"] == 1
    again = merges.apply_merges([entry], applied_by="admin1", dry_run=False)
    assert again["totals"]["skipped"] == 1
    assert again["results"][0]["reason"] == "already_applied"


def test_extraction_starting_mid_run_stops_at_the_next_merge_and_a_rerun_finishes(pg_env, graph, merges):
    _seed_files("cf_1")
    canonical = _node(graph, "client", "northwind-trading")
    first = _node(graph, "client", "northwind-trading-co")
    second = _node(graph, "client", "northwind-trading-inc")
    for node_id, quote in ((canonical, "One."), (first, "Two."), (second, "Three.")):
        _claim(graph, fact_id=node_id, file_id="cf_1", quote=quote)
    entries = [
        {"canonical_id": canonical, "merged_id": first},
        {"canonical_id": canonical, "merged_id": second},
    ]
    blocker = {"reason": "facts_extraction_running", "message": "A pass is running."}
    answers = iter([None, blocker])

    stopped = merges.apply_merges(entries, applied_by="admin1", dry_run=False, stop_check=lambda: next(answers))

    assert stopped["totals"]["merged"] == 1
    assert stopped["stopped_by"] == blocker
    assert stopped["not_attempted"] == 1
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM nodes WHERE id = :id"), {"id": second}).scalar() == 1
        pending = conn.execute(
            sa.text("SELECT COUNT(*) FROM graph_merge_log WHERE stats_rebuilt_at IS NULL")
        ).scalar()
        claims = conn.execute(sa.text("SELECT claims_count FROM graph_collection_stats")).scalar()
    assert pending == 0
    assert claims == 3

    finished = merges.apply_merges(entries, applied_by="admin1", dry_run=False, stop_check=lambda: None)

    assert finished["totals"] == {"merged": 1, "skipped": 1, "refused": 0}
    assert finished["not_attempted"] == 0


def test_a_relationship_between_the_nodes_refuses_unless_dropped_and_undo_brings_it_back(pg_env, graph, merges):
    _seed_files("cf_1", "cf_2")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    _claim(graph, fact_id=canonical, file_id="cf_1", quote="One.")
    edge = graph.create_edge(src=merged, type="subsidiary_of", dst=canonical)
    _claim(graph, edge_id=edge, file_id="cf_2", quote="The Co is a subsidiary.")
    entry = {"canonical_id": canonical, "merged_id": merged}

    refused = merges.apply_merges([entry], applied_by="admin1", dry_run=False)
    assert refused["results"][0]["reason"] == "edge_between_nodes"
    assert refused["results"][0]["edge_types"] == ["subsidiary_of"]

    applied = merges.apply_merges([{**entry, "drop_internal_edges": True}], applied_by="admin1", dry_run=False)
    assert applied["results"][0]["counts"]["internal_edges_dropped"] == 1
    assert applied["results"][0]["counts"]["internal_edge_claims_dropped"] == 1
    assert _edges(pg_env) == set()

    result = merges.undo(applied["results"][0]["merge_id"], undone_by="admin1")
    assert _edges(pg_env) == {(result["restored_node_id"], "subsidiary_of", canonical)}
    assert result["edge_claims_restored"] == 1


@pytest.mark.parametrize(
    ("canonical_verdict", "merged_verdict"),
    [(None, "restricted"), (None, "revealed"), ("revealed", None), ("wrong", "restricted")],
)
def test_different_corrections_refuse_the_merge(pg_env, graph, merges, canonical_verdict, merged_verdict):
    _seed_files("cf_1")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    _claim(graph, fact_id=canonical, file_id="cf_1", quote="One.")
    _claim(graph, fact_id=merged, file_id="cf_1", quote="Two.")
    for node_id, verdict in ((canonical, canonical_verdict), (merged, merged_verdict)):
        if verdict:
            graph.upsert_correction(
                subject_kind="fact",
                subject_id=node_id,
                natural_keys={"aliases": []},
                verdict=verdict,
                reason="test",
                decided_by="admin1",
            )

    result = merges.apply_merges([{"canonical_id": canonical, "merged_id": merged}], applied_by="admin1", dry_run=False)

    assert result["results"][0]["reason"] == "corrections_differ"


def test_a_shared_correction_covers_both_names_and_undo_splits_it_again(pg_env, graph, merges):
    _seed_files("cf_1")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    _claim(graph, fact_id=canonical, file_id="cf_1", quote="One.")
    _claim(graph, fact_id=merged, file_id="cf_1", quote="Two.")
    for node_id, slug in ((canonical, "northwind-trading"), (merged, "northwind-trading-co")):
        graph.upsert_correction(
            subject_kind="fact",
            subject_id=node_id,
            natural_keys={"aliases": [f"client:{slug}"]},
            verdict="restricted",
            reason="legal",
            decided_by="admin1",
        )

    snapshot = merges.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")

    with pg_env.connect() as conn:
        rows = dict(conn.execute(sa.text("SELECT subject_id, natural_keys FROM corrections")).all())
    assert rows == {canonical: {"aliases": ["client:northwind-trading", "client:northwind-trading-co"]}}

    restored = merges.undo(snapshot["merge_id"], undone_by="admin1")["restored_node_id"]

    with pg_env.connect() as conn:
        rows = dict(conn.execute(sa.text("SELECT subject_id, natural_keys FROM corrections")).all())
    assert rows == {
        canonical: {"aliases": ["client:northwind-trading"]},
        restored: {"aliases": ["client:northwind-trading-co"]},
    }


def test_undo_goes_newest_first(pg_env, graph, merges):
    _seed_files("cf_1")
    canonical = _node(graph, "client", "northwind-trading")
    first = _node(graph, "client", "northwind-trading-co")
    second = _node(graph, "client", "northwind-trading-inc")
    for node_id, quote in ((canonical, "One."), (first, "Two."), (second, "Three.")):
        _claim(graph, fact_id=node_id, file_id="cf_1", quote=quote)
    older = merges.merge_nodes(canonical_id=canonical, merged_id=first, merged_by="admin1")["merge_id"]
    newer = merges.merge_nodes(canonical_id=canonical, merged_id=second, merged_by="admin1")["merge_id"]

    with pytest.raises(ValueError, match=newer):
        merges.undo(older, undone_by="admin1")

    merges.undo(newer, undone_by="admin1")
    assert merges.undo(older, undone_by="admin1")["claims_gone"] == 0


def test_a_retained_quote_leaves_with_its_document(pg_env, graph, merges):
    _seed_files("cf_1")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    _claim(graph, fact_id=canonical, file_id="cf_1", quote="Shared sentence.")
    _claim(graph, fact_id=merged, file_id="cf_1", quote="Shared sentence.")
    merge_id = merges.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")["merge_id"]
    with pg_env.connect() as conn:
        stored = conn.execute(sa.text("SELECT snapshot FROM graph_merge_log WHERE id = :id"), {"id": merge_id}).scalar()
        retained = conn.execute(sa.text("SELECT COUNT(*) FROM graph_merge_retained_claims")).scalar()
    assert "Shared sentence." not in json.dumps(stored)
    assert retained == 1

    with pg_env.begin() as conn:
        conn.execute(sa.text("DELETE FROM corpus_files WHERE id = 'cf_1'"))

    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM graph_merge_retained_claims")).scalar() == 0


def _name_joining_off():
    from app.switches import switch_value

    return patch(
        "app.switches.switch_value",
        side_effect=lambda name: (
            False if name in {"graph_write_time_resolution", "graph_auto_reconcile"} else switch_value(name)
        ),
    )


def test_undo_after_a_re_extraction_does_not_bring_back_the_old_quote(pg_env, graph, merges):
    from tests.db_pg.test_graph_ingest_pg import _node as _ingest_node
    from tests.db_pg.test_graph_ingest_pg import _seed_ready_doc

    _seed_uploader("uploader1")
    old_quote = "Northwind Trading signed the deal."
    new_quote = "Northwind Trading renewed in spring."
    doc = _seed_ready_doc(pg_env, text=f"{old_quote} {new_quote}")
    with _name_joining_off():
        graph.ingest_batch(
            nodes=[
                _ingest_node("client:northwind-trading", doc, old_quote),
                _ingest_node("client:northwind-trading-co", doc, old_quote),
            ]
        )
    with pg_env.connect() as conn:
        owners = dict(conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases")).all())
    canonical = owners["client:northwind-trading"]
    merged = owners["client:northwind-trading-co"]
    merge_id = merges.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")["merge_id"]

    graph.ingest_batch(
        full_documents=[doc],
        nodes=[_ingest_node("client:northwind-trading", doc, new_quote)],
        orphan_sweep_grace_seconds=0,
    )
    with pg_env.connect() as conn:
        retained = conn.execute(sa.text("SELECT COUNT(*) FROM graph_merge_retained_claims")).scalar()
    assert retained == 0

    result = merges.undo(merge_id, undone_by="admin1")

    with pg_env.connect() as conn:
        quotes = conn.execute(sa.text("SELECT quote FROM claims")).scalars().all()
    assert quotes == [new_quote]
    assert result["claims_restored"] == 0
    assert result["claims_gone"] == 1


def test_undo_restores_a_kept_quote_into_the_collection_its_document_is_in_now(pg_env, graph, merges):
    _seed_files("cf_1", corpus=CORPUS_A)
    _seed_files("cf_2", corpus=CORPUS_B)
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    _claim(graph, fact_id=canonical, file_id="cf_1", quote="Shared sentence.")
    _claim(graph, fact_id=merged, file_id="cf_1", quote="Shared sentence.")
    merge_id = merges.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")["merge_id"]
    graph.reassign_file_corpus("cf_1", CORPUS_B)
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET corpus_id = :c WHERE id = 'cf_1'"), {"c": CORPUS_B})

    restored = merges.undo(merge_id, undone_by="admin1")["restored_node_id"]

    with pg_env.connect() as conn:
        corpus = conn.execute(sa.text("SELECT corpus_id FROM claims WHERE fact_id = :id"), {"id": restored}).scalar()
    assert corpus == CORPUS_B


def test_undoing_a_separation_keeps_a_claim_added_to_the_new_node_later(pg_env, graph, merges):
    _seed_files("cf_1", "cf_2")
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET path = '/ai/x.md' WHERE id = 'cf_1'"))
    node = _node(graph, "service", "strategy")
    graph.add_alias(fact_id=node, type="service", natural_key="service:ai-value-backlog")
    moved = _claim(graph, fact_id=node, file_id="cf_1", quote="Backlog work.")
    _claim(graph, fact_id=node, file_id="cf_2", quote="Shared sentence.")
    separated = merges.separate(
        node_id=node, separated_by="admin1", aliases=["service:ai-value-backlog"], file_glob="/ai/*"
    )
    new_id = separated["new_node_id"]
    later = _claim(graph, fact_id=new_id, file_id="cf_2", quote="Shared sentence.")

    undone = merges.undo(separated["id"], undone_by="admin1")

    with pg_env.connect() as conn:
        owners = dict(conn.execute(sa.text("SELECT id, fact_id FROM claims WHERE id = ANY(:ids)"), {"ids": [moved, later]}).all())
    assert owners == {moved: node, later: new_id}
    assert undone["claims_restored"] == 1
    assert undone["claims_gone"] == 0
    assert undone["new_node_removed"] is False


def _attrs(pg_env, claim_id: str) -> dict:
    with pg_env.connect() as conn:
        return conn.execute(sa.text("SELECT attrs FROM claims WHERE id = :id"), {"id": claim_id}).scalar()


def _attr_claim(graph, *, attrs: dict, fact_id=None, edge_id=None) -> str:
    return graph.add_claim(
        fact_id=fact_id,
        edge_id=edge_id,
        corpus_file_id="cf_1",
        corpus_id=CORPUS_A,
        file_sha256="sha1",
        quote="Shared sentence.",
        attrs=attrs,
    )


def test_a_collapsed_edge_keeps_the_attributes_only_the_merged_claim_carried(pg_env, graph, merges):
    _seed_files("cf_1")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    partner = _node(graph, "engagement", "harbor-review")
    survivor = graph.create_edge(src=canonical, type="sponsored_by", dst=partner)
    loser = graph.create_edge(src=merged, type="sponsored_by", dst=partner)
    kept = _attr_claim(graph, edge_id=survivor, attrs={"role": "buyer"})
    _attr_claim(graph, edge_id=loser, attrs={"amount": 100})

    snapshot = merges.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")

    assert _attrs(pg_env, kept) == {"role": "buyer", "amount": 100}
    assert snapshot["counts"]["claim_attrs_added"] == 1

    merges.undo(snapshot["merge_id"], undone_by="admin1")

    assert _attrs(pg_env, kept) == {"role": "buyer"}
    with pg_env.connect() as conn:
        restored = conn.execute(
            sa.text("SELECT c.attrs FROM claims c JOIN edges e ON e.id = c.edge_id WHERE e.src <> :canonical"),
            {"canonical": canonical},
        ).scalar()
    assert restored == {"amount": 100}


def test_a_merged_node_keeps_the_attributes_only_its_claim_carried(pg_env, graph, merges):
    _seed_files("cf_1")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    kept = _attr_claim(graph, fact_id=canonical, attrs={"region": "north"})
    _attr_claim(graph, fact_id=merged, attrs={"revenue": "5M"})

    merges.merge_nodes(canonical_id=canonical, merged_id=merged, merged_by="admin1")

    assert _attrs(pg_env, kept) == {"region": "north", "revenue": "5M"}


def test_a_different_value_for_one_attribute_refuses_unless_the_plan_keeps_the_canonicals(pg_env, graph, merges):
    _seed_files("cf_1")
    canonical = _node(graph, "client", "northwind-trading")
    merged = _node(graph, "client", "northwind-trading-co")
    kept = _attr_claim(graph, fact_id=canonical, attrs={"revenue": "5M"})
    _attr_claim(graph, fact_id=merged, attrs={"revenue": "7M"})
    entry = {"canonical_id": canonical, "merged_id": merged}

    refused = merges.apply_merges([entry], applied_by="admin1", dry_run=False)
    assert refused["results"][0]["reason"] == "claim_attrs_conflict"
    assert refused["results"][0]["attr_keys"] == ["revenue"]
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM nodes WHERE id = :id"), {"id": merged}).scalar() == 1

    applied = merges.apply_merges(
        [{**entry, "keep_canonical_attr_values": True}], applied_by="admin1", dry_run=False
    )
    assert applied["results"][0]["counts"]["claim_attr_values_dropped"] == 1
    assert _attrs(pg_env, kept) == {"revenue": "5M"}

    restored = merges.undo(applied["results"][0]["merge_id"], undone_by="admin1")["restored_node_id"]
    with pg_env.connect() as conn:
        value = conn.execute(sa.text("SELECT attrs FROM claims WHERE fact_id = :id"), {"id": restored}).scalar()
    assert value == {"revenue": "7M"}


def test_separate_moves_chosen_evidence_reports_edge_claims_and_undoes(pg_env, graph, merges):
    _seed_files("cf_backlog", "cf_diligence")
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET path = '/ai/backlog.md' WHERE id = 'cf_backlog'"))
        conn.execute(sa.text("UPDATE corpus_files SET path = '/deals/diligence.md' WHERE id = 'cf_diligence'"))
    fused = _node(graph, "service", "strategy")
    graph.add_alias(fact_id=fused, type="service", natural_key="service:ai-value-backlog")
    partner = _node(graph, "engagement", "harbor-review")
    kept = _claim(graph, fact_id=fused, file_id="cf_diligence", quote="Diligence work.")
    moved = _claim(graph, fact_id=fused, file_id="cf_backlog", quote="Backlog work.")
    edge = graph.create_edge(src=fused, type="used_on", dst=partner)
    edge_claim = _claim(graph, edge_id=edge, file_id="cf_backlog", quote="Backlog on the harbor review.")

    dry = merges.separate(
        node_id=fused, separated_by="admin1", aliases=["service:ai-value-backlog"], file_glob="/ai/*", dry_run=True
    )
    assert dry["claims_moved"] == 1 and dry["edge_claims_left"] == 1
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT fact_id FROM claims WHERE id = :id"), {"id": moved}).scalar() == fused

    result = merges.separate(
        node_id=fused, separated_by="admin1", aliases=["service:ai-value-backlog"], file_glob="/ai/*"
    )

    new_id = result["new_node_id"]
    with pg_env.connect() as conn:
        owner = dict(conn.execute(sa.text("SELECT id, fact_id FROM claims WHERE fact_id IS NOT NULL")).all())
        alias_owner = conn.execute(
            sa.text("SELECT fact_id FROM node_aliases WHERE natural_key = 'service:ai-value-backlog'")
        ).scalar()
    assert owner == {kept: fused, moved: new_id}
    assert alias_owner == new_id
    assert _claim_edge(pg_env, edge_claim) == edge
    assert result["edge_claim_ids_left"] == [edge_claim]

    undone = merges.undo(result["id"], undone_by="admin1")

    assert undone["new_node_removed"] is True
    with pg_env.connect() as conn:
        assert conn.execute(sa.text("SELECT fact_id FROM claims WHERE id = :id"), {"id": moved}).scalar() == fused
        assert conn.execute(sa.text("SELECT COUNT(*) FROM nodes WHERE id = :id"), {"id": new_id}).scalar() == 0


def test_the_plan_uses_exact_core_only_and_keeps_clusters_with_one_anchor(pg_env, graph):
    _seed_files("cf_a", corpus=CORPUS_A)
    _seed_files("cf_b", corpus=CORPUS_B)
    strong = _node(graph, "client", "northwind-trading")
    spelled = _node(graph, "client", "northwind-trading-co")
    tail = _node(graph, "client", "northwind")
    other_a = _node(graph, "client", "quay-partners")
    other_b = _node(graph, "client", "quay-partners-llc")
    _claim(graph, fact_id=strong, file_id="cf_a", quote="One.", corpus=CORPUS_A)
    _claim(graph, fact_id=strong, file_id="cf_b", quote="One in B.", corpus=CORPUS_B)
    _claim(graph, fact_id=spelled, file_id="cf_a", quote="Two.", corpus=CORPUS_A)
    _claim(graph, fact_id=other_a, file_id="cf_a", quote="Three.", corpus=CORPUS_A)
    _claim(graph, fact_id=other_b, file_id="cf_b", quote="Four.", corpus=CORPUS_B)

    with pg_env.connect() as conn:
        plan = build_plan(conn)
        anchored = build_plan(conn, anchors=parse_anchors(["# real clients", "client:Northwind Trading"]))

    by_canonical = {entry["canonical_id"]: entry for entry in plan["merges"]}
    assert set(by_canonical) == {strong, other_a}
    assert [m["id"] for m in by_canonical[strong]["merged"]] == [spelled]
    assert tail not in [m["id"] for m in by_canonical[strong]["merged"]]
    assert by_canonical[strong]["merged"][0]["disjoint_evidence"] is False
    assert by_canonical[other_a]["merged"][0]["disjoint_evidence"] is True
    assert _flatten_plan(plan)[0]["allow_disjoint"] is False
    rows = list(csv.DictReader(io.StringIO(plan_to_csv(plan))))
    assert {r["merged_id"] for r in rows} == {spelled, other_b}

    assert [entry["canonical_id"] for entry in anchored["merges"]] == [strong]
    assert anchored["excluded"]["no_anchor"] == 1


def test_the_plan_script_redacts_names(pg_env, graph, tmp_path, capsys):
    _seed_files("cf_a")
    a = _node(graph, "client", "northwind-trading")
    b = _node(graph, "client", "northwind-trading-co")
    _claim(graph, fact_id=a, file_id="cf_a", quote="One.")
    _claim(graph, fact_id=b, file_id="cf_a", quote="Two.")
    out = tmp_path / "plan.json"
    out_csv = tmp_path / "plan.csv"

    code = plan_main(
        [
            "--dsn",
            str(pg_env.url.render_as_string(hide_password=False)),
            "--out",
            str(out),
            "--csv",
            str(out_csv),
            "--redact",
        ]
    )

    assert code == 0
    assert "northwind" not in out.read_text(encoding="utf-8")
    assert "northwind" not in out_csv.read_text(encoding="utf-8")
    assert json.loads(out.read_text(encoding="utf-8"))["totals"]["merges"] == 1
    capsys.readouterr()
