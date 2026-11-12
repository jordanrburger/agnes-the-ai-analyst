from __future__ import annotations

import pytest
import sqlalchemy as sa

from tests.db_pg.test_artifacts_pg import _upgrade


@pytest.fixture
def repos(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid, email in (("u1", "alice@example.com"), ("u2", "bob@example.com")):
            conn.execute(
                sa.text(
                    "INSERT INTO users (id, email, name, created_at) VALUES (:id, :email, :id, now()) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"id": uid, "email": email},
            )
    from src.repositories.data_app_user_tags_pg import DataAppUserTagsPgRepository
    from src.repositories.data_apps_pg import DataAppsPgRepository

    return DataAppsPgRepository(pg_engine), DataAppUserTagsPgRepository(pg_engine)


def test_labels_are_private_normalized_counted_and_die_with_the_app(repos):
    from src.repositories.artifact_user_tags_pg import InvalidTag

    apps, tags = repos
    first = apps.create(slug="planner", name="Planner", owner_user_id="u1")
    second = apps.create(slug="forms", name="Forms", owner_user_id="u1")

    assert tags.update_tags("u1", first, add=["  Q3  Plan ", "q3 plan", "Ops"]) == ["ops", "q3 plan"]
    tags.update_tags("u1", second, add=["ops"])
    tags.update_tags("u2", first, add=["theirs"])

    assert tags.tags_for("u1", [first, second]) == {first: ["ops", "q3 plan"], second: ["ops"]}
    assert tags.tags_for("u2", [first, second]) == {first: ["theirs"]}
    assert tags.list_tags("u1") == [{"tag": "ops", "count": 2}, {"tag": "q3 plan", "count": 1}]

    assert tags.update_tags("u1", first, replace=["only"], remove=["nothing"]) == ["only"]
    with pytest.raises(InvalidTag):
        tags.update_tags("u1", first, add=["x" * 41])
    with pytest.raises(InvalidTag):
        tags.update_tags("u1", first, add=[f"t{i}" for i in range(21)])
    assert tags.tags_for("u1", [first]) == {first: ["only"]}

    apps.delete(first)
    assert tags.tags_for("u1", [first]) == {}
    assert tags.tags_for("u2", [first]) == {}


def test_a_labelled_app_is_found_by_its_label_whatever_the_page_cap(repos):
    apps, tags = repos
    old = apps.create(slug="old-report", name="Old report", owner_user_id="u1")
    apps.create(slug="newer", name="Newer", owner_user_id="u1")
    tags.update_tags("u1", old, add=["quarterly"])
    tags.update_tags("u2", old, add=["theirs"])

    assert tags.app_ids_for_tag("u1", "quarterly") == [old]
    assert tags.app_ids_for_tag("u2", "quarterly") == []
    assert [row["slug"] for row in apps.list(include_drafts=False, ids=[old], limit=1)] == ["old-report"]
    assert apps.list(include_drafts=False, ids=[]) == []
