from __future__ import annotations

from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import url_string

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]

_PREV = "0665_table_profile_owner"
_THIS = "0667_facet_embeddings_per_model"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_a_vector_without_a_model_keeps_its_row_under_the_empty_model_and_a_second_model_can_sit_beside_it(pg_engine):
    from alembic import command

    cfg = _cfg(url_string(pg_engine))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            sa.text(
                "INSERT INTO session_facet_embeddings (source, thread_id, text_sha256, embedding_version, "
                "embedding_model, embedding, embedded_at) "
                "VALUES ('chat', 't1', 'abc', 1, NULL, ARRAY[0.1]::real[], now())"
            )
        )

    command.upgrade(cfg, _THIS)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            sa.text(
                "INSERT INTO session_facet_embeddings (source, thread_id, text_sha256, embedding_version, "
                "embedding_model, embedding, embedded_at) "
                "VALUES ('chat', 't1', 'abc', 1, 'BAAI/bge-m3', ARRAY[0.2]::real[], now())"
            )
        )
        models = sorted(
            r[0]
            for r in conn.execute(
                sa.text("SELECT embedding_model FROM session_facet_embeddings WHERE thread_id = 't1'")
            )
        )
    assert models == ["", "BAAI/bge-m3"]
