from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def repos(pg_engine_with_schema, monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_with_schema.url))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()
    from src.repositories import memory_domains_repo, memory_items_repo

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    memory_domains_repo().ensure_seed(domain_id="md_data", slug="data", name="Data")
    return memory_items_repo()


def _create(repo, item_id="mem_1", domains=("md_finance",)):
    return repo.create_item(
        item_id=item_id,
        title="definition of bench",
        statement="Bench means the is_bench flag in the assignments table.",
        entities=["is_bench"],
        scope="all",
        domain_ids=list(domains),
        provenance="proposal",
        proposal_id="prop_1",
        created_by="u1",
    )


def test_a_created_item_has_revision_one_and_its_domains(repos):
    item = _create(repos)
    assert item["id"] == "mem_1"
    assert item["revision"] == 1
    assert item["status"] == "active"
    assert item["domain_ids"] == ["md_finance"]
    assert item["statement"].startswith("Bench means")
    assert item["verification"] == "unverified"


def test_a_revision_replaces_the_current_statement_and_keeps_history(repos):
    _create(repos)
    updated = repos.add_revision(
        "mem_1",
        title="definition of bench",
        statement="Bench is anyone under 20% utilisation.",
        entities=[],
        scope="all",
        domain_ids=["md_data"],
        proposal_id="prop_2",
        created_by="u2",
    )
    assert updated["revision"] == 2
    assert updated["statement"] == "Bench is anyone under 20% utilisation."
    assert updated["domain_ids"] == ["md_data"]
    assert [r["revision"] for r in repos.list_revisions("mem_1", reader=MemoryReader.organisation())] == [1, 2]
    assert repos.list_revisions("mem_1", reader=MemoryReader.organisation())[0]["statement"].startswith("Bench means")
    assert [r["domain_ids"] for r in repos.list_revisions("mem_1", reader=MemoryReader.organisation())] == [["md_finance"], ["md_data"]]
    assert repos.revision_proposals(["mem_1", "missing"], reader=MemoryReader.organisation()) == {
        "mem_1": ["prop_1", "prop_2"],
        "missing": [],
    }


def test_a_retired_item_takes_no_revision_and_cannot_be_retired_twice(repos):
    _create(repos)
    assert repos.retire("mem_1") is True
    assert repos.retire("mem_1") is False
    assert repos.get("mem_1", reader=MemoryReader.organisation())["status"] == "retired"
    with pytest.raises(LookupError):
        repos.add_revision(
            "mem_1",
            title="t",
            statement="s",
            entities=[],
            scope="all",
            domain_ids=[],
            proposal_id=None,
            created_by=None,
        )


def test_listing_filters_by_status_and_domain(repos):
    _create(repos, "mem_1", ("md_finance",))
    _create(repos, "mem_2", ("md_data",))
    repos.retire("mem_2")
    assert [i["id"] for i in repos.list_items(status="active", reader=MemoryReader.organisation())] == ["mem_1"]
    assert [i["id"] for i in repos.list_items(domain_id="md_data", reader=MemoryReader.organisation())] == ["mem_2"]
    assert repos.existing_ids(["mem_1", "mem_9"], reader=MemoryReader.organisation()) == {"mem_1"}
    assert repos.count(reader=MemoryReader.organisation()) == 2


def test_an_unknown_domain_is_refused(repos):
    with pytest.raises(ValueError, match="unknown_domain"):
        _create(repos, domains=("md_missing",))
    assert repos.get("mem_1", reader=MemoryReader.organisation()) is None


def test_locking_items_reports_the_status_of_those_that_exist(repos):
    _create(repos, "mem_1")
    _create(repos, "mem_2")
    repos.retire("mem_2")
    with repos.transaction() as conn:
        assert repos.lock_items(["mem_2", "mem_1", "mem_9", "mem_1"], conn=conn) == {
            "mem_1": "active",
            "mem_2": "retired",
        }
        assert repos.lock_items([], conn=conn) == {}
