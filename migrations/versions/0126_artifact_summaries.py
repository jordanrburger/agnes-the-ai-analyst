"""artifacts wave 3 — a summary and keywords on every version, used for search.

Three nullable columns on ``publication_versions``:

- ``summary`` — one or two sentences describing the version (at most 2000
  characters, enforced by ``src/artifacts/summaries.py``, the single
  normalizer every writer goes through).
- ``keywords`` — a JSON array of at most 20 lower-cased, trimmed strings of at
  most 40 characters each.
- ``summary_source`` — who wrote ``summary``: ``'author'`` (the publisher or
  their assistant, trusted as given) or ``'llm'`` (the optional
  ``artifacts-summarize`` worker job). NULL while there is no summary.

A summary belongs to the VERSION it was published with: a new version does
not inherit its predecessor's. The list and detail pages show the HEAD
version's. No backfill — every version published before this revision simply
has no summary.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0126_artifact_summaries
Revises: 0125_artifact_user_tags
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0126_artifact_summaries"
down_revision: str | None = "0125_artifact_user_tags"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "publication_versions"
_COLUMNS = (
    ("summary", sa.Text()),
    ("keywords", JSONB()),
    ("summary_source", sa.String()),
)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _TABLE not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns(_TABLE)}
    for name, type_ in _COLUMNS:
        if name not in existing:
            op.add_column(_TABLE, sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _TABLE not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns(_TABLE)}
    for name, _type in reversed(_COLUMNS):
        if name in existing:
            op.drop_column(_TABLE, name)
