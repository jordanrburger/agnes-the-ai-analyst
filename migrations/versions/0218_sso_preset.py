"""sso_config presets: an issuer-located OIDC provider next to Entra

Revision ID: 0218_sso_preset
Revises: 0217_admin_queue_notify_state
Create Date: 2026-10-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0218_sso_preset"
down_revision: str | None = "0217_admin_queue_notify_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PROVIDER_TYPES = "provider_type IN ('entra_oidc', 'okta_oidc', 'generic_oidc')"
_LOCATOR = (
    "(provider_type = 'entra_oidc' AND tenant_id IS NOT NULL AND issuer IS NULL) "
    "OR (provider_type <> 'entra_oidc' AND issuer IS NOT NULL AND tenant_id IS NULL)"
)


def upgrade() -> None:
    op.add_column("sso_config", sa.Column("issuer", sa.Text(), nullable=True))
    op.alter_column("sso_config", "tenant_id", existing_type=sa.String(), nullable=True)
    op.drop_constraint("ck_sso_config_provider_type", "sso_config", type_="check")
    op.create_check_constraint("ck_sso_config_provider_type", "sso_config", _PROVIDER_TYPES)
    op.create_check_constraint("ck_sso_config_locator", "sso_config", _LOCATOR)


def downgrade() -> None:
    op.execute("DELETE FROM sso_config WHERE provider_type <> 'entra_oidc'")
    op.drop_constraint("ck_sso_config_locator", "sso_config", type_="check")
    op.drop_constraint("ck_sso_config_provider_type", "sso_config", type_="check")
    op.create_check_constraint("ck_sso_config_provider_type", "sso_config", "provider_type IN ('entra_oidc')")
    op.alter_column("sso_config", "tenant_id", existing_type=sa.String(), nullable=False)
    op.drop_column("sso_config", "issuer")
