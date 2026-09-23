"""session_facet_embeddings: record which embedding model produced each vector.

Devin review, PR #2746 (FIX 1). The cache identity for a stored embedding was
``(text_sha256, embedding_version)`` only, but the actual model is
independently configurable via ``AGNES_EMBED_MODEL``
(``src/ingest/embeddings.py::_MODEL_NAME``) — an operator can switch to a
different 384-dim model without ever touching ``EMBEDDING_VERSION``. Without
this column, old rows stayed cache hits under the new model, new rows joined
the new vector space, and ``run_fit`` (filtering only on version) blended both
in one KMeans run: valid floats, incoherent topics, no error anywhere.

Nullable, no server default: an existing row predates this column and its
model is genuinely unknown. Treating unknown as "does not match the current
model" is the safe direction — it costs one re-embed rather than silently
trusting a match nothing ever verified.

PG-only under the A3 ratchet, same as the table itself: no ``src/db.py``
step, no DuckDB sibling.

Revision ID: 0145_facet_embedding_model
Revises: 0144_session_topics
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0145_facet_embedding_model"
down_revision: str | None = "0144_session_topics"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session_facet_embeddings", sa.Column("embedding_model", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_facet_embeddings", "embedding_model")
