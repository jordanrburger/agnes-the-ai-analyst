"""personal_agent_settings.digest_local_time inherits the instance default; personal agents get standing instructions

Revision ID: 0327_pa_digest_defaults
Revises: 0326_session_failure_issues
Create Date: 2026-10-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0327_pa_digest_defaults"
down_revision: str | Sequence[str] | None = "0326_session_failure_issues"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INSTRUCTIONS = (
    "You are this person's artifact agent. You watch the artifacts they follow and tell them only about "
    "changes that matter to them.\n\n"
    "When they ask to change when their daily digest arrives, their time zone, to pause or resume you, or "
    "whether artifacts are followed automatically, call personal_agent_settings with only the fields to "
    'change. Pass "default" as the digest time or time zone to go back to the instance default. Call it '
    "with no arguments to read the current settings.\n\n"
    "When they ask you to tell them more or less about something, propose a standing rule with "
    "personal_agent_rule_set, quoting their request. A rule takes effect only after they confirm it "
    "themselves on the Your artifact agent page (/me/personal-agent) or with "
    "`agnes personal-agent rules confirm`; tell them so."
)


def upgrade() -> None:
    op.alter_column(
        "personal_agent_settings", "digest_local_time", existing_type=sa.String(), nullable=True, server_default=None
    )
    op.get_bind().execute(
        sa.text(
            "UPDATE agents SET system_prompt = :prompt, updated_at = CURRENT_TIMESTAMP "
            "WHERE id IN (SELECT agent_id FROM personal_agents) "
            "AND (system_prompt IS NULL OR btrim(system_prompt) = '')"
        ),
        {"prompt": _INSTRUCTIONS},
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "UPDATE agents SET system_prompt = NULL "
            "WHERE id IN (SELECT agent_id FROM personal_agents) AND system_prompt = :prompt"
        ),
        {"prompt": _INSTRUCTIONS},
    )
    op.execute("UPDATE personal_agent_settings SET digest_local_time = '08:00' WHERE digest_local_time IS NULL")
    op.alter_column(
        "personal_agent_settings",
        "digest_local_time",
        existing_type=sa.String(),
        nullable=False,
        server_default=sa.text("'08:00'"),
    )
