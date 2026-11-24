"""Re-apply the personal-purpose filter of ops_llm_user_daily on databases that ran the first 0646

Revision ID: 0649_ops_llm_user_daily_filter
Revises: 0648_ops_llm_account_id
Create Date: 2026-11-24
"""

from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0649_ops_llm_user_daily_filter"
down_revision: str | Sequence[str] | None = "0648_ops_llm_account_id"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _module(revision_id: str) -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision(revision_id).module


def upgrade() -> None:
    definition = _module("0648_ops_llm_account_id")._user_daily()
    op.execute(f"CREATE OR REPLACE VIEW ops_llm_user_daily AS {definition}")


def downgrade() -> None:
    pass
