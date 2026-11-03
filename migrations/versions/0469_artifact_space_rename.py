from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0469_artifact_space_rename"
down_revision = "0468_artifact_import_state_guard"
branch_labels = None
depends_on = None

_RENAMES = (
    ("TABLE", "artifact_collections", "artifact_spaces"),
    ("TABLE", "artifact_collection_members", "artifact_space_members"),
    ("COLUMN", "artifact_space_members.collection_artifact_id", "space_artifact_id"),
    ("INDEX", "artifact_collections_pkey", "artifact_spaces_pkey"),
    ("INDEX", "artifact_collection_members_pkey", "artifact_space_members_pkey"),
    ("INDEX", "ix_artifact_collection_members_member", "ix_artifact_space_members_member"),
    ("CONSTRAINT", "artifact_spaces.ck_artifact_collections_home_mode", "ck_artifact_spaces_home_mode"),
    ("CONSTRAINT", "artifact_spaces.ck_artifact_collections_index_layout", "ck_artifact_spaces_index_layout"),
    ("CONSTRAINT", "artifact_spaces.ck_artifact_collections_revision", "ck_artifact_spaces_revision"),
    ("CONSTRAINT", "artifact_spaces.artifact_collections_artifact_id_fkey", "artifact_spaces_artifact_id_fkey"),
    ("CONSTRAINT", "artifact_spaces.artifact_collections_created_by_fkey", "artifact_spaces_created_by_fkey"),
    ("CONSTRAINT", "artifact_space_members.ck_artifact_collection_members_self", "ck_artifact_space_members_self"),
    (
        "CONSTRAINT",
        "artifact_space_members.ck_artifact_collection_members_position",
        "ck_artifact_space_members_position",
    ),
    (
        "CONSTRAINT",
        "artifact_space_members.artifact_collection_members_collection_artifact_id_fkey",
        "artifact_space_members_space_artifact_id_fkey",
    ),
    (
        "CONSTRAINT",
        "artifact_space_members.artifact_collection_members_member_artifact_id_fkey",
        "artifact_space_members_member_artifact_id_fkey",
    ),
    (
        "CONSTRAINT",
        "artifact_space_members.artifact_collection_members_created_by_fkey",
        "artifact_space_members_created_by_fkey",
    ),
)


def _statement(kind: str, old: str, new: str) -> str:
    if kind == "TABLE":
        return f"ALTER TABLE {old} RENAME TO {new}"
    if kind == "INDEX":
        return f"ALTER INDEX {old} RENAME TO {new}"
    table, name = old.split(".")
    if kind == "COLUMN":
        return f"ALTER TABLE {table} RENAME COLUMN {name} TO {new}"
    return f"ALTER TABLE {table} RENAME CONSTRAINT {name} TO {new}"


def _reverse(kind: str, old: str, new: str) -> tuple[str, str, str]:
    if kind == "TABLE" or kind == "INDEX":
        return kind, new, old
    table, name = old.split(".")
    return kind, f"{table}.{new}", name


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("artifact_collections"):
        return
    for kind, old, new in _RENAMES:
        op.execute(_statement(kind, old, new))


def downgrade() -> None:
    if not _has_table("artifact_spaces"):
        return
    for kind, old, new in reversed(_RENAMES):
        op.execute(_statement(*_reverse(kind, old, new)))
