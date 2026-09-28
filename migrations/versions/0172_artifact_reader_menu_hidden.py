"""artifacts.reader_menu_hidden — per-item reader-menu deny-list.

``artifacts.reader_menu`` (0153) is the all-or-nothing switch for the whole
floating reader menu. This column is the finer-grained control layered on
top: the item keys (``src/artifacts/reader_menu.py::READER_MENU_ITEMS``) the
author has chosen to hide, e.g. ``["versions", "markdown"]``. It is a
DENY-list — an empty list (the default, and every pre-existing artifact)
shows every item, so a shortcut added in a later release appears on existing
artifacts without a data migration.

Hiding a shortcut is discoverability, never access control: the underlying
routes stay reachable by URL for anyone the artifact's own grants admit. See
``src/artifacts/reader_menu.py`` module docstring.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic is the only schema step, no ``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0172_artifact_reader_menu_hidden
Revises: 0171_chat_profile_context
Create Date: 2026-09-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0172_artifact_reader_menu_hidden"
down_revision: str | None = "0171_chat_profile_context"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "artifacts" not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns("artifacts")}
    if "reader_menu_hidden" not in existing:
        op.add_column(
            "artifacts",
            sa.Column("reader_menu_hidden", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "artifacts" not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns("artifacts")}
    if "reader_menu_hidden" in existing:
        op.drop_column("artifacts", "reader_menu_hidden")
