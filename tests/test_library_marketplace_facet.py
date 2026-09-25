"""Marketplace page filters by source marketplace.

An organization that registers one marketplace per business domain (finance,
marketing, …) needs to narrow the Marketplace page to one of them. Each
curated plugin row carries the marketplace it came from, the Filter menu offers
a "Marketplace" category listing the registered marketplaces by display name,
and a plugin's `category` lands in the Tags facet the way a store entity's
already does.
"""

from __future__ import annotations

import html
import re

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


def _marketplace_page(seeded_app) -> str:
    r = seeded_app["client"].get("/marketplace?tab=verified", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text
    return r.text


@pytest.fixture
def switch_on(monkeypatch):
    monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")


def _facet_options(page: str, cat: str) -> dict[str, str]:
    """``{value: label}`` of one Filter-menu category."""
    block = re.search(rf'<div class="fbar-cat" data-cat="{cat}">(.*?)</div>\s*</div>', page, re.DOTALL)
    assert block, f"no {cat!r} category in the Filter menu"
    return {
        html.unescape(k): html.unescape(v)
        for k, v in re.findall(
            rf'data-facet="{cat}" value="([^"]*)"><span class="fbar-menu__opt-text">([^<]*)</span>',
            block.group(1),
        )
    }


def test_marketplace_facet_lists_each_registered_marketplace(seeded_app, switch_on):
    _seed(
        [
            ("finance-mp", "Finance skills", [("budget-helper", "Data & Analytics")]),
            ("marketing-mp", "Marketing skills", [("campaign-writer", "Communication"), ("seo-audit", "Research")]),
        ]
    )
    page = _marketplace_page(seeded_app)

    assert _facet_options(page, "marketplace") == {"finance-mp": "Finance skills", "marketing-mp": "Marketing skills"}
    # Counts are rows, the number the filter leaves on screen.
    assert re.search(r'value="marketing-mp">.*?opt-n">2<', page, re.DOTALL)
    # Each row carries the value the facet slices on, and the engine knows the facet.
    assert page.count('data-marketplace="marketing-mp"') == 2
    assert page.count('data-marketplace="finance-mp"') == 1
    assert "{ key: 'marketplace', attr: 'data-marketplace', label: 'Marketplace' }" in page


def test_curated_plugin_category_is_a_tag(seeded_app, switch_on):
    _seed(
        [
            ("finance-mp", "Finance skills", [("budget-helper", "Data & Analytics")]),
            ("marketing-mp", "Marketing skills", [("campaign-writer", "Communication")]),
        ]
    )
    tags = _facet_options(_marketplace_page(seeded_app), "tag")
    assert {"Data & Analytics", "Communication"} <= set(tags)


def test_one_marketplace_offers_no_marketplace_facet(seeded_app, switch_on):
    _seed([("only-mp", "Only skills", [("a-plugin", "Research"), ("b-plugin", "Productivity")])])
    page = _marketplace_page(seeded_app)
    assert 'data-cat="marketplace"' not in page
    # The row still carries its marketplace — the facet is withheld, not the data.
    assert page.count('data-marketplace="only-mp"') == 2
