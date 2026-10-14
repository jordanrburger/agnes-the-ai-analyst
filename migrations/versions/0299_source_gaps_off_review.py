"""source gaps leave the Review queue: open gap-only memory proposals move to the source_gap kind,
and gap evidence stops counting toward an open memory proposal's support

Revision ID: 0299_source_gaps_off_review
Revises: 0298_attachment_fetch_faults
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0299_source_gaps_off_review"
down_revision: str | Sequence[str] | None = "0298_attachment_fetch_faults"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_MOVE = sa.text(
    "UPDATE improvement_proposals p "
    "SET target_kind = 'source_gap', "
    "status = CASE WHEN p.status IN ('drafted', 'evaluating') THEN 'unverified' ELSE p.status END, "
    "updated_at = now() "
    "WHERE p.target_kind = 'memory' "
    "AND p.status IN ('drafted', 'evaluating', 'unverified', 'verified', 'rejected') "
    "AND p.created_by = 'improvement-agent' "
    "AND EXISTS (SELECT 1 FROM improvement_proposal_evidence e WHERE e.proposal_id = p.id "
    "AND e.withdrawn_at IS NULL AND e.evidence_kind = 'signal' AND e.signal_kind = 'source_gap') "
    "AND NOT EXISTS (SELECT 1 FROM improvement_proposal_evidence e WHERE e.proposal_id = p.id "
    "AND e.withdrawn_at IS NULL AND e.evidence_kind NOT IN ('withdrawal', 'recheck') "
    "AND (e.evidence_kind <> 'signal' OR e.signal_kind IS DISTINCT FROM 'source_gap'))"
)
_RESUPPORT = sa.text(
    "UPDATE improvement_proposals p "
    "SET support_distinct_users = (SELECT count(DISTINCT e.user_id) FROM improvement_proposal_evidence e "
    "WHERE e.proposal_id = p.id AND e.user_id IS NOT NULL AND e.confirmed_by_user IS NOT false "
    "AND e.withdrawn_at IS NULL AND e.evidence_kind NOT IN ('withdrawal', 'recheck') "
    "AND e.signal_kind IS DISTINCT FROM 'source_gap'), updated_at = now() "
    "WHERE p.target_kind = 'memory' "
    "AND p.status IN ('drafted', 'evaluating', 'unverified', 'verified') "
    "AND EXISTS (SELECT 1 FROM improvement_proposal_evidence e WHERE e.proposal_id = p.id "
    "AND e.signal_kind = 'source_gap')"
)
_RESUPPORT_WITH_GAPS = sa.text(
    "UPDATE improvement_proposals p "
    "SET support_distinct_users = (SELECT count(DISTINCT e.user_id) FROM improvement_proposal_evidence e "
    "WHERE e.proposal_id = p.id AND e.user_id IS NOT NULL AND e.confirmed_by_user IS NOT false "
    "AND e.withdrawn_at IS NULL AND e.evidence_kind NOT IN ('withdrawal', 'recheck')), updated_at = now() "
    "WHERE EXISTS (SELECT 1 FROM improvement_proposal_evidence e WHERE e.proposal_id = p.id "
    "AND e.signal_kind = 'source_gap')"
)
_RESTORE = sa.text(
    "UPDATE improvement_proposals SET target_kind = 'memory', updated_at = now() WHERE target_kind = 'source_gap'"
)


def upgrade() -> None:
    op.execute(_MOVE)
    op.execute(_RESUPPORT)


def downgrade() -> None:
    op.execute(_RESTORE)
    op.execute(_RESUPPORT_WITH_GAPS)
