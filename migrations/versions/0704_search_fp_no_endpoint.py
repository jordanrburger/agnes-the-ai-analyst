from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0704_search_fp_no_endpoint"
down_revision = "0703_sharepoint_reader_binding"
branch_labels = None
depends_on = None

DROP_ENDPOINT = sa.text(
    "UPDATE artifact_search_sections "
    "SET model_fingerprint = regexp_replace(model_fingerprint, '^([^|]*[|][^|]*)[|].*[|]([^|]*)$', '\\1|\\2') "
    "WHERE model_fingerprint ~ '^[^|]*[|][^|]*[|].*[|][^|]*$'"
)


def upgrade() -> None:
    op.execute(DROP_ENDPOINT)


def downgrade() -> None:
    pass
