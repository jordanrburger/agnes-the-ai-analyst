"""SQLAlchemy model for ``data_apps`` (v96) — hosted user web apps registry.

Mirrors the DuckDB DDL (``src/db.py``'s ``_DATA_APPS_CREATE_SQL`` / shared by
fresh-install and ``_v95_to_v96``) and the Alembic migration
``migrations/versions/0043_data_apps_v96.py`` column-for-column — with TWO
Postgres-only exceptions, ``data_identity`` (revision ``0113``),
``data_package_ids`` (revision ``0123``) and ``size`` (revision ``0193``): the
DuckDB app-state ladder is frozen (A3), so these columns exist on this side
alone and every reader defaults their absence to ``'owner'`` / ``[]`` /
the default size class respectively (``src.data_apps.identity.data_identity_of``
/ ``src.data_apps.packages.declared_package_ids_of`` /
``src.data_apps.sizes.resolve``), plus ``files_cache_ttl_s`` (revision
``0336``), which a DuckDB-backed row simply lacks and
``src/data_apps/files.py::serving_headers`` reads as ``0`` (no-cache).
Cross-engine behavior
parity (not just schema) is covered by
``tests/db_pg/test_data_apps_contract.py``; the raw-SQL PG repository lives
at ``src/repositories/data_apps_pg.py``.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class DataApp(Base):
    __tablename__ = "data_apps"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    slug: Mapped[str] = mapped_column(String, unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, server_default=text("''"), nullable=True)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    repo_mode: Mapped[str] = mapped_column(String, server_default=text("'internal'"), nullable=False)
    repo_url: Mapped[str | None] = mapped_column(String, server_default=text("''"), nullable=True)
    repo_branch: Mapped[str | None] = mapped_column(String, server_default=text("'main'"), nullable=True)
    deployed_sha: Mapped[str | None] = mapped_column(String, server_default=text("''"), nullable=True)
    runtime_tag: Mapped[str | None] = mapped_column(String, server_default=text("''"), nullable=True)
    state: Mapped[str] = mapped_column(String, server_default=text("'created'"), nullable=False)
    state_detail: Mapped[str | None] = mapped_column(Text, server_default=text("''"), nullable=True)
    secrets_enc: Mapped[str | None] = mapped_column(Text, server_default=text("''"), nullable=True)
    env: Mapped[str | None] = mapped_column(Text, server_default=text("'{}'"), nullable=True)
    cpu_limit: Mapped[str | None] = mapped_column(String, server_default=text("''"), nullable=True)
    mem_limit: Mapped[str | None] = mapped_column(String, server_default=text("''"), nullable=True)
    idle_timeout_s: Mapped[int | None] = mapped_column(Integer, server_default=text("1800"), nullable=True)
    sleep_mode: Mapped[str | None] = mapped_column(String, server_default=text("'recreate'"), nullable=True)
    service_token_id: Mapped[str | None] = mapped_column(String, server_default=text("''"), nullable=True)
    # v99: draft model — a draft row points back at its production app via
    # parent_app_id, is flagged is_draft so list(include_drafts=False)
    # excludes it, and records the git branch it was built from.
    parent_app_id: Mapped[str | None] = mapped_column(String, server_default=text("''"), nullable=True)
    is_draft: Mapped[bool | None] = mapped_column(Boolean, server_default=text("false"), nullable=True)
    draft_branch: Mapped[str | None] = mapped_column(String, server_default=text("''"), nullable=True)
    # v108: linked (externally-hosted) apps — external_url/source_ref/
    # description_override carry no server default in the migration (mirror that
    # exactly so autogenerate sees no drift); managed is NOT NULL DEFAULT FALSE.
    external_url: Mapped[str | None] = mapped_column(String, nullable=True)
    source_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    managed: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    description_override: Mapped[str | None] = mapped_column(Text, nullable=True)
    # NULL until the app's first (re)deploy / request — no DuckDB default either.
    last_request_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_deploy_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 0113 (PG-only): 'owner' | 'viewer' — whose grants the app reads data
    # with. NOT NULL with a server default so existing rows read 'owner'.
    data_identity: Mapped[str] = mapped_column(String, server_default=text("'owner'"), nullable=False)
    # 0123 (PG-only): declarative list of `data_packages.id` this app is built
    # on — never an enforcement boundary, see module docstring.
    data_package_ids: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    size: Mapped[str | None] = mapped_column(String, nullable=True)
    trashed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trashed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    usage_tracking: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    files_cache_ttl_s: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    criticality: Mapped[int] = mapped_column(Integer, server_default=text("3"), nullable=False)
    stop_paused_after_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    asleep_since: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Neither the DuckDB DDL nor the alembic migration marks these NOT NULL
    # (both rely on the default) — mirror that exactly so autogenerate
    # doesn't see a constraint the applied migration never creates.
    created_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=text("now()"), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, server_default=text("now()"), nullable=True)

    __table_args__ = (
        CheckConstraint("size IS NULL OR size IN ('xsmall', 'small', 'medium', 'large')", name="ck_data_apps_size"),
        CheckConstraint("criticality IN (1, 2, 3)", name="ck_data_apps_criticality"),
        CheckConstraint(
            "stop_paused_after_s IS NULL OR stop_paused_after_s >= 0", name="ck_data_apps_stop_paused_after_s"
        ),
    )


class DataAppUserTag(Base):
    __tablename__ = "data_app_user_tags"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), primary_key=True)
    tag: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_data_app_user_tags_user_tag", "user_id", "tag"),)


class DataAppAgentAccess(Base):
    __tablename__ = "data_app_agent_access"

    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_by: Mapped[str | None] = mapped_column(String, nullable=True)
    manifest_sha: Mapped[str | None] = mapped_column(String, nullable=True)
    allowed_agent_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    append_agent_ids: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


_ALERT_EVENTS_DEFAULT = text("""'["deploy_succeeded","deploy_failed","app_error"]'::jsonb""")


class DataAppAlertSettings(Base):
    __tablename__ = "data_app_alert_settings"

    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), primary_key=True)
    events: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=_ALERT_EVENTS_DEFAULT)
    bell: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    telegram: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class DataAppAlertSlackChannel(Base):
    __tablename__ = "data_app_alert_slack_channels"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False)
    channel_id: Mapped[str] = mapped_column(String, nullable=False)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (UniqueConstraint("app_id", "channel_id", name="uq_data_app_alert_slack_channels_app_channel"),)


class DataAppAlertWebhook(Base):
    __tablename__ = "data_app_alert_webhooks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    signing_key_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    events: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=_ALERT_EVENTS_DEFAULT)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    disabled_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_data_app_alert_webhooks_app", "app_id"),)


class DataAppAlertEvent(Base):
    __tablename__ = "data_app_alert_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False)
    event: Mapped[str] = mapped_column(String, nullable=False)
    dedupe_key: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    reason_key: Mapped[str | None] = mapped_column(String, nullable=True)
    deploy_trigger: Mapped[str | None] = mapped_column(String, nullable=True)
    deployment_id: Mapped[str | None] = mapped_column(String, nullable=True)
    suppressed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_data_app_alert_events_cooldown", "app_id", "event", "reason_key", "created_at"),)


class DataAppAlertDelivery(Base):
    __tablename__ = "data_app_alert_deliveries"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    event_id: Mapped[str] = mapped_column(String, nullable=False)
    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False)
    event: Mapped[str] = mapped_column(String, nullable=False)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    target_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "channel IN ('bell', 'telegram', 'slack', 'webhook')", name="ck_data_app_alert_deliveries_channel"
        ),
        CheckConstraint(
            "status IN ('sent', 'failed', 'skipped', 'suppressed', 'pending')",
            name="ck_data_app_alert_deliveries_status",
        ),
        Index("ix_data_app_alert_deliveries_app", "app_id", "created_at"),
    )


class DataAppScalingDecision(Base):
    __tablename__ = "data_app_scaling_decisions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    mode: Mapped[str] = mapped_column(String, nullable=False)
    criticality: Mapped[int] = mapped_column(Integer, nullable=False)
    classification: Mapped[str] = mapped_column(String, nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    from_size: Mapped[str] = mapped_column(String, nullable=False)
    to_size: Mapped[str | None] = mapped_column(String, nullable=True)
    applied: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    signals: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))

    __table_args__ = (Index("ix_data_app_scaling_decisions_app_created", "app_id", "created_at"),)
