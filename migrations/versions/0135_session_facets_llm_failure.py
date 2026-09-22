"""session_facets: keep the model's own failure fields beside the reconciled ones

Reconciliation OVERWRITES ``failure_type``/``failure_detail`` with whichever
rule decided the verdict, so the stored row holds no record of what the model
itself said. That is fine while the only writer is a full extraction — it has
``LlmFacets`` in hand — but the late-feedback sweep re-applies Rule 1 to a
STORED row, with no transcript and no LLM call, and Rule 1's negative branch
consumes exactly those two model fields.

Inferring them from ``success_signal_source`` almost works and then loses
data: a positive rating deliberately clears the failure fields (a row reading
``task_succeeded=True`` while still labelled ``capability_gap`` is
self-contradictory), so after an up-then-down flip there is nothing left to
carry forward and the sweep stores the generic ``quality_issue`` where a fresh
extraction would restore the model's own diagnosis.

These two columns are the model's raw output, written once at extraction and
never touched by reconciliation, so the sweep and a fresh extraction agree
however many times the verdict flips.

Nullable with no backfill: rows extracted before this migration genuinely have
no record of the model's fields, and inventing one would be worse than the
caller's documented fallback (``app/worker/kinds_session_facets.py`` reconciles
a NULL row from its reconciled fields, exactly as before).

PG-only under the A3 ratchet: no ``src/db.py`` step, no DuckDB sibling.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0135_session_facets_llm_failure"
down_revision: str | None = "0134_issue_comment_attachments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("llm_failure_type", sa.String(), nullable=True))
    op.add_column("session_facets", sa.Column("llm_failure_detail", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_facets", "llm_failure_detail")
    op.drop_column("session_facets", "llm_failure_type")
