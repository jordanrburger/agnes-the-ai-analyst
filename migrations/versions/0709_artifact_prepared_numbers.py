"""artifact_prepared_consents and artifact_prepared_results: a reader's consent to keep and prepare their own numbers of a per-reader report, and those numbers, encrypted

Revision ID: 0709_artifact_prepared_numbers
Revises: 0707_chat_message_copied_from, 0708_drop_data_app_signals
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0709_artifact_prepared_numbers"
down_revision: str | Sequence[str] | None = ("0707_chat_message_copied_from", "0708_drop_data_app_signals")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATES = (
    "active",
    "paused_signin",
    "paused_failures",
    "paused_budget",
    "paused_capacity",
    "paused_inactive",
    "needs_reconsent",
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("CREATE SEQUENCE IF NOT EXISTS artifact_prepared_consent_generation_seq")
    op.create_table(
        "artifact_prepared_consents",
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("computation_digest", sa.Text(), nullable=False),
        sa.Column("data_mode", sa.Text(), nullable=False),
        sa.Column("credential_identity", sa.Text(), nullable=True),
        sa.Column("source_ids", sa.Text(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("state", sa.Text(), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("last_call_count", sa.Integer(), nullable=True),
        sa.Column("last_open_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_prepared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("planned_on", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("artifact_id", "user_id", name="pk_artifact_prepared_consents"),
        sa.CheckConstraint(
            "state IN (" + ", ".join(f"'{state}'" for state in _STATES) + ")",
            name="ck_artifact_prepared_consents_state",
        ),
        sa.CheckConstraint("generation >= 1", name="ck_artifact_prepared_consents_generation"),
        if_not_exists=True,
    )
    op.create_index("ix_artifact_prepared_consents_user", "artifact_prepared_consents", ["user_id"], if_not_exists=True)
    op.create_table(
        "artifact_prepared_results",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("consent_generation", sa.Integer(), nullable=False),
        sa.Column("binding_digest", sa.Text(), nullable=False),
        sa.Column("wrapped_key", sa.LargeBinary(), nullable=False),
        sa.Column("key_version", sa.Integer(), nullable=False),
        sa.Column("nonce", sa.LargeBinary(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("artifact_id", "user_id", name="pk_artifact_prepared_results"),
        sa.ForeignKeyConstraint(
            ["artifact_id", "user_id"],
            ["artifact_prepared_consents.artifact_id", "artifact_prepared_consents.user_id"],
            ondelete="CASCADE",
            name="fk_artifact_prepared_results_consent",
        ),
        sa.CheckConstraint("expires_at > computed_at", name="ck_artifact_prepared_results_expiry"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_artifact_prepared_results_expires", "artifact_prepared_results", ["expires_at"], if_not_exists=True
    )


def downgrade() -> None:
    op.drop_index("ix_artifact_prepared_results_expires", table_name="artifact_prepared_results")
    op.drop_table("artifact_prepared_results")
    op.drop_index("ix_artifact_prepared_consents_user", table_name="artifact_prepared_consents")
    op.drop_table("artifact_prepared_consents")
    op.execute("DROP SEQUENCE artifact_prepared_consent_generation_seq")
