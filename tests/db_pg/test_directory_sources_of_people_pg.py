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
