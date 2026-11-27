from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0681_search_fp_no_endpoint"
down_revision = "0680_workflow_run_history"
branch_labels = None
depends_on = None

DROP_ENDPOINT = sa.text(
    "UPDATE artifact_search_sections "
    "SET model_fingerprint = regexp_replace(model_fingerprint, "
    "'^([^|]*[|][^|]*)[|](builtin|https?://[^|]*)[|](.*)$', '\\1|\\3') "
    "WHERE model_fingerprint ~ '^[^|]*[|][^|]*[|](builtin|https?://[^|]*)[|]'"
)

RESTORE_BUILTIN = sa.text(
    "UPDATE artifact_search_sections "
    "SET model_fingerprint = regexp_replace(model_fingerprint, '^([^|]*[|][^|]*)[|](.*)$', '\\1|builtin|\\2') "
    "WHERE model_fingerprint ~ '^[^|]*[|][^|]*[|]'"
)


def upgrade() -> None:
    op.execute(DROP_ENDPOINT)


def downgrade() -> None:
    op.execute(RESTORE_BUILTIN)
