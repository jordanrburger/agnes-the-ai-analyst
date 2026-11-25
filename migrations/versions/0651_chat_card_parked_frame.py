from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0651_chat_card_parked_frame"
down_revision = "0650_artifact_certified_locks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_card_facts", sa.Column("parked_frame", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_card_facts", "parked_frame")
