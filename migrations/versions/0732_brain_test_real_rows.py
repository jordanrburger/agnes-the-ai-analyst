"""brain test guard: inside a Brain test run real rows are read-only and every insert is tagged

Revision ID: 0732_brain_test_real_rows
Revises: 0731_ontology_draft_auto
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0732_brain_test_real_rows"
down_revision: str | Sequence[str] | None = "0731_ontology_draft_auto"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TRIGGER = "brain_test_guard"
FUNCTION = "agnes_brain_test_guard"
TAGGED = (
    "brain_test_held",
    "chat_card_facts",
    "decision_offers",
    "decision_request_votes",
    "decision_requests",
    "memory_question_asks",
    "memory_open_questions",
    "memory_open_question_groups",
    "company_decision_usage",
    "company_decisions",
    "memory_item_usage",
    "memory_item_dismissals",
    "memory_item_links",
    "memory_item_domains",
    "memory_item_revisions",
    "memory_items",
    "improvement_proposal_evidence",
    "improvement_proposals",
    "memory_signal_placements",
    "memory_signal_captures",
    "memory_signals",
    "fast_path_decisions",
    "session_facet_embeddings",
    "session_facets",
    "chat_messages",
    "chat_sessions",
)

_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION agnes_brain_test_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    run text := nullif(current_setting('agnes.test_run', true), '');
BEGIN
    IF run IS NULL THEN
        RETURN COALESCE(NEW, OLD);
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.test_run_id IS NULL THEN
            NEW.test_run_id := run;
        END IF;
        RETURN NEW;
    END IF;
    IF OLD.test_run_id IS DISTINCT FROM run THEN
        RAISE EXCEPTION 'Brain test run % cannot change a row of % it did not write', run, TG_TABLE_NAME
            USING ERRCODE = 'insufficient_privilege', HINT = 'brain_test_real_row';
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(_FUNCTION_SQL)
    for table in reversed(TAGGED):
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {table}")
        op.execute(
            f"CREATE TRIGGER {TRIGGER} BEFORE INSERT OR UPDATE OR DELETE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION {FUNCTION}()"
        )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in reversed(TAGGED):
        op.execute(f"DROP TRIGGER IF EXISTS {TRIGGER} ON {table}")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}()")
