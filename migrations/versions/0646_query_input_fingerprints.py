"""Row count and hash of every MCP input a certification was made on.

Revision ID: 0646_query_input_fingerprints
Revises: 0645_session_facets_brain_use
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0646_query_input_fingerprints"
down_revision: str | None = "0645_session_facets_brain_use"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE certified_query_certifications ADD COLUMN input_fingerprints jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE certified_query_certifications DROP COLUMN IF EXISTS input_fingerprints")
