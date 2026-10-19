import pytest

from app.services.per_user_connections import _catalog_slug


@pytest.mark.parametrize(
    ("source", "slug"),
    [
        ({"url": "https://mcp.notion.com/mcp", "name": "Team wiki"}, "notion"),
        ({"url": "https://mcp.example.com/notion", "name": "Notion"}, "notion"),
        ({"url": "https://mcp.example.com/wiki", "name": "Internal wiki"}, None),
    ],
)
def test_a_source_takes_its_logo_from_the_catalog_by_url_then_by_name(source, slug):
    assert _catalog_slug(source) == slug
