from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
import sqlalchemy as sa

from src.directory.sync import ListedUser
from src.repositories.directory_pg import DirectoryPgRepository

pytestmark = pytest.mark.pg_only

NOW = datetime(2026, 11, 14, tzinfo=UTC)
_DB: dict[str, Any] = {}


@pytest.fixture(autouse=True)
def _db(pg_engine_at_head):
    _DB["engine"] = pg_engine_at_head
    yield
    _DB.clear()


@pytest.fixture
def repo(pg_engine_at_head):
    return DirectoryPgRepository(pg_engine_at_head)


def scalar(query, **params):
    with _DB["engine"].connect() as conn:
        return conn.execute(sa.text(query), params).scalar()


def execute(query, **params):
    with _DB["engine"].begin() as conn:
        conn.execute(sa.text(query), params)


def status(email):
    return scalar("SELECT status FROM directory_people WHERE lower(primary_email) = :e", e=email)


def departed_at(email):
    return scalar("SELECT departed_at FROM directory_people WHERE lower(primary_email) = :e", e=email)


def _identities(person_id):
    with _DB["engine"].connect() as conn:
        found = conn.execute(
            sa.text("SELECT kind, value FROM directory_identities WHERE person_id = :p"), {"p": person_id}
        ).all()
    return sorted((r[0], r[1]) for r in found)


def _import(repo, source, rows):
    spoken = [{"email": r["email"], "present_fields": sorted(k for k in r if k != "email"), **r} for r in rows]
    return repo.replace_source(source=source, generated_at=NOW, rows=spoken, imported_by="adm1")


def _listed(repo, source, *users):
    return repo.apply_listed(source, list(users))


def test_providers_are_ranked_on_their_source_row_and_always_fill_after_imports(repo):
    _listed(repo, "sync:entra", ListedUser(external_id="e1", email="ada@x.com", title="Entra Title"))
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com", title="Okta Title"))
    assert repo.get("ada@x.com")["title"] == "Entra Title"
    assert repo.set_source_rank("sync:okta", 1) is True
    assert repo.get("ada@x.com")["title"] == "Okta Title"
    assert [(s["source"], s["rank"]) for s in repo.list_sources() if s["kind"] == "sync"] == [
        ("sync:okta", 1),
        ("sync:entra", 2),
    ]
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Hr Title"}])
    assert repo.get("ada@x.com")["title"] == "Hr Title"
    assert [s["source"] for s in repo.list_sources()][-2:] == ["sync:okta", "sync:entra"]
    assert repo.set_source_rank("sync:google", 1) is True
    assert repo.set_source_rank("sync:ldap", 1) is False


def test_an_empty_value_moves_on_to_the_next_source_unless_that_source_holds_it_even_when_empty(repo):
    _import(repo, "lms", [{"email": "alice@x.com", "title": None}])
    _import(repo, "hr", [{"email": "alice@x.com", "title": "Hr Title", "unit": "Sales"}])
    held = repo.get("alice@x.com")
    assert (held["source"], held["title"], held["filled_from"]) == ("lms", "Hr Title", {"title": "hr", "unit": "hr"})
    assert repo.set_source_held_empty("lms", ["title"]) is True
    assert (repo.get("alice@x.com")["title"], repo.get("alice@x.com")["unit"]) == (None, "Sales")
    repo.set_admin_edits(repo.resolve_person("alice@x.com")["id"], {"title": "Lead"}, set_by="adm1")
    assert repo.get("alice@x.com")["title"] == "Lead"
    assert [s["held_empty"] for s in repo.list_sources() if s["source"] == "lms"] == [["title"]]
    assert repo.set_source_held_empty("nope", ["title"]) is False


def test_an_import_removal_keeps_the_row_departs_the_person_and_a_return_restores_them(repo, pg_engine_at_head):
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Eng"}, {"email": "bob@x.com"}])
    _import(repo, "hr", [{"email": "bob@x.com"}])
    assert scalar("SELECT removed_at IS NOT NULL FROM directory_source_rows WHERE email = 'ada@x.com'") is True
    assert (status("ada@x.com"), departed_at("ada@x.com") is not None) == ("departed", True)
    assert repo.get("ada@x.com")["title"] == "Eng"
    assert repo.source_emails("hr") == ["bob@x.com"]
    items, _ = repo.departed(10)
    assert [(i["email"], i["sources"]) for i in items] == [("ada@x.com", [{"source": "hr", "state": "removed"}])]
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Eng"}, {"email": "bob@x.com"}])
    assert (status("ada@x.com"), departed_at("ada@x.com")) == ("active", None)
    _import(repo, "hr", [{"email": "bob@x.com"}])
    execute("UPDATE directory_source_rows SET removed_at = now() - interval '31 days' WHERE email = 'ada@x.com'")
    execute("UPDATE directory_people SET departed_at = now() - interval '31 days' WHERE primary_email = 'ada@x.com'")
    _import(repo, "hr", [{"email": "bob@x.com"}, {"email": "cy@x.com"}])
    assert scalar("SELECT count(*) FROM directory_source_rows WHERE email = 'ada@x.com'") == 0
    assert repo.get("ada@x.com") is None


def test_with_two_holders_the_person_leaves_only_once_both_drop_them(repo):
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Hr"}, {"email": "bea@x.com", "title": "Hr"}])
    _import(repo, "contractors", [{"email": "ada@x.com", "unit": "Crew"}, {"email": "zed@x.com"}])
    _listed(
        repo,
        "sync:okta",
        ListedUser(external_id="o1", email="ada@x.com", account_status="disabled"),
        ListedUser(external_id="o2", email="bea@x.com", title="Okta"),
    )
    assert status("ada@x.com") == "active"
    _import(repo, "hr", [{"email": "zed@x.com"}])
    ada, bea = repo.get("ada@x.com"), repo.get("bea@x.com")
    assert (status("ada@x.com"), ada["source"], ada["title"], ada["unit"]) == ("active", "contractors", None, "Crew")
    assert (status("bea@x.com"), bea["source"], bea["title"]) == ("active", "sync:okta", "Okta")
    _import(repo, "contractors", [{"email": "zed@x.com"}])
    ada = repo.get("ada@x.com")
    assert (status("ada@x.com"), ada["source"], ada["title"], ada["unit"]) == ("departed", "hr", "Hr", "Crew")


def test_dropping_the_main_source_decides_its_people_without_a_main_source(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com", account_status="disabled"))
    execute("UPDATE org_sources SET main = true WHERE source = 'hr'")
    assert status("ada@x.com") == "active"
    assert repo.remove_source("hr")["source"] == "hr"
    assert status("ada@x.com") == "departed"
