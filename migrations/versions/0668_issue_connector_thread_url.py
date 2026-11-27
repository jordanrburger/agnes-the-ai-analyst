"""issue_connector_links.thread_url: the web address of a connector's thread

Revision ID: 0668_issue_connector_thread_url
Revises: 0667_facet_embeddings_per_model
Create Date: 2026-11-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0668_issue_connector_thread_url"
down_revision: str | Sequence[str] | None = "0667_facet_embeddings_per_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("issue_connector_links", sa.Column("thread_url", sa.String(2048), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_connector_links", "thread_url")
