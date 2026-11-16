from __future__ import annotations

import pytest
import sqlalchemy as sa

from src.db_pg import create_pg_engine

CHUNK_TEXT = "confidential chunk text"


def test_a_failed_statement_does_not_carry_its_parameters_in_the_error_text(pg_engine):
    engine = create_pg_engine(pg_engine.url)
    try:
        with pytest.raises(sa.exc.DBAPIError) as caught, engine.begin() as conn:
            conn.execute(sa.text("INSERT INTO table_that_does_not_exist (body) VALUES (:body)"), {"body": CHUNK_TEXT})
    finally:
        engine.dispose()
    assert CHUNK_TEXT not in str(caught.value)
    assert "table_that_does_not_exist" in str(caught.value)
