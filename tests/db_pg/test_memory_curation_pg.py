from __future__ import annotations

import pytest

pytestmark = pytest.mark.pg


@pytest.fixture
def people(pg_engine_with_schema, monkeypatch, tmp_path):
    from tests.db_pg._parity_sweep_util import build_seeded_client

    build_seeded_client("pg", tmp_path, monkeypatch, pg_engine_with_schema)
    from src.repositories import (
        memory_domains_repo,
        resource_grants_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    memory_domains_repo().ensure_seed(domain_id="md_finance", slug="finance", name="Finance")
    memory_domains_repo().ensure_seed(domain_id="md_data", slug="data", name="Data")
    group = user_groups_repo().create("Finance curators", created_by="admin1")
    user_group_members_repo().add_member("analyst1", group["id"], "admin", "admin1")
    resource_grants_repo().create(group["id"], "memory_domain_curation", "md_finance", assigned_by="admin1")
    return {
        "admin": {"id": "admin1", "email": "admin@test.com"},
        "curator": {"id": "analyst1", "email": "analyst@test.com"},
    }


def test_an_admin_curates_everything(people):
    from src.corporate_memory.curation import curated_domain_ids, may_decide

    assert curated_domain_ids(people["admin"]) is None
    assert may_decide(people["admin"], []) is True
    assert may_decide(people["admin"], ["md_finance", "md_data"]) is True


def test_a_curator_decides_only_inside_their_domains(people):
    from src.corporate_memory.curation import curated_domain_ids, may_decide

    curator = people["curator"]
    assert curated_domain_ids(curator) == {"md_finance"}
    assert may_decide(curator, ["md_finance"]) is True
    assert may_decide(curator, ["md_finance", "md_data"]) is False
    assert may_decide(curator, []) is False


def test_the_type_is_offered_on_the_access_page(people):
    from app.resource_types import RESOURCE_TYPES, ResourceFamily, ResourceType

    spec = RESOURCE_TYPES[ResourceType.MEMORY_DOMAIN_CURATION]
    assert spec.family is ResourceFamily.KNOWLEDGE
    assert spec.id_format == "<memory_domain_id>"

    blocks = spec.list_blocks()
    assert len(blocks) == 1
    resource_ids = {item["resource_id"] for item in blocks[0]["items"]}
    assert resource_ids == {"md_finance", "md_data"}


def test_the_scope_is_withheld():
    from src.grant_scopes import takes_everyone_scope

    assert takes_everyone_scope("memory_domain_curation") is False
