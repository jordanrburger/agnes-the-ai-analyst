from __future__ import annotations


def test_list_all_narrowed_to_one_resource_returns_only_that_resources_grants(seeded_app_both):
    from src.repositories import resource_grants_repo, user_groups_repo

    grants = resource_grants_repo()
    finance = user_groups_repo().create(name="Finance", created_by="admin@test.com")["id"]
    sales = user_groups_repo().create(name="Sales", created_by="admin@test.com")["id"]
    grants.create(group_id=finance, resource_type="artifact", resource_id="a1")
    grants.create(group_id=sales, resource_type="artifact", resource_id="a1")
    grants.create(group_id=finance, resource_type="artifact", resource_id="a2")

    narrowed = grants.list_all(resource_type="artifact", resource_id="a1")

    assert sorted((r["group_id"], r["resource_type"], r["resource_id"]) for r in narrowed) == sorted(
        [(finance, "artifact", "a1"), (sales, "artifact", "a1")]
    )
    unfiltered = {(r["group_id"], r["resource_type"], r["resource_id"]) for r in grants.list_all(resource_type="artifact")}
    assert {(finance, "artifact", "a1"), (sales, "artifact", "a1"), (finance, "artifact", "a2")} <= unfiltered
    assert grants.list_all(resource_type="artifact", resource_id="missing") == []
