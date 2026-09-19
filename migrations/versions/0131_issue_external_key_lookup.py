"""issue_reports: index the tracker key the way `get` looks it up

``IssueReportsPgRepository.get`` resolves three identifier forms in ONE
statement, and one of them is the support tracker's key:

    WHERE r.id = :ref
       OR (r.external_key IS NOT NULL AND UPPER(r.external_key) = UPPER(:ref))

Without an index that matches the second branch, Postgres cannot satisfy it
from any existing index, and a disjunction is only as indexed as its worst
arm: the whole ``OR`` degrades to a sequential scan. That is not confined to
tracker-key lookups — it takes the ORDINARY ``iss_…`` read down with it, which
is every drawer open, every comment, every screenshot fetch and every outbound
delivery. Measured on 50 000 rows before this index: 9.2 ms and a Seq Scan for
an exact id that the primary key alone answers in 0.09 ms. (Devin Review.)

Functional, because the lookup folds case AND surrounding whitespace — the
tracker key is the one identifier a person retypes out of an email, so
``teag-123`` has to find ``TEAG-123``, and the stored value is the tracker's
string byte for byte while every surface hands it back trimmed. A plain index
on the column cannot serve ``UPPER(BTRIM(...))``, and an index normalizing
DIFFERENTLY from the query is the same as no index at all — the expression
here and the one in ``get`` are one decision written twice, so they change
together.

Partial, because NULL is the NORMAL state here: the absence of a key IS the
outbound send queue, so on an instance with no tracker configured every row is
NULL and the indexed subset is empty. The predicate matches the query's own
``external_key IS NOT NULL`` so the planner can use it.

Not UNIQUE, deliberately. The key belongs to the tracker's namespace, not
ours, and we take whatever it pushes: a duplicate is the tracker's mistake,
and a unique index would turn it into a failed inbound sync
(``apply_external_change`` writes the key) rather than an ambiguity we can
handle on our side. ``get`` handles it by REFUSING to guess — an id or a
number still resolves, a key matching two rows resolves to nothing — so
nothing is rejected at write time and no read is answered arbitrarily.

PG-ONLY (A3 PG-first ratchet): no ``src/db.py`` ladder step, no DuckDB
sibling. ``SCHEMA_VERSION`` does not move.

Revision ID: 0131_issue_external_key_lookup
Revises: 0130_chat_feedback_session_fk
Create Date: 2026-09-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0131_issue_external_key_lookup"
down_revision: str | None = "0130_chat_feedback_session_fk"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "idx_issue_reports_external_key_upper"


def upgrade() -> None:
    # Raw DDL rather than `op.create_index`: the indexed item is an
    # EXPRESSION, and alembic's column list does not express one.
    op.execute(
        sa.text(
            f"CREATE INDEX IF NOT EXISTS {_INDEX} ON issue_reports (UPPER(BTRIM(external_key))) "
            "WHERE external_key IS NOT NULL"
        )
    )


def downgrade() -> None:
    op.execute(sa.text(f"DROP INDEX IF EXISTS {_INDEX}"))
