"""GET /documentation/api — curated API guide page.

Auth-gated (any logged-in user, NO admin requirement — same audience
rationale as /marketplace/format-guide), renders docs/api-reference.md.
"""

from __future__ import annotations


def test_api_guide_requires_login(seeded_app):
    """Anonymous user does not get the page."""
    client = seeded_app["client"]
    r = client.get("/documentation/api", follow_redirects=False)
    assert r.status_code in (302, 303, 307, 401)
