"""Unit tests for ``src/semantic_autodraft.py`` (semantic-phase5, wave 2):
the headless auto-draft trigger prompt, and the ``table_registry`` dedup-flag
clearing shared by the ``authoring_suggestions`` approve and reject paths.
"""

from __future__ import annotations

import pytest

from src.semantic_autodraft import build_trigger_prompt, clear_pending_for_document


class TestBuildTriggerPrompt:
    def test_overrides_the_wait_for_go_ahead_instruction(self):
        """Regression guard (Task 3's whole reason for existing): the
        semantic-model-builder persona instructs the agent to "get an
        explicit go-ahead before applying" a document. Literally followed in
        a headless session with no human present, the agent drafts, asks a
        question, and never calls apply_semantic_model — silently producing
        zero suggestions with no error. The trigger prompt MUST explicitly
        override that instruction for this context, or a future edit to
        this prompt could silently reintroduce the bug.
        """
        prompt = build_trigger_prompt({"id": "orders", "name": "Orders", "source_type": "local"})
        lowered = prompt.lower()
        # Rule 1: don't end the turn on a question / wait for a go-ahead.
        assert "do not end your turn" in lowered or "not end your turn" in lowered
        assert "question" in lowered
        assert "no human" in lowered or "there is no human" in lowered
        # It must actually instruct the direct apply call.
        assert "apply_semantic_model" in prompt
        # ...and explain this is not a review bypass (the moderation queue
        # still applies to a non-admin caller).
        assert "moderation queue" in lowered or "review" in lowered


class TestClearPendingForDocument:
    """A3 PG-first ratchet: ``table_registry.semantic_draft_pending_at`` is a
    Postgres-only column, so ``clear_pending_for_document`` no-ops on a
    DuckDB-backend instance rather than touching a column that doesn't
    exist there. These tests pin the no-op — no raise, no crash — for every
    ORDINARY (non-auto-drafted) semantic-layer suggestion's approve/reject,
    which is exactly what calls this function on every instance regardless
    of backend. The actual clearing behavior can only be exercised on
    Postgres — see ``tests/db_pg/test_semantic_autodraft_pg.py``.
    """

    @pytest.fixture
    def system_db(self, e2e_env):
        return e2e_env

    def _register(self, id_, name=None):
        from src.repositories import table_registry_repo

        table_registry_repo().register(id=id_, name=name or id_, source_type="local", query_mode="local")

    def test_noop_on_duckdb_backend_does_not_raise(self, system_db):
        """No mark_semantic_draft_pending call here at all — that method
        doesn't exist on the DuckDB repo either. The claim under test is
        only that clearing never crashes an approve/reject on this
        backend."""
        self._register("orders")
        self._register("customers")

        document = {
            "semantic_model": [
                {
                    "name": "retail",
                    "datasets": [
                        {"name": "orders", "source": "orders", "fields": []},
                        {"name": "customers", "source": "customers", "fields": []},
                    ],
                }
            ]
        }
        from src.repositories import table_registry_repo

        before = table_registry_repo().list_all()

        clear_pending_for_document(document)

        assert table_registry_repo().list_all() == before
        assert {row["id"] for row in before} >= {"orders", "customers"}

    def _pg_path_clears(self, monkeypatch):
        import src.repositories as repos

        real = repos.table_registry_repo()
        cleared = []

        class _Recording:
            def __getattr__(self, attr):
                return getattr(real, attr)

            def clear_semantic_draft_pending(self, table_id):
                cleared.append(table_id)

        recording = _Recording()
        monkeypatch.setattr(repos, "use_pg", lambda: True)
        monkeypatch.setattr(repos, "table_registry_repo", lambda: recording)
        return cleared
