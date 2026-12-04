"""End-to-end tests for the LLM fact-extraction stage against the REAL
ingest chokepoint (``connectors/sharepoint/facts_extraction.py`` ->
``app.api.graph.facts_ingest``).

PG-only, no DuckDB half to parametrize against (A3 ratchet) — the facts
schema, the ingest run reports and the prompt-override row all live in
Postgres. Seeding mirrors ``tests/db_pg/test_graph_ingest_pg.py``'s style
(raw SQL for ``corpus_files``/``corpus_chunks``, the repo factory for the
mapping row) so the two files agree about what an ingestable document
looks like.

What these tests prove that the unit tests cannot: the batch this stage
produces is accepted BY THE ACTUAL VALIDATORS — the verbatim gate, the
anonymize-fail-closed declaration, the audience format check — rather than
by a mock that agrees with whatever we send.

No network: every test drives a stub extractor.
"""

from __future__ import annotations

import json
import secrets
from datetime import datetime, timezone
from pathlib import Path

import pytest
from src.sharepoint_access.scope import read_scope_for_user as _scope
import sqlalchemy as sa
from tests.helpers.read_scope import collection_scope

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_A = "col_facts_a"
CONNECTION_ID = "conn-facts-1"


# ---------------------------------------------------------------------------
# fixtures / seeding
# ---------------------------------------------------------------------------


@pytest.fixture
def pg_env(tmp_path, monkeypatch, pg_engine_at_head):

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from tests.db_pg._parity_sweep_util import _seed_pg_system_groups

    _seed_pg_system_groups(pg_engine_at_head)

    from src.repositories import user_group_members_repo, users_repo

    users_repo().create(id="admin1", email="admin@test.com", name="Admin")
    with pg_engine_at_head.connect() as conn:
        admin_gid = conn.execute(sa.text("SELECT id FROM user_groups WHERE name = 'Admin'")).scalar()
    user_group_members_repo().add_member("admin1", admin_gid, source="system_seed")

    # The stage attributes its ingest to the scheduler system user; seed it
    # rather than let each test discover the dependency.
    monkeypatch.setattr(
        "connectors.sharepoint.facts_extraction._ingest_identity",
        lambda: {"id": "admin1", "email": "admin@test.com"},
    )
    return pg_engine_at_head


def _seed_collection(collection_id: str = CORPUS_A) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, :by)"),
            {"id": collection_id, "slug": collection_id, "name": collection_id, "by": "admin1"},
        )


def _seed_document(
    *,
    corpus_id: str = CORPUS_A,
    file_id: str,
    doc_id: str,
    text: str,
    filename: str | None = None,
    path: str | None = None,
    sha256: str | None = None,
    status: str = "indexed",
) -> None:
    """``sha256`` defaults to a value DERIVED from ``file_id`` — distinct
    files get distinct content hashes unless a caller deliberately passes
    the SAME literal ``sha256`` for two files (the LLM-cache tests do
    exactly that, to seed byte-identical documents). A single shared
    literal default here would silently collide two unrelated documents
    under the content-hash cache — a real regression this default exists
    to keep the rest of this file's fixtures from tripping over."""
    if sha256 is None:
        sha256 = "sha-md-" + file_id

    from src.db_pg import get_engine
    from src.repositories import corpus_file_sources_repo

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status, path) "
                "VALUES (:id, :corpus_id, :filename, :sha256, :status, :path)"
            ),
            {
                "id": file_id,
                "corpus_id": corpus_id,
                "filename": filename or f"{file_id}.md",
                "sha256": sha256,
                "status": status,
                "path": path,
            },
        )
        if text:
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text) "
                    "VALUES (:id, :corpus_id, :file_id, 0, :text)"
                ),
                {
                    "id": "ck_" + secrets.token_hex(8),
                    "corpus_id": corpus_id,
                    "file_id": file_id,
                    "text": text,
                },
            )
    corpus_file_sources_repo().upsert(
        corpus_file_id=file_id,
        corpus_id=corpus_id,
        source_stable_id=f"graph:{file_id}",
        source_doc_id=doc_id,
        source_sha256="sha-src-" + file_id,
    )


def _seed_connection(*, scopes: list[dict] | None = None) -> None:
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id=CONNECTION_ID,
        name="SharePoint",
        source_type="sharepoint",
        config={
            "scopes": scopes
            if scopes is not None
            else [{"source_scope_id": "site:1", "collection_id": CORPUS_A, "anonymize": False}]
        },
    )


_ONTOLOGY_DOCUMENT = {
    "version": "0.1.0",
    "semantic_model": [
        {
            "name": "corpus ontology",
            "datasets": [
                {
                    "name": "engagement",
                    "source": "ontology_node_type:engagement",
                    "description": "One unit of contracted work.",
                    "fields": [{"name": "name"}],
                },
                {"name": "client", "source": "ontology_node_type:client", "fields": [{"name": "name"}]},
            ],
            "relationships": [{"name": "for_client", "from": "engagement", "to": "client"}],
        }
    ],
}


def _seed_ontology() -> None:
    from src.repositories import semantic_model_repo

    semantic_model_repo().upsert(
        id="sm_ontology",
        slug="corpus-ontology",
        name="corpus ontology",
        description="ontology",
        document=json.dumps(_ONTOLOGY_DOCUMENT),
        document_json=_ONTOLOGY_DOCUMENT,
        spec_version="0.1.0",
        content_hash="hash1",
        source="upload",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )


class StubExtractor:
    """The model seam: canned replies, keyed by the order documents are
    submitted in."""

    def __init__(self, replies, *, model: str = "claude-haiku-5-5") -> None:
        self._replies = dict(replies) if isinstance(replies, dict) else list(replies)
        self.model = model
        self.usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}
        self.seen: list[str] = []

    def call(self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw) -> str:
        self.seen.append(user_message)
        self.usage["calls"] += 1
        self.usage["input_tokens"] += 1000
        self.usage["output_tokens"] += 100
        if isinstance(self._replies, dict):
            reply = next(reply for phrase, reply in self._replies.items() if phrase in user_message)
        else:
            reply = self._replies[min(len(self.seen) - 1, len(self._replies) - 1)]
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def usage_snapshot(self) -> dict:
        return dict(self.usage)


def _stream(*facts: dict) -> str:
    nodes = [f for f in facts if "id" in f]
    edges = [f for f in facts if "src" in f]
    return "\n".join(["NODES", *[json.dumps(n) for n in nodes], "EDGES", *[json.dumps(e) for e in edges]])


def _run(extractor, **kwargs):
    from connectors.sharepoint.facts_extraction import run_facts_extraction

    kwargs.setdefault("transport", "sync")
    return run_facts_extraction(CONNECTION_ID, extractor=extractor, **kwargs)


# ---------------------------------------------------------------------------
# The wire format the real validators accept
# ---------------------------------------------------------------------------


def test_a_pass_writes_claims_through_the_real_ingest_chokepoint(pg_env):
    """The batch this stage builds is accepted BY THE ACTUAL ingest
    validators — not by a mock that agrees with whatever we send."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {"name": "Northwind rollout"},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    report = _run(StubExtractor([_stream(node)]))

    assert report["docs_extracted"] == 1
    assert report["nodes_emitted"] == 1
    assert report["claims_written"] == 1
    assert report["claims_rejected"] == 0
    assert report["ingest_failures"] == []

    from src.repositories import graph_repo

    found = graph_repo().search(_scope({"id": "admin1"}), type="engagement", filters={}, q=None, limit=10)
    assert [s["id"] for s in found["subjects"]] == ["engagement:northwind-rollout"] or found["subjects"]


def test_an_edge_lands_with_its_endpoints(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout is delivered for Contoso Ltd.")

    facts = [
        {
            "id": "engagement:northwind-rollout",
            "type": "engagement",
            "attrs": {},
            "evidence": [{"doc_id": "doc1", "quote": "The Northwind rollout"}],
        },
        {
            "id": "client:contoso-ltd",
            "type": "client",
            "attrs": {},
            "evidence": [{"doc_id": "doc1", "quote": "Contoso Ltd"}],
        },
        {
            "src": "engagement:northwind-rollout",
            "type": "for_client",
            "dst": "client:contoso-ltd",
            "attrs": {},
            "evidence": [{"doc_id": "doc1", "quote": "is delivered for Contoso Ltd"}],
        },
    ]
    report = _run(StubExtractor([_stream(*facts)]))

    assert report["nodes_emitted"] == 2
    assert report["edges_emitted"] == 1
    assert report["claims_written"] == 3
    assert report["claims_rejected"] == 0


def test_a_fabricated_quote_never_reaches_the_server(pg_env):
    """The in-process gate drops it, so `claims_rejected` at the ingest is
    zero — a producer that pre-checks must not show up as somebody else's
    rejection count."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    bad = {
        "id": "engagement:x",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "This sentence was never in the document."}],
    }
    report = _run(StubExtractor([_stream(bad), _stream(bad)]))

    assert report["facts_quotes_dropped"] == 1
    assert report["claims_written"] == 0
    assert report["claims_rejected"] == 0


# ---------------------------------------------------------------------------
# Per-connection retry policy override — connection.config.extraction.
# facts.retry_mode wins over the instance-level extraction.facts.retry_mode.
# One high-value connection can keep the corrective retry ON (a dropped
# quote there is a lost citation) while a long-tail connection runs with it
# OFF, without an instance.yaml edit that would flip every connection at
# once.
# ---------------------------------------------------------------------------


def test_a_connections_retry_mode_off_beats_the_instance_default(pg_env):
    """No instance-level `extraction.facts.retry_mode` is set in this test
    env, so the instance default is `on_gate_fail` (retries on a genuine
    failure) — the connection's own `off` override must still win."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    from src.repositories import source_connections_repo

    source_connections_repo().config_patch(CONNECTION_ID, {"extraction": {"facts": {"retry_mode": "off"}}})

    bad = {
        "id": "engagement:x",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "This sentence was never in the document."}],
    }
    # Only ONE reply scripted: a retry call reusing the last reply would
    # not error, but the call COUNT below still proves whether it happened.
    extractor = StubExtractor([_stream(bad)])
    report = _run(extractor)

    assert len(extractor.seen) == 1, "the connection's `off` override must suppress the retry entirely"
    assert report["facts_retries"] == 0
    assert report["facts_quotes_dropped"] == 1


def test_a_connection_with_no_override_falls_back_to_the_instance_default(pg_env):
    """The complement of the test above: a connection whose config sets
    nothing under `extraction.facts` behaves exactly like today (the
    instance default, `on_gate_fail` — one retry on a genuine failure)."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    bad = {
        "id": "engagement:x",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "This sentence was never in the document."}],
    }
    extractor = StubExtractor([_stream(bad), _stream(bad)])
    report = _run(extractor)

    assert len(extractor.seen) == 2, "no connection override — the instance default (on_gate_fail) retries"
    assert report["facts_retries"] == 1


# ---------------------------------------------------------------------------
# Deterministic quote repair, end to end through the REAL verbatim gate —
# cost-levers spec 2026-09-02 §2.1/§2.2. Proves the repaired quote is not
# just accepted by the in-process pre-check but also by
# `GraphPgRepository.ingest_batch`'s own, independent gate.
# ---------------------------------------------------------------------------


def test_a_normalization_artifact_is_repaired_with_no_retry(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The client’s rollout began in March.")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        # Straight apostrophe; the stored chunk has a curly one.
        "evidence": [{"doc_id": "doc1", "quote": "client's rollout"}],
    }
    extractor = StubExtractor([_stream(node)])
    report = _run(extractor)

    assert extractor.usage["calls"] == 1, "repaired before any retry — zero extra model calls"
    assert report["facts_retries"] == 0
    assert report["facts_quotes_repaired"] == 1
    assert report["facts_quotes_dropped"] == 0
    assert report["claims_written"] == 1
    assert report["claims_rejected"] == 0


def test_a_quote_spanning_two_chunks_ships_with_no_retry(pg_env):
    """A quote crossing what the extraction happened to split as two
    separate chunks, but present verbatim in the joined text the model was
    shown, passes on the FIRST attempt — no retry, no drop."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="")  # corpus_files row only

    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        for ordinal, chunk_text in enumerate(
            ["The Northwind rollout began in March", "and concluded successfully in April."]
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text) "
                    "VALUES (:id, :corpus_id, :file_id, :ordinal, :text)"
                ),
                {
                    "id": "ck_" + secrets.token_hex(8),
                    "corpus_id": CORPUS_A,
                    "file_id": "cf_1",
                    "ordinal": ordinal,
                    "text": chunk_text,
                },
            )

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "began in March\n\nand concluded successfully"}],
    }
    extractor = StubExtractor([_stream(node)])
    report = _run(extractor)

    assert extractor.usage["calls"] == 1
    assert report["facts_retries"] == 0
    assert report["facts_quotes_dropped"] == 0
    assert report["claims_written"] == 1
    assert report["claims_rejected"] == 0


# ---------------------------------------------------------------------------
# Idempotent re-runs
# ---------------------------------------------------------------------------


def test_a_second_pass_skips_an_unchanged_document(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }

    first = _run(StubExtractor([_stream(node)]))
    assert first["docs_extracted"] == 1

    second_extractor = StubExtractor([_stream(node)])
    second = _run(second_extractor)

    assert second["docs_extracted"] == 0
    assert second["docs_unchanged"] == 1
    assert second_extractor.seen == [], "an unchanged document must cost ZERO model calls"


def test_changed_content_is_re_extracted_and_replaces_its_claims(pg_env):
    """Replace mode (`full_documents`): a re-extraction must not leave the
    claims the new pass no longer makes."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    old = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    _run(StubExtractor([_stream(old)]))

    # The document's content changed (a re-crawl rewrote the markdown).
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE corpus_files SET sha256 = :s WHERE id = 'cf_1'"),
            {"s": "sha-md-2"},
        )
        conn.execute(sa.text("DELETE FROM corpus_chunks WHERE file_id = 'cf_1'"))
        conn.execute(
            sa.text(
                "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text) "
                "VALUES (:id, :corpus_id, 'cf_1', 0, :text)"
            ),
            {
                "id": "ck_" + secrets.token_hex(8),
                "corpus_id": CORPUS_A,
                "text": "The Northwind rollout finished in June.",
            },
        )

    new = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout finished in June"}],
    }
    second = _run(StubExtractor([_stream(new)]))
    assert second["docs_extracted"] == 1

    with get_engine().connect() as conn:
        quotes = [r[0] for r in conn.execute(sa.text("SELECT quote FROM claims")).fetchall()]
    assert quotes == ["rollout finished in June"], "the stale claim must be replaced, never accumulated"


def test_an_edit_reads_nothing_until_an_admin_starts_a_reread(pg_env, monkeypatch):
    from connectors.sharepoint.facts_counts import count_read_documents
    from connectors.sharepoint.facts_extraction import facts_document_counts

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    first = _run(StubExtractor([_stream(node)]))
    assert first["docs_extracted"] == 1
    assert first["prompt_origin"] == "builtin"

    from src.repositories import facts_prompt_repo

    facts_prompt_repo().set("EXTRACT DIFFERENTLY", updated_by="admin@test.com")

    idle = StubExtractor([])
    second = _run(idle)
    assert second["docs_extracted"] == 0
    assert second["docs_unchanged"] == 1
    assert idle.seen == []
    assert second["prompt_origin"] == "admin"
    assert facts_document_counts(CONNECTION_ID) == (0, 1)
    assert count_read_documents() == 1
    assert count_read_documents(collection_scope([])) == 0
    assert count_read_documents(collection_scope([CORPUS_A])) == 1

    reread = _run(StubExtractor([_stream(node)]), reread=True)
    assert reread["docs_extracted"] == 1
    assert facts_document_counts(CONNECTION_ID) == (0, 0)


def test_a_collection_without_a_connection_counts_its_pending_documents_from_its_own_ledger(pg_env):
    from connectors.sharepoint.facts_extraction import facts_document_counts, save_state
    from src.db_pg import get_engine
    from src.facts.collection_scope import ledger_key
    from src.repositories import corpus_file_sources_repo

    _seed_collection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
                "VALUES ('cf_2', :corpus_id, 'upload.md', 'sha-md-cf_2', 'indexed')"
            ),
            {"corpus_id": CORPUS_A},
        )
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status, parent_file_id) "
                "VALUES ('cf_member', :corpus_id, 'inside.md', 'sha-md-cf_member', 'indexed', 'cf_1')"
            ),
            {"corpus_id": CORPUS_A},
        )

    sources = corpus_file_sources_repo()
    assert [r["file_id"] for r in sources.pending_extraction_candidates([CORPUS_A])] == ["cf_1"]
    plain = sources.pending_extraction_candidates([CORPUS_A], source_anchored=False)
    assert {r["file_id"] for r in plain} == {"cf_1", "cf_2"}

    assert facts_document_counts(ledger_key(CORPUS_A)) == (2, 0)
    ledger = {"version": 1, "docs": {"cf_2": {"status": "done", "extracted_sha": "sha-md-cf_2"}}}
    save_state(ledger_key(CORPUS_A), ledger)
    assert facts_document_counts(ledger_key(CORPUS_A)) == (1, 1)


def test_a_pass_over_a_collection_without_a_connection_extracts_an_upload_and_keeps_the_ledger(pg_env):
    from connectors.sharepoint.facts_extraction import facts_document_counts, load_state, run_facts_extraction
    from src.db_pg import get_engine
    from src.facts.collection_scope import ledger_key
    from src.repositories import corpus_file_sources_repo

    _seed_collection()
    _seed_ontology()
    upload_sha, kept_sha = "a" * 16 + "0" * 48, "b" * 16 + "0" * 48
    with get_engine().begin() as conn:
        for file_id, sha, text in (
            ("cf_up", upload_sha, "The Northwind rollout began in March."),
            ("cf_keep", kept_sha, "The Contoso audit ended in May."),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
                    "VALUES (:id, :corpus_id, :filename, :sha, 'indexed')"
                ),
                {"id": file_id, "corpus_id": CORPUS_A, "filename": f"{file_id}.md", "sha": sha},
            )
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_chunks (id, corpus_id, file_id, ordinal, text) "
                    "VALUES (:id, :corpus_id, :file_id, 0, :text)"
                ),
                {"id": "ck_" + secrets.token_hex(8), "corpus_id": CORPUS_A, "file_id": file_id, "text": text},
            )
    sources = corpus_file_sources_repo()
    sources.upsert(corpus_file_id="cf_keep", corpus_id=CORPUS_A, source_stable_id="stable-keep")
    assert facts_document_counts(ledger_key(CORPUS_A)) == (2, 0)

    def fact(doc_id: str, name: str, quote: str) -> str:
        node = {"id": f"engagement:{name}", "type": "engagement", "attrs": {}}
        return _stream({**node, "evidence": [{"doc_id": doc_id, "quote": quote}]})

    replies = {
        "Northwind": fact("cf_up", "northwind", "rollout began in March"),
        "Contoso": fact("cf_keep", "contoso", "audit ended in May"),
    }
    first = run_facts_extraction(ledger_key(CORPUS_A), extractor=StubExtractor(replies), transport="sync")
    assert first["docs_extracted"] == 2

    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT quote, corpus_file_id FROM claims ORDER BY quote")).fetchall()
        stable = conn.execute(
            sa.text("SELECT source_stable_id FROM corpus_file_sources WHERE corpus_file_id = 'cf_keep'")
        ).scalar_one()
    assert [tuple(r) for r in rows] == [("audit ended in May", "cf_keep"), ("rollout began in March", "cf_up")]
    assert stable == "stable-keep"
    assert set(load_state(ledger_key(CORPUS_A))["docs"]) == {"cf_up", "cf_keep"}
    assert facts_document_counts(ledger_key(CORPUS_A)) == (0, 0)

    idle = StubExtractor([])
    second = run_facts_extraction(ledger_key(CORPUS_A), extractor=idle, transport="sync")
    assert second["docs_extracted"] == 0
    assert idle.seen == []


def _collection_fact(doc_id: str, name: str, quote: str) -> str:
    node = {"id": f"engagement:{name}", "type": "engagement", "attrs": {}}
    return _stream({**node, "evidence": [{"doc_id": doc_id, "quote": quote}]})


def test_a_collection_key_drives_the_counts_the_job_queue_and_the_ledger_cleanup(pg_env):
    from connectors.sharepoint.facts_extraction import (
        enqueue_facts_extraction_passes,
        facts_document_counts,
        load_state,
        run_facts_extraction,
    )
    from src.facts.collection_scope import drop_ledger, ledger_key

    key = ledger_key(CORPUS_A)
    _seed_collection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    assert facts_document_counts(key) == (1, 0)

    jobs = enqueue_facts_extraction_passes(key)
    assert len(jobs) == 1
    assert not jobs[0]["deduped"]

    replies = {"Northwind": _collection_fact("doc1", "northwind", "rollout began in March")}
    run_facts_extraction(key, extractor=StubExtractor(replies), transport="sync")
    assert facts_document_counts(key) == (0, 0)
    assert set(load_state(key)["docs"]) == {"cf_1"}

    drop_ledger(CORPUS_A)
    assert load_state(key)["docs"] == {}


def test_the_sweep_queues_one_pass_per_changed_collection_and_misses_no_file_added_while_it_runs(pg_env, monkeypatch):
    from connectors.sharepoint.facts_extraction import load_state, run_facts_extraction
    from src.facts.collection_scope import ledger_key
    from src.graph_extraction_sweep import _SEEN, _SUBMITTED, run
    from src.repositories import jobs_repo

    monkeypatch.setenv("AGNES_EXTRACTION_FACTS_ENABLED", "1")
    _SEEN.clear()
    _SUBMITTED.clear()
    key = ledger_key(CORPUS_A)
    _seed_collection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    _seed_document(file_id="cf_2", doc_id="doc2", text="The Contoso audit ended in May.")
    _seed_collection("col_crawled")
    _seed_document(corpus_id="col_crawled", file_id="cf_sp", doc_id="doc_sp", text="Crawled by SharePoint.")
    _seed_connection(scopes=[{"source_scope_id": "site:1", "collection_id": "col_crawled"}])
    _seed_collection("col_private")
    _seed_document(corpus_id="col_private", file_id="cf_private", doc_id="doc_p", text="A private note.")
    _share_with_a_group(CORPUS_A)
    _share_with_a_group("col_crawled")

    def passes() -> list[str]:
        return [job["status"] for job in jobs_repo().list(kind="sharepoint-facts-extraction")]

    assert run()["queued"] == [key]
    assert passes() == ["queued"]

    from app.worker.kinds import _run_sharepoint_facts_extraction
    from app.worker.runtime import _maybe_continue_facts_extraction

    queued = jobs_repo().list(kind="sharepoint-facts-extraction")[0]
    _maybe_continue_facts_extraction(queued, {"interrupted": True, "interrupted_reason": "timeout"})
    assert passes() == ["queued"]
    with pg_env.begin() as conn:
        conn.execute(sa.text("DELETE FROM resource_grants WHERE resource_id = :id"), {"id": CORPUS_A})
    assert _run_sharepoint_facts_extraction(queued["payload_json"]) == {"skipped": "collection_not_eligible"}
    _share_with_a_group(CORPUS_A)

    _seed_document(file_id="cf_3", doc_id="doc3", text="The Fabrikam plan was signed.")
    assert run()["queued"] == []
    assert passes() == ["queued"]

    replies = {
        "Northwind": _collection_fact("doc1", "northwind", "rollout began in March"),
        "Contoso": _collection_fact("doc2", "contoso", "audit ended in May"),
        "Fabrikam": _collection_fact("doc3", "fabrikam", "plan was signed"),
    }

    def read(limit: int | None = None) -> None:
        run_facts_extraction(key, extractor=StubExtractor(replies), transport="sync", max_documents=limit)

    def finish_pass() -> None:
        job = jobs_repo().claim_next(kinds=["sharepoint-facts-extraction"], worker_id="w1")
        assert job["priority"] < -1
        jobs_repo().complete(job["id"], "w1", job["lease_token"])

    finish_pass()
    assert run()["queued"] == [key]

    read(limit=1)
    finish_pass()
    assert run()["queued"] == [key]

    finish_pass()
    assert run()["queued"] == []

    read()
    assert run()["queued"] == []

    from src.sharepoint_access.connection_removal import prune_removed_connections

    prune_removed_connections()
    assert set(load_state(key)["docs"]) == {"cf_1", "cf_2", "cf_3"}

    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET sha256 = 'sha-new', updated_at = now() WHERE id = 'cf_1'"))
    assert run()["queued"] == [key]


def _share_with_a_group(collection_id: str) -> None:
    from src.repositories import resource_grants_repo, user_groups_repo

    group_id = user_groups_repo().get_by_name("Admin")["id"]
    resource_grants_repo().create(group_id, "collection", collection_id, assigned_by="admin1")


def test_the_sweep_keeps_two_collection_passes_in_flight_and_waits_at_the_spend_cap(pg_env, monkeypatch):
    from src.graph_extraction_sweep import _SEEN, _SUBMITTED, run

    monkeypatch.setenv("AGNES_EXTRACTION_FACTS_ENABLED", "1")
    _SEEN.clear()
    _SUBMITTED.clear()
    _seed_ontology()
    for n in (1, 2, 3):
        _seed_collection(f"col_{n}")
        _seed_document(corpus_id=f"col_{n}", file_id=f"cf_{n}", doc_id=f"doc{n}", text=f"Document {n}.")
        _share_with_a_group(f"col_{n}")

    import app.instance_config as ic

    with monkeypatch.context() as blocked:
        blocked.setattr(ic, "_instance_config", {"extraction": {"facts": {"daily_spend_cap_usd": -1}}})
        assert run()["queued"] == []

    first = run()["queued"]
    assert len(first) == 2
    assert run()["queued"] == []

    from src.facts.collection_scope import ledger_key
    from src.repositories import jobs_repo

    for _ in range(2):
        job = jobs_repo().claim_next(kinds=["sharepoint-facts-extraction"], worker_id="w1")
        jobs_repo().complete(job["id"], "w1", job["lease_token"])
    with monkeypatch.context() as blocked:
        blocked.setattr(ic, "_instance_config", {"extraction": {"facts": {"daily_spend_cap_usd": -1}}})
        assert run()["queued"] == []
    after_reset = run()["queued"]
    assert len(after_reset) == 2
    assert {ledger_key(f"col_{n}") for n in (1, 2, 3)} - set(first) <= set(after_reset)

    from connectors.sharepoint.state_store import merge_docs

    for key in after_reset:
        job = jobs_repo().claim_next(kinds=["sharepoint-facts-extraction"], worker_id="w1")
        jobs_repo().complete(job["id"], "w1", job["lease_token"])
        file_id = f"cf_{key.rsplit('_', 1)[1]}"
        merge_docs("facts", key, set_entries={file_id: {"status": "batch-submitted", "batch_id": "b1"}})
    assert sorted(run()["queued"]) == sorted(after_reset)
    waiting = jobs_repo().list(kind="sharepoint-facts-extraction", status="queued")
    assert [job["payload_json"]["max_documents"] for job in waiting] == [0, 0]

    for _ in range(2):
        job = jobs_repo().claim_next(kinds=["sharepoint-facts-extraction"], worker_id="w1")
        jobs_repo().complete(job["id"], "w1", job["lease_token"])
    monkeypatch.setattr(ic, "_instance_config", {"extraction": {"facts": {"transport": "sync"}}})
    run()
    waiting = jobs_repo().list(kind="sharepoint-facts-extraction", status="queued")
    assert waiting and all("max_documents" not in job["payload_json"] for job in waiting)


def test_a_full_listing_then_a_change_leaves_the_same_ledger_as_a_full_re_listing(pg_env):
    from connectors.sharepoint.facts_extraction import load_state, run_facts_extraction
    from src.db_pg import get_engine
    from src.facts.collection_scope import ledger_key

    first, second = "col_facts_a", "col_facts_b"
    _seed_collection(first)
    _seed_collection(second)
    _seed_ontology()
    alpha, beta, beta_changed = "Alpha began in March.", "Beta ended in May.", "Beta ended in June."
    _seed_document(corpus_id=first, file_id="a1", doc_id="a1", text=alpha, sha256="sha-alpha")
    _seed_document(corpus_id=first, file_id="a2", doc_id="a2", text=beta, sha256="sha-beta")

    def run(corpus_id: str, replies: dict) -> dict:
        return run_facts_extraction(ledger_key(corpus_id), extractor=StubExtractor(replies), transport="sync")

    initial = run(
        first,
        {
            "Alpha": _collection_fact("a1", "alpha", "began in March"),
            "May": _collection_fact("a2", "beta", "ended in May"),
        },
    )
    assert initial["docs_extracted"] == 2

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET sha256 = 'sha-beta-2' WHERE id = 'a2'"))
        conn.execute(sa.text("UPDATE corpus_chunks SET text = :text WHERE file_id = 'a2'"), {"text": beta_changed})
    changed = run(first, {"June": _collection_fact("a2", "beta", "ended in June")})
    assert changed["docs_extracted"] == 1

    _seed_document(corpus_id=second, file_id="b1", doc_id="b1", text=alpha, sha256="sha-alpha")
    _seed_document(corpus_id=second, file_id="b2", doc_id="b2", text=beta_changed, sha256="sha-beta-2")
    relisted = run(
        second,
        {
            "Alpha": _collection_fact("b1", "alpha", "began in March"),
            "June": _collection_fact("b2", "beta", "ended in June"),
        },
    )
    assert relisted["docs_extracted"] == 2

    def by_content(corpus_id: str) -> dict:
        docs = load_state(ledger_key(corpus_id))["docs"].values()
        return {entry["extracted_sha"]: entry["status"] for entry in docs}

    assert by_content(first) == by_content(second) == {"sha-alpha": "done", "sha-beta-2": "done"}


def test_purging_a_deleted_collection_drops_its_ledger_and_a_sharepoint_purge_keeps_it(pg_env):
    from app.worker.kinds import _purge_released_content
    from connectors.sharepoint.facts_extraction import load_state, save_state
    from src.facts.collection_scope import ledger_key
    from src.repositories import file_corpora_repo

    _seed_collection()
    key = ledger_key(CORPUS_A)
    save_state(key, {"version": 1, "docs": {"cf_1": {"status": "done", "extracted_sha": "sha-1"}}})
    file_corpora_repo().soft_delete(CORPUS_A)

    _purge_released_content({"corpus_id": CORPUS_A}, "sharepoint")
    assert set(load_state(key)["docs"]) == {"cf_1"}

    _purge_released_content({"corpus_id": CORPUS_A}, "all")
    assert load_state(key)["docs"] == {}


# ---------------------------------------------------------------------------
# Skips and refusals
# ---------------------------------------------------------------------------


def test_a_spreadsheet_is_extracted_like_any_other_document(pg_env):
    """No tabular skip: a spreadsheet's markdown-table conversion goes
    through the exact same walk, model call and verbatim gate as prose —
    its cells and rows can state facts, so it must reach the model."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(
        file_id="cf_1",
        doc_id="doc1",
        text="| Department | Budget |\n| Marketing | 45000 |",
        filename="numbers.md",
        path="Finance/numbers.xlsx",
    )
    node = {
        "id": "engagement:marketing-budget",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "Marketing | 45000"}],
    }

    extractor = StubExtractor([_stream(node)])
    report = _run(extractor)

    assert report["docs_skipped_tabular"] == 0
    assert report["docs_extracted"] == 1
    assert extractor.seen != [], "a spreadsheet's markdown table must reach the model"


def test_a_stale_skipped_tabular_state_entry_is_re_planned(pg_env):
    """A per-document state entry written by an older Agnes version (before
    the tabular skip was removed) must not be trusted as "done" — the next
    pass re-extracts it exactly like a document that was never processed."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(
        file_id="cf_1",
        doc_id="doc1",
        text="| Department | Budget |\n| Marketing | 45000 |",
        filename="numbers.md",
        path="Finance/numbers.xlsx",
    )

    from connectors.sharepoint.facts_extraction import save_state

    save_state(
        CONNECTION_ID,
        {"version": 1, "docs": {"cf_1": {"status": "skipped-tabular", "at": "2026-01-01T00:00:00+00:00"}}},
    )

    node = {
        "id": "engagement:marketing-budget",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "Marketing | 45000"}],
    }
    extractor = StubExtractor([_stream(node)])
    report = _run(extractor)

    assert report["docs_extracted"] == 1
    assert extractor.seen != [], "a stale skipped-tabular entry must not block re-extraction"


def test_a_not_yet_indexed_document_is_left_for_the_next_pass(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="Some text.", status="pending")

    extractor = StubExtractor([_stream()])
    report = _run(extractor)

    assert report["docs_skipped_not_indexed"] == 1
    assert extractor.seen == []


def test_an_instance_with_no_ontology_refuses_to_run(pg_env):
    """Extracting against no schema is not a cheaper extraction — it is a
    different, unusable one."""
    from connectors.sharepoint.facts_extraction import FactsExtractionUnavailable

    _seed_collection()
    _seed_connection()
    _seed_document(file_id="cf_1", doc_id="doc1", text="Some text.")

    with pytest.raises(FactsExtractionUnavailable, match="no ontology"):
        _run(StubExtractor([_stream()]))


def test_one_document_failing_never_costs_the_others_their_results(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    _seed_document(file_id="cf_2", doc_id="doc2", text="The Contoso rollout began in April.")

    good = {
        "id": "engagement:a",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "began in March"}],
    }
    good2 = {
        "id": "engagement:b",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc2", "quote": "began in April"}],
    }

    class Flaky(StubExtractor):
        def call(
            self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw
        ) -> str:
            if "doc1" in user_message:
                self.seen.append(user_message)
                raise ValueError("model returned nonsense for this one")
            return super().call(user_message)

    report = _run(Flaky([_stream(good), _stream(good2)]), concurrency=1)

    assert report["facts_failed"] == 1
    assert report["docs_extracted"] == 1, "the healthy document still landed"
    assert report["claims_written"] == 1


def test_a_permanent_model_error_fails_only_that_document(pg_env):
    """A 400 ``invalid_request_error`` (e.g. "prompt is too long") on the
    SYNC transport fails only THAT document: `facts_failed` counts it (with
    `facts_failed_reasons` naming why), the healthy document still lands,
    and the pass returns NORMALLY rather than raising
    `FactsExtractionUnavailable` — the sync-transport half of the same
    contract the batch transport's `invalid_request` handling
    (`_requeue_or_fail`) already has. Mirrors
    `test_one_document_failing_never_costs_the_others_their_results`, but
    for the SPECIFIC permanent-error class the live 2026-09 incident hit."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    _seed_document(file_id="cf_2", doc_id="doc2", text="The Contoso rollout began in April.")

    good2 = {
        "id": "engagement:b",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc2", "quote": "began in April"}],
    }

    from connectors.sharepoint.facts_extraction import FactsDocumentError

    class OneDocPermanentlyFails(StubExtractor):
        def call(
            self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw
        ) -> str:
            if "doc1" in user_message:
                self.seen.append(user_message)
                raise FactsDocumentError(
                    "fact extraction permanently failed (invalid_request): BadRequestError: "
                    "prompt is too long: 316295 tokens > 200000 maximum",
                    reason="invalid_request",
                )
            return super().call(user_message)

    report = _run(OneDocPermanentlyFails([_stream(good2)]), concurrency=1)

    assert report["facts_failed"] == 1
    assert report["facts_failed_reasons"] == {"invalid_request": 1}
    assert report["docs_extracted"] == 1, "the healthy document still landed"
    assert report["claims_written"] == 1


def test_an_unreachable_model_stops_the_pass_loudly(pg_env):
    """Never a silent "0 facts": that is indistinguishable from a corpus
    that genuinely has none."""
    from connectors.sharepoint.facts_extraction import FactsExtractionUnavailable

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="Some text.")

    with pytest.raises(FactsExtractionUnavailable):
        _run(StubExtractor([FactsExtractionUnavailable("no credential")]))


def test_a_provider_limit_hit_ends_the_sync_pass_cleanly_instead_of_failing_the_job(pg_env):
    """A closed-set provider refusal (TCRD-296 synthesis F.25) is NOT the
    same failure posture as an unreachable model above: the pass completes
    with ``interrupted_reason: "provider_limit"`` rather than raising —
    the whole point is that this ends up a `done` job, not a `failed` one,
    so the crawl's streamed trigger has a condition to check instead of a
    failed-job row to retry blindly."""
    from connectors.sharepoint.facts_extraction import ProviderLimitHit
    from src.repositories import extraction_conditions_repo

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="Some text.")

    report = _run(
        StubExtractor([ProviderLimitHit("workspace usage limit hit", reason="workspace_limit", retry_after_s=None)])
    )
    assert report["interrupted"] is True
    assert report["interrupted_reason"] == "provider_limit"

    conditions = extraction_conditions_repo().list_active()
    assert len(conditions) == 1
    assert conditions[0]["reason"] == "workspace_limit"
    assert conditions[0]["provider"] == "anthropic"


def test_a_successful_sync_pass_clears_an_active_provider_limit_condition(pg_env):
    """The signal the provider is answering again: once a pass for a
    provider completes WITHOUT hitting a refusal, whatever condition that
    provider had active is cleared — this is what makes the manual trigger
    (``POST …/facts-extract``) a real "clear" action rather than a no-op."""
    from src.repositories import extraction_conditions_repo

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    extraction_conditions_repo().record(
        reason="workspace_limit",
        provider="anthropic",
        model="claude-haiku-5-5",
        region=None,
        message="stale condition from an earlier pass",
        retry_after_s=None,
    )
    assert extraction_conditions_repo().list_active() != []

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {"name": "Northwind rollout"},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    report = _run(StubExtractor([_stream(node)]))
    assert report["interrupted"] is False

    assert extraction_conditions_repo().list_active() == []


# ---------------------------------------------------------------------------
# Anonymization declaration — the fail-closed ingest gate
# ---------------------------------------------------------------------------


def test_an_anonymize_marked_collection_is_declared_so_the_gate_accepts_it(pg_env):
    """The ingest REFUSES a batch touching an anonymize-marked corpus that
    the batch does not declare (403 anonymization_not_declared). This pass
    must declare it — the documents it quotes were anonymized by the crawl
    before they were ever ingested."""
    _seed_collection()
    _seed_connection(scopes=[{"source_scope_id": "site:1", "collection_id": CORPUS_A, "anonymize": True}])
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="PERSON_a1b2c3 led the Northwind rollout.")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "led the Northwind rollout"}],
    }
    report = _run(StubExtractor([_stream(node)]))

    assert report["ingest_failures"] == [], "an undeclared anonymize-marked corpus would 403 here"
    assert report["claims_written"] == 1

    from src.repositories import graph_ingest_runs_repo

    runs = graph_ingest_runs_repo().list_recent(limit=5)
    assert runs and runs[0]["anonymization"]["declared"] is True
    assert runs[0]["anonymization"]["scopes"][CORPUS_A]["docs_anonymized"] == 1


def test_a_refused_batchs_ledger_downgrade_survives_a_pass_whose_every_flush_is_refused(pg_env, monkeypatch):
    """TCRD-296 gap #62: the ledger correction a refused flush applies
    (``_BatchShipper._revert_ledger``) must be PERSISTED, not merely held
    in memory — a pass with exactly one batch, and that batch refused,
    never reaches the success branch's own ``save_state`` call. Forces a
    REAL ingest refusal (the anonymize-fail-closed gate, undeclared) rather
    than a mock, so this proves the real `POST …/facts/ingest` -> shipper
    -> ledger path end to end."""
    _seed_collection()
    _seed_connection(scopes=[{"source_scope_id": "site:1", "collection_id": CORPUS_A, "anonymize": True}])
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="PERSON_a1b2c3 led the Northwind rollout.")

    # The producer-side declaration this pass would normally make on its
    # own — suppressed, so the SAME undeclared-anonymize-marked-corpus gate
    # `test_an_anonymize_marked_collection_is_declared_so_the_gate_accepts_it`
    # proves accepts a correct declaration now refuses this one instead.
    monkeypatch.setattr("connectors.sharepoint.facts_extraction.anonymize_marked_collection_ids", lambda conn: set())

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "led the Northwind rollout"}],
    }
    report = _run(StubExtractor([_stream(node)]))

    assert report["docs_extracted"] == 1
    assert len(report["ingest_failures"]) == 1
    assert report["ingest_failures"][0]["status"] == 403
    assert report["claims_written"] == 0

    from connectors.sharepoint.facts_extraction import load_state

    # A FRESH load — proves the correction was actually written to the
    # state store, not merely mutated on the in-memory `docs_state` this
    # run's own `state` object happened to hold.
    persisted = load_state(CONNECTION_ID)
    entry = persisted["docs"]["cf_1"]
    assert entry["status"] == "ingest_refused"
    assert entry["retry_count"] == 1


# ---------------------------------------------------------------------------
# Usage accounting + concurrency
# ---------------------------------------------------------------------------


def test_the_run_reports_what_it_spent(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    node = {
        "id": "engagement:a",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "began in March"}],
    }

    report = _run(StubExtractor([_stream(node)]))
    usage = report["facts_usage"]

    assert usage["calls"] == 1
    assert usage["input_tokens"] == 1000
    assert usage["documents"] == 1
    assert usage["model"] == "claude-haiku-5-5"
    assert usage["estimated_cost_usd"] > 0

    from src.repositories import graph_ingest_runs_repo

    runs = graph_ingest_runs_repo().list_recent(limit=5)
    assert runs[0]["llm_usage"]["input_tokens"] == 1000


# ---------------------------------------------------------------------------
# Content-hash LLM response cache (cost-levers spec 2026-09-02, lever B) —
# end to end against the REAL `facts_llm_cache` table.
# ---------------------------------------------------------------------------


def test_facts_llm_cache_pg_repository_round_trips(pg_env):
    from src.repositories import facts_llm_cache_repo

    repo = facts_llm_cache_repo()
    assert repo.get("missing-key") is None

    repo.put(
        "key1",
        sha256="sha-1",
        model="claude-haiku-5-5",
        fingerprint="fp1",
        response={"text": "NODES\nEDGES\n"},
        usage={"input_tokens": 1000, "output_tokens": 100},
    )
    row = repo.get("key1")
    assert row["response"] == {"text": "NODES\nEDGES\n"}
    assert row["usage"] == {"input_tokens": 1000, "output_tokens": 100}
    assert row["sha256"] == "sha-1"
    assert row["model"] == "claude-haiku-5-5"
    assert row["fingerprint"] == "fp1"

    stats = repo.stats()
    assert stats == {"rows": 1, "distinct_documents": 1}

    # Upsert: the SAME key overwrites its own row rather than erroring.
    repo.put(
        "key1", sha256="sha-1", model="claude-haiku-5-5", fingerprint="fp1", response={"text": "NODES\nEDGES\nmore"}
    )
    assert repo.get("key1")["response"] == {"text": "NODES\nEDGES\nmore"}
    assert repo.stats()["rows"] == 1

    assert repo.clear() == 1
    assert repo.get("key1") is None
    assert repo.stats() == {"rows": 0, "distinct_documents": 0}


def test_a_byte_identical_document_is_served_from_cache_not_a_second_model_call(pg_env):
    """The lever's own scenario: a consultancy keeps several copies of the
    same document (v1/v2/final in different folders) — two different
    files, same content hash, cost ONE model call between them."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    text = "The Northwind rollout began in March."
    _seed_document(file_id="cf_1", doc_id="doc1", text=text, sha256="sha-dup-1")
    _seed_document(file_id="cf_2", doc_id="doc2", text=text, sha256="sha-dup-1")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    # Only ONE reply scripted — a second real call would reuse it (the stub
    # clamps its index), so the call COUNT below is what actually proves
    # the cache, not merely "the pass didn't crash".
    extractor = StubExtractor([_stream(node)])
    # concurrency=1 is load-bearing (see the next test): the pass extracts
    # documents in parallel by default, so doc 2 can start before doc 1 has
    # written its cache row — a legitimate miss that shows up as a second
    # model call and made this test flaky in CI.
    report = _run(extractor, concurrency=1)

    assert report["docs_extracted"] == 2
    assert len(extractor.seen) == 1, "the second, byte-identical document must cost zero model calls"
    assert report["facts_usage"]["cache_hits"] == 1

    from src.repositories import facts_llm_cache_repo

    assert facts_llm_cache_repo().stats()["rows"] == 1


def test_a_cache_served_reply_ships_claims_under_the_serving_documents_own_doc_id(pg_env):
    """TCRD-296 gap #62: cf_1 and cf_2 share a converted-markdown hash (the
    LLM-cache key) but are DIFFERENT documents (different doc_id) — a
    legitimate cache hit whose replayed reply, uncorrected, still cites
    cf_1's doc_id. The claim the cache-served reply produces for cf_2 must
    land on cf_2, never silently attach to cf_1 or get rejected."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    text = "The Northwind rollout began in March."
    _seed_document(file_id="cf_1", doc_id="doc1", text=text, sha256="sha-dup-2")
    _seed_document(file_id="cf_2", doc_id="doc2", text=text, sha256="sha-dup-2")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    extractor = StubExtractor([_stream(node)])
    # concurrency=1 is load-bearing, not tidiness. The pass extracts
    # documents in parallel (`extraction.facts.concurrency`, default 3) and
    # there is no in-flight guard on the content hash, so at the default two
    # documents sharing one hash can BOTH be dispatched before either has
    # written its cache row — a legitimate miss that costs a second model
    # call. This test's subject is what a cache HIT does to the replayed
    # reply's doc_id, so the hit has to be a precondition rather than a
    # scheduling coincidence; measured at the default it failed 1 run in 12.
    # (An in-flight guard would make the parallel case hit too. That is an
    # efficiency feature this pass does not have and this test should not be
    # the place it gets asserted into existence.)
    report = _run(extractor, concurrency=1)

    assert report["docs_extracted"] == 2
    assert len(extractor.seen) == 1, "the cache hit must still cost zero model calls"
    assert report["claims_written"] == 2, "each document's own evidence is a separate, valid claim"
    assert report["claims_rejected"] == 0
    assert report["facts_evidence_doc_id_rewritten"] == 1

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT corpus_file_id FROM claims ORDER BY corpus_file_id")).mappings().all()
    assert sorted(r["corpus_file_id"] for r in rows) == ["cf_1", "cf_2"]


def test_llm_cache_can_be_disabled_even_on_postgres(pg_env, monkeypatch):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    text = "The Northwind rollout began in March."
    _seed_document(file_id="cf_1", doc_id="doc1", text=text, sha256="sha-dup-2")
    _seed_document(file_id="cf_2", doc_id="doc2", text=text, sha256="sha-dup-2")

    monkeypatch.setenv("AGNES_EXTRACTION_FACTS_LLM_CACHE", "0")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    extractor = StubExtractor([_stream(node), _stream(node)])
    report = _run(extractor)

    assert report["docs_extracted"] == 2
    assert len(extractor.seen) == 2, "the cache is off — both documents call the model"
    assert report["facts_usage"]["cache_hits"] == 0


@pytest.mark.parametrize("workers", [1, 4])
def test_concurrency_does_not_change_the_outcome(pg_env, workers):
    """The knob buys wall clock, never a different result: same documents,
    same claims, same counters at 1 and at 4."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    for i in range(6):
        _seed_document(
            file_id=f"cf_{i}",
            doc_id=f"doc{i}",
            text=f"The rollout number {i} began in March.",
        )

    def reply(message: str) -> str:
        doc_id = json.loads(message.split("```json\n", 1)[1].split("\n```", 1)[0])["doc_id"]
        index = doc_id.removeprefix("doc")
        return _stream(
            {
                "id": f"engagement:rollout-{index}",
                "type": "engagement",
                "attrs": {},
                "evidence": [{"doc_id": doc_id, "quote": f"rollout number {index} began in March"}],
            }
        )

    class Scripted(StubExtractor):
        def call(
            self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw
        ) -> str:
            self.seen.append(user_message)
            self.usage["calls"] += 1
            self.usage["input_tokens"] += 1000
            return reply(user_message)

    report = _run(Scripted([]), concurrency=workers)

    assert report["docs_extracted"] == 6
    assert report["claims_written"] == 6
    assert report["facts_quotes_dropped"] == 0
    assert report["concurrency"] == workers

    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        quotes = sorted(r[0] for r in conn.execute(sa.text("SELECT quote FROM claims")).fetchall())
    assert quotes == sorted(f"rollout number {i} began in March" for i in range(6))


def test_concurrency_source_is_reported(pg_env, monkeypatch):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="Some text here.")

    report = _run(StubExtractor([_stream()]))
    assert report["concurrency"] == 3
    assert report["concurrency_source"] == "default"


def test_a_multi_batch_pass_reports_each_batchs_own_spend(pg_env, monkeypatch):
    """`GET /api/graph/ingest-runs` SUMS every persisted run's `llm_usage`,
    so a batch reporting the run's running total would inflate a
    multi-batch pass's cost — a 3-batch pass would read as 2x what it
    actually spent."""
    import connectors.sharepoint.facts_extraction as stage

    monkeypatch.setattr(stage, "DEFAULT_BATCH_DOCUMENTS", 1)  # one batch per document

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    for i in range(3):
        _seed_document(file_id=f"cf_{i}", doc_id=f"doc{i}", text=f"The rollout number {i} began in March.")

    def reply(message: str) -> str:
        doc_id = json.loads(message.split("```json\n", 1)[1].split("\n```", 1)[0])["doc_id"]
        index = doc_id.removeprefix("doc")
        return _stream(
            {
                "id": f"engagement:rollout-{index}",
                "type": "engagement",
                "attrs": {},
                "evidence": [{"doc_id": doc_id, "quote": f"rollout number {index} began in March"}],
            }
        )

    class Scripted(StubExtractor):
        def call(
            self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw
        ) -> str:
            self.seen.append(user_message)
            self.usage["calls"] += 1
            self.usage["input_tokens"] += 1000
            return reply(user_message)

    report = _run(Scripted([]), concurrency=1)
    assert report["ingest_batches"] == 3
    assert report["facts_usage"]["input_tokens"] == 3000

    from src.repositories import graph_ingest_runs_repo

    runs = graph_ingest_runs_repo().list_recent(limit=10)
    assert len(runs) == 3
    per_batch = [r["llm_usage"]["input_tokens"] for r in runs]
    assert sorted(per_batch) == [1000, 1000, 1000], "each batch reports ITS OWN spend, not the running total"
    assert sum(per_batch) == report["facts_usage"]["input_tokens"]


def test_a_multi_batch_pass_sweeps_orphans_exactly_once(pg_env, monkeypatch):
    """TCRD-296 C.12: a 3-batch pass calls ``sweep_orphans()`` exactly
    ONCE, after the whole pass has shipped — not once per batch (the live
    finding: 7 parallel passes each sweeping per batch deleted 75,447
    subjects against 10,784 created in 30 minutes, ~13% of documents
    failing on a foreign-key violation). A pre-existing, genuinely stale
    orphan proves the single sweep that DOES run is a real one, not a
    no-op — and the pass report carries the count."""
    import connectors.sharepoint.facts_extraction as stage
    from src.db_pg import get_engine
    from src.repositories import graph_repo
    from src.repositories.graph_pg import GraphPgRepository

    monkeypatch.setattr(stage, "DEFAULT_BATCH_DOCUMENTS", 1)  # one batch per document

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    for i in range(3):
        _seed_document(file_id=f"cf_{i}", doc_id=f"doc{i}", text=f"The rollout number {i} began in March.")

    stale_id = graph_repo().create_node(type="engagement", natural_key="engagement:pre-existing-orphan")
    with get_engine().begin() as conn:
        conn.execute(
            sa.text("UPDATE nodes SET created_at = now() - interval '1 hour' WHERE id = :id"),
            {"id": stale_id},
        )

    calls = {"n": 0}
    real_sweep = GraphPgRepository.sweep_orphans

    def _counting_sweep(self, **kwargs):
        calls["n"] += 1
        return real_sweep(self, **kwargs)

    monkeypatch.setattr(GraphPgRepository, "sweep_orphans", _counting_sweep)

    def reply(message: str) -> str:
        doc_id = json.loads(message.split("```json\n", 1)[1].split("\n```", 1)[0])["doc_id"]
        index = doc_id.removeprefix("doc")
        return _stream(
            {
                "id": f"engagement:rollout-{index}",
                "type": "engagement",
                "attrs": {},
                "evidence": [{"doc_id": doc_id, "quote": f"rollout number {index} began in March"}],
            }
        )

    class Scripted(StubExtractor):
        def call(
            self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw
        ) -> str:
            self.seen.append(user_message)
            self.usage["calls"] += 1
            self.usage["input_tokens"] += 1000
            return reply(user_message)

    report = _run(Scripted([]), concurrency=1)

    assert report["ingest_batches"] == 3
    assert calls["n"] == 1, "sweep_orphans() must run once per PASS, not once per batch"
    assert report["orphans_swept"] >= 1
    assert report["orphans_sweep_skipped"] is False

    with get_engine().connect() as conn:
        still_there = conn.execute(sa.text("SELECT 1 FROM nodes WHERE id = :id"), {"id": stale_id}).scalar()
    assert still_there is None, "the pass's own single end-of-pass sweep must still reap a real orphan"


def test_an_expired_deadline_stops_between_documents_and_keeps_what_it_paid_for(pg_env):
    """The crawl that preceded this pass genuinely finished, so the run is
    not failed — the block says `interrupted: timeout`, whatever was
    already extracted is SHIPPED (those calls are paid for either way), and
    the per-document state means the rest is simply next run's work."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    for i in range(4):
        _seed_document(file_id=f"cf_{i}", doc_id=f"doc{i}", text=f"The rollout number {i} began in March.")

    class ExpiringDeadline:
        """Expires once one document has been submitted."""

        def __init__(self) -> None:
            self.checks = 0

        @property
        def expired(self) -> bool:
            self.checks += 1
            return self.checks > 1

    def reply(message: str) -> str:
        doc_id = json.loads(message.split("```json\n", 1)[1].split("\n```", 1)[0])["doc_id"]
        index = doc_id.removeprefix("doc")
        return _stream(
            {
                "id": f"engagement:rollout-{index}",
                "type": "engagement",
                "attrs": {},
                "evidence": [{"doc_id": doc_id, "quote": f"rollout number {index} began in March"}],
            }
        )

    class Scripted(StubExtractor):
        def call(
            self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw
        ) -> str:
            self.seen.append(user_message)
            self.usage["calls"] += 1
            return reply(user_message)

    report = _run(Scripted([]), concurrency=1, deadline=ExpiringDeadline())

    assert report["interrupted"] is True
    assert report["interrupted_reason"] == "timeout"
    assert report["docs_extracted"] == 1, "the one document already submitted was drained, not abandoned"
    assert report["claims_written"] == 1

    # …and the next run picks up where this one stopped.
    second = _run(Scripted([]))
    assert second["docs_extracted"] == 3
    assert second["docs_unchanged"] == 1


# ---------------------------------------------------------------------------
# `on_progress` — the liveness seam (owner-frustration fix, 2026-09-02): a
# healthy multi-hour facts pass never checkpointed at all, so the crawl's own
# `_STALL_AFTER_S`-derived liveness check declared it dead the longer (and
# more expensive) it ran. This proves the REAL walk/submit/drain loop calls
# it, not just the wiring closure on the crawler side (covered separately in
# `tests/test_sharepoint_crawler.py::TestFactsProgressCheckpointing`).
# ---------------------------------------------------------------------------


def test_on_progress_fires_before_the_first_document_and_after_each_one(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    _seed_document(file_id="cf_2", doc_id="doc2", text="The Contoso rollout began in April.")

    node1 = {
        "id": "engagement:a",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "began in March"}],
    }
    node2 = {
        "id": "engagement:b",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc2", "quote": "began in April"}],
    }

    updates: list[dict] = []
    _run(
        StubExtractor([_stream(node1), _stream(node2)]),
        concurrency=1,  # deterministic submission/drain order
        on_progress=lambda update: updates.append(dict(update)),
    )

    # Fired once BEFORE the first submission — the honest "we don't know
    # yet" value — so a caller wired to a run recorder can flip its row's
    # phase to "facts" immediately rather than only once a (possibly slow)
    # first document finishes.
    assert updates[0] == {"docs_done": 0, "docs_total": 0, "current_path": None}
    # …then once per document, `docs_total` GROWING as the walk discovers
    # more candidates — never invented ahead of what has actually been
    # submitted (the same honesty rule `files_seen` follows on the crawl
    # side).
    assert updates[1] == {"docs_done": 1, "docs_total": 1, "current_path": "cf_1.md"}
    assert updates[2] == {"docs_done": 2, "docs_total": 2, "current_path": "cf_2.md"}
    assert len(updates) == 3


def test_on_progress_counts_a_failed_document_as_done_too(pg_env):
    """A document that errors is still one fewer left — the checkpoint this
    drives must move even on a run that is about to fail one document."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    _seed_document(file_id="cf_2", doc_id="doc2", text="The Contoso rollout began in April.")

    good = {
        "id": "engagement:b",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc2", "quote": "began in April"}],
    }

    class Flaky(StubExtractor):
        def call(
            self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw
        ) -> str:
            if "doc1" in user_message:
                self.seen.append(user_message)
                raise ValueError("model returned nonsense")
            return super().call(user_message)

    updates: list[dict] = []
    report = _run(
        Flaky([_stream(good)]),
        concurrency=1,
        on_progress=lambda update: updates.append(dict(update)),
    )

    assert report["facts_failed"] == 1
    docs_done_sequence = [u["docs_done"] for u in updates]
    assert docs_done_sequence == [0, 1, 2], "the failed document still advances docs_done"


def test_on_progress_is_never_called_when_the_stage_refuses_to_run(pg_env):
    """No corpus was walked, so there is nothing to report progress on —
    never a call with invented zeros for a pass that never started."""
    from connectors.sharepoint.facts_extraction import FactsExtractionUnavailable

    _seed_collection()
    _seed_connection()
    _seed_document(file_id="cf_1", doc_id="doc1", text="Some text.")

    updates: list[dict] = []
    with pytest.raises(FactsExtractionUnavailable, match="no ontology"):
        _run(StubExtractor([_stream()]), on_progress=lambda update: updates.append(dict(update)))
    assert updates == []


# ---------------------------------------------------------------------------
# Batch transport (extraction.facts.transport: batch) — the SAME ingest
# chokepoint and gate contract as the sync tests above, driven through the
# Batches API instead. No network: `FakeBatchesAPI` stands in for
# `client.messages.batches`.
# ---------------------------------------------------------------------------


def _fake_message(text: str, *, usage: dict) -> object:
    block = type("_FBlock", (), {"type": "text", "text": text})()
    usage_obj = type(
        "_FUsage",
        (),
        {
            "input_tokens": usage.get("input_tokens", 0),
            "output_tokens": usage.get("output_tokens", 0),
            "cache_creation_input_tokens": usage.get("cache_creation_input_tokens", 0),
            "cache_read_input_tokens": usage.get("cache_read_input_tokens", 0),
        },
    )()
    return type("_FMessage", (), {"content": [block], "usage": usage_obj})()


def _fake_batch_result(
    custom_id: str, *, kind: str, message: object | None = None, error_type: str | None = None
) -> object:
    error = None
    if error_type is not None:
        error = type("_FError", (), {"type": error_type, "message": error_type})()
    result = type("_FResult", (), {"type": kind, "message": message, "error": error})()
    return type("_FItem", (), {"custom_id": custom_id, "result": result})()


class FakeBatchesAPI:
    """No-network double for ``client.messages.batches``.

    ``outcomes`` maps ``custom_id -> ("succeeded", reply_text) |
    ("errored", error_type) | ("canceled", None) | ("expired", None)`` — OR
    a LIST of such tuples, consumed in order across repeated ``create()``
    calls for the same custom_id (the seam a corrective-retry-batch test
    uses: the FIRST batch gets entry 0, the follow-up retry batch entry 1).
    A batch is ``ended`` immediately after ``create()`` unless ``hold()``
    is called for its id right after — the seam the resumability/deadline
    tests use to keep a batch ``in_progress`` until ``release()``.
    """

    def __init__(self, outcomes: dict | None = None, *, usage: dict | None = None) -> None:
        self.outcomes = outcomes or {}
        self.usage = usage or {"input_tokens": 1000, "output_tokens": 100}
        self.created: list[list] = []
        self.retrieved: list[str] = []
        self._next_id = 0
        self._held: set[str] = set()
        self._results: dict[str, list] = {}
        self._attempt: dict[str, int] = {}

    def create(self, *, requests):
        self._next_id += 1
        batch_id = f"batch_{self._next_id}"
        self.created.append(list(requests))
        results = []
        for req in requests:
            custom_id = req["custom_id"]
            spec = self.outcomes.get(custom_id, ("succeeded", "NODES\nEDGES\n"))
            if isinstance(spec, list):
                idx = min(self._attempt.get(custom_id, 0), len(spec) - 1)
                self._attempt[custom_id] = self._attempt.get(custom_id, 0) + 1
                kind, payload = spec[idx]
            else:
                kind, payload = spec
            if kind == "succeeded":
                results.append(
                    _fake_batch_result(custom_id, kind="succeeded", message=_fake_message(payload, usage=self.usage))
                )
            elif kind == "errored":
                results.append(_fake_batch_result(custom_id, kind="errored", error_type=payload or "overloaded_error"))
            else:
                results.append(_fake_batch_result(custom_id, kind=kind))
        self._results[batch_id] = results
        return type("_FBatch", (), {"id": batch_id})()

    def hold(self, batch_id: str) -> None:
        self._held.add(batch_id)

    def release(self, batch_id: str) -> None:
        self._held.discard(batch_id)

    def retrieve(self, batch_id: str):
        self.retrieved.append(batch_id)
        status = "in_progress" if batch_id in self._held else "ended"
        return type("_FBatch", (), {"id": batch_id, "processing_status": status})()

    def results(self, batch_id: str):
        # Reversed on purpose — the SDK's own contract is "any order", and
        # this proves the collector never assumes submission order.
        return iter(list(reversed(self._results.get(batch_id, []))))


class FakeBatchClient:
    def __init__(self, api: FakeBatchesAPI) -> None:
        self.messages = type("_FMessages", (), {"batches": api})()


class SyncRetryBatchClient(FakeBatchClient):
    """A :class:`FakeBatchClient` that ALSO answers ``client.messages.
    create(...)`` — the corrective retry's own client when
    ``extraction.facts.retry_transport: sync`` skips the follow-up batch
    and calls the model directly (``_run_batch_pass``'s nested
    ``_sync_retry``). Every call is recorded in ``sync_calls`` so a test can
    assert it fired (or didn't) without instrumenting the model itself."""

    def __init__(self, api: FakeBatchesAPI, *, retry_reply: str) -> None:
        super().__init__(api)
        self.sync_calls: list[dict] = []
        calls = self.sync_calls
        reply_text = retry_reply

        def _create(*, model, max_tokens, thinking, system, messages):
            calls.append({"model": model, "max_tokens": max_tokens, "messages": messages})
            return _fake_message(reply_text, usage={"input_tokens": 10, "output_tokens": 5})

        self.messages.create = _create


def _run_batch(batch_client, **kwargs):
    from connectors.sharepoint.facts_extraction import run_facts_extraction

    return run_facts_extraction(CONNECTION_ID, transport="batch", batch_client=batch_client, **kwargs)


class _RefusingBatchesAPI:
    """A ``client.messages.batches`` double whose ``create()`` raises
    immediately — the live incident's own failure point ("every facts pass
    failed at batch submission")."""

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc

    def create(self, *, requests):
        raise self._exc


def test_a_provider_limit_hit_at_batch_submission_ends_the_pass_cleanly(pg_env):
    """The batch transport's own version of the sync-transport test above —
    the live incident's exact shape: a workspace usage-limit exhaustion
    surfaces AT SUBMISSION, before any document-level result exists."""
    from connectors.sharepoint.facts_extraction import ProviderLimitHit
    from src.repositories import extraction_conditions_repo

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="Some text.")

    api = _RefusingBatchesAPI(
        ProviderLimitHit("batch submission refused (workspace_limit)", reason="workspace_limit", retry_after_s=None)
    )
    report = _run_batch(FakeBatchClient(api))

    assert report["interrupted"] is True
    assert report["interrupted_reason"] == "provider_limit"
    conditions = extraction_conditions_repo().list_active()
    assert len(conditions) == 1
    assert conditions[0]["reason"] == "workspace_limit"
    # The Batches API is Anthropic-only — no Vertex region applies.
    assert conditions[0]["region"] == ""


def test_batch_pass_writes_claims_through_the_real_ingest_chokepoint(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")
    _seed_document(file_id="cf_2", doc_id="doc2", text="Contoso Ltd signed in April.")

    node1 = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    node2 = {
        "id": "client:contoso-ltd",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc2", "quote": "Contoso Ltd signed"}],
    }
    api = FakeBatchesAPI({"cf_1": ("succeeded", _stream(node1)), "cf_2": ("succeeded", _stream(node2))})
    report = _run_batch(FakeBatchClient(api))

    assert report["docs_extracted"] == 2
    assert report["docs_via_batch"] == 2
    assert report["docs_via_sync"] == 0
    assert report["claims_written"] == 2
    assert report["ingest_failures"] == []
    assert len(api.created) == 1, "both documents fit in one batch"

    from src.repositories import graph_repo

    found = graph_repo().search(_scope({"id": "admin1"}), type="engagement", filters={}, q=None, limit=10)
    assert found["subjects"], "the batch pass's facts must be readable back through the real search path"


def test_batch_gate_failure_defers_to_a_follow_up_retry_batch_by_default(pg_env):
    """``extraction.facts.retry_transport`` defaults to ``batch`` — a
    verbatim-gate failure must submit ONE follow-up batch (never a live
    sync call) and recover through the SAME merge rule `extract_one`'s own
    retry branch applies."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March for Contoso.")

    bad = {
        "id": "client:contoso",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "This sentence was never in the document."}],
    }
    fixed = {
        "id": "client:contoso",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "for Contoso"}],
    }
    api = FakeBatchesAPI({"cf_1": [("succeeded", _stream(bad)), ("succeeded", _stream(fixed))]})
    report = _run_batch(FakeBatchClient(api))

    assert len(api.created) == 2, "the gate failure must submit a follow-up retry batch"
    assert report["docs_extracted"] == 1
    assert report["claims_written"] == 1
    assert report["facts_retries"] == 1
    assert report["facts_quotes_dropped"] == 0
    assert report["docs_via_batch"] == 1

    from connectors.sharepoint.facts_extraction import load_state

    state = load_state(CONNECTION_ID)
    assert state["docs"]["cf_1"]["status"] == "done"


def test_batch_gate_failure_with_sync_retry_transport_labels_the_call_with_the_document_id(pg_env, monkeypatch):
    """``extraction.facts.retry_transport: sync`` skips the follow-up batch
    and calls the model directly (``_run_batch_pass``'s nested
    ``_sync_retry``) — recorded as ``purpose=facts_retry`` with
    ``subject_id`` equal to the document's own file id, the same join key
    the batch transport's own generation record already carries."""
    import connectors.sharepoint.facts_extraction as stage

    monkeypatch.setattr(stage, "_retry_transport_mode", lambda: "sync")
    records: list = []
    monkeypatch.setattr("src.observability.llm_tracing.record_call", records.append)

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March for Contoso.")

    bad = {
        "id": "client:contoso",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "This sentence was never in the document."}],
    }
    fixed = {
        "id": "client:contoso",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "for Contoso"}],
    }
    api = FakeBatchesAPI({"cf_1": ("succeeded", _stream(bad))})
    client = SyncRetryBatchClient(api, retry_reply=_stream(fixed))
    report = _run_batch(client)

    assert len(api.created) == 1, "retry_transport: sync must never submit a follow-up batch"
    assert len(client.sync_calls) == 1, "the gate failure must call the model directly"
    assert report["claims_written"] == 1

    retry_records = [r for r in records if r.purpose == "facts_retry"]
    assert len(retry_records) == 1
    assert retry_records[0].workload == "extraction"
    assert retry_records[0].subject_id == "cf_1"


def test_batch_retry_batch_that_still_fails_is_dropped_and_counted(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    bad = {
        "id": "client:x",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "never appeared"}],
    }
    still_bad = {
        "id": "client:x",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "still never appeared"}],
    }
    api = FakeBatchesAPI({"cf_1": [("succeeded", _stream(bad)), ("succeeded", _stream(still_bad))]})
    report = _run_batch(FakeBatchClient(api))

    assert len(api.created) == 2
    assert report["docs_extracted"] == 1, "the document is still processed — zero facts, not zero documents"
    assert report["claims_written"] == 0
    assert report["facts_quotes_dropped"] == 1
    assert report["facts_retries"] == 1


def test_batch_submission_records_batch_submitted_state_before_collection(pg_env):
    """The per-doc state entry a submission writes — checked mid-flight,
    before this pass's own collection step runs, by holding the batch
    `in_progress` for a moment via a second, isolated pass."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    api = FakeBatchesAPI({"cf_1": ("succeeded", _stream())})

    # Auto-hold every batch this test submits `in_progress` (the id is only
    # known after `create()`, so it can't be `hold()`ed ahead of time), and
    # expire the deadline on the SECOND check (Phase 1's submission gate
    # passes; Phase 2's first poll of the held batch sees it expired) — the
    # pass stops right after submission, before collection ever runs.
    real_create = api.create

    def create_and_hold(*, requests):
        batch = real_create(requests=requests)
        api.hold(batch.id)
        return batch

    api.create = create_and_hold  # type: ignore[method-assign]

    class ExpireAfterOne:
        def __init__(self) -> None:
            self.checks = 0

        def expired(self) -> bool:
            self.checks += 1
            return self.checks > 1

    report = _run_batch(FakeBatchClient(api), deadline=ExpireAfterOne())
    assert report["interrupted"] is True
    assert report["docs_extracted"] == 0

    from connectors.sharepoint.facts_extraction import load_state

    state = load_state(CONNECTION_ID)
    entry = state["docs"]["cf_1"]
    assert entry["status"] == "batch-submitted"
    assert entry["batch_id"] == "batch_1"
    assert entry["custom_id"] == "cf_1"
    assert entry["phase"] == "initial"
    assert "submitted_at" in entry


def test_batch_transient_error_requeues_and_a_later_pass_recovers(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    api = FakeBatchesAPI({"cf_1": ("errored", "overloaded_error")})
    first = _run_batch(FakeBatchClient(api))
    assert first["docs_extracted"] == 0
    assert first["facts_failed"] == 0, "a transient error is requeued, not counted as a permanent failure"

    from connectors.sharepoint.facts_extraction import load_state

    state = load_state(CONNECTION_ID)
    assert "cf_1" not in state["docs"], "cleared back to plain pending so the next pass replans it"
    assert state["batch_attempts"]["cf_1"] == 1

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    api2 = FakeBatchesAPI({"cf_1": ("succeeded", _stream(node))})
    second = _run_batch(FakeBatchClient(api2))
    assert second["docs_extracted"] == 1
    assert second["claims_written"] == 1


def test_batch_invalid_request_fails_without_consuming_an_attempt(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    api = FakeBatchesAPI({"cf_1": ("errored", "invalid_request_error")})
    report = _run_batch(FakeBatchClient(api))
    assert report["facts_failed"] == 1
    assert report["docs_extracted"] == 0
    # Same `facts_failed_reasons` breakdown the sync transport's
    # `FactsDocumentError` handling records — one report shape regardless
    # of which transport actually ran.
    assert report["facts_failed_reasons"] == {"invalid_request": 1}

    from connectors.sharepoint.facts_extraction import load_state

    state = load_state(CONNECTION_ID)
    assert state["docs"]["cf_1"]["status"] == "failed"
    assert "invalid_request" in state["docs"]["cf_1"]["reason"]
    assert "cf_1" not in state.get("batch_attempts", {}), "a permanent failure never consumes a retry attempt"


def test_batch_deadline_mid_poll_leaves_state_resumable(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    api = FakeBatchesAPI({"cf_1": ("succeeded", _stream(node))})

    class CountingDeadline:
        """Not expired for the FIRST check (Phase 1's submission gate);
        expired every check after — the FIRST poll of the freshly-submitted
        batch (which `FakeBatchesAPI` reports as `in_progress` while held)
        sees it, so the pass stops without ever sleeping."""

        def __init__(self) -> None:
            self.checks = 0

        def expired(self) -> bool:
            self.checks += 1
            return self.checks > 1

    # The batch id is only known after `create()`; submit once un-held to
    # learn it, then re-run against a client that holds it — instead,
    # simplest: hold ALL future batches by patching create to hold
    # immediately.
    real_create = api.create

    def create_and_hold(*, requests):
        batch = real_create(requests=requests)
        api.hold(batch.id)
        return batch

    api.create = create_and_hold  # type: ignore[method-assign]

    report = _run_batch(FakeBatchClient(api), deadline=CountingDeadline())
    assert report["interrupted"] is True
    assert report["interrupted_reason"] == "timeout"
    assert report["docs_extracted"] == 0

    from connectors.sharepoint.facts_extraction import load_state

    state = load_state(CONNECTION_ID)
    entry = state["docs"]["cf_1"]
    assert entry["status"] == "batch-submitted"
    batch_id = entry["batch_id"]

    # The batch finishes on Anthropic's side while we were between passes.
    api.release(batch_id)

    second = _run_batch(FakeBatchClient(api))
    assert second["docs_extracted"] == 1
    assert second["claims_written"] == 1
    assert len(api.created) == 1, "the second pass resumed the SAME batch — it never resubmitted"

    state2 = load_state(CONNECTION_ID)
    assert state2["docs"]["cf_1"]["status"] == "done"


def test_batch_resume_treats_a_29_day_old_entry_as_expired_without_a_network_call(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    from datetime import timedelta

    from connectors.sharepoint.facts_extraction import BATCH_RESULT_RETENTION_DAYS, load_state, save_state

    stale_at = (datetime.now(timezone.utc) - timedelta(days=BATCH_RESULT_RETENTION_DAYS + 1)).isoformat(
        timespec="seconds"
    )
    state = load_state(CONNECTION_ID)
    state["docs"]["cf_1"] = {
        "status": "batch-submitted",
        "batch_id": "batch_ancient",
        "custom_id": "cf_1",
        "submitted_at": stale_at,
        "phase": "initial",
    }
    save_state(CONNECTION_ID, state)

    api = FakeBatchesAPI({})
    first = _run_batch(FakeBatchClient(api))
    assert first["docs_extracted"] == 0
    assert api.created == [], "the stale entry never becomes a Phase 1 submission this pass"
    assert "batch_ancient" not in api.retrieved, "expired-by-age is checked BEFORE any network call"

    state_after = load_state(CONNECTION_ID)
    assert "cf_1" not in state_after["docs"], "requeued back to plain pending for the NEXT pass to resubmit"

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    api2 = FakeBatchesAPI({"cf_1": ("succeeded", _stream(node))})
    second = _run_batch(FakeBatchClient(api2))
    assert second["docs_extracted"] == 1


def test_batch_cost_uses_the_batch_price_multiplier(pg_env):
    from src.llm_pricing import aggregate_cost_usd

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    api = FakeBatchesAPI({"cf_1": ("succeeded", _stream(node))}, usage={"input_tokens": 2000, "output_tokens": 300})
    report = _run_batch(FakeBatchClient(api))

    expected = aggregate_cost_usd(model=report["model"], input_tokens=2000, output_tokens=300, batch=True)
    assert report["facts_usage"]["estimated_cost_usd"] == round(expected, 4)
    assert report["facts_usage"]["input_tokens"] == 2000
    assert report["facts_usage"]["output_tokens"] == 300


def test_batch_default_transport_is_still_sync(pg_env):
    """No behavior change for a caller that never opts in —
    extraction.facts.transport defaults to sync."""
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="The Northwind rollout began in March.")

    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
    }
    report = _run(StubExtractor([_stream(node)]))
    assert report["docs_via_batch"] == 0
    assert report["docs_via_sync"] == 1


# ---------------------------------------------------------------------------
# Auto-continuation (TCRD-296 gap #61): a pass that stopped on its own time
# budget with documents still pending re-enqueues itself.
# ---------------------------------------------------------------------------


def _seed_four_documents() -> None:
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    for i in range(4):
        _seed_document(file_id=f"cf_{i}", doc_id=f"doc{i}", text=f"The rollout number {i} began in March.")


class _ExpireAfterOne:
    """Expires once one document has been submitted — same shape as
    ``test_an_expired_deadline_stops_between_documents_and_keeps_what_it_paid_for``'s
    own fixture above."""

    def __init__(self) -> None:
        self.checks = 0

    @property
    def expired(self) -> bool:
        self.checks += 1
        return self.checks > 1


def _reply_for(message: str) -> str:
    doc_id = json.loads(message.split("```json\n", 1)[1].split("\n```", 1)[0])["doc_id"]
    index = doc_id.removeprefix("doc")
    return _stream(
        {
            "id": f"engagement:rollout-{index}",
            "type": "engagement",
            "attrs": {},
            "evidence": [{"doc_id": doc_id, "quote": f"rollout number {index} began in March"}],
        }
    )


class _ScriptedExtractor(StubExtractor):
    def call(self, user_message: str, *, subject_id: str | None = None, cache_prefix: str | None = None, **_kw) -> str:
        self.seen.append(user_message)
        self.usage["calls"] += 1
        return _reply_for(user_message)


def _mark_job_done(job_id: str) -> None:
    """Force a QUEUED job straight to 'done' — bypassing the claim/lease
    lifecycle (already covered elsewhere) so a chain-cap test doesn't have
    to wait out each continuation's real `run_after` delay."""
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE jobs SET status = 'done' WHERE id = :id"), {"id": job_id})


def test_facts_preflight_refuses_managed_collection_before_reading_documents(pg_env):
    from connectors.sharepoint.facts_extraction import FactsExtractionUnavailable, facts_document_counts
    from src.db_pg import get_engine
    from src.repositories import document_reader_access_repo, source_connections_repo

    connection_id = "managed-documents"
    _seed_collection()
    source_connections_repo().create(id=connection_id, name="Managed", source_type="google_drive_documents", config={})
    assert document_reader_access_repo().reserve_collection(connection_id, CORPUS_A)
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_managed", doc_id="managed-doc", text="The managed engagement starts in March.")

    reads: list[str] = []

    def record_reads(conn, cursor, statement, parameters, context, executemany):
        if "corpus_file" in statement or "corpus_chunks" in statement:
            reads.append(statement)

    engine = get_engine()
    extractor = _ScriptedExtractor([])
    sa.event.listen(engine, "before_cursor_execute", record_reads)
    try:
        with pytest.raises(FactsExtractionUnavailable, match="managed Collections require a reader-scoped producer"):
            _run(extractor)
        assert facts_document_counts(CONNECTION_ID) == (0, 0)
    finally:
        sa.event.remove(engine, "before_cursor_execute", record_reads)

    assert reads == []
    assert extractor.seen == []


def test_count_pending_documents_counts_never_attempted_documents(pg_env):
    from connectors.sharepoint.facts_extraction import count_pending_documents

    _seed_four_documents()
    assert count_pending_documents(CONNECTION_ID) == 4


def test_count_pending_documents_excludes_done_documents(pg_env):
    from connectors.sharepoint.facts_extraction import count_pending_documents

    _seed_four_documents()
    _run(_ScriptedExtractor([]), concurrency=1)
    assert count_pending_documents(CONNECTION_ID) == 0


def test_count_pending_documents_counts_what_a_timed_out_pass_left_behind(pg_env):
    from connectors.sharepoint.facts_extraction import count_pending_documents

    _seed_four_documents()
    report = _run(_ScriptedExtractor([]), concurrency=1, deadline=_ExpireAfterOne())
    assert report["interrupted_reason"] == "timeout"
    assert count_pending_documents(CONNECTION_ID) == 3


def test_count_pending_documents_excludes_a_terminal_skip_state(pg_env):
    from connectors.sharepoint.facts_extraction import count_pending_documents, load_state

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text="")  # no chunk text -> skipped-no-text

    _run(_ScriptedExtractor([]), concurrency=1)

    assert load_state(CONNECTION_ID)["docs"]["cf_1"]["status"] == "skipped-no-text"
    assert count_pending_documents(CONNECTION_ID) == 0


def test_count_pending_documents_is_zero_for_unknown_connection(pg_env):
    from connectors.sharepoint.facts_extraction import count_pending_documents

    assert count_pending_documents("does-not-exist") == 0


def test_count_pending_documents_is_zero_with_no_ontology(pg_env):
    from connectors.sharepoint.facts_extraction import count_pending_documents

    _seed_collection()
    _seed_connection()
    _seed_document(file_id="cf_1", doc_id="doc1", text="hello")
    assert count_pending_documents(CONNECTION_ID) == 0


def test_count_pending_documents_matches_the_per_file_predicate_it_replaced(pg_env, monkeypatch):
    """Parity fixture for TCRD-296 gap #72: the bounded, single-query
    candidate fetch (``CorpusFileSourcesPgRepository
    .pending_extraction_candidates``) must reproduce EXACTLY the same
    per-file predicate the old ``list_for_corpus`` + per-file ``get()``
    loop applied — one file per branch of :func:`count_pending_documents`'s
    own docstring:

    * not ``processing_status == "indexed"`` -> excluded
    * indexed but never source-anchored (no ``source_doc_id``) -> excluded
    * indexed + anchored but a TERMINAL skip state -> excluded regardless
      of sha
    * indexed + anchored + ``"done"`` at the CURRENT sha/model/fingerprint
      -> excluded (up to date)
    * indexed + anchored + ``"done"`` under a STALE sha -> included
    * indexed + anchored + ``"done"`` under a STALE model/fingerprint
      (current sha) -> included

    ``model``/``prompt_fingerprint`` are pinned via monkeypatch so the
    "current" value in each ledger entry is under this test's control,
    not the live default prompt/model resolution.
    """
    from connectors.sharepoint.facts_extraction import count_pending_documents, load_state, save_state
    from src.db_pg import get_engine
    from src.repositories import corpus_file_sources_repo

    monkeypatch.setattr("connectors.sharepoint.facts_extraction._model", lambda: "model-fixed")
    monkeypatch.setattr("connectors.sharepoint.facts_prompt.prompt_fingerprint", lambda system_text: "fp-fixed")

    _seed_collection()
    _seed_connection()
    _seed_ontology()

    def _seed_file(file_id: str, *, processing_status: str, anchored: bool, sha256: str) -> None:
        with get_engine().begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status) "
                    "VALUES (:id, :corpus_id, :filename, :sha256, :status)"
                ),
                {
                    "id": file_id,
                    "corpus_id": CORPUS_A,
                    "filename": f"{file_id}.md",
                    "sha256": sha256,
                    "status": processing_status,
                },
            )
        corpus_file_sources_repo().upsert(
            corpus_file_id=file_id,
            corpus_id=CORPUS_A,
            source_stable_id=f"graph:{file_id}",
            source_doc_id=f"doc-{file_id}" if anchored else None,
        )

    _seed_file("cf_not_indexed", processing_status="queued", anchored=True, sha256="sha-current")
    _seed_file("cf_no_doc_id", processing_status="indexed", anchored=False, sha256="sha-current")
    _seed_file("cf_terminal_skip", processing_status="indexed", anchored=True, sha256="sha-current")
    _seed_file("cf_up_to_date", processing_status="indexed", anchored=True, sha256="sha-current")
    _seed_file("cf_stale_sha", processing_status="indexed", anchored=True, sha256="sha-current")
    _seed_file("cf_stale_model", processing_status="indexed", anchored=True, sha256="sha-current")

    state = load_state(CONNECTION_ID)
    state["docs"]["cf_terminal_skip"] = {"status": "skipped-no-text"}
    state["docs"]["cf_up_to_date"] = {
        "status": "done",
        "extracted_sha": "sha-current",
        "model": "model-fixed",
        "prompt_fingerprint": "fp-fixed",
    }
    state["docs"]["cf_stale_sha"] = {
        "status": "done",
        "extracted_sha": "sha-OLD",
        "model": "model-fixed",
        "prompt_fingerprint": "fp-fixed",
    }
    state["docs"]["cf_stale_model"] = {
        "status": "done",
        "extracted_sha": "sha-current",
        "model": "model-OLD",
        "prompt_fingerprint": "fp-OLD",
    }
    # `cf_not_indexed`/`cf_no_doc_id` never got a ledger entry — the
    # "never attempted" case, which is pending by construction and would
    # only be excluded by the pre-filter (processing_status/source_doc_id)
    # this test is checking, not by anything in the ledger.
    save_state(CONNECTION_ID, state)

    assert count_pending_documents(CONNECTION_ID) == 1
    assert count_pending_documents(CONNECTION_ID, reread=True) == 2


def test_maybe_continue_pass_enqueues_a_delayed_job_carrying_the_run_options(pg_env):
    from connectors.sharepoint.facts_extraction import (
        FACTS_CONTINUATION_DELAY_S,
        facts_extraction_idempotency_key,
        maybe_continue_pass,
    )
    from src.repositories import jobs_repo

    _seed_four_documents()
    report = _run(_ScriptedExtractor([]), concurrency=1, deadline=_ExpireAfterOne())
    assert report["interrupted_reason"] == "timeout"

    before = datetime.now(timezone.utc)
    new_job_id = maybe_continue_pass(
        CONNECTION_ID,
        payload={"connection_id": CONNECTION_ID, "doc_ids": ["doc1"], "timeout_s": 900},
        report=report,
        original_job_id="orig-job-1",
    )
    assert new_job_id is not None

    job = jobs_repo().get(new_job_id)
    assert job["kind"] == "sharepoint-facts-extraction"
    assert job["idempotency_key"] == facts_extraction_idempotency_key(CONNECTION_ID)
    assert job["status"] == "queued"
    assert job["payload_json"] == {
        "connection_id": CONNECTION_ID,
        "doc_ids": ["doc1"],
        "timeout_s": 900,
        "max_documents": 999,
        "continued_from": "orig-job-1",
    }
    run_after = job["run_after"]
    if run_after.tzinfo is None:
        run_after = run_after.replace(tzinfo=timezone.utc)
    delta_s = (run_after - before).total_seconds()
    assert FACTS_CONTINUATION_DELAY_S - 5 <= delta_s <= FACTS_CONTINUATION_DELAY_S + 15


def test_maybe_continue_pass_does_nothing_for_a_non_timeout_reason(pg_env):
    from connectors.sharepoint.facts_extraction import maybe_continue_pass
    from src.repositories import jobs_repo

    _seed_four_documents()
    result = maybe_continue_pass(
        CONNECTION_ID,
        payload={"connection_id": CONNECTION_ID},
        report={"interrupted": False, "interrupted_reason": None},
        original_job_id="orig-job-1",
    )
    assert result is None
    assert jobs_repo().list(kind="sharepoint-facts-extraction", status="queued", limit=10) == []


def test_maybe_continue_pass_does_not_chain_onto_a_provider_limit_stop(pg_env):
    """A provider refusal (TCRD-296 synthesis F.25) reports
    ``interrupted_reason: "provider_limit"``, never ``"timeout"`` — the
    self-continuation chain must not re-enqueue into the SAME condition
    that just stopped the pass; the crawl's OWN streamed trigger is what
    stays suppressed while the condition is active
    (``streamed_pass_suppressed_by_provider_limit``, exercised in
    ``tests/db_pg/test_extraction_conditions_pg.py``)."""
    from connectors.sharepoint.facts_extraction import maybe_continue_pass
    from src.repositories import jobs_repo

    _seed_four_documents()
    result = maybe_continue_pass(
        CONNECTION_ID,
        payload={"connection_id": CONNECTION_ID},
        report={"interrupted": True, "interrupted_reason": "provider_limit"},
        original_job_id="orig-job-1",
    )
    assert result is None
    assert jobs_repo().list(kind="sharepoint-facts-extraction", status="queued", limit=10) == []


def test_maybe_continue_pass_does_nothing_when_nothing_is_pending(pg_env):
    from connectors.sharepoint.facts_extraction import maybe_continue_pass
    from src.repositories import jobs_repo

    _seed_four_documents()
    _run(_ScriptedExtractor([]), concurrency=1)  # fully drains the corpus

    result = maybe_continue_pass(
        CONNECTION_ID,
        payload={"connection_id": CONNECTION_ID},
        report={"interrupted": True, "interrupted_reason": "timeout"},
        original_job_id="orig-job-1",
    )
    assert result is None
    assert jobs_repo().list(kind="sharepoint-facts-extraction", status="queued", limit=10) == []


def test_maybe_continue_pass_stamps_continued_by_job_id_on_the_original(pg_env):
    from connectors.sharepoint.facts_extraction import maybe_continue_pass
    from src.repositories import jobs_repo

    _seed_four_documents()
    jobs_repo().enqueue("sharepoint-facts-extraction", {"connection_id": CONNECTION_ID})
    claimed = jobs_repo().claim_next(kinds=["sharepoint-facts-extraction"], worker_id="w1")
    report = {"interrupted": True, "interrupted_reason": "timeout"}
    jobs_repo().complete(claimed["id"], "w1", claimed["lease_token"], report)

    new_job_id = maybe_continue_pass(
        CONNECTION_ID, payload={"connection_id": CONNECTION_ID}, report=report, original_job_id=claimed["id"]
    )

    assert new_job_id is not None
    original = jobs_repo().get(claimed["id"])
    assert original["payload_json"]["result"]["continued_by_job_id"] == new_job_id
    assert original["payload_json"]["result"]["interrupted_reason"] == "timeout"


def test_maybe_continue_pass_stops_at_the_chain_cap(pg_env):
    from connectors.sharepoint.facts_extraction import MAX_CONSECUTIVE_FACTS_CONTINUATIONS, maybe_continue_pass

    _seed_four_documents()
    report = {"interrupted": True, "interrupted_reason": "timeout"}

    for _ in range(MAX_CONSECUTIVE_FACTS_CONTINUATIONS):
        job_id = maybe_continue_pass(
            CONNECTION_ID, payload={"connection_id": CONNECTION_ID}, report=report, original_job_id=None
        )
        assert job_id is not None
        _mark_job_done(job_id)

    refused = maybe_continue_pass(
        CONNECTION_ID, payload={"connection_id": CONNECTION_ID}, report=report, original_job_id=None
    )
    assert refused is None


def test_maybe_continue_pass_resets_the_chain_once_a_pass_drains_the_backlog(pg_env):
    from connectors.sharepoint.facts_extraction import load_state, maybe_continue_pass

    _seed_four_documents()
    report = {"interrupted": True, "interrupted_reason": "timeout"}

    job_id = maybe_continue_pass(
        CONNECTION_ID, payload={"connection_id": CONNECTION_ID}, report=report, original_job_id=None
    )
    assert job_id is not None
    assert load_state(CONNECTION_ID)["facts_continuation_chain"] == 1
    _mark_job_done(job_id)

    _run(_ScriptedExtractor([]), concurrency=1)  # drains the whole backlog

    result = maybe_continue_pass(
        CONNECTION_ID, payload={"connection_id": CONNECTION_ID}, report=report, original_job_id=None
    )
    assert result is None
    assert load_state(CONNECTION_ID)["facts_continuation_chain"] == 0


# ---------------------------------------------------------------------------
# Partitioned passes (TCRD-296 gap #67)
# ---------------------------------------------------------------------------


def test_merge_docs_is_a_per_document_upsert_not_a_whole_payload_overwrite(pg_env):
    """The crux: two writers persisting DIFFERENT document keys through
    ``state_store.merge_docs`` must both survive — the bug a whole-payload
    ``save_state`` overwrite would reproduce (the second writer's stale
    in-memory snapshot of the FIRST writer's key would clobber it)."""
    from connectors.sharepoint.facts_extraction import load_state
    from connectors.sharepoint.state_store import merge_docs

    _seed_collection()
    _seed_connection()
    _seed_ontology()

    merge_docs("facts", CONNECTION_ID, set_entries={"cf_1": {"status": "done", "extracted_sha": "a"}}, removed=[])
    merge_docs("facts", CONNECTION_ID, set_entries={"cf_2": {"status": "done", "extracted_sha": "b"}}, removed=[])

    docs = load_state(CONNECTION_ID)["docs"]
    assert docs["cf_1"] == {"status": "done", "extracted_sha": "a"}
    assert docs["cf_2"] == {"status": "done", "extracted_sha": "b"}


def test_merge_docs_removal_touches_only_the_named_keys(pg_env):
    from connectors.sharepoint.facts_extraction import load_state
    from connectors.sharepoint.state_store import merge_docs

    _seed_collection()
    _seed_connection()
    _seed_ontology()

    merge_docs(
        "facts",
        CONNECTION_ID,
        set_entries={"cf_1": {"status": "done"}, "cf_2": {"status": "done"}},
        removed=[],
    )
    merge_docs("facts", CONNECTION_ID, set_entries={}, removed=["cf_1"])

    docs = load_state(CONNECTION_ID)["docs"]
    assert "cf_1" not in docs
    assert docs["cf_2"] == {"status": "done"}


def test_two_sequential_partitions_both_persist_without_clobbering_each_other(pg_env):
    """End to end: two partitions of the SAME connection's facts pass, run
    one after the other (each partition's in-memory state was loaded
    BEFORE the other's own writes — the exact staleness a whole-payload
    ``save_state`` would clobber on), both leave their own documents
    ``done`` in the shared ledger."""
    from connectors.sharepoint.facts_extraction import _partition_of, load_state

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    for i in range(6):
        _seed_document(file_id=f"cf_{i}", doc_id=f"doc{i}", text=f"The rollout number {i} began in March.")

    count = 2
    owned = {index: [f"cf_{i}" for i in range(6) if _partition_of(f"cf_{i}", count) == index] for index in range(count)}
    assert owned[0] and owned[1]  # both partitions actually own something

    _run(_ScriptedExtractor([]), concurrency=1, partition=(0, count))
    _run(_ScriptedExtractor([]), concurrency=1, partition=(1, count))

    docs = load_state(CONNECTION_ID)["docs"]
    for file_id in owned[0] + owned[1]:
        assert docs[file_id]["status"] == "done", (file_id, docs.get(file_id))


def test_a_partitioned_pass_only_ever_touches_its_own_documents(pg_env):
    from connectors.sharepoint.facts_extraction import _partition_of, load_state

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    for i in range(6):
        _seed_document(file_id=f"cf_{i}", doc_id=f"doc{i}", text=f"The rollout number {i} began in March.")

    count = 2
    owned0 = [f"cf_{i}" for i in range(6) if _partition_of(f"cf_{i}", count) == 0]
    owned1 = [f"cf_{i}" for i in range(6) if _partition_of(f"cf_{i}", count) == 1]
    assert owned0 and owned1

    _run(_ScriptedExtractor([]), concurrency=1, partition=(0, count))

    docs = load_state(CONNECTION_ID)["docs"]
    for file_id in owned0:
        assert file_id in docs
    for file_id in owned1:
        assert file_id not in docs  # untouched by partition 0


def test_enqueue_facts_extraction_passes_fans_out_by_pending_backlog(pg_env, monkeypatch):
    from connectors.sharepoint.facts_extraction import enqueue_facts_extraction_passes
    from src.repositories import jobs_repo

    _seed_four_documents()
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *path, default=None: {"concurrency_passes": 4, "max_documents_per_pass": 0, "transport": "sync"}.get(
            path[-1], default
        ),
    )

    jobs = enqueue_facts_extraction_passes(CONNECTION_ID, pending=8001)  # ceil(8001/2000) = 5, capped at 4
    assert len(jobs) == 4
    keys = {job["idempotency_key"] for job in jobs}
    assert len(keys) == 4  # every partition gets its own key
    live = jobs_repo().list(kind="sharepoint-facts-extraction", status="queued", limit=10)
    assert len(live) == 4
    partitions = sorted(job["payload_json"]["partition"]["index"] for job in live)
    assert partitions == [0, 1, 2, 3]
    for job in live:
        assert job["payload_json"]["partition"]["count"] == 4


def test_enqueue_facts_extraction_passes_runs_one_pass_when_the_transport_is_batch(pg_env, monkeypatch):
    from connectors.sharepoint.facts_extraction import enqueue_facts_extraction_passes

    _seed_four_documents()
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *path, default=None: {
            "concurrency_passes": 4,
            "max_documents_per_pass": 0,
            "transport": "batch",
            "provider": "anthropic",
        }.get(path[-1], default),
    )

    jobs = enqueue_facts_extraction_passes(CONNECTION_ID, pending=8001)

    assert len(jobs) == 1
    assert "partition" not in jobs[0]["payload_json"]


def test_enqueue_facts_extraction_passes_second_call_is_a_no_op(pg_env, monkeypatch):
    from connectors.sharepoint.facts_extraction import enqueue_facts_extraction_passes
    from src.repositories import jobs_repo

    monkeypatch.setattr("connectors.sharepoint.facts_extraction._transport_mode", lambda: "sync")
    _seed_four_documents()
    first = enqueue_facts_extraction_passes(CONNECTION_ID, pending=5000)
    second = enqueue_facts_extraction_passes(CONNECTION_ID, pending=5000)
    assert [j["id"] for j in first] == [j["id"] for j in second]
    assert all(j.get("deduped") for j in second)
    live = jobs_repo().list(kind="sharepoint-facts-extraction", status="queued", limit=50)
    assert len(live) == len(first)  # nothing piled up


def test_enqueue_facts_extraction_passes_with_no_backlog_is_a_single_legacy_shaped_job(pg_env):
    """count==1 (no real backlog) keeps today's payload/key shape byte for
    byte — no ``partition`` key at all — so every pre-existing caller/test
    of the singular trigger stays unaffected."""
    from connectors.sharepoint.facts_extraction import enqueue_facts_extraction_passes, facts_extraction_idempotency_key

    _seed_four_documents()
    jobs = enqueue_facts_extraction_passes(CONNECTION_ID, pending=0)
    assert len(jobs) == 1
    assert jobs[0]["idempotency_key"] == facts_extraction_idempotency_key(CONNECTION_ID)
    assert "partition" not in jobs[0]["payload_json"]


def test_any_facts_pass_running_sees_a_held_partition_lock(pg_env):
    from connectors.sharepoint.state_store import any_facts_pass_running, facts_pass_lock

    _seed_collection()
    _seed_connection()

    assert any_facts_pass_running(CONNECTION_ID) is False
    with facts_pass_lock(CONNECTION_ID, partition=(1, 4)):
        assert any_facts_pass_running(CONNECTION_ID) is True
    assert any_facts_pass_running(CONNECTION_ID) is False


def test_two_different_partition_indices_can_run_at_once(pg_env):
    from connectors.sharepoint.state_store import any_facts_pass_running, facts_pass_lock

    _seed_collection()
    _seed_connection()

    held: list[bool] = []
    with facts_pass_lock(CONNECTION_ID, partition=(0, 4)), facts_pass_lock(CONNECTION_ID, partition=(1, 4)):
        held.append(any_facts_pass_running(CONNECTION_ID))
    assert held == [True]
    assert any_facts_pass_running(CONNECTION_ID) is False


def test_the_same_partition_index_cannot_run_twice_at_once(pg_env):
    from connectors.sharepoint.state_store import FactsPassLocked, facts_pass_lock

    _seed_collection()
    _seed_connection()

    with facts_pass_lock(CONNECTION_ID, partition=(2, 4)):
        with pytest.raises(FactsPassLocked):
            with facts_pass_lock(CONNECTION_ID, partition=(2, 4)):
                pass


def test_reset_no_claims_refuses_while_a_partition_is_running(pg_env):
    from connectors.sharepoint.facts_extraction import reset_no_claims_ledger_entries
    from connectors.sharepoint.state_store import FactsPassLocked, facts_pass_lock

    _seed_collection()
    _seed_connection()

    with facts_pass_lock(CONNECTION_ID, partition=(3, 4)):
        with pytest.raises(FactsPassLocked):
            reset_no_claims_ledger_entries(CONNECTION_ID)


def test_a_multi_partition_pass_sweeps_orphans_only_once_the_last_partition_finishes(pg_env, monkeypatch):
    """#2220's end-of-pass sweep must fire once per CONNECTION, after the
    LAST partition of a generation finishes — never once per partition."""
    from src.repositories import jobs_repo

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    for i in range(4):
        _seed_document(file_id=f"cf_{i}", doc_id=f"doc{i}", text=f"The rollout number {i} began in March.")

    sweep_calls: list[str] = []
    monkeypatch.setattr(
        "connectors.sharepoint.facts_extraction._run_end_of_pass_orphan_sweep",
        lambda report: sweep_calls.append("swept"),
    )

    count = 2
    # Partition 1 is still "queued" while partition 0 runs — so partition
    # 0 finishing must NOT sweep yet.
    jobs_repo().enqueue(
        "sharepoint-facts-extraction",
        {"connection_id": CONNECTION_ID, "partition": {"index": 1, "count": count}},
        idempotency_key="sharepoint-facts-extraction:%s:1/%d" % (CONNECTION_ID, count),
    )
    _run(_ScriptedExtractor([]), concurrency=1, partition=(0, count))
    assert sweep_calls == []

    # Now no sibling is queued/running any more — the LAST partition sweeps.
    jobs_repo().list(kind="sharepoint-facts-extraction", status="queued", limit=10)
    from src.db_pg import get_engine
    import sqlalchemy as sa2

    with get_engine().begin() as conn:
        conn.execute(sa2.text("UPDATE jobs SET status = 'done' WHERE kind = 'sharepoint-facts-extraction'"))

    _run(_ScriptedExtractor([]), concurrency=1, partition=(1, count))
    assert sweep_calls == ["swept"]


def _seed_two_documents_one_in_a_data_room() -> None:
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(
        file_id="cf_own", doc_id="doc_own", text="The Northwind rollout began in March.", path="Acme/Notes/a.md"
    )
    _seed_document(
        file_id="cf_room", doc_id="doc_room", text="Customer list: Contoso renewed in May.", path="Acme/Data Room/b.md"
    )


def _set_exclude_paths(patterns: list[str]) -> None:
    from src.repositories import source_connections_repo

    source_connections_repo().config_patch(CONNECTION_ID, {"extraction": {"facts": {"exclude_paths": patterns}}})


_OWN_NODE = {
    "id": "engagement:northwind-rollout",
    "type": "engagement",
    "attrs": {},
    "evidence": [{"doc_id": "doc_own", "quote": "rollout began in March"}],
}
_ROOM_NODE = {
    "id": "client:contoso",
    "type": "client",
    "attrs": {},
    "evidence": [{"doc_id": "doc_room", "quote": "Contoso renewed in May"}],
}


def test_an_excluded_path_is_skipped_only_while_the_switch_is_on(pg_env, monkeypatch):
    _seed_two_documents_one_in_a_data_room()
    _set_exclude_paths(["*/data room/*"])

    monkeypatch.setattr("connectors.sharepoint.facts_exclusions.exclude_paths_enabled", lambda: False)
    off = StubExtractor({"Northwind": _stream(_OWN_NODE), "Contoso": _stream(_ROOM_NODE)})
    assert _run(off)["docs_extracted"] == 2

    from connectors.sharepoint.facts_extraction import save_state

    save_state(CONNECTION_ID, {"version": 1, "docs": {}})
    monkeypatch.setattr("connectors.sharepoint.facts_exclusions.exclude_paths_enabled", lambda: True)
    on = StubExtractor([_stream(_OWN_NODE)])
    report = _run(on)
    assert report["docs_extracted"] == 1
    assert report["docs_skipped_excluded"] == 1
    assert all("Contoso" not in message for message in on.seen)

    from connectors.sharepoint.facts_extraction import count_pending_documents

    assert count_pending_documents(CONNECTION_ID) == 0
    _set_exclude_paths([])
    assert count_pending_documents(CONNECTION_ID) == 1


def test_a_start_date_holds_back_older_documents_only_while_the_switch_is_on(pg_env, monkeypatch):
    from datetime import UTC, datetime

    from connectors.sharepoint.facts_extraction import count_pending_documents, save_state
    from src.repositories import corpus_file_sources_repo, source_connections_repo

    _seed_two_documents_one_in_a_data_room()
    corpus_file_sources_repo().set_source_modified_at("cf_own", datetime(2026, 11, 12, tzinfo=UTC))
    corpus_file_sources_repo().set_source_modified_at("cf_room", datetime(2025, 3, 1, tzinfo=UTC))
    source_connections_repo().config_patch(CONNECTION_ID, {"extraction": {"facts": {"extract_since": "2026-11-10"}}})

    monkeypatch.setattr("connectors.sharepoint.facts_exclusions.extract_since_enabled", lambda: False)
    assert count_pending_documents(CONNECTION_ID) == 2

    monkeypatch.setattr("connectors.sharepoint.facts_exclusions.extract_since_enabled", lambda: True)
    assert count_pending_documents(CONNECTION_ID) == 1
    on = StubExtractor([_stream(_OWN_NODE)])
    report = _run(on)
    assert report["docs_extracted"] == 1
    assert report["docs_skipped_before_since"] == 1
    assert all("Contoso" not in message for message in on.seen)
    assert count_pending_documents(CONNECTION_ID) == 0

    trial = StubExtractor([_stream(_ROOM_NODE)])
    assert _run(trial, doc_ids=["doc_room"])["docs_extracted"] == 1

    save_state(CONNECTION_ID, {"version": 1, "docs": {}})
    source_connections_repo().config_patch(CONNECTION_ID, {"extraction": {"facts": {}}})
    assert count_pending_documents(CONNECTION_ID) == 2


def test_a_document_with_no_known_change_date_is_held_back_by_a_start_date():
    from datetime import UTC, datetime

    from connectors.sharepoint.facts_exclusions import modified_before

    since = datetime(2026, 11, 10, tzinfo=UTC)
    assert modified_before(None, since)
    assert modified_before("not a date", since)
    assert modified_before("2026-11-09T23:59:59", since)
    assert not modified_before("2026-11-10T00:00:00+00:00", since)
    assert not modified_before(datetime(2026, 11, 11, tzinfo=UTC).replace(tzinfo=None), since)
    assert not modified_before(None, None)


def test_a_start_date_must_be_written_in_full():
    from connectors.sharepoint.facts_exclusions import normalize_extract_since

    assert normalize_extract_since(" 2026-11-10 ") == "2026-11-10"
    for bad in ("20261110", "2026-W46-1", "2026-02-30", "10 Nov"):
        with pytest.raises(ValueError):
            normalize_extract_since(bad)


def test_prune_removes_excluded_evidence_and_sweeps_what_it_orphaned(pg_env, monkeypatch):
    _seed_two_documents_one_in_a_data_room()
    monkeypatch.setattr("connectors.sharepoint.facts_exclusions.exclude_paths_enabled", lambda: True)
    assert _run(StubExtractor({"Northwind": _stream(_OWN_NODE), "Contoso": _stream(_ROOM_NODE)}))["docs_extracted"] == 2
    _set_exclude_paths(["*/DATA ROOM/*"])
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE nodes SET created_at = now() - interval '1 day'"))

    from connectors.sharepoint.facts_exclusions import prune_excluded_evidence
    from src.repositories import source_connections_repo

    connection = source_connections_repo().get(CONNECTION_ID)
    dry = prune_excluded_evidence(connection, dry_run=True, max_files=10, sweep_limit=100)
    assert (dry["files_excluded"], dry["files_with_claims"], dry["claims"]) == (1, 1, 1)

    results = []
    for _ in range(5):
        results.append(prune_excluded_evidence(connection, dry_run=False, max_files=10, sweep_limit=100))
        if results[-1]["done"]:
            break
    assert results[-1]["done"]
    assert sum(r["claims_deleted"] for r in results) == 1
    assert sum(r["nodes_swept"] for r in results) == 1

    with pg_env.connect() as conn:
        remaining = conn.execute(sa.text("SELECT corpus_file_id FROM claims")).scalars().all()
        aliases = conn.execute(sa.text("SELECT natural_key FROM node_aliases ORDER BY 1")).scalars().all()
    assert remaining == ["cf_own"]
    assert not any("contoso" in key for key in aliases)


def test_exclude_globs_treat_brackets_as_literal_text():
    from connectors.sharepoint.facts_exclusions import glob_to_like, path_is_excluded

    assert path_is_excluded("Acme/Data Room/a.md", ["*/data room/*"])
    assert path_is_excluded("Acme/VDR/a.md", ["*/v?r/*"])
    assert path_is_excluded("Acme/[Orbit] Data Room/a.md", ["*/[orbit] data room/*"])
    assert not path_is_excluded("Acme/Notes/a.md", ["*/data room/*"])
    assert glob_to_like("*/50%_off/*") == "%/50\\%\\_off/%"
    assert path_is_excluded("Acme/İ/a.md", ["acme/?/a.md"])


def test_an_excluded_document_in_a_submitted_batch_keeps_its_ledger_entry(monkeypatch):
    from types import SimpleNamespace

    from connectors.sharepoint.facts_exclusions import EXCLUDED_STATUS, included_files

    monkeypatch.setattr("connectors.sharepoint.facts_exclusions.exclude_paths_enabled", lambda: True)
    connection = {"config": {"extraction": {"facts": {"exclude_paths": ["*/data room/*"]}}}}
    docs_state = {"in_batch": {"status": "batch-submitted"}, "done_before": {"status": "done"}}
    rows = [
        {"id": "in_batch", "path": "A/Data Room/x.md"},
        {"id": "done_before", "path": "A/Data Room/y.md"},
        {"id": "kept", "path": "A/Notes/z.md"},
    ]
    report = SimpleNamespace(docs_skipped_excluded=0)

    assert [r["id"] for r in included_files(rows, connection, report, None, docs_state)] == ["kept"]
    assert report.docs_skipped_excluded == 2
    assert docs_state["in_batch"]["status"] == "batch-submitted"
    assert docs_state["done_before"]["status"] == EXCLUDED_STATUS


SECOND_CONNECTION_ID = "conn-facts-2"


def _extract_then_share_the_collection(pg_env, monkeypatch, *, first: list[str], second: list[str]) -> dict:
    _seed_two_documents_one_in_a_data_room()
    monkeypatch.setattr("connectors.sharepoint.facts_exclusions.exclude_paths_enabled", lambda: True)
    assert _run(StubExtractor({"Northwind": _stream(_OWN_NODE), "Contoso": _stream(_ROOM_NODE)}))["docs_extracted"] == 2
    _set_exclude_paths(first)
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE nodes SET created_at = now() - interval '1 day'"))

    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id=SECOND_CONNECTION_ID,
        name="SharePoint 2",
        source_type="sharepoint",
        config={
            "scopes": [{"source_scope_id": "site:2", "collection_id": CORPUS_A, "anonymize": False}],
            "extraction": {"facts": {"exclude_paths": second}},
        },
    )
    return source_connections_repo().get(CONNECTION_ID)


def _claim_files(pg_env) -> list[str]:
    with pg_env.connect() as conn:
        return conn.execute(sa.text("SELECT corpus_file_id FROM claims ORDER BY 1")).scalars().all()


def test_prune_of_a_shared_collection_takes_only_what_every_connection_excludes(pg_env, monkeypatch):
    connection = _extract_then_share_the_collection(
        pg_env, monkeypatch, first=["*/data room/*", "*/notes/*"], second=["*/data room/*"]
    )

    from connectors.sharepoint.facts_exclusions import prune_excluded_evidence

    dry = prune_excluded_evidence(connection, dry_run=True, max_files=10, sweep_limit=100)
    assert (dry["files_excluded"], dry["files_with_claims"], dry["claims"]) == (1, 1, 1)
    assert dry["shared_collections_skipped"] == 0

    real = prune_excluded_evidence(connection, dry_run=False, max_files=10, sweep_limit=100)
    assert (real["files_pruned"], real["claims_deleted"]) == (1, 1)
    assert _claim_files(pg_env) == ["cf_own"]

    from connectors.sharepoint.facts_extraction import load_state

    assert load_state(CONNECTION_ID)["docs"]["cf_room"]["status"] == "skipped-excluded"


def test_prune_leaves_a_shared_collection_when_another_connection_excludes_nothing(pg_env, monkeypatch):
    connection = _extract_then_share_the_collection(pg_env, monkeypatch, first=["*/data room/*"], second=[])

    from connectors.sharepoint.facts_exclusions import prune_excluded_evidence

    dry = prune_excluded_evidence(connection, dry_run=True, max_files=10, sweep_limit=100)
    assert dry["shared_collections_skipped"] == 1
    assert (dry["files_excluded"], dry["claims"]) == (0, 0)

    real = prune_excluded_evidence(connection, dry_run=False, max_files=10, sweep_limit=100)
    assert (real["files_pruned"], real["claims_deleted"]) == (0, 0)
    assert _claim_files(pg_env) == ["cf_own", "cf_room"]


def test_prune_of_a_shared_collection_refuses_while_the_other_connection_is_extracting(pg_env, monkeypatch):
    connection = _extract_then_share_the_collection(
        pg_env, monkeypatch, first=["*/data room/*"], second=["*/data room/*"]
    )

    from connectors.sharepoint.facts_exclusions import PruneRefused, prune_excluded_evidence
    from connectors.sharepoint.facts_extraction import save_state
    from connectors.sharepoint.state_store import facts_pass_lock

    with facts_pass_lock(SECOND_CONNECTION_ID):
        with pytest.raises(PruneRefused) as running:
            prune_excluded_evidence(connection, dry_run=False, max_files=10, sweep_limit=100)
    assert running.value.error == "facts_extraction_running"

    save_state(SECOND_CONNECTION_ID, {"version": 1, "docs": {"cf_room": {"status": "batch-submitted"}}})
    with pytest.raises(PruneRefused) as in_flight:
        prune_excluded_evidence(connection, dry_run=False, max_files=10, sweep_limit=100)
    assert in_flight.value.error == "facts_batch_in_flight"
    assert _claim_files(pg_env) == ["cf_own", "cf_room"]


def _room_file_and_identical_copy(pg_env, monkeypatch, *, copy_status: str) -> dict:
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    text = "The Northwind rollout began in March."
    node = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc_same", "quote": "rollout began in March"}],
    }
    _seed_document(file_id="cf_a_room", doc_id="doc_same", text=text, path="Acme/Data Room/x.md", sha256="ab" * 32)
    _seed_document(
        file_id="cf_z_kept",
        doc_id="doc_same",
        text=text,
        path="Acme/Notes/x.md",
        sha256="ab" * 32,
        status=copy_status,
    )
    monkeypatch.setattr("connectors.sharepoint.facts_exclusions.exclude_paths_enabled", lambda: True)
    _run(StubExtractor({"Northwind": _stream(node)}))
    assert _claim_files(pg_env) == ["cf_a_room"]
    _set_exclude_paths(["*/data room/*"])

    from src.repositories import source_connections_repo

    return source_connections_repo().get(CONNECTION_ID)


def test_prune_keeps_claims_a_kept_identical_copy_relies_on(pg_env, monkeypatch):
    connection = _room_file_and_identical_copy(pg_env, monkeypatch, copy_status="indexed")

    from connectors.sharepoint.facts_exclusions import prune_excluded_evidence

    dry = prune_excluded_evidence(connection, dry_run=True, max_files=10, sweep_limit=100)
    assert (dry["files_excluded"], dry["files_with_claims"], dry["claims"]) == (0, 0, 0)
    assert (dry["files_kept_for_copy"], dry["claims_kept_for_copy"]) == (1, 1)

    real = prune_excluded_evidence(connection, dry_run=False, max_files=10, sweep_limit=100)
    assert (real["files_pruned"], real["claims_deleted"]) == (0, 0)
    assert real["done"] and (real["files_kept_for_copy"], real["claims_kept_for_copy"]) == (1, 1)
    assert _claim_files(pg_env) == ["cf_a_room"]

    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE corpus_files SET path = 'Acme/Data Room/y.md' WHERE id = 'cf_z_kept'"))
    dry = prune_excluded_evidence(connection, dry_run=True, max_files=10, sweep_limit=100)
    assert (dry["files_excluded"], dry["files_with_claims"], dry["claims"]) == (2, 1, 1)
    assert dry["files_kept_for_copy"] == 0
    real = prune_excluded_evidence(connection, dry_run=False, max_files=10, sweep_limit=100)
    assert real["claims_deleted"] == 1
    assert _claim_files(pg_env) == []


def test_prune_takes_claims_whose_only_copy_was_never_extracted(pg_env, monkeypatch):
    connection = _room_file_and_identical_copy(pg_env, monkeypatch, copy_status="queued")

    from connectors.sharepoint.facts_exclusions import prune_excluded_evidence
    from connectors.sharepoint.facts_extraction import load_state, save_state

    state = load_state(CONNECTION_ID)
    state["docs"]["cf_z_kept"] = {"status": "done"}
    save_state(CONNECTION_ID, state)
    dry = prune_excluded_evidence(connection, dry_run=True, max_files=10, sweep_limit=100)
    assert (dry["files_kept_for_copy"], dry["claims_kept_for_copy"]) == (1, 1)

    del state["docs"]["cf_z_kept"]
    save_state(CONNECTION_ID, state)
    dry = prune_excluded_evidence(connection, dry_run=True, max_files=10, sweep_limit=100)
    assert (dry["files_excluded"], dry["files_with_claims"], dry["claims"]) == (1, 1, 1)
    assert (dry["files_kept_for_copy"], dry["claims_kept_for_copy"]) == (0, 0)

    real = prune_excluded_evidence(connection, dry_run=False, max_files=10, sweep_limit=100)
    assert (real["files_pruned"], real["claims_deleted"]) == (1, 1)
    assert _claim_files(pg_env) == []


def test_claims_are_dated_from_the_path_first_and_the_source_modified_time_second(pg_env):
    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(
        file_id="cf_dated",
        doc_id="doc_dated",
        text="The Northwind rollout began in March.",
        path="Acme/202605_Rollout/a.md",
    )
    _seed_document(file_id="cf_plain", doc_id="doc_plain", text="Contoso renewed in May.", path="Acme/Notes/b.md")
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE corpus_file_sources SET source_modified_at = '2025-07-14T10:00:00+00:00' "
                "WHERE corpus_file_id IN ('cf_dated', 'cf_plain')"
            )
        )

    dated = {
        "id": "engagement:northwind-rollout",
        "type": "engagement",
        "attrs": {},
        "evidence": [{"doc_id": "doc_dated", "quote": "rollout began in March"}],
    }
    plain = {
        "id": "client:contoso",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc_plain", "quote": "Contoso renewed in May"}],
    }
    assert _run(StubExtractor({"Northwind": _stream(dated), "Contoso": _stream(plain)}))["docs_extracted"] == 2

    with pg_env.connect() as conn:
        dates = dict(conn.execute(sa.text("SELECT corpus_file_id, document_date::text FROM claims")).all())
    assert dates == {"cf_dated": "2026-05-01", "cf_plain": "2025-07-14"}

    from connectors.sharepoint.facts_extraction import count_pending_documents

    assert count_pending_documents(CONNECTION_ID) == 0
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE corpus_file_sources SET source_modified_at = '2025-09-02T08:00:00+00:00' "
                "WHERE corpus_file_id = 'cf_plain'"
            )
        )
    assert count_pending_documents(CONNECTION_ID) == 1

    _run(StubExtractor([_stream(plain)]))
    with pg_env.connect() as conn:
        redated = conn.execute(
            sa.text("SELECT document_date::text FROM claims WHERE corpus_file_id = 'cf_plain'")
        ).scalar_one()
    assert redated == "2025-09-02"
    assert count_pending_documents(CONNECTION_ID) == 0


def _price_list(rows: int) -> str:
    body = "\n".join(f"| SKU-{i:03d} | Widget {i} | {i}.50 EUR |" for i in range(rows))
    return "| SKU | Item | Price |\n| --- | --- | --- |\n" + body


def _row_node(index: int) -> dict:
    return {
        "id": f"client:widget-{index}",
        "type": "client",
        "attrs": {},
        "evidence": [{"doc_id": "doc1", "quote": f"SKU-{index:03d} | Widget {index} | {index}.50 EUR"}],
    }


@pytest.fixture
def table_parts(monkeypatch):
    monkeypatch.setattr("connectors.sharepoint.facts_table_parts.resolve_limits", lambda: (3, 10_000))


@pytest.mark.parametrize("transport", ["sync", "batch"])
def test_a_failed_part_leaves_the_document_not_done(pg_env, table_parts, transport):
    from connectors.sharepoint.facts_extraction import FactsDocumentError, load_state

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text=_price_list(7))

    if transport == "sync":
        extractor = StubExtractor(
            [
                _stream(_row_node(0)),
                FactsDocumentError("prompt is too long", reason="invalid_request"),
                _stream(_row_node(6)),
            ]
        )
        report = _run(extractor)
    else:
        api = FakeBatchesAPI(
            {
                "cf_1__p0": ("succeeded", _stream(_row_node(0))),
                "cf_1__p1": ("errored", "overloaded_error"),
                "cf_1__p2": ("succeeded", _stream(_row_node(6))),
            }
        )
        report = _run_batch(FakeBatchClient(api))
        assert [request["custom_id"] for request in api.created[0]] == ["cf_1__p0", "cf_1__p1", "cf_1__p2"]

    assert report["docs_extracted"] == 0
    assert report["claims_written"] == 0
    assert load_state(CONNECTION_ID)["docs"].get("cf_1", {}).get("status") != "done"


def test_a_batch_pass_merges_every_part_under_one_document(pg_env, table_parts):
    from connectors.sharepoint.facts_extraction import load_state

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text=_price_list(7))

    api = FakeBatchesAPI(
        {
            "cf_1__p0": ("succeeded", _stream(_row_node(0), _row_node(1))),
            "cf_1__p1": ("succeeded", _stream(_row_node(3))),
            "cf_1__p2": ("succeeded", _stream(_row_node(6))),
        }
    )
    report = _run_batch(FakeBatchClient(api))

    assert report["docs_extracted"] == 1
    assert report["docs_in_parts"] == 1
    assert report["document_parts"] == 3
    assert report["claims_written"] == 4
    assert report["facts_usage"]["calls"] == 3
    assert report["facts_usage"]["documents"] == 1
    entry = load_state(CONNECTION_ID)["docs"]["cf_1"]
    assert entry["status"] == "done"
    assert entry["parts"] == 3


_LONG_PROSE = "\n\n".join(
    [
        "The Northwind rollout began in March.",
        *[f"Paragraph {i} restates the plan for the quarter and names nobody new." for i in range(12)],
    ]
)
_ROLLOUT = {
    "id": "engagement:northwind-rollout",
    "type": "engagement",
    "attrs": {},
    "evidence": [{"doc_id": "doc1", "quote": "rollout began in March"}],
}


@pytest.fixture
def empty_reply_guard(monkeypatch):
    monkeypatch.setattr("connectors.sharepoint.facts_empty_reply.min_chars", lambda: 300)
    monkeypatch.setattr(
        "connectors.sharepoint.facts_table_parts._positive_setting",
        lambda key, default: {"table_part_rows": 50, "table_part_chars": 250}.get(key, default),
    )


def _claim_quotes() -> list[str]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return [r[0] for r in conn.execute(sa.text("SELECT quote FROM claims")).fetchall()]


def test_an_empty_reply_on_a_long_document_keeps_its_claims_and_is_not_cached(pg_env, empty_reply_guard):
    from connectors.sharepoint.facts_extraction import load_state, save_state
    from src.repositories import facts_llm_cache_repo

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text=_LONG_PROSE)
    _run(StubExtractor([_stream(_ROLLOUT)]))
    assert _claim_quotes() == ["rollout began in March"]
    facts_llm_cache_repo().clear()
    save_state(CONNECTION_ID, {"version": 1, "docs": {}})

    document_only = _stream({"id": "document:doc1", "type": "document", "attrs": {}, "evidence": []})
    extractor = StubExtractor(["NODES\nEDGES", document_only])
    report = _run(extractor, concurrency=1)

    assert _claim_quotes() == ["rollout began in March"]
    assert len(extractor.seen) > 2
    assert all('"part": "' in message for message in extractor.seen[1:])
    assert (report["empty_replies"], report["empty_replies_rescued"], report["empty_replies_still_empty"]) == (1, 0, 1)
    assert report["docs_extracted"] == 0
    entry = load_state(CONNECTION_ID)["docs"]["cf_1"]
    assert entry["status"] == "empty_reply"
    assert entry["attempts"] == 1
    assert facts_llm_cache_repo().stats()["rows"] == len(extractor.seen) - 1
    again = StubExtractor(["NODES\nEDGES"])
    assert _run(again)["docs_unchanged"] == 1
    assert again.seen == []


@pytest.mark.parametrize("transport", ["sync", "batch"])
def test_facts_from_the_sections_mark_an_empty_reply_document_done(pg_env, empty_reply_guard, transport):
    from connectors.sharepoint.facts_extraction import load_state

    _seed_collection()
    _seed_connection()
    _seed_ontology()
    _seed_document(file_id="cf_1", doc_id="doc1", text=_LONG_PROSE)

    if transport == "sync":
        report = _run(StubExtractor({'"part": "': _stream(_ROLLOUT), "Metadata row": "NODES\nEDGES"}))
    else:
        client = SyncRetryBatchClient(
            FakeBatchesAPI({"cf_1": ("succeeded", "NODES\nEDGES")}), retry_reply=_stream(_ROLLOUT)
        )
        report = _run_batch(client)
        assert client.sync_calls

    assert (report["empty_replies"], report["empty_replies_rescued"], report["empty_replies_still_empty"]) == (1, 1, 0)
    assert report["docs_extracted"] == 1
    assert _claim_quotes() == ["rollout began in March"]
    assert load_state(CONNECTION_ID)["docs"]["cf_1"]["status"] == "done"


def test_the_daily_spend_cap_is_fifty_dollars_unless_an_amount_is_saved(pg_env, monkeypatch):
    import app.instance_config as ic
    from connectors.sharepoint.facts_pass_limits import facts_spend_cap_state

    monkeypatch.setattr(ic, "_instance_config", {"extraction": {"facts": {}}})
    state = facts_spend_cap_state()
    assert (state["status"], state["cap_usd"], state["spent_usd"]) == ("under_cap", 50.0, 0.0)

    monkeypatch.setattr(ic, "_instance_config", {"extraction": {"facts": {"daily_spend_cap_usd": 0}}})
    assert facts_spend_cap_state()["status"] == "no_cap_set"

    from src.repositories import llm_calls_repo
    from tests.db_pg.test_llm_calls_cost_since_pg import _row

    now = datetime.now(timezone.utc)
    llm_calls_repo().insert_batch(
        [
            _row(workload="extraction", purpose="facts_extraction", created_at=now, cost=0.1),
            _row(workload="semantic_layer", purpose="ontology_draft", created_at=now, cost=0.4),
        ]
    )
    monkeypatch.setattr(ic, "_instance_config", {"extraction": {"facts": {"daily_spend_cap_usd": 0.4}}})
    state = facts_spend_cap_state()
    assert (state["status"], state["spent_usd"]) == ("reached", 0.5)
