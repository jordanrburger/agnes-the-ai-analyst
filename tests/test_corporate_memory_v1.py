"""Tests for Corporate Memory V1: verification detector, confidence, contradiction, entities.

Three-tier testing approach:
- Tier 1: Unit tests (no LLM, no mocking) — schema, parsing, confidence math, entity matching
- Tier 2: Integration tests (mocked LLM) — full pipelines with golden file responses
- Tier 3: Live LLM tests (CI-skippable) — marked with @pytest.mark.live_llm
"""

from pathlib import Path


FIXTURES_DIR = Path(__file__).parent / "fixtures"
SESSIONS_DIR = FIXTURES_DIR / "sessions"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _fresh_db(tmp_path, monkeypatch):
    """Create a fresh DuckDB with the latest schema."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    # Force re-creation of shared connection
    import src.db as db_module

    db_module._system_db_conn = None
    db_module._system_db_path = None
    conn = db_module.get_system_db()
    return conn


# ===========================================================================
# TIER 1: Unit Tests (no LLM)
# ===========================================================================


class TestSchemaV8Migration:
    """Test DuckDB schema v7 -> v8 migration."""

    def test_fresh_install_has_v8_tables(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()
        }
        assert "knowledge_contradictions" in tables
        # v29 renamed session_extraction_state → session_processor_state with
        # composite (processor_name, session_file) PK so multiple processors
        # can track their own processed-set independently.
        assert "session_processor_state" in tables
        assert "session_extraction_state" not in tables
        conn.close()

    def test_knowledge_items_has_new_columns(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        columns = {
            row[0]
            for row in conn.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name = 'knowledge_items'"
            ).fetchall()
        }
        # v49: ``domain`` scalar column dropped; v8 metadata is otherwise intact.
        # The junction lives in ``knowledge_item_domains`` now.
        new_columns = {
            "confidence",
            "entities",
            "source_type",
            "source_ref",
            "valid_from",
            "valid_until",
            "supersedes",
            "sensitivity",
            "is_personal",
        }
        assert new_columns.issubset(columns), f"Missing: {new_columns - columns}"
        assert "domain" not in columns, "v49 dropped knowledge_items.domain scalar"
        conn.close()

    def test_schema_version_matches_constant(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.db import SCHEMA_VERSION, get_schema_version

        assert get_schema_version(conn) == SCHEMA_VERSION
        conn.close()

    def test_verification_evidence_table_exists(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()
        }
        assert "verification_evidence" in tables
        conn.close()


class TestKnowledgeRepositoryV1:
    """Test extended KnowledgeRepository with V1 fields."""

    def test_create_with_new_fields(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)

        repo.create(
            id="kv_test001",
            title="Test item",
            content="Test content",
            category="business_logic",
            source_user="analyst@test.com",
            confidence=0.90,
            domain="finance",
            entities=["churn", "MRR"],
            source_type="user_verification",
            source_ref="session-2026-04-22-analyst",
            sensitivity="internal",
        )

        item = repo.get_by_id("kv_test001")
        assert item is not None
        assert item["confidence"] == 0.90
        assert item["domain"] == "finance"
        assert item["source_type"] == "user_verification"
        assert item["source_ref"] == "session-2026-04-22-analyst"
        assert item["is_personal"] is False
        conn.close()

    def test_list_by_domain(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)

        repo.create(id="k1", title="A", content="a", category="x", domain="finance")
        repo.create(id="k2", title="B", content="b", category="x", domain="engineering")
        repo.create(id="k3", title="C", content="c", category="x", domain="finance")

        finance_items = repo.list_by_domain("finance")
        assert len(finance_items) == 2
        assert all(i["domain"] == "finance" for i in finance_items)
        conn.close()

    def test_set_personal_flag(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)

        repo.create(id="k1", title="A", content="a", category="x", source_user="me@test.com")
        repo.set_personal("k1", True)
        item = repo.get_by_id("k1")
        assert item["is_personal"] is True

        repo.set_personal("k1", False)
        item = repo.get_by_id("k1")
        assert item["is_personal"] is False
        conn.close()

    def test_exclude_personal_from_list(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)

        repo.create(id="k1", title="Public", content="a", category="x", is_personal=False)
        repo.create(id="k2", title="Personal", content="b", category="x", is_personal=True)

        all_items = repo.list_items(exclude_personal=False)
        assert len(all_items) == 2

        public_only = repo.list_items(exclude_personal=True)
        assert len(public_only) == 1
        assert public_only[0]["id"] == "k1"
        conn.close()

    def test_user_contributions(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)

        repo.create(id="k1", title="A", content="a", category="x", source_user="alice@test.com")
        repo.create(id="k2", title="B", content="b", category="x", source_user="bob@test.com")
        repo.create(id="k3", title="C", content="c", category="x", source_user="alice@test.com")

        alice_items = repo.get_user_contributions("alice@test.com")
        assert len(alice_items) == 2
        conn.close()

    def test_contradiction_crud(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)

        cid = repo.create_contradiction(
            item_a_id="k1",
            item_b_id="k2",
            explanation="They disagree on churn definition",
            severity="hard",
            suggested_resolution="k1 is more recent and verified",
        )
        assert cid.startswith("kc_")

        contradictions = repo.list_contradictions(resolved=False)
        assert len(contradictions) == 1
        assert contradictions[0]["item_a_id"] == "k1"

        repo.resolve_contradiction(cid, "admin@test.com", "kept_a")
        resolved = repo.list_contradictions(resolved=True)
        assert len(resolved) == 1
        assert resolved[0]["resolution"] == "kept_a"
        conn.close()

    def test_session_processor_state(self, tmp_path, monkeypatch):
        """Post-v29: session-processed bookkeeping moved out of
        KnowledgeRepository into SessionProcessorStateRepository, keyed by
        (processor_name, session_file). Each processor tracks its own
        processed-set independently."""
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.session_processor_state import SessionProcessorStateRepository

        repo = SessionProcessorStateRepository(conn)

        assert repo.is_processed("verification", "alice/session1.jsonl", "abc123") is False

        repo.mark_processed("verification", "alice/session1.jsonl", "alice", 3, "abc123")
        assert repo.is_processed("verification", "alice/session1.jsonl", "abc123") is True
        # Different hash → treated as unprocessed (live append invalidation).
        assert repo.is_processed("verification", "alice/session1.jsonl", "different") is False
        # Another session not seen at all.
        assert repo.is_processed("verification", "alice/session2.jsonl", "any") is False
        # Different processor → independent state.
        assert repo.is_processed("usage", "alice/session1.jsonl", "abc123") is False
        conn.close()

    def test_find_contradiction_candidates(self, tmp_path, monkeypatch):
        """Domain-only narrowing (ADR D4)."""
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)

        repo.create(
            id="k1",
            title="Churn is revenue-based",
            content="MRR churn",
            category="x",
            domain="finance",
            status="approved",
        )
        repo.create(
            id="k2",
            title="NPS calculation",
            content="Rolling 90 day",
            category="x",
            domain="product",
            status="approved",
        )
        repo.create(
            id="k3",
            title="Churn is customer-count based",
            content="Customer churn",
            category="x",
            domain="finance",
            status="approved",
        )

        candidates = repo.find_contradiction_candidates(
            new_item_id="k_new",
            domain="finance",
        )
        ids = {c["id"] for c in candidates}
        # Only same-domain candidates are surfaced; the LLM does the rest.
        assert ids == {"k1", "k3"}
        conn.close()


class TestSessionParsing:
    """Test JSONL session file parsing (no LLM)."""

    def test_parse_correction_session(self):
        from services.session_pipeline.lib import parse_jsonl as parse_session

        turns = parse_session(SESSIONS_DIR / "correction_churn_metric.jsonl")
        assert len(turns) == 4
        # The fixtures carry the shape production writes — role and content
        # live under ``message``, never at the top level.
        assert turns[0]["message"]["role"] == "assistant"
        assert turns[1]["message"]["role"] == "user"
        assert "wrong" in turns[1]["message"]["content"].lower()

    def test_parse_empty_file(self, tmp_path):
        from services.session_pipeline.lib import parse_jsonl as parse_session

        empty_file = tmp_path / "empty.jsonl"
        empty_file.write_text("")
        turns = parse_session(empty_file)
        assert turns == []

    def test_parse_malformed_line_skipped(self, tmp_path):
        from services.session_pipeline.lib import parse_jsonl as parse_session

        bad_file = tmp_path / "bad.jsonl"
        bad_file.write_text('{"role": "user", "content": "ok"}\nNOT_JSON\n{"role": "assistant", "content": "sure"}\n')
        turns = parse_session(bad_file)
        assert len(turns) == 2  # malformed line skipped


# ===========================================================================
# Regression tests — pd-ps review (V1 must-fix)
# ===========================================================================


class TestContradictionCandidateSqlNarrowing:
    """Repository candidate narrowing (ADR Decision 4).

    Domain is the only SQL narrowing applied.
    """

    def test_domain_excludes_other_domain(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)

        repo.create(
            id="k_finance",
            title="Churn is MRR-based",
            content="finance fact",
            category="x",
            domain="finance",
            status="approved",
        )
        repo.create(
            id="k_data", title="Churn pipeline doc", content="data fact", category="x", domain="data", status="approved"
        )

        candidates = repo.find_contradiction_candidates(
            new_item_id="k_new",
            domain="finance",
        )
        assert {c["id"] for c in candidates} == {"k_finance"}
        conn.close()

    def test_no_domain_returns_all_approved_items(self, tmp_path, monkeypatch):
        """When the new item has no domain, all approved/mandatory/pending
        items are surfaced — the LLM does the narrowing."""
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)
        repo.create(id="k1", title="A", content="a", category="x", status="approved")
        repo.create(id="k2", title="B", content="b", category="x", status="pending")
        repo.create(id="k3", title="C", content="c", category="x", status="rejected")

        candidates = repo.find_contradiction_candidates(new_item_id="k_new")
        ids = {c["id"] for c in candidates}
        # rejected items are out; approved + pending stay in.
        assert ids == {"k1", "k2"}
        conn.close()

    def test_domain_only_returns_all_same_domain(self, tmp_path, monkeypatch):
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)
        repo.create(id="f1", title="Revenue", content="x", category="x", domain="finance", status="approved")
        repo.create(id="f2", title="Margin", content="y", category="x", domain="finance", status="approved")
        repo.create(id="p1", title="Churn", content="z", category="x", domain="product", status="approved")
        candidates = repo.find_contradiction_candidates(new_item_id="k_new", domain="finance")
        assert {c["id"] for c in candidates} == {"f1", "f2"}
        conn.close()

    def test_self_id_excluded_from_candidates(self, tmp_path, monkeypatch):
        """An item never contradicts itself — id != new_item_id must be enforced."""
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)
        repo.create(id="self_id", title="Churn metric", content="x", category="x", domain="finance", status="approved")
        repo.create(id="other", title="Churn metric", content="y", category="x", domain="finance", status="approved")
        candidates = repo.find_contradiction_candidates(
            new_item_id="self_id",
            domain="finance",
        )
        assert {c["id"] for c in candidates} == {"other"}
        conn.close()

    def test_personal_items_excluded_from_contradiction_candidates(self, tmp_path, monkeypatch):
        """Personal items must NOT enter the LLM prompt as candidates — the
        Haiku call is a read site that exfiltrates content to the external
        API, and the LLM can paraphrase personal content into the persisted
        knowledge_contradictions.suggested_resolution.merged_content. ADR
        Decision 1 ("hard privacy boundary, not a UI hint") applies here."""
        conn = _fresh_db(tmp_path, monkeypatch)
        from src.repositories.knowledge import KnowledgeRepository

        repo = KnowledgeRepository(conn)
        repo.create(
            id="public",
            title="Public def",
            content="x",
            category="x",
            domain="finance",
            status="approved",
            is_personal=False,
        )
        repo.create(
            id="private",
            title="Private def",
            content="confidential",
            category="x",
            domain="finance",
            status="approved",
            is_personal=True,
        )

        candidates = repo.find_contradiction_candidates(
            new_item_id="k_new",
            domain="finance",
        )
        ids = {c["id"] for c in candidates}
        assert ids == {"public"}
        # Defense in depth: also confirm by content match — even if the SQL
        # changed shape, no row carrying "confidential" must come back.
        assert all("confidential" not in (c.get("content") or "") for c in candidates)
        conn.close()
