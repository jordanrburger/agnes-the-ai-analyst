"""graph_ingest_runs.corpus_ids GIN index — the SharePoint source card's
per-connection "last run report" lookup.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately NO matching ``_vN_to_v(N+1)`` step in ``src/db.py``.

``/admin/data-sources`` renders each SharePoint card's "Rejected facts (last
pass)" badges from the newest run report touching THAT connection's own
scope collections (``GraphIngestRunsPgRepository.
latest_for_corpus_ids_by_key``). Connections whose newest run is recent are
resolved from a short ``created_at`` window; the rest — typically a
connection no facts pass has touched in a while, or ever — fall back to a
``corpus_ids @> [<collection>]`` probe per scope collection. Without this
index each probe is a scan of the whole run history, synchronously, inside
the page render. ``jsonb_path_ops``: the query only ever uses ``@>``.

One row per ingest batch, each holding a short array of collection ids — a
small table next to ``corpus_chunks`` (``0101``), so this builds in place in
the startup migration without the row-count escape hatch that one needs.

Revision ID: 0184_ingest_runs_corpus_gin
Revises: 0183_artifact_search_reindex
Create Date: 2026-10-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0184_ingest_runs_corpus_gin"
down_revision: str | None = "0183_artifact_search_reindex"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX_NAME = "idx_graph_ingest_runs_corpus_ids_gin"


def upgrade() -> None:
    op.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON graph_ingest_runs USING gin (corpus_ids jsonb_path_ops)"))


def downgrade() -> None:
    op.execute(sa.text(f"DROP INDEX IF EXISTS {INDEX_NAME}"))
