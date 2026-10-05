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
    # First in the menu: on this page it is the question people browse by.
    assert page.index('<div class="fbar-cat" data-cat="marketplace">') < page.index(
        '<div class="fbar-cat" data-cat="tag">'
    )
    # Counts are rows, the number the filter leaves on screen.
    assert re.search(r'value="marketing-mp">.*?opt-n">2<', page, re.DOTALL)
    # Each row carries the value the facet slices on, and the engine knows the facet.
    assert page.count('data-marketplace="marketing-mp"') == 2
    assert page.count('data-marketplace="finance-mp"') == 1
    assert "{ key: 'marketplace', attr: 'data-marketplace', label: 'Marketplace' }" in page
    # The choice rides the URL so a team can share a link to its own shelf.
    assert "function syncMarketplaceUrl()" in page


def test_card_meta_names_the_marketplace(seeded_app, switch_on):
    _seed(
        [
            ("finance-mp", "Finance skills", [("budget-helper", "Data & Analytics")]),
            ("marketing-mp", "Marketing skills", [("campaign-writer", "Communication")]),
        ]
    )
    page = _marketplace_page(seeded_app)
    assert 'data-meta="Finance skills"' in page
    # The category moved to the tag pill; it no longer doubles on the meta line.
    assert 'data-meta="Data &amp; Analytics"' not in page


def test_builtin_marketplace_is_named_after_the_instance_and_sorts_last(seeded_app, switch_on, monkeypatch):
    from app import instance_config
    from src.db import get_system_db
    from src.repositories.marketplace_registry import MarketplaceRegistryRepository

    # `is_builtin` is fixed at first insert, so the built-in row goes in first.
    conn = get_system_db()
    try:
        MarketplaceRegistryRepository(conn).register(
            id="aaa-builtin",
            name="Agnes Built-in",
            url="https://example.com/aaa-builtin.git",
            curator_name="C",
            curator_email="c@example.com",
            is_builtin=True,
        )
    finally:
        conn.close()

    _seed(
        [
            ("aaa-builtin", "Agnes Built-in", [("starter-kit", "Productivity")]),
            ("zeta-mp", "Zeta team", [("zeta-tool", "Research")]),
        ]
    )

    # A white-labelled instance: members know it by its own name, not the product's.
    monkeypatch.setattr(instance_config, "get_instance_name", lambda: "Example Analyst")
    page = _marketplace_page(seeded_app)
    assert list(_facet_options(page, "marketplace").values()) == ["Zeta team", "From Example Analyst"]
    assert 'data-meta="From Example Analyst"' in page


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
    assert '<div class="fbar-cat" data-cat="marketplace">' not in page
    # The row still carries its marketplace — the facet is withheld, not the data.
    assert page.count('data-marketplace="only-mp"') == 2


def test_unnarrowed_library_offers_it_after_tags(seeded_app, monkeypatch):
    """With the switch off, /library is the one page plugins live on, beside
    files, data and skills: the facet is offered there too, but as one
    refinement among the others, not ahead of them."""
    monkeypatch.delenv("AGNES_NAMED_BROWSE_DESTINATIONS", raising=False)
    _seed(
        [
            ("finance-mp", "Finance skills", [("budget-helper", "Data & Analytics")]),
            ("marketing-mp", "Marketing skills", [("campaign-writer", "Communication")]),
        ]
    )
    r = seeded_app["client"].get("/library", headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 200, r.text
    page = r.text
    assert _facet_options(page, "marketplace") == {"finance-mp": "Finance skills", "marketing-mp": "Marketing skills"}
    assert page.index('<div class="fbar-cat" data-cat="tag">') < page.index(
        '<div class="fbar-cat" data-cat="marketplace">'
    )
