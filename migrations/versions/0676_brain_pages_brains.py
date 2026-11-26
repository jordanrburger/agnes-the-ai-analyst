from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0676_brain_pages_brains"
down_revision = "0675_brain_pages_for_people"
branch_labels = None
depends_on = None

_BRAIN_EMAIL = "brain@system.local"


def upgrade() -> None:
    op.add_column("brain_topics", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("brain_areas", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE brain_topics SET closed_at = now()")
    op.execute("UPDATE brain_areas SET closed_at = now()")
    op.add_column("brain_assignments", sa.Column("audience_key", sa.String(), nullable=True))
    op.execute(
        "UPDATE brain_assignments a SET audience_key = ar.audience_key "
        "FROM brain_topics t JOIN brain_areas ar ON ar.slug = t.area_slug WHERE t.id = a.topic_id"
    )
    op.execute("UPDATE brain_assignments SET audience_key = 'everyone' WHERE audience_key IS NULL")
    op.alter_column("brain_assignments", "audience_key", nullable=False)
    op.drop_constraint("brain_assignments_pkey", "brain_assignments", type_="primary")
    op.create_primary_key("brain_assignments_pkey", "brain_assignments", ["audience_key", "item_id"])
    op.execute(
        sa.text(
            "UPDATE artifacts SET origin = 'brain' "
            "WHERE owner_user_id IN (SELECT id FROM users WHERE lower(email) = :email)"
        ).bindparams(email=_BRAIN_EMAIL)
    )


def downgrade() -> None:
    op.execute("UPDATE artifacts SET origin = 'person' WHERE origin = 'brain'")
    op.execute(
        "DELETE FROM brain_assignments a USING brain_assignments b "
        "WHERE a.item_id = b.item_id AND a.audience_key > b.audience_key"
    )
    op.drop_constraint("brain_assignments_pkey", "brain_assignments", type_="primary")
    op.create_primary_key("brain_assignments_pkey", "brain_assignments", ["item_id"])
    op.drop_column("brain_assignments", "audience_key")
    op.drop_column("brain_areas", "closed_at")
    op.drop_column("brain_topics", "closed_at")
