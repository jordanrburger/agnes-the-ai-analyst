"""The fragmentation audit against a real Postgres fact graph.

The pure similarity rules are covered by ``tests/test_facts_entity_
resolution.py``; what can only be proven here is the SQL the operator
script runs against a live instance — that it reads the graph correctly,
that it refuses to write, and that the two numbers a design decision
actually hangs on (surplus nodes, and how many clusters span disjoint
collections) come out right on data whose answer is known.
"""

from __future__ import annotations

import secrets
from pathlib import Path

import pytest
import sqlalchemy as sa

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def pg_env(tmp_path, monkeypatch, pg_engine):
    from alembic.config import Config

    from tests.db_pg._schema_replay import migrate_to_head

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    return pg_engine


def _seed_fact(conn, *, fact_id: str, type: str, natural_key: str) -> None:
    conn.execute(sa.text("INSERT INTO nodes (id, type) VALUES (:id, :type)"), {"id": fact_id, "type": type})
    conn.execute(
        sa.text("INSERT INTO node_aliases (fact_id, type, natural_key) VALUES (:fid, :type, :nk)"),
        {"fid": fact_id, "type": type, "nk": natural_key},
    )


def _seed_claim(conn, *, fact_id: str, corpus_id: str, quote: str = "q") -> None:
    conn.execute(
        sa.text(
            "INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :id, :id, 'u') ON CONFLICT DO NOTHING"
        ),
        {"id": corpus_id},
    )
    file_id = "cf_" + secrets.token_hex(6)
    conn.execute(
        sa.text(
            "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
            "VALUES (:id, :corpus_id, :fn, :sha, 'indexed')"
        ),
        {"id": file_id, "corpus_id": corpus_id, "fn": f"{file_id}.md", "sha": "sha_" + file_id},
    )
    conn.execute(
        sa.text(
            "INSERT INTO claims (id, fact_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash) "
            "VALUES (:id, :fact_id, :cf, :corpus_id, :sha, :quote, :qh)"
        ),
        {
            "id": "c_" + secrets.token_hex(6),
            "fact_id": fact_id,
            "cf": file_id,
            "corpus_id": corpus_id,
            "sha": "sha_" + file_id,
            "quote": quote,
            "qh": secrets.token_hex(8),
        },
    )


def _audit(conn, **kwargs):
    from scripts.facts_fragmentation_report import audit
    from src.facts.resolution import TIERS

    kwargs.setdefault("tiers", TIERS)
    kwargs.setdefault("sample", 5)
    kwargs.setdefault("max_block", 500)
    return audit(conn, **kwargs)


def test_audit_counts_surplus_nodes_for_the_motivating_case(pg_env):
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
        _seed_fact(conn, fact_id="f2", type="client", natural_key="client:acme-corporation")
        _seed_fact(conn, fact_id="f3", type="client", natural_key="client:acme")
        _seed_fact(conn, fact_id="f4", type="client", natural_key="client:vantable-systems")
    with pg_env.connect() as conn:
        report = _audit(conn)

    client = report["by_type"]["client"]
    assert client["facts"] == 4
    assert client["clusters"] == 1
    # Three spellings of one client -> two surplus nodes.
    assert client["redundant_facts"] == 2
    assert client["largest_cluster"] == 3
    assert report["totals"]["redundant_facts"] == 2


def test_audit_does_not_count_aliases_already_merged_onto_one_fact(pg_env):
    # The post-merge shape: `merge_nodes` leaves both names pointing at the
    # surviving fact. The audit must read that as repaired, not duplicated.
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
        conn.execute(
            sa.text("INSERT INTO node_aliases (fact_id, type, natural_key) VALUES (:f, 'client', :nk)"),
            {"f": "f1", "nk": "client:acme-corporation"},
        )
    with pg_env.connect() as conn:
        report = _audit(conn)

    assert report["totals"]["redundant_facts"] == 0
    assert report["by_type"]["client"]["clusters"] == 0


def test_audit_flags_a_cluster_whose_facts_come_from_disjoint_collections(pg_env):
    # The confidentiality case: merging these two joins two tenants' data.
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
        _seed_fact(conn, fact_id="f2", type="client", natural_key="client:acme-corporation")
        _seed_claim(conn, fact_id="f1", corpus_id="col_a")
        _seed_claim(conn, fact_id="f2", corpus_id="col_b")
    with pg_env.connect() as conn:
        report = _audit(conn)

    assert report["by_type"]["client"]["cross_collection_clusters"] == 1
    assert report["totals"]["cross_collection_clusters"] == 1


def test_a_cluster_sharing_a_collection_is_not_flagged_cross_collection(pg_env):
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
        _seed_fact(conn, fact_id="f2", type="client", natural_key="client:acme-corporation")
        _seed_claim(conn, fact_id="f1", corpus_id="col_a")
        _seed_claim(conn, fact_id="f2", corpus_id="col_a")
    with pg_env.connect() as conn:
        report = _audit(conn)

    assert report["by_type"]["client"]["cross_collection_clusters"] == 0


def test_audit_reports_clusters_the_current_ingest_rules_would_miss(pg_env):
    # `acme-corp` / `acme-corporation` is exactly the pair today's two rules
    # do NOT fire on: neither slug is a token-prefix of the other, and they
    # are not single tokens one edit apart.
    from src.repositories.graph_pg import _duplicate_candidate_reason

    assert _duplicate_candidate_reason("acme-corp", "acme-corporation") is None

    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
        _seed_fact(conn, fact_id="f2", type="client", natural_key="client:acme-corporation")
    with pg_env.connect() as conn:
        report = _audit(conn)

    assert report["by_type"]["client"]["missed_by_current_rules"] == 1


def test_audit_counts_possible_duplicate_of_edges_already_in_the_graph(pg_env):
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme")
        _seed_fact(conn, fact_id="f2", type="client", natural_key="client:acme-group")
        conn.execute(
            sa.text("INSERT INTO edges (id, src, dst, type) VALUES ('e1', 'f1', 'f2', 'possible_duplicate_of')")
        )
    with pg_env.connect() as conn:
        report = _audit(conn)

    assert report["totals"]["already_proposed_edges"] == 1


def test_audit_never_mixes_types(pg_env):
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
        _seed_fact(conn, fact_id="f2", type="person", natural_key="person:acme-corporation")
    with pg_env.connect() as conn:
        report = _audit(conn)

    assert report["totals"]["redundant_facts"] == 0


def test_audit_on_an_empty_graph_reports_zero(pg_env):
    with pg_env.connect() as conn:
        report = _audit(conn)
    assert report["totals"]["facts"] == 0
    assert report["totals"]["fragmentation_rate"] == 0.0


def test_the_audit_connection_refuses_writes(pg_env):
    """The whole tool's safety claim: it is pointed at live instances, so a
    bug in it must not be able to change the graph.

    This drives the script's OWN engine construction rather than restating
    it. An earlier version issued `SET default_transaction_read_only = on`
    on an already-open connection, which does nothing to the transaction
    already in flight — the claim read true and was false.
    """
    from scripts.facts_fragmentation_report import read_only_engine

    engine = read_only_engine(pg_env.url.render_as_string(hide_password=False))
    with engine.connect() as conn, pytest.raises(Exception, match="read-only"):
        conn.execute(sa.text("INSERT INTO nodes (id, type) VALUES ('x', 'client')"))
        conn.commit()


def test_the_audit_connection_can_still_read(pg_env):
    # A read-only connection that cannot read either would pass the test
    # above for the wrong reason.
    from scripts.facts_fragmentation_report import read_only_engine

    engine = read_only_engine(pg_env.url.render_as_string(hide_password=False))
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT COUNT(*) FROM nodes")).scalar() == 0


# ---------------------------------------------------------------------------
# The invariant any resolution design has to keep: re-running extraction
# converges. Lives here rather than beside `merge_nodes` in
# `test_facts_ingest_pg.py` only to keep that busy file conflict-free; it is
# the same subject.
# ---------------------------------------------------------------------------


def _ready_doc(engine, *, corpus_id: str = "col_a", file_id: str = "cf_a1", doc_id: str = "doc1", text: str) -> str:
    """One indexed corpus_file + chunk, mapped to ``doc_id``.

    `ingest_batch` resolves a producer's ``doc_id`` through
    ``corpus_file_sources``, not by hashing anything, so the mapping row is
    what makes the document resolvable at all.
    """
    from src.repositories import corpus_file_sources_repo

    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :id, :id, 'u') "
                "ON CONFLICT DO NOTHING"
            ),
            {"id": corpus_id},
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
                "VALUES (:id, :c, :fn, :sha, 'indexed')"
            ),
            {"id": file_id, "c": corpus_id, "fn": f"{file_id}.md", "sha": "sha_" + file_id},
        )
        conn.execute(
            sa.text("INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text) VALUES (:id, :c, :f, 0, :t)"),
            {"id": "ck_" + secrets.token_hex(6), "c": corpus_id, "f": file_id, "t": text},
        )
    corpus_file_sources_repo().upsert(
        corpus_file_id=file_id, corpus_id=corpus_id, source_stable_id=file_id, source_doc_id=doc_id
    )
    return doc_id


@pytest.fixture
def repo(pg_env):
    from src import db_pg
    from src.repositories.graph_pg import GraphPgRepository

    return GraphPgRepository(db_pg.get_engine())


def test_re_ingesting_after_a_merge_converges_instead_of_resurrecting_the_duplicate(pg_env, repo):
    """A merge must survive the next extraction pass.

    Deterministic slugs are what make a re-run idempotent, so a repair that
    the next crawl silently undoes would be worse than no repair at all: the
    graph would oscillate and every merge would have to be redone forever.
    Resolution therefore has to live in `node_aliases` — the merged name
    keeps its row and that row now points at the canonical fact — and NOT in
    the node id. This pins that.
    """
    quote_a = "Fabrikam Diligence work started."
    quote_b = "Fabrikam-Diligence continued."
    doc_id = _ready_doc(pg_env, text=f"{quote_a} {quote_b}")

    batch = {
        "nodes": [
            {
                "id": "engagement:fabrikam-diligence",
                "type": "engagement",
                "attrs": {},
                "evidence": [{"doc_id": doc_id, "quote": quote_a}],
            },
            {
                "id": "engagement:fabrikam-dilligence",
                "type": "engagement",
                "attrs": {},
                "evidence": [{"doc_id": doc_id, "quote": quote_b}],
            },
        ]
    }
    repo.ingest_batch(**batch)

    with pg_env.connect() as conn:
        ids = dict(conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases ORDER BY natural_key")).all())
    canonical_id = ids["engagement:fabrikam-diligence"]
    duplicate_id = ids["engagement:fabrikam-dilligence"]
    assert canonical_id != duplicate_id, "two spellings start life as two nodes — that is the problem"

    repo.merge_nodes(canonical_id=canonical_id, merged_id=duplicate_id, merged_by="admin1")

    # The next extraction pass emits exactly the same nodes it did before.
    repo.ingest_batch(**batch)

    with pg_env.connect() as conn:
        facts = conn.execute(sa.text("SELECT id FROM nodes WHERE type = 'engagement'")).scalars().all()
        aliases = dict(conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases")).all())
    assert facts == [canonical_id], "re-ingest must not resurrect the merged-away node"
    assert aliases["engagement:fabrikam-dilligence"] == canonical_id
    assert aliases["engagement:fabrikam-diligence"] == canonical_id


def test_a_merged_alias_keeps_its_per_corpus_provenance(pg_env, repo):
    """S9: `node_alias_sources` gates the DISPLAY NAME by which corpus's
    evidence established that exact string. A merge repoints
    `node_aliases.fact_id` but never touches `(type, natural_key)`, so the
    provenance rows must ride along untouched — if they did not, merging
    would silently blank or widen a name's visibility.
    """
    quote_a = "Fabrikam Diligence work started."
    quote_b = "Fabrikam-Diligence continued."
    doc_id = _ready_doc(pg_env, text=f"{quote_a} {quote_b}")

    repo.ingest_batch(
        nodes=[
            {
                "id": "engagement:fabrikam-diligence",
                "type": "engagement",
                "attrs": {},
                "evidence": [{"doc_id": doc_id, "quote": quote_a}],
            },
            {
                "id": "engagement:fabrikam-dilligence",
                "type": "engagement",
                "attrs": {},
                "evidence": [{"doc_id": doc_id, "quote": quote_b}],
            },
        ]
    )
    with pg_env.connect() as conn:
        before = sorted(conn.execute(sa.text("SELECT type, natural_key, corpus_id FROM node_alias_sources")).all())
        ids = dict(conn.execute(sa.text("SELECT natural_key, fact_id FROM node_aliases")).all())
    assert before, "the ingest path must record alias provenance in the first place"

    repo.merge_nodes(
        canonical_id=ids["engagement:fabrikam-diligence"],
        merged_id=ids["engagement:fabrikam-dilligence"],
        merged_by="admin1",
    )

    with pg_env.connect() as conn:
        after = sorted(conn.execute(sa.text("SELECT type, natural_key, corpus_id FROM node_alias_sources")).all())
    assert after == before


# ---------------------------------------------------------------------------
# Unknown evidence and the ingest-rule baseline (#2752).
# ---------------------------------------------------------------------------


def test_a_cluster_whose_facts_have_no_evidence_is_unknown_not_cross_collection(pg_env):
    """An empty collection set means UNKNOWN, not disjoint.

    Set intersection cannot tell the two apart — an empty set intersects
    nothing — so unevidenced facts used to be reported as a tenant-crossing
    merge, which is the single scariest number in this report.
    """
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
        _seed_fact(conn, fact_id="f2", type="client", natural_key="client:acme-corporation")
    with pg_env.connect() as conn:
        report = _audit(conn)

    client = report["by_type"]["client"]
    assert client["clusters"] == 1
    assert client["cross_collection_clusters"] == 0
    assert client["unknown_evidence_clusters"] == 1


def test_missed_by_current_rules_ignores_a_match_between_two_aliases_of_one_fact(pg_env):
    """Ingest proposes an EDGE between two facts; there is no self-edge.

    So a match between two aliases already on the same fact cannot connect
    the fact still adrift, and must not mark the cluster reached. Here the
    current rule matches `vantable`/`vantablee` (one typo apart, same fact)
    but neither of them against `the-vantable-llc` on the other fact.
    """
    from src.repositories.graph_pg import _duplicate_candidate_reason

    assert _duplicate_candidate_reason("vantable", "vantablee")
    assert _duplicate_candidate_reason("vantable", "the-vantable-llc") is None
    assert _duplicate_candidate_reason("vantablee", "the-vantable-llc") is None

    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:vantable")
        conn.execute(
            sa.text("INSERT INTO node_aliases (fact_id, type, natural_key) VALUES ('f1', 'client', :nk)"),
            {"nk": "client:vantablee"},
        )
        _seed_fact(conn, fact_id="f2", type="client", natural_key="client:the-vantable-llc")
    with pg_env.connect() as conn:
        report = _audit(conn)

    client = report["by_type"]["client"]
    assert client["clusters"] == 1, "the two facts must land in one cluster to begin with"
    assert client["missed_by_current_rules"] == 1


def test_audit_surfaces_blocks_it_skipped(pg_env):
    """An audit that silently drops its hardest cases is not an audit."""
    with pg_env.begin() as conn:
        for i, suffix in enumerate(("alpha", "bravo", "charlie", "delta")):
            _seed_fact(conn, fact_id=f"f{i}", type="client", natural_key=f"client:shared-{suffix}")
    with pg_env.connect() as conn:
        report = _audit(conn, max_block=2)

    assert report["totals"]["skipped_blocks"] >= 1
    assert report["by_type"]["client"]["skipped_blocks"]


# ---------------------------------------------------------------------------
# Proven splits behind unknown evidence; authoritative alias type (#2752).
# ---------------------------------------------------------------------------


def test_a_proven_collection_split_is_reported_even_when_another_fact_is_unevidenced(pg_env):
    """Unknown evidence and a proven split are independent facts about a
    cluster. Treating them as exclusive hid a demonstrable tenant-crossing
    merge behind one unevidenced sibling.
    """
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
        _seed_fact(conn, fact_id="f2", type="client", natural_key="client:acme-corporation")
        _seed_fact(conn, fact_id="f3", type="client", natural_key="client:acme-inc")
        _seed_claim(conn, fact_id="f1", corpus_id="col_a")
        _seed_claim(conn, fact_id="f2", corpus_id="col_b")
        # f3 carries no evidence at all.
    with pg_env.connect() as conn:
        report = _audit(conn)

    client = report["by_type"]["client"]
    assert client["clusters"] == 1
    assert client["unknown_evidence_clusters"] == 1
    assert client["cross_collection_clusters"] == 1, "col_a vs col_b is disjoint and proven"


def test_the_stored_alias_type_is_authoritative_over_the_key_prefix(pg_env):
    """`_resolve_alias` writes `declared_type or prefix_type`, so an alias
    row's type can disagree with its own node-id prefix. Grouping by the
    stored type is not enough if the comparison then re-derives the type
    from the prefix and refuses the pair.
    """
    with pg_env.begin() as conn:
        _seed_fact(conn, fact_id="f1", type="organization", natural_key="client:acme")
        _seed_fact(conn, fact_id="f2", type="organization", natural_key="organization:acme-corp")
    with pg_env.connect() as conn:
        report = _audit(conn)

    org = report["by_type"]["organization"]
    assert org["clusters"] == 1
    assert org["redundant_facts"] == 1


# ---------------------------------------------------------------------------
# Snapshot consistency and per-type alias identity (#2752).
# ---------------------------------------------------------------------------


def test_the_audit_reads_one_consistent_snapshot(pg_env):
    """The audit runs several statements and is pointed at LIVE instances.

    Under the default READ COMMITTED each statement gets a fresh snapshot,
    so a concurrent ingest or merge between them yields a report that mixes
    two graph states — old alias ownership against new counts and evidence.
    """
    from scripts.facts_fragmentation_report import read_only_engine

    engine = read_only_engine(pg_env.url.render_as_string(hide_password=False))
    with engine.connect() as conn:
        level = conn.execute(sa.text("SHOW transaction_isolation")).scalar()
    assert level == "repeatable read"


def test_two_types_sharing_a_natural_key_do_not_corrupt_each_other(pg_env):
    """`node_aliases` is keyed on `(type, natural_key)`, so the same natural
    key can legitimately exist under two types. Indexing alias -> fact by
    the natural key alone silently kept one arbitrary row, and the other
    type's whole report then resolved against the wrong fact.

    Built so EITHER row winning the collision is detectable: `client` has
    two of its three aliases on one fact (surplus 1) while `organization`
    has all three on separate facts (surplus 2), so whichever type loses
    the collision reports the other's shape.
    """
    with pg_env.begin() as conn:
        # client: cA carries two aliases, cB one -> 2 facts, surplus 1.
        _seed_fact(conn, fact_id="cA", type="client", natural_key="client:acme-corp")
        conn.execute(
            sa.text("INSERT INTO node_aliases (fact_id, type, natural_key) VALUES ('cA', 'client', :nk)"),
            {"nk": "client:acme-inc"},
        )
        _seed_fact(conn, fact_id="cB", type="client", natural_key="client:acme-corporation")
        # organization: the same two natural keys, but on separate facts,
        # plus a third -> 3 facts, surplus 2.
        _seed_fact(conn, fact_id="oA", type="organization", natural_key="client:acme-corp")
        _seed_fact(conn, fact_id="oB", type="organization", natural_key="client:acme-inc")
        _seed_fact(conn, fact_id="oC", type="organization", natural_key="organization:acme-corporation")
    with pg_env.connect() as conn:
        report = _audit(conn)

    assert report["by_type"]["client"]["redundant_facts"] == 1
    assert report["by_type"]["organization"]["redundant_facts"] == 2


# ---------------------------------------------------------------------------
# Withheld incident edges (#2752).
# ---------------------------------------------------------------------------


def _seed_edge_claim(conn, *, edge_id: str, src: str, dst: str, corpus_id: str, type: str = "related_to") -> None:
    conn.execute(
        sa.text(
            "INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :id, :id, 'u') ON CONFLICT DO NOTHING"
        ),
        {"id": corpus_id},
    )
    file_id = "cf_" + secrets.token_hex(6)
    conn.execute(
        sa.text(
            "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
            "VALUES (:id, :c, :fn, :sha, 'indexed')"
        ),
        {"id": file_id, "c": corpus_id, "fn": f"{file_id}.md", "sha": "sha_" + file_id},
    )
    conn.execute(
        sa.text("INSERT INTO edges (id, src, dst, type) VALUES (:id, :src, :dst, :type)"),
        {"id": edge_id, "src": src, "dst": dst, "type": type},
    )
    conn.execute(
        sa.text(
            "INSERT INTO claims (id, edge_id, corpus_file_id, corpus_id, file_sha256, quote, quote_hash) "
            "VALUES (:id, :edge, :cf, :c, :sha, 'q', :qh)"
        ),
        {
            "id": "c_" + secrets.token_hex(6),
            "edge": edge_id,
            "cf": file_id,
            "c": corpus_id,
            "sha": "sha_" + file_id,
            "qh": secrets.token_hex(8),
        },
    )


def _withhold(conn, *, subject_kind: str, subject_id: str, verdict: str) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO corrections (subject_kind, subject_id, natural_keys, verdict, reason, decided_by) "
            "VALUES (:k, :i, CAST('[]' AS JSONB), :v, 'test', 'admin1')"
        ),
        {"k": subject_kind, "i": subject_id, "v": verdict},
    )


def _two_facts_in_disjoint_collections(conn) -> None:
    _seed_fact(conn, fact_id="f1", type="client", natural_key="client:acme-corp")
    _seed_fact(conn, fact_id="f2", type="client", natural_key="client:acme-corporation")
    _seed_claim(conn, fact_id="f1", corpus_id="col_a")
    _seed_claim(conn, fact_id="f2", corpus_id="col_b")


def test_an_incident_edge_legitimately_creates_collection_overlap(pg_env):
    """Control for the test below: a LIVE incident edge's claim really does
    evidence both endpoints, so its collection belongs to both and the two
    facts are no longer disjoint."""
    with pg_env.begin() as conn:
        _two_facts_in_disjoint_collections(conn)
        _seed_edge_claim(conn, edge_id="e1", src="f1", dst="f2", corpus_id="col_shared")
    with pg_env.connect() as conn:
        report = _audit(conn)

    assert report["by_type"]["client"]["cross_collection_clusters"] == 0


def test_an_edge_withheld_by_a_correction_does_not_hide_a_collection_split(pg_env):
    """`wrong`/`restricted` edges are excluded from the read path's own
    existence union (see graph_pg.py's module docstring). Counting their
    claims here let invalid shared evidence manufacture an overlap between
    facts whose VALID evidence is disjoint — suppressing the report's most
    safety-sensitive number.
    """
    for verdict in ("wrong", "restricted"):
        with pg_env.begin() as conn:
            conn.execute(sa.text("DELETE FROM corrections"))
            conn.execute(sa.text("DELETE FROM claims"))
            conn.execute(sa.text("DELETE FROM edges"))
            conn.execute(sa.text("DELETE FROM node_aliases"))
            conn.execute(sa.text("DELETE FROM nodes"))
            _two_facts_in_disjoint_collections(conn)
            _seed_edge_claim(conn, edge_id="e1", src="f1", dst="f2", corpus_id="col_shared")
            _withhold(conn, subject_kind="edge", subject_id="e1", verdict=verdict)
        with pg_env.connect() as conn:
            report = _audit(conn)

        assert report["by_type"]["client"]["cross_collection_clusters"] == 1, verdict
