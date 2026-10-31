import sqlalchemy as sa
from alembic import op

revision = "0452_artifact_collection_reader"
down_revision = "0451_standing_capture_telemetry"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "artifact_collections", sa.Column("home_mode", sa.String(), nullable=False, server_default="authored")
    )
    op.add_column(
        "artifact_collections", sa.Column("index_layout", sa.String(), nullable=False, server_default="cards")
    )
    op.add_column("artifact_collections", sa.Column("revision", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("artifact_collection_members", sa.Column("group_label", sa.String(200), nullable=True))
    op.create_check_constraint(
        "ck_artifact_collections_home_mode", "artifact_collections", "home_mode IN ('authored', 'index')"
    )
    op.create_check_constraint(
        "ck_artifact_collections_index_layout", "artifact_collections", "index_layout IN ('cards', 'list')"
    )
    op.create_check_constraint("ck_artifact_collections_revision", "artifact_collections", "revision >= 0")


def downgrade() -> None:
    op.drop_constraint("ck_artifact_collections_revision", "artifact_collections", type_="check")
    op.drop_constraint("ck_artifact_collections_index_layout", "artifact_collections", type_="check")
    op.drop_constraint("ck_artifact_collections_home_mode", "artifact_collections", type_="check")
    op.drop_column("artifact_collection_members", "group_label")
    op.drop_column("artifact_collections", "revision")
    op.drop_column("artifact_collections", "index_layout")
    op.drop_column("artifact_collections", "home_mode")
