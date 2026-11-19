from __future__ import annotations

from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from src.repositories.directory_pg import DirectoryPgRepository

pytestmark = pytest.mark.pg_only

NOW = datetime(2026, 11, 14, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_at_head):
    return DirectoryPgRepository(pg_engine_at_head)


def _import(repo, source, rows):
    spoken = [{"email": r["email"], "present_fields": sorted(k for k in r if k != "email"), **r} for r in rows]
    return repo.replace_source(source=source, generated_at=NOW, rows=spoken, imported_by="adm1")


def _person(repo, email):
    return repo.resolve_person(email)["id"]


def test_removing_a_source_keeps_the_person_and_reordering_flips_only_the_fields_it_speaks_for(repo):
    _import(repo, "hr", [{"email": "alice@x.com", "unit": "Sales", "title": "Hr Title"}])
    _import(repo, "lms", [{"email": "alice@x.com", "title": "Lms Title"}])
    held = repo.get("alice@x.com")
    assert (held["source"], held["unit"], held["title"]) == ("hr", "Sales", "Hr Title")

    assert repo.set_source_rank("lms", 1) is True
    held = repo.get("alice@x.com")
    assert (held["source"], held["unit"], held["title"], held["filled_from"]) == (
        "lms",
        "Sales",
        "Lms Title",
        {"unit": "hr"},
    )
    assert [s["source"] for s in repo.list_sources() if s["kind"] == "import"] == ["lms", "hr"]

    repo.remove_source("lms")
    held = repo.get("alice@x.com")
    assert (held["source"], held["unit"], held["title"]) == ("hr", "Sales", "Hr Title")
    assert repo.source_emails("hr") == ["alice@x.com"]


def test_an_empty_value_in_a_present_column_clears_the_field_for_later_sources(repo):
    _import(repo, "lms", [{"email": "alice@x.com", "title": None}])
    _import(repo, "hr", [{"email": "alice@x.com", "title": "Hr Title", "unit": "Sales"}, {"email": "dana@x.com"}])
    held = repo.get("alice@x.com")
    assert (held["title"], held["unit"]) == (None, "Sales")

    _import(repo, "crm", [{"email": "dana@x.com", "title": None}])
    held = repo.get("dana@x.com")
    assert (held["source"], held["title"], held["filled_from"]) == ("hr", None, {"title": "crm"})
    repo.set_admin_edits(_person(repo, "dana@x.com"), {"title": "Lead"}, set_by="adm1", reason="promoted")
    items, _ = repo.differences(10)
    assert [(i["email"], i["field"], i["source_value"], i["source"]) for i in items] == [
        ("dana@x.com", "title", None, "crm")
    ]


def test_a_person_imported_before_their_account_is_linked_to_it_on_the_next_import(repo, pg_engine_at_head):
    _import(repo, "hr", [{"email": "ana@x.com", "unit": "Ops"}])
    assert repo.resolve_person("ana@x.com")["user_id"] is None
    with pg_engine_at_head.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email) VALUES ('u_ana', 'Ana@x.com')"))
    _import(repo, "hr", [{"email": "ana@x.com", "unit": "Ops"}])
    assert repo.resolve_person("ana@x.com")["user_id"] == "u_ana"


def test_an_admin_edit_survives_snapshots_shows_as_a_difference_and_release_returns_the_source_value(repo):
    _import(repo, "hr", [{"email": "bob@x.com", "unit": "Ops"}, {"email": "carol@x.com", "unit": "Ops"}])
    bob = _person(repo, "bob@x.com")
    repo.set_admin_edits(
        bob,
        {"unit": {"unit": "Finance", "unit_path": None}},
        set_by="adm1",
        reason="moved",
    )
    assert repo.get("bob@x.com")["unit"] == "Finance"

    _import(repo, "hr", [{"email": "carol@x.com", "unit": "Ops"}])
    held = repo.get("bob@x.com")
    assert (held["source"], held["unit"], held["filled_from"]) == ("admin", "Finance", {"unit": "admin"})

    _import(repo, "hr", [{"email": "bob@x.com", "unit": "Ops"}, {"email": "carol@x.com", "unit": "Ops"}])
    held = repo.get("bob@x.com")
    assert (held["source"], held["unit"]) == ("hr", "Finance")
    items, more = repo.differences(10)
    assert more is False
    assert [(i["email"], i["field"], i["admin_value"], i["source_value"], i["source"]) for i in items] == [
        ("bob@x.com", "unit", ["Finance"], ["Ops"], "hr")
    ]
    (edit,) = repo.admin_edits([bob])
    assert (edit["set_by"], edit["reason"]) == ("adm1", "moved")

    assert repo.release_admin_edit(bob, "unit") is True
    assert repo.release_admin_edit(bob, "unit") is False
    assert repo.get("bob@x.com")["unit"] == "Ops"
    assert repo.differences(10) == ([], False)


def test_a_person_only_an_admin_knew_keeps_only_the_edited_field_as_an_edit_once_a_source_names_them(repo):
    zed = repo.ensure_person("zed@x.com")
    repo.set_admin_edits(zed, {"title": "Boss"}, set_by="adm1")
    held = repo.get("zed@x.com")
    assert (held["source"], held["title"]) == ("admin", "Boss")

    _import(repo, "hr", [{"email": "zed@x.com", "manager_email": "boss@x.com", "title": "Clerk", "unit": "Ops"}])
    held = repo.get("zed@x.com")
    assert (held["source"], held["manager_email"], held["unit"], held["title"]) == ("hr", "boss@x.com", "Ops", "Boss")
    assert [e["field"] for e in repo.admin_edits([zed])] == ["title"]
    assert [s["row_count"] for s in repo.list_sources() if s["source"] == "admin"] == [1]
    repo.set_admin_edits(zed, {"unit": "Ops"}, set_by="adm1")
    assert [s["row_count"] for s in repo.list_sources() if s["source"] == "admin"] == [1]
    repo.release_admin_edit(zed, "unit")
    repo.release_admin_edit(zed, "title")
    assert [s["row_count"] for s in repo.list_sources() if s["source"] == "admin"] == [0]
