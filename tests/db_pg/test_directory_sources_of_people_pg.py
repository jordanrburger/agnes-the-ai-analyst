from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
import sqlalchemy as sa

from src.directory.main_source import MainSourceError
from src.directory.sync import ListedUser
from src.repositories.directory_imports_pg import DirectoryImportsPgRepository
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


def _person(repo, email):
    return repo.resolve_person(email)["id"]


def _set_main(repo, source):
    return repo.set_main_source(source, plan_id=repo.main_source_plan(source)["plan_id"])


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


def test_choosing_a_main_source_hides_provider_only_people_and_switching_it_off_restores_them_unchanged(
    repo, pg_engine_at_head
):
    _import(repo, "hr", [{"email": "ada@x.com", "title": "Hr Title"}])
    _listed(
        repo,
        "sync:okta",
        ListedUser(external_id="o1", email="ada@x.com", title="Okta"),
        ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob", aliases=("robert@x.com",)),
    )
    bob = _person(repo, "bob@x.com")
    identities = _identities(bob)
    changes = scalar("SELECT count(*) FROM directory_changes")
    plan = repo.main_source_plan("hr")
    assert (plan["leaving"]["count"], plan["returning"]["count"], plan["departures"]["count"]) == (1, 0, 0)
    assert [p["email"] for p in plan["leaving"]["sample"]] == ["bob@x.com"]
    assert repo.set_main_source("hr", plan_id=plan["plan_id"])["source"] == "hr"
    assert repo.main_source() == {"source": "hr", "kind": "import"}
    assert repo.get("bob@x.com") is None and repo.get("ada@x.com")["title"] == "Hr Title"
    assert _identities(bob) == identities and repo.resolve_person("robert@x.com")["id"] == bob
    off = repo.main_source_plan(None)
    assert off["returning"]["count"] == 1
    repo.set_main_source(None, plan_id=off["plan_id"])
    assert repo.get("bob@x.com")["title"] == "Okta Bob"
    assert scalar("SELECT count(*) FROM directory_changes") == changes


def test_a_stale_plan_an_ineligible_source_and_a_move_above_the_main_source_are_refused(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _import(repo, "lms", [{"email": "ada@x.com"}])
    plan = repo.main_source_plan("lms")
    _listed(repo, "sync:okta", ListedUser(external_id="o3", email="cy@x.com"))
    with pytest.raises(MainSourceError) as stale:
        repo.set_main_source("lms", plan_id=plan["plan_id"])
    assert stale.value.code == "main_source_plan_stale" and repo.main_source() is None
    with pytest.raises(MainSourceError) as kind:
        repo.main_source_plan("sync:okta")
    assert kind.value.code == "main_source_not_eligible"
    with pytest.raises(MainSourceError) as missing:
        repo.main_source_plan("nope")
    assert missing.value.code == "directory_source_not_found"
    _set_main(repo, "lms")
    assert [s["source"] for s in repo.list_sources() if s["kind"] == "import"] == ["lms", "hr"]
    with pytest.raises(MainSourceError) as pinned:
        repo.set_source_rank("lms", 2)
    assert pinned.value.code == "directory_source_main_pinned"
    assert repo.set_source_rank("hr", 1) is True
    assert [(s["source"], s["rank"]) for s in repo.list_sources() if s["kind"] == "import"] == [("lms", 1), ("hr", 2)]


def test_with_a_main_source_provider_status_never_departs_a_person_it_holds(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _set_main(repo, "hr")
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com", account_status="deleted"))
    assert status("ada@x.com") == "active"
    _import(repo, "hr", [{"email": "zed@x.com"}])
    assert status("ada@x.com") == "departed"


def test_the_main_source_renames_a_person_it_pairs_by_alias_on_its_next_write_and_never_at_once(repo):
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com", aliases=("ada.l@x.com",)))
    _import(repo, "hr", [{"email": "ada.l@x.com", "title": "Eng"}])
    ada = _person(repo, "ada@x.com")
    plan = repo.main_source_plan("hr")
    assert plan["primary_emails"]["sample"] == [
        {"person_id": ada, "email": "ada@x.com", "name": None, "new_email": "ada.l@x.com"}
    ]
    repo.set_main_source("hr", plan_id=plan["plan_id"])
    assert repo.resolve_person(ada)["primary_email"] == "ada@x.com"
    _import(repo, "hr", [{"email": "ada.l@x.com", "title": "Eng"}])
    assert repo.resolve_person(ada)["primary_email"] == "ada.l@x.com" and "ada@x.com" in repo.aliases(ada)
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada.okta@x.com"))
    assert repo.resolve_person(ada)["primary_email"] == "ada.l@x.com" and "ada.okta@x.com" in repo.aliases(ada)


def test_removing_the_main_source_lists_provider_only_people_again(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob"))
    _set_main(repo, "hr")
    assert repo.get("bob@x.com") is None
    assert repo.remove_source("hr")["source"] == "hr"
    assert repo.main_source() is None and repo.get("bob@x.com")["title"] == "Okta Bob"


def test_with_a_main_source_an_import_plan_counts_provider_held_people_as_leaving(repo, pg_engine_at_head):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o1", email="ada@x.com"))
    imports = DirectoryImportsPgRepository(pg_engine_at_head)
    assert imports.held_elsewhere("hr", {"ada@x.com"}) == {"ada@x.com"}
    _set_main(repo, "hr")
    assert imports.held_elsewhere("hr", {"ada@x.com"}) == set()
    assert imports.held_elsewhere("hr", {"ada@x.com"}, removing=True) == {"ada@x.com"}


def test_the_preview_counts_only_people_listed_now_and_treats_an_expired_removal_as_gone(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}, {"email": "eve@x.com"}])
    _listed(
        repo,
        "sync:okta",
        ListedUser(external_id="o1", email="eve@x.com"),
        ListedUser(external_id="o2", email="old@x.com", account_status="deleted"),
    )
    _import(repo, "hr", [{"email": "ada@x.com"}])
    execute("UPDATE directory_source_rows SET removed_at = now() - interval '31 days' WHERE email = 'eve@x.com'")
    execute("UPDATE directory_people SET departed_at = now() - interval '31 days' WHERE primary_email = 'old@x.com'")
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="old@x.com", account_status="deleted"))
    assert (repo.get("old@x.com"), status("eve@x.com")) == (None, "active")
    plan = repo.main_source_plan("hr")
    assert [p["email"] for p in plan["leaving"]["sample"]] == ["eve@x.com"]
    assert (plan["edited_leaving"]["count"], plan["departures"]["count"]) == (0, 0)
    repo.set_main_source("hr", plan_id=plan["plan_id"])
    assert (repo.get("eve@x.com"), status("eve@x.com")) == (None, "active")
    off = repo.main_source_plan(None)
    assert ([p["email"] for p in off["returning"]["sample"]], off["departures"]["count"]) == (["eve@x.com"], 0)


def test_a_provider_only_person_is_listed_added_by_an_admin_and_marked_as_left(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob"))
    assert repo.only_in_provider(10) == ([], False)
    _set_main(repo, "hr")
    items, more = repo.only_in_provider(10)
    assert [(i["email"], i["providers"]) for i in items] == [
        ("bob@x.com", [{"source": "sync:okta", "account_status": "active", "departure": False}])
    ]
    bob = _person(repo, "bob@x.com")
    assert repo.include_person(_person(repo, "ada@x.com"), set_by="adm1") == "not_only_in_provider"
    assert repo.include_person(bob, set_by="adm1") == "included"
    assert repo.include_person(bob, set_by="adm1") == "already_included"
    assert repo.get("bob@x.com")["source"] == "admin" and repo.only_in_provider(10)[0] == []
    assert repo.mark_left(_person(repo, "ada@x.com"), left=True, set_by="adm1") == "not_admin_held"
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", account_status="disabled"))
    notices, _ = repo.provider_notices(10)
    assert [(n["email"], n["held_by"], n["admin_held"], n["providers"]) for n in notices] == [
        ("bob@x.com", "admin", True, [{"source": "sync:okta", "account_status": "disabled", "departure": True}])
    ]
    assert repo.mark_left(bob, left=True, set_by="adm1") == "marked"
    assert status("bob@x.com") == "departed" and repo.provider_notices(10)[0] == []
    _import(repo, "hr", [{"email": "ada@x.com"}, {"email": "bob@x.com"}])
    assert status("bob@x.com") == "active"


def test_an_ignored_person_returns_only_when_a_provider_reports_a_change(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob"))
    _set_main(repo, "hr")
    bob = _person(repo, "bob@x.com")
    assert repo.ignore_person(bob, set_by="adm1") is True
    assert repo.only_in_provider(10)[0] == []
    assert repo.ignore_person(bob, set_by="adm1") is False
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Okta Bob"))
    assert repo.only_in_provider(10)[0] == []
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com", title="Staff"))
    assert [i["email"] for i in repo.only_in_provider(10)[0]] == ["bob@x.com"]
    assert repo.ignore_person(_person(repo, "ada@x.com"), set_by="adm1") is False


def test_a_plain_field_edit_does_not_keep_a_provider_only_person_listed_and_the_preview_counts_them_apart(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(
        repo,
        "sync:okta",
        ListedUser(external_id="o2", email="bob@x.com"),
        ListedUser(external_id="o3", email="cy@x.com"),
    )
    repo.set_admin_edits(_person(repo, "bob@x.com"), {"title": "Fixed"}, set_by="adm1")
    plan = repo.main_source_plan("hr")
    assert (plan["leaving"]["count"], plan["edited_leaving"]["count"]) == (1, 1)
    assert plan["edited_leaving"]["sample"][0]["email"] == "bob@x.com"
    repo.set_main_source("hr", plan_id=plan["plan_id"])
    assert repo.get("bob@x.com") is None
    assert sorted(i["email"] for i in repo.only_in_provider(10)[0]) == ["bob@x.com", "cy@x.com"]


def test_a_source_that_starts_listing_an_admin_added_person_releases_the_hold_and_decides_from_then_on(repo):
    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(repo, "sync:okta", ListedUser(external_id="o2", email="bob@x.com"))
    _set_main(repo, "hr")
    bob = _person(repo, "bob@x.com")
    assert repo.include_person(bob, set_by="adm1") == "included"
    _import(repo, "hr", [{"email": "ada@x.com"}, {"email": "bob@x.com"}])
    assert scalar("SELECT count(*) FROM directory_admin_edits WHERE person_id = :p AND field = 'included'", p=bob) == 0
    with _DB["engine"].connect() as conn:
        audited = conn.execute(
            sa.text("SELECT user_id, params FROM audit_log WHERE action = 'directory.review_include'")
        ).all()
    assert [(r[0], r[1]) for r in audited] == [(None, {"person_id": bob, "included": False, "source": "hr"})]
    assert repo.mark_left(bob, left=True, set_by="adm1") == "not_admin_held"
    assert status("bob@x.com") == "active"
    _import(repo, "hr", [{"email": "ada@x.com"}])
    assert status("bob@x.com") == "departed" and departed_at("bob@x.com") is not None


def test_review_lists_page_through_batches_with_the_same_people_as_one_page(repo, monkeypatch):
    from src.directory import review

    _import(repo, "hr", [{"email": "ada@x.com"}])
    _listed(
        repo,
        "sync:okta",
        *[ListedUser(external_id=f"o{i}", email=f"p{i}@x.com") for i in range(6)],
        ListedUser(external_id="gone", email="gone@x.com", account_status="deleted"),
    )
    _set_main(repo, "hr")
    repo.ignore_person(_person(repo, "p3@x.com"), set_by="adm1")
    whole = [i["email"] for i in repo.only_in_provider(100)[0]]
    assert whole == ["p0@x.com", "p1@x.com", "p2@x.com", "p4@x.com", "p5@x.com"]
    monkeypatch.setattr(review, "_BATCH", 2)
    paged, after = [], None
    while True:
        items, more = repo.only_in_provider(2, after)
        paged += [i["email"] for i in items]
        if not more:
            break
        after = (items[-1]["email"], items[-1]["person_id"])
    assert paged == whole
