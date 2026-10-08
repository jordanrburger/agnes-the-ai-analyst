"""artifacts — an Editor's re-run budget for a version's security review.

An Editor may re-run a version's viewer-data security review
(``src/artifacts/code_review.py::rerun``) only when the previous check failed
or never ran, and each re-run is one call to the instance's model. Review
round 4 found that loop unbounded: a check that keeps failing could be re-run
forever. Two nullable columns on ``artifact_versions`` count an Editor's
re-runs per version in a rolling window (admins are not counted):

- ``code_review_reruns`` — re-runs since the window opened;
- ``code_review_rerun_window_at`` — when the current window opened.

NULL means "never re-run". The limit and window are configuration
(``artifacts.code_review.rerun_limit`` / ``rerun_window_seconds``).

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0163_artifact_code_review_reruns
Revises: 0162_artifact_code_review
Create Date: 2026-09-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0163_artifact_code_review_reruns"
down_revision: str | None = "0162_artifact_code_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_versions"
_COLUMNS = (
    ("code_review_reruns", sa.Integer()),
    ("code_review_rerun_window_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _TABLE not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns(_TABLE)}
    for name, type_ in _COLUMNS:
        if name not in existing:
            op.add_column(_TABLE, sa.Column(name, type_, nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if _TABLE not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns(_TABLE)}
    for name, _type in reversed(_COLUMNS):
        if name in existing:
            op.drop_column(_TABLE, name)
