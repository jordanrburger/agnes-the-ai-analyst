from app.services.per_user_connections import _catalog_slug


def test_a_source_takes_the_logo_of_the_catalog_entry_at_its_url():
    assert _catalog_slug({"url": "https://mcp.notion.com/mcp", "name": "Team wiki"}) == "notion"


def test_a_source_at_another_url_falls_back_to_its_name():
    assert _catalog_slug({"url": "https://mcp.example.com/notion", "name": "Notion"}) == "notion"


def test_a_source_the_catalog_lacks_has_no_logo():
    assert _catalog_slug({"url": "https://mcp.example.com/wiki", "name": "Internal wiki"}) is None
