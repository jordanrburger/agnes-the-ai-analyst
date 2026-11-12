"""Marketplace page filters by source marketplace.

An organization that registers one marketplace per business domain (finance,
marketing, …) browses the Marketplace page by it. Each curated plugin row
carries the marketplace it came from; the Filter menu's first category,
Marketplace, names the registered marketplaces (the bundled one last, as
"From <instance name>") — in the menu rather than at rest, because an
organization can register tens of them. Each card's meta line names its
marketplace, and a plugin's `category` lands in the Tags facet the way a
store entity's already does.
"""

from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed(marketplaces: list[tuple[str, str, list[tuple[str, str]]]]) -> None:
    """Register marketplaces ``(id, display name, [(plugin, category)])`` and
    grant every plugin to a group ``analyst1`` is in."""
    from src.db import get_system_db
    from src.repositories.marketplace_registry import MarketplaceRegistryRepository
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        group = UserGroupsRepository(conn).create(name="facet-group", created_by="test")
        UserGroupMembersRepository(conn).add_member("analyst1", group["id"], source="admin")
        for mid, name, plugins in marketplaces:
            MarketplaceRegistryRepository(conn).register(
                id=mid,
                name=name,
                url=f"https://example.com/{mid}.git",
                curator_name="C",
                curator_email="c@example.com",
            )
            for plugin, category in plugins:
                conn.execute(
                    "INSERT OR REPLACE INTO marketplace_plugins (marketplace_id, name, description, category)"
                    " VALUES (?, ?, ?, ?)",
                    [mid, plugin, f"{plugin} description", category],
                )
                ResourceGrantsRepository(conn).create(
                    group_id=group["id"],
                    resource_type="marketplace_plugin",
                    resource_id=f"{mid}/{plugin}",
                    assigned_by="test",
                )
    finally:
        conn.close()


def _marketplace_rows(seeded_app) -> list[dict]:
    r = seeded_app["client"].get(
        "/api/library/page", params={"destination": "marketplace"}, headers=_auth(seeded_app["analyst_token"])
    )
    assert r.status_code == 200, r.text
    return [row["page"] for section in r.json()["sections"] for row in section["rows"]]


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")


def test_marketplace_facet_lists_each_registered_marketplace(seeded_app, switch_on):
    _seed(
        [
            ("finance-mp", "Finance skills", [("budget-helper", "Data & Analytics")]),
            ("marketing-mp", "Marketing skills", [("campaign-writer", "Communication"), ("seo-audit", "Research")]),
        ]
    )
    rows = _marketplace_rows(seeded_app)
    keys = [row["marketplace_key"] for row in rows if row["marketplace_key"]]
    assert keys.count("marketing-mp") == 2
    assert keys.count("finance-mp") == 1
    assert {row["marketplace_key"]: row["marketplace_label"] for row in rows if row["marketplace_key"]} == {
        "finance-mp": "Finance skills",
        "marketing-mp": "Marketing skills",
    }


def test_curated_plugin_category_is_a_tag(seeded_app, switch_on):
    _seed(
        [
            ("finance-mp", "Finance skills", [("budget-helper", "Data & Analytics")]),
            ("marketing-mp", "Marketing skills", [("campaign-writer", "Communication")]),
        ]
    )
    tags = {tag for row in _marketplace_rows(seeded_app) for tag in row["tags"]}
    assert {"Data & Analytics", "Communication"} <= tags


def test_store_items_are_filed_under_the_flea_market(seeded_app, switch_on):
    import uuid

    from src.repositories import store_entities_repo

    store_entities_repo().create(
        id=uuid.uuid4().hex,
        owner_user_id="analyst1",
        owner_username="analyst1",
        type="skill",
        name="flea-skill",
        description="flea-skill description",
        category="Productivity",
        version="1.0.0",
        visibility_status="approved",
    )
    _seed([("team-tools", "Flea Market", [("budget-helper", "Data & Analytics")])])
    rows = _marketplace_rows(seeded_app)
    assert {row["type_key"]: row["marketplace_label"] for row in rows} == {
        "skill": "Flea Market",
        "plugin": "Flea Market (team-tools)",
    }
    assert [row["meta_text"] for row in rows if row["type_key"] == "plugin"] == ["Flea Market (team-tools)"]
