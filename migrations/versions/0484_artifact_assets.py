from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0484_artifact_assets"
down_revision: str | None = "0483_artifact_revision_outlines"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE artifact_asset_generation_seq")
    op.execute(
        """
        CREATE TABLE artifact_assets (
            artifact_id text NOT NULL,
            sha256 text NOT NULL,
            generation bigint NOT NULL,
            size bigint NOT NULL,
            media_type text NOT NULL,
            media_class text NOT NULL,
            state text NOT NULL DEFAULT 'pending',
            object_key text NOT NULL,
            filename text,
            created_by text,
            created_at timestamptz NOT NULL DEFAULT now(),
            unused_since timestamptz,
            uploaded_at timestamptz,
            upload_expires_at timestamptz,
            PRIMARY KEY (artifact_id, sha256),
            CONSTRAINT fk_artifact_assets_artifact FOREIGN KEY (artifact_id)
                REFERENCES artifacts (id) ON DELETE CASCADE,
            CONSTRAINT ck_artifact_assets_sha256 CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_artifact_assets_generation CHECK (generation >= 1),
            CONSTRAINT ck_artifact_assets_size CHECK (size >= 0),
            CONSTRAINT ck_artifact_assets_class CHECK (media_class IN ('image', 'video', 'audio', 'file')),
            CONSTRAINT ck_artifact_assets_state CHECK (state IN ('pending', 'ready', 'deleting')),
            CONSTRAINT uq_artifact_assets_object_key UNIQUE (object_key)
        )
        """
    )
    op.execute("CREATE INDEX ix_artifact_assets_state ON artifact_assets (state, unused_since)")
    op.execute(
        """
        CREATE TABLE artifact_asset_refs (
            artifact_id text NOT NULL,
            sha256 text NOT NULL,
            holder_kind text NOT NULL,
            holder_id text NOT NULL,
            revision integer NOT NULL DEFAULT 0,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (artifact_id, sha256, holder_kind, holder_id, revision),
            CONSTRAINT fk_artifact_asset_refs_asset FOREIGN KEY (artifact_id, sha256)
                REFERENCES artifact_assets (artifact_id, sha256) ON DELETE CASCADE,
            CONSTRAINT ck_artifact_asset_refs_holder CHECK (holder_kind IN ('revision', 'working_copy'))
        )
        """
    )
    op.execute(
        """
        CREATE TABLE artifact_asset_leases (
            artifact_id text NOT NULL,
            sha256 text NOT NULL,
            holder text NOT NULL,
            expires_at timestamptz NOT NULL,
            PRIMARY KEY (artifact_id, sha256, holder),
            CONSTRAINT fk_artifact_asset_leases_asset FOREIGN KEY (artifact_id, sha256)
                REFERENCES artifact_assets (artifact_id, sha256) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_artifact_asset_leases_expires ON artifact_asset_leases (expires_at)")


def downgrade() -> None:
    count = op.get_bind().exec_driver_sql("SELECT count(*) FROM artifact_assets").scalar()
    if count:
        raise RuntimeError(
            f"refusing to drop artifact_assets: {count} stored assets would be orphaned in the object store; "
            "delete the artifacts that carry them first"
        )
    op.execute("DROP TABLE artifact_asset_leases")
    op.execute("DROP TABLE artifact_asset_refs")
    op.execute("DROP TABLE artifact_assets")
    op.execute("DROP SEQUENCE artifact_asset_generation_seq")
