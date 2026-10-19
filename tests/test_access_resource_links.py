from app.api.access import _resource_href


def test_a_personal_connection_links_to_its_card_on_settings():
    item = {"scope": "per_user", "enabled": True}
    assert _resource_href("mcp_source", "src_notion", item) == "/settings/connections?source=src_notion"


def test_a_shared_or_disabled_connection_has_no_link():
    assert _resource_href("mcp_source", "src_wiki", {"scope": "shared", "enabled": True}) is None
    assert _resource_href("mcp_source", "src_old", {"scope": "per_user", "enabled": False}) is None


def test_a_data_package_links_to_its_catalog_page():
    assert _resource_href("data_package", "pkg_1", {"slug": "sales"}) == "/catalog/p/sales"
