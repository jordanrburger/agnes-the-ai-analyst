"""``data_app_tables`` — declarations for app-owned tables, on Postgres.

PG-side by necessity, not by preference: ``data_app_tables`` is a
Postgres-only table (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"), so Postgres is the only backend any of this can run on at all.
There is no DuckDB sibling to parametrize against, which is why this file
follows ``tests/db_pg/test_semantic_health_mutes_pg.py``'s PG-only shape
rather than the cross-engine contract shape.

This is Task A of the app-owned-tables build (persistence only): the data
plane that writes the actual parquet parts and the REST/CLI/MCP surface that
fronts this repository land in later tasks. Every test here exercises
:class:`src.repositories.data_app_tables_pg.DataAppTablesPgRepository`
directly.
"""

from __future__ import annotations

from datetime import UTC
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.data_app_tables_pg import DataAppTablesPgRepository

    return DataAppTablesPgRepository(pg_engine)


def _declare(repo, **overrides):
    body = {
        "app_id": "app_aaaaaaaaaaaa",
        "app_slug": "survey-app",
        "table_name": "answers",
        "view_name": "app_survey_app_answers",
        "source_name": "data_app_app_aaaaaaaaaaaa",
        "columns": [{"name": "q1", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}],
        "primary_key": ["q1"],
        "description": "Survey answers",
        "declared_via": "api",
        "created_by": "owner@test.com",
    }
    body.update(overrides)
    return repo.create(**body)


class TestCreateAndRead:
    def test_create_returns_the_stored_row(self, repo):
        row = _declare(repo)
        assert row["id"].startswith("dat_")
        assert row["app_id"] == "app_aaaaaaaaaaaa"
        assert row["app_slug"] == "survey-app"
        assert row["table_name"] == "answers"
        assert row["view_name"] == "app_survey_app_answers"
        assert row["source_name"] == "data_app_app_aaaaaaaaaaaa"
        # JSONB decoded to Python lists, not raw JSON strings.
        assert row["columns"] == [{"name": "q1", "type": "VARCHAR"}, {"name": "score", "type": "INTEGER"}]
        assert row["primary_key"] == ["q1"]
        assert row["description"] == "Survey answers"
        assert row["declared_via"] == "api"
        assert row["created_by"] == "owner@test.com"
        # Fresh stats.
        assert row["row_count"] == 0
        assert row["size_bytes"] == 0
        assert row["part_count"] == 0
        assert row["last_append_at"] is None
        assert row["last_compacted_at"] is None
        # Timestamps present and tz-aware.
        assert row["created_at"] is not None
        assert row["created_at"].tzinfo is not None
        assert row["updated_at"] is not None
        assert row["updated_at"].tzinfo is not None

    def test_primary_key_may_be_none(self, repo):
        row = _declare(repo, primary_key=None, table_name="no_pk")
        assert row["primary_key"] is None

    def test_get_returns_the_row_by_id(self, repo):
        created = _declare(repo)
        found = repo.get(created["id"])
        assert found is not None
        assert found["id"] == created["id"]

    def test_get_of_an_unknown_id_is_none(self, repo):
        assert repo.get("dat_nope") is None

    def test_get_by_app_table(self, repo):
        created = _declare(repo)
        found = repo.get_by_app_table("app_aaaaaaaaaaaa", "answers")
        assert found is not None
        assert found["id"] == created["id"]
        assert repo.get_by_app_table("app_aaaaaaaaaaaa", "nope") is None
        assert repo.get_by_app_table("app_other", "answers") is None

    def test_get_by_view_name(self, repo):
        created = _declare(repo)
        found = repo.get_by_view_name("app_survey_app_answers")
        assert found is not None
        assert found["id"] == created["id"]
        assert repo.get_by_view_name("app_nope_answers") is None

    def test_get_by_slug_table(self, repo):
        created = _declare(repo)
        found = repo.get_by_slug_table("survey-app", "answers")
        assert found is not None
        assert found["id"] == created["id"]
        assert repo.get_by_slug_table("survey-app", "nope") is None
        assert repo.get_by_slug_table("other-app", "answers") is None

    def test_list_for_app_orders_by_table_name(self, repo):
        _declare(repo, table_name="zeta", view_name="app_survey_app_zeta")
        _declare(repo, table_name="alpha", view_name="app_survey_app_alpha")
        _declare(
            repo,
            app_id="app_bbbbbbbbbbbb",
            app_slug="other-app",
            table_name="answers",
            view_name="app_other_app_answers",
            source_name="data_app_app_bbbbbbbbbbbb",
        )

        rows = repo.list_for_app("app_aaaaaaaaaaaa")
        assert [r["table_name"] for r in rows] == ["alpha", "zeta"]

    def test_list_all_returns_every_declared_table(self, repo):
        _declare(repo, table_name="one", view_name="app_survey_app_one")
        _declare(
            repo,
            app_id="app_bbbbbbbbbbbb",
            app_slug="other-app",
            table_name="two",
            view_name="app_other_app_two",
            source_name="data_app_app_bbbbbbbbbbbb",
        )

        rows = repo.list_all()
        assert {(r["app_id"], r["table_name"]) for r in rows} == {
            ("app_aaaaaaaaaaaa", "one"),
            ("app_bbbbbbbbbbbb", "two"),
        }


class TestUpdateColumns:
    def test_it_rewrites_the_column_set_and_bumps_updated_at(self, repo):
        created = _declare(repo)
        before = created["updated_at"]

        new_columns = [
            {"name": "q1", "type": "VARCHAR"},
            {"name": "score", "type": "INTEGER"},
            {"name": "notes", "type": "VARCHAR"},
        ]
        repo.update_columns(created["id"], new_columns)

        after = repo.get(created["id"])
        assert after["columns"] == new_columns
        # description/primary_key unchanged when not passed.
        assert after["description"] == "Survey answers"
        assert after["primary_key"] == ["q1"]
        assert after["updated_at"] >= before

    def test_it_can_also_replace_primary_key_and_description(self, repo):
        created = _declare(repo)

        repo.update_columns(
            created["id"],
            [{"name": "q1", "type": "VARCHAR"}],
            primary_key=["q1", "score"],
            description="Updated description",
        )

        after = repo.get(created["id"])
        assert after["primary_key"] == ["q1", "score"]
        assert after["description"] == "Updated description"

    def test_passing_none_primary_key_keeps_the_existing_one(self, repo):
        created = _declare(repo)

        repo.update_columns(created["id"], [{"name": "q1", "type": "VARCHAR"}], primary_key=None)

        after = repo.get(created["id"])
        assert after["primary_key"] == ["q1"]


class TestRecordAppend:
    def test_it_atomically_bumps_the_counters(self, repo):
        created = _declare(repo)

        repo.record_append(created["id"], n_rows=3, size_bytes=1024)

        after = repo.get(created["id"])
        assert after["row_count"] == 3
        assert after["size_bytes"] == 1024
        assert after["part_count"] == 1
        assert after["last_append_at"] is not None
        assert after["last_append_at"].tzinfo is not None

    def test_two_appends_sum_rather_than_overwrite(self, repo):
        created = _declare(repo)

        repo.record_append(created["id"], n_rows=3, size_bytes=1024)
        repo.record_append(created["id"], n_rows=5, size_bytes=2048)

        after = repo.get(created["id"])
        assert after["row_count"] == 8
        assert after["size_bytes"] == 3072
        assert after["part_count"] == 2


class TestSetStats:
    def test_it_overwrites_the_counters_wholesale(self, repo):
        created = _declare(repo)
        repo.record_append(created["id"], n_rows=3, size_bytes=1024)
        repo.record_append(created["id"], n_rows=5, size_bytes=2048)

        repo.set_stats(created["id"], row_count=6, size_bytes=1500, part_count=1)

        after = repo.get(created["id"])
        assert after["row_count"] == 6
        assert after["size_bytes"] == 1500
        assert after["part_count"] == 1

    def test_it_can_set_last_compacted_at(self, repo):
        from datetime import datetime

        created = _declare(repo)
        ts = datetime.now(UTC)

        repo.set_stats(created["id"], row_count=1, size_bytes=1, part_count=1, last_compacted_at=ts)

        after = repo.get(created["id"])
        assert after["last_compacted_at"] is not None

    def test_omitting_last_compacted_at_leaves_it_unchanged(self, repo):
        from datetime import datetime

        created = _declare(repo)
        ts = datetime.now(UTC)
        repo.set_stats(created["id"], row_count=1, size_bytes=1, part_count=1, last_compacted_at=ts)

        repo.set_stats(created["id"], row_count=2, size_bytes=2, part_count=2)

        after = repo.get(created["id"])
        assert after["last_compacted_at"] is not None
        assert after["row_count"] == 2


class TestDelete:
    def test_delete_removes_it_and_reports_whether_it_did(self, repo):
        created = _declare(repo)

        assert repo.delete(created["id"]) is True
        assert repo.get(created["id"]) is None
        assert repo.delete(created["id"]) is False


class TestAggregates:
    def test_count_for_app(self, repo):
        _declare(repo, table_name="one", view_name="app_survey_app_one")
        _declare(repo, table_name="two", view_name="app_survey_app_two")
        _declare(
            repo,
            app_id="app_bbbbbbbbbbbb",
            app_slug="other-app",
            table_name="answers",
            view_name="app_other_app_answers",
            source_name="data_app_app_bbbbbbbbbbbb",
        )

        assert repo.count_for_app("app_aaaaaaaaaaaa") == 2
        assert repo.count_for_app("app_bbbbbbbbbbbb") == 1
        assert repo.count_for_app("app_unknown") == 0

    def test_sum_bytes_for_app(self, repo):
        one = _declare(repo, table_name="one", view_name="app_survey_app_one")
        two = _declare(repo, table_name="two", view_name="app_survey_app_two")
        repo.record_append(one["id"], n_rows=1, size_bytes=1000)
        repo.record_append(two["id"], n_rows=1, size_bytes=2500)

        assert repo.sum_bytes_for_app("app_aaaaaaaaaaaa") == 3500
        assert repo.sum_bytes_for_app("app_unknown") == 0


class TestUniqueConstraints:
    def test_duplicate_app_id_table_name_raises_integrity_error(self, repo):
        _declare(repo)

        with pytest.raises(sa.exc.IntegrityError):
            _declare(repo, view_name="app_survey_app_answers_2")

    def test_duplicate_view_name_raises_integrity_error(self, repo):
        _declare(repo)

        with pytest.raises(sa.exc.IntegrityError):
            _declare(repo, table_name="answers2")
