"""Drop the legacy corporate memory tables

Revision ID: 0257_drop_knowledge_items
Revises: 0256_semantic_annotations
Create Date: 2026-10-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0257_drop_knowledge_items"
down_revision: str | Sequence[str] | None = "0256_semantic_annotations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DROP_ORDER = (
    "knowledge_item_follow_ups",
    "knowledge_item_domains",
    "knowledge_item_user_dismissed",
    "knowledge_votes",
    "verification_evidence",
    "knowledge_item_relations",
    "knowledge_contradictions",
    "knowledge_items",
)

_LEGACY_DDL = (
    """CREATE TABLE knowledge_items (
    id character varying NOT NULL,
    title character varying NOT NULL,
    content text,
    category character varying,
    tags jsonb,
    status character varying DEFAULT 'pending'::character varying NOT NULL,
    contributors jsonb,
    source_user character varying,
    audience character varying,
    confidence double precision,
    domain character varying,
    entities jsonb,
    source_type character varying DEFAULT 'claude_local_md'::character varying NOT NULL,
    source_ref character varying,
    valid_from timestamp with time zone,
    valid_until timestamp with time zone,
    supersedes character varying,
    sensitivity character varying DEFAULT 'internal'::character varying NOT NULL,
    is_personal boolean DEFAULT false NOT NULL,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone,
    is_required boolean
)""",
    """CREATE TABLE knowledge_contradictions (
    id character varying NOT NULL,
    item_a_id character varying NOT NULL,
    item_b_id character varying NOT NULL,
    explanation text,
    severity character varying,
    suggested_resolution text,
    resolved boolean DEFAULT false NOT NULL,
    resolved_by character varying,
    resolved_at timestamp with time zone,
    resolution character varying,
    detected_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
)""",
    """CREATE TABLE knowledge_item_relations (
    item_a_id character varying NOT NULL,
    item_b_id character varying NOT NULL,
    relation_type character varying NOT NULL,
    score double precision,
    resolved boolean DEFAULT false NOT NULL,
    resolved_by character varying,
    resolved_at timestamp with time zone,
    resolution character varying,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
)""",
    """CREATE TABLE verification_evidence (
    id character varying NOT NULL,
    item_id character varying NOT NULL,
    source_user character varying,
    source_ref character varying,
    detection_type character varying,
    user_quote text,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
)""",
    """CREATE TABLE knowledge_votes (
    item_id character varying NOT NULL,
    user_id character varying NOT NULL,
    vote integer,
    voted_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
)""",
    """CREATE TABLE knowledge_item_user_dismissed (
    user_id character varying NOT NULL,
    item_id character varying NOT NULL,
    dismissed_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
)""",
    """CREATE TABLE knowledge_item_domains (
    item_id character varying NOT NULL,
    domain_id character varying NOT NULL,
    added_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    added_by character varying
)""",
    """CREATE TABLE knowledge_item_follow_ups (
    id character varying NOT NULL,
    item_id character varying NOT NULL,
    "position" integer NOT NULL,
    text text NOT NULL,
    applies_to jsonb DEFAULT '[]'::jsonb NOT NULL,
    source character varying DEFAULT 'authored'::character varying NOT NULL,
    evidence jsonb,
    created_by character varying,
    created_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL,
    updated_at timestamp with time zone DEFAULT CURRENT_TIMESTAMP NOT NULL
)""",
    """ALTER TABLE ONLY knowledge_contradictions
    ADD CONSTRAINT knowledge_contradictions_pkey PRIMARY KEY (id)""",
    """ALTER TABLE ONLY knowledge_item_domains
    ADD CONSTRAINT knowledge_item_domains_pkey PRIMARY KEY (item_id, domain_id)""",
    """ALTER TABLE ONLY knowledge_item_follow_ups
    ADD CONSTRAINT knowledge_item_follow_ups_pkey PRIMARY KEY (id)""",
    """ALTER TABLE ONLY knowledge_item_relations
    ADD CONSTRAINT knowledge_item_relations_pkey PRIMARY KEY (item_a_id, item_b_id, relation_type)""",
    """ALTER TABLE ONLY knowledge_item_user_dismissed
    ADD CONSTRAINT knowledge_item_user_dismissed_pkey PRIMARY KEY (user_id, item_id)""",
    """ALTER TABLE ONLY knowledge_items
    ADD CONSTRAINT knowledge_items_pkey PRIMARY KEY (id)""",
    """ALTER TABLE ONLY knowledge_votes
    ADD CONSTRAINT knowledge_votes_pkey PRIMARY KEY (item_id, user_id)""",
    """ALTER TABLE ONLY knowledge_item_follow_ups
    ADD CONSTRAINT uq_knowledge_item_follow_ups_item_position UNIQUE (item_id, "position")""",
    """ALTER TABLE ONLY verification_evidence
    ADD CONSTRAINT verification_evidence_pkey PRIMARY KEY (id)""",
    """CREATE INDEX idx_knowledge_item_domains_domain ON knowledge_item_domains USING btree (domain_id)""",
    """CREATE INDEX idx_knowledge_item_follow_ups_item ON knowledge_item_follow_ups USING btree (item_id)""",
    """CREATE INDEX idx_knowledge_item_relations_resolved ON knowledge_item_relations USING btree (resolved)""",
    """CREATE INDEX idx_knowledge_item_user_dismissed_user ON knowledge_item_user_dismissed USING btree (user_id)""",
    """CREATE INDEX idx_knowledge_items_category ON knowledge_items USING btree (category)""",
    """CREATE INDEX idx_knowledge_items_domain ON knowledge_items USING btree (domain)""",
    """CREATE INDEX idx_knowledge_items_source_user ON knowledge_items USING btree (source_user)""",
    """CREATE INDEX idx_knowledge_items_status ON knowledge_items USING btree (status)""",
    """CREATE INDEX idx_verification_evidence_item ON verification_evidence USING btree (item_id)""",
    """CREATE INDEX ix_knowledge_item_follow_ups_applies_to ON knowledge_item_follow_ups USING gin (applies_to)""",
    """ALTER TABLE ONLY knowledge_item_domains
    ADD CONSTRAINT knowledge_item_domains_domain_id_fkey FOREIGN KEY (domain_id) REFERENCES memory_domains(id) ON DELETE CASCADE""",
    """ALTER TABLE ONLY knowledge_item_follow_ups
    ADD CONSTRAINT knowledge_item_follow_ups_item_id_fkey FOREIGN KEY (item_id) REFERENCES knowledge_items(id) ON DELETE CASCADE""",
)


def upgrade() -> None:
    op.drop_constraint("fk_resource_grants_memory_item", "resource_grants", type_="foreignkey")
    for table in _DROP_ORDER:
        op.drop_table(table, if_exists=True)
    op.execute(sa.text("DELETE FROM resource_grants WHERE resource_type = 'memory_item'"))
    op.create_foreign_key(
        "fk_resource_grants_memory_item",
        "resource_grants",
        "memory_items",
        ["resource_id_memory_item"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_resource_grants_memory_item", "resource_grants", type_="foreignkey")
    op.execute(sa.text("DELETE FROM resource_grants WHERE resource_type = 'memory_item'"))
    for statement in _LEGACY_DDL:
        op.execute(sa.text(statement))
    op.create_foreign_key(
        "fk_resource_grants_memory_item",
        "resource_grants",
        "knowledge_items",
        ["resource_id_memory_item"],
        ["id"],
        ondelete="CASCADE",
    )
