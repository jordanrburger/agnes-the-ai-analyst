from __future__ import annotations

import pytest

from tests.remote import _corpus_agnes_data as data
from tests.remote._client import brief, json_or_none

pytestmark = pytest.mark.remote


@pytest.fixture(scope="module")
def memory_domains(admin, seeder, remote_config) -> dict[str, str]:
    domains: dict[str, str] = {}
    for domain in data.memory_domains(remote_config.slug_prefix):
        response = admin.post("/api/admin/memory-domains", json=domain)
        assert response.status_code == 201, f"create memory domain; {brief(response)}"
        domain_id = (json_or_none(response) or {})["id"]
        domains[domain["slug"]] = domain_id
        seeder.register_cleanup(
            f"memory domain {domain['slug']}", data.delete_action(admin, f"/api/admin/memory-domains/{domain_id}")
        )
    return domains


def test_memory_domains_are_listed(memory_domains, admin):
    response = admin.get("/api/memory/domains")
    assert response.status_code == 200, f"list memory domains; {brief(response)}"
    slugs = {d.get("slug") for d in (json_or_none(response) or {}).get("domains") or []}
    missing = sorted(set(memory_domains) - slugs)
    assert not missing, f"created memory domains not listed: {missing}"
