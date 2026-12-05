from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class KnowledgeImport(Base):
    __tablename__ = "knowledge_imports"

    id: Mapped[str] = mapped_column(PG_UUID(as_uuid=False), primary_key=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str | None] = mapped_column(Text, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    cloud_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    site_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    auth_kind: Mapped[str | None] = mapped_column(Text, nullable=True)
    access_token_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    refresh_token_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    token_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    connected_account: Mapped[str | None] = mapped_column(Text, nullable=True)
    account_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    scopes: Mapped[str | None] = mapped_column(Text, nullable=True)
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("source IN ('confluence')", name="ck_knowledge_imports_source"),
        CheckConstraint(
            "state IN ('connecting', 'connected', 'inventory_queued', 'inventory_running', "
            "'needs_reconnect', 'inventory_done', 'inventory_failed', 'closed')",
            name="ck_knowledge_imports_state",
        ),
        CheckConstraint("auth_kind IS NULL OR auth_kind IN ('oauth', 'token')", name="ck_knowledge_imports_auth_kind"),
        CheckConstraint(
            "state <> 'closed' OR (access_token_enc IS NULL AND refresh_token_enc IS NULL AND closed_at IS NOT NULL)",
            name="ck_knowledge_imports_closed_tokens",
        ),
        Index("ux_knowledge_imports_open", "source", unique=True, postgresql_where=text("state <> 'closed'")),
        Index("ix_knowledge_imports_closed", "closed_at", postgresql_where=text("state = 'closed'")),
    )


class KnowledgeImportFlow(Base):
    __tablename__ = "knowledge_import_flows"

    nonce: Mapped[str] = mapped_column(Text, primary_key=True)
    import_id: Mapped[str] = mapped_column(
        PG_UUID(as_uuid=False), ForeignKey("knowledge_imports.id", ondelete="CASCADE"), nullable=False
    )
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    session_hash: Mapped[str] = mapped_column(Text, nullable=False)
    client_id: Mapped[str] = mapped_column(Text, nullable=False)
    redirect_uri: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_knowledge_import_flows_import", "import_id"),)


class KnowledgeImportItem(Base):
    __tablename__ = "knowledge_import_items"

    import_id: Mapped[str] = mapped_column(
        PG_UUID(as_uuid=False), ForeignKey("knowledge_imports.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    source_id: Mapped[str] = mapped_column(Text, primary_key=True)
    parent_source_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    space_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at_source: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at_source: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    author: Mapped[str | None] = mapped_column(Text, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        Index("ix_knowledge_import_items_space", "import_id", "kind", "space_id"),
        Index("ix_knowledge_import_items_parent", "import_id", "kind", "parent_source_id"),
    )


class KnowledgeImportRun(Base):
    __tablename__ = "knowledge_import_runs"

    id: Mapped[str] = mapped_column(PG_UUID(as_uuid=False), primary_key=True)
    import_id: Mapped[str] = mapped_column(
        PG_UUID(as_uuid=False), ForeignKey("knowledge_imports.id", ondelete="CASCADE"), nullable=False
    )
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    user_id: Mapped[str] = mapped_column(Text, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    space_id: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    phase: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'planning'"))
    mode: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'import'"))
    plan_digest: Mapped[str | None] = mapped_column(Text, nullable=True)
    bound_plan_id: Mapped[str | None] = mapped_column(PG_UUID(as_uuid=False), nullable=True)
    verified_import_run_id: Mapped[str | None] = mapped_column(PG_UUID(as_uuid=False), nullable=True)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    plan: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    progress: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'running', 'done', 'failed', 'cancelled')", name="ck_knowledge_import_runs_state"
        ),
        CheckConstraint("phase IN ('planning', 'importing', 'reconcile', 'verifying')", name="ck_knowledge_import_runs_phase"),
        CheckConstraint("mode IN ('import', 'preview', 'verify')", name="ck_knowledge_import_runs_mode"),
        Index(
            "ux_knowledge_import_runs_active",
            "import_id",
            unique=True,
            postgresql_where=text("state IN ('queued', 'running')"),
        ),
        Index("ix_knowledge_import_runs_import", "import_id", text("created_at DESC")),
    )


class KnowledgeImportArtifact(Base):
    __tablename__ = "knowledge_import_artifacts"

    id: Mapped[str] = mapped_column(PG_UUID(as_uuid=False), primary_key=True)
    import_id: Mapped[str] = mapped_column(
        PG_UUID(as_uuid=False), ForeignKey("knowledge_imports.id", ondelete="CASCADE"), nullable=False
    )
    run_id: Mapped[str] = mapped_column(
        PG_UUID(as_uuid=False), ForeignKey("knowledge_import_runs.id", ondelete="CASCADE"), nullable=False
    )
    cloud_id: Mapped[str] = mapped_column(Text, nullable=False)
    space_id: Mapped[str] = mapped_column(Text, nullable=False)
    root_page_id: Mapped[str] = mapped_column(Text, nullable=False)
    part: Mapped[int] = mapped_column(Integer, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    export_id: Mapped[str] = mapped_column(Text, nullable=False)
    members: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    state: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'planned'"))
    artifact_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    bundle_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    report: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    role: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'artifact'"))
    parent_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    position: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    synthetic: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    fallback: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    curation: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    reconciled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        CheckConstraint(
            "state IN ('planned', 'accepting', 'accepted', 'done', 'failed')",
            name="ck_knowledge_import_artifacts_state",
        ),
        CheckConstraint("role IN ('artifact', 'space')", name="ck_knowledge_import_artifacts_role"),
        UniqueConstraint("import_id", "root_page_id", "part", name="ux_knowledge_import_artifacts_root"),
        Index("ix_knowledge_import_artifacts_run", "run_id", "ordinal"),
    )


class KnowledgeImportPage(Base):
    __tablename__ = "knowledge_import_pages"

    cloud_id: Mapped[str] = mapped_column(Text, primary_key=True)
    source_page_id: Mapped[str] = mapped_column(Text, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(Text, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    page_id: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    import_id: Mapped[str] = mapped_column(PG_UUID(as_uuid=False), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (Index("ix_knowledge_import_pages_artifact", "artifact_id"),)
