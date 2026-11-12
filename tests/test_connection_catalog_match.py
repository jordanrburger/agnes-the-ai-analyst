import pytest

from app.services.connection_popularity import source_catalog_entry


@pytest.mark.parametrize(
    ("source", "slug"),
    [
        ({"url": "https://mcp.notion.com/mcp", "name": "Team wiki"}, "notion"),
        ({"url": "https://mcp.example.com/notion", "name": "Notion"}, "notion"),
        ({"url": "https://mcp.example.com/wiki", "name": "Internal wiki"}, None),
    ],
)
def test_a_source_matches_the_catalog_by_url_then_by_name(source, slug):
    entry = source_catalog_entry(source)
    assert (entry or {}).get("slug") == slug
