from __future__ import annotations

import secrets
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from src.artifacts.link_words import SEPARATOR, WORD_COUNT, WORD_LIST

revision: str = "0605_artifact_link_words"
down_revision: str | Sequence[str] | None = "0604_session_sensitivity_answers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _draw(taken: set[str]) -> str:
    while True:
        words = SEPARATOR.join(secrets.choice(WORD_LIST) for _ in range(WORD_COUNT))
        if words not in taken:
            taken.add(words)
            return words


def upgrade() -> None:
    op.create_table(
        "artifact_link_words",
        sa.Column("words", sa.String(), primary_key=True),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_artifact_link_words_artifact", "artifact_link_words", ["artifact_id"])
    op.add_column("artifacts", sa.Column("link_words", sa.String(), nullable=True))
    op.create_unique_constraint("uq_artifacts_link_words", "artifacts", ["link_words"])
    op.create_foreign_key("fk_artifacts_link_words", "artifacts", "artifact_link_words", ["link_words"], ["words"])
    bind = op.get_bind()
    ids = list(
        bind.execute(
            sa.text("SELECT id FROM artifacts WHERE head_version IS NOT NULL AND link_words IS NULL ORDER BY id")
        ).scalars()
    )
    if not ids:
        return
    taken: set[str] = set()
    rows = [{"words": _draw(taken), "id": artifact_id} for artifact_id in ids]
    bind.execute(
        sa.text("INSERT INTO artifact_link_words (words, artifact_id) VALUES (:words, :id)"),
        rows,
    )
    bind.execute(sa.text("UPDATE artifacts SET link_words = :words WHERE id = :id"), rows)
    bind.execute(sa.text("SET CONSTRAINTS fk_artifacts_home_page IMMEDIATE"))
    bind.execute(sa.text("SET CONSTRAINTS fk_artifacts_home_page DEFERRED"))


def downgrade() -> None:
    op.drop_constraint("fk_artifacts_link_words", "artifacts", type_="foreignkey")
    op.drop_constraint("uq_artifacts_link_words", "artifacts", type_="unique")
    op.drop_column("artifacts", "link_words")
    op.drop_index("ix_artifact_link_words_artifact", table_name="artifact_link_words")
    op.drop_table("artifact_link_words")
