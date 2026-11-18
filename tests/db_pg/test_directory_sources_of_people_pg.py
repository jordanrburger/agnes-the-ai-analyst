from __future__ import annotations

from datetime import UTC, datetime

import pytest

from src.directory.sync import ListedUser
from src.repositories.directory_pg import DirectoryPgRepository

pytestmark = pytest.mark.pg_only

NOW = datetime(2026, 11, 14, tzinfo=UTC)


@pytest.fixture
def repo(pg_engine_at_head):
    return DirectoryPgRepository(pg_engine_at_head)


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
