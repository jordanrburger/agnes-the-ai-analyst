"""artifacts — watches and watch channels (readers subscribe to changes).

Any user who may READ an artifact can watch it. What happens on a change is
decided by a **channel** the user owns and reuses across every artifact they
watch — so a reader following twenty artifacts has ONE agent (or ONE URL)
that gets ONE digest, not twenty of each.

``artifact_watch_channels`` (per user, at most 20 — enforced by the service):

- ``target_kind = 'url'`` — Agnes POSTs a signed ``artifacts.changed``
  digest to ``url``. The signing key is stored (it has to be, to sign) and shown to the user
  exactly once, like ``agent_webhooks.secret``.
- ``target_kind = 'agent'`` — Agnes runs the user's agent (``agent_id``;
  ``agent_slug`` is only the label shown back, a slug can be renamed) with
  ``instruction`` under the USER's identity, and relays the answer to
  ``deliver_to`` (``agnes`` = session history + an in-app notification,
  ``telegram`` / ``slack`` = the user's linked account).
- ``digest_minutes`` coalesces every change arriving within the window into
  one delivery (0 = deliver each change on its own). ``pending_changes``
  holds the changes of the open window until the delivery job takes them.

``artifact_watches`` is the subscription itself: one artifact, one channel,
which change kinds. One row per (artifact, channel). ``last_status`` /
``last_error`` record a change that was deliberately NOT delivered for this
artifact (the user lost access, the artifact is in the trash).

The same revision renames ``artifact_webhooks.secret_hash`` to
``signing_key``: the value shown once at creation is now the HMAC key itself,
so a receiver verifies with the plain recipe (HMAC-SHA256 of the raw body with
the secret it was shown). Signing with ``sha256(secret)`` — the old contract —
meant the standard recipe could never verify. Pre-release: no compatibility
shim.

Every FK cascades: purging the artifact drops its watches, deleting the
account drops the channels and watches, deleting a channel drops the
watches that used it.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0128_artifact_watches
Revises: 0127_artifact_feedback
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0128_artifact_watches"
down_revision: str | None = "0127_artifact_feedback"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHANNELS = "artifact_watch_channels"
_WATCHES = "artifact_watches"


def _columns(bind, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if "artifact_webhooks" in existing and "secret_hash" in _columns(bind, "artifact_webhooks"):
        op.alter_column("artifact_webhooks", "secret_hash", new_column_name="signing_key")
    if _CHANNELS not in existing:
        op.create_table(
            _CHANNELS,
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("name", sa.String(), nullable=False),
            sa.Column("target_kind", sa.String(), nullable=False),
            sa.Column("url", sa.Text(), nullable=True),
            sa.Column("signing_key", sa.Text(), nullable=True),
            sa.Column("agent_id", sa.String(), nullable=True),
            sa.Column("agent_slug", sa.String(), nullable=True),
            sa.Column("instruction", sa.Text(), nullable=True),
            sa.Column("deliver_to", sa.String(), nullable=False, server_default=sa.text("'agnes'")),
            sa.Column("digest_minutes", sa.Integer(), nullable=False, server_default=sa.text("15")),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("failure_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("last_delivery_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_status", sa.String(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("pending_changes", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
            ),
            sa.CheckConstraint("target_kind IN ('url', 'agent')", name="ck_artifact_watch_channels_kind"),
            sa.CheckConstraint(
                "(target_kind = 'url' AND url IS NOT NULL AND signing_key IS NOT NULL) OR "
                "(target_kind = 'agent' AND agent_id IS NOT NULL AND agent_slug IS NOT NULL "
                "AND instruction IS NOT NULL)",
                name="ck_artifact_watch_channels_target",
            ),
            sa.CheckConstraint(
                "deliver_to IN ('agnes', 'telegram', 'slack')", name="ck_artifact_watch_channels_deliver_to"
            ),
            sa.CheckConstraint(
                "digest_minutes >= 0 AND digest_minutes <= 1440", name="ck_artifact_watch_channels_digest"
            ),
            sa.UniqueConstraint("user_id", "name", name="uq_artifact_watch_channels_name"),
        )
        op.create_index("ix_artifact_watch_channels_user", _CHANNELS, ["user_id"])
    if _WATCHES not in existing:
        op.create_table(
            _WATCHES,
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "publication_id", sa.String(), sa.ForeignKey("publications.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("channel_id", sa.String(), sa.ForeignKey(f"{_CHANNELS}.id", ondelete="CASCADE"), nullable=False),
            sa.Column("events", JSONB(), nullable=False),
            sa.Column("last_status", sa.String(), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.Column("last_event_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
            ),
            sa.UniqueConstraint("publication_id", "channel_id", name="uq_artifact_watches_pub_channel"),
        )
        # The two read shapes: "the watches on this artifact" (the change
        # fan-out) and "everything this user watches" (their own list).
        op.create_index("ix_artifact_watches_pub", _WATCHES, ["publication_id"])
        op.create_index("ix_artifact_watches_user", _WATCHES, ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    if _WATCHES in existing:
        op.drop_index("ix_artifact_watches_user", table_name=_WATCHES)
        op.drop_index("ix_artifact_watches_pub", table_name=_WATCHES)
        op.drop_table(_WATCHES)
    if _CHANNELS in existing:
        op.drop_index("ix_artifact_watch_channels_user", table_name=_CHANNELS)
        op.drop_table(_CHANNELS)
    if "artifact_webhooks" in existing and "signing_key" in _columns(bind, "artifact_webhooks"):
        op.alter_column("artifact_webhooks", "signing_key", new_column_name="secret_hash")
