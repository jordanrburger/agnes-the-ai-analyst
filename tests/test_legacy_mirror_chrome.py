"""The `/_legacy` mirror must render with the chrome of the page it mirrors.

A flipped page keeps its Jinja twin at `/_legacy<path>`. The navigation derives
its active item from `request.url.path`, so on the mirror every highlight went
dark and the section tab strip vanished — making the side-by-side comparison a
comparison of two chromes rather than of two renderers.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.web.legacy_mirror import LEGACY_MIRROR_PREFIX, canonical_chrome_path
from app.web.router import templates

TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"
# partial -> the nav state it derives from the request path
NAV_PARTIALS = {
    "_admin_nav.html": "the admin sidebar's active item",
    "_admin_tabs.html": "the section tab strip",
    "_app_rail.html": "the app rail's admin/builder state",
}


@pytest.mark.parametrize(
    "path, expected",
    [
        ("/admin/knowledge-digests", "/admin/knowledge-digests"),
        ("/_legacy/admin/knowledge-digests", "/admin/knowledge-digests"),
        ("/_legacy/", "/"),
        ("/_legacy", "/"),
        # only the prefix as a whole path segment — a page that merely starts
        # with those characters is its own page, not a mirror
        ("/_legacyish/admin", "/_legacyish/admin"),
        ("/admin/_legacy/x", "/admin/_legacy/x"),
        ("/", "/"),
    ],
)
def test_canonical_chrome_path(path: str, expected: str) -> None:
    assert canonical_chrome_path(path) == expected


def test_chrome_path_is_a_jinja_global() -> None:
    assert templates.env.globals["chrome_path"] is canonical_chrome_path


@pytest.mark.parametrize("partial, what", sorted(NAV_PARTIALS.items()))
def test_nav_partials_normalize_the_request_path(partial: str, what: str) -> None:
    text = (TEMPLATES / partial).read_text(encoding="utf-8")
    raw = text.count("request.url.path")
    wrapped = text.count("chrome_path(request.url.path)")
    assert raw and raw == wrapped, (
        f"{partial} derives {what} from a raw request.url.path. Wrap it in "
        f"chrome_path(...) so a page served from {LEGACY_MIRROR_PREFIX} renders "
        "with the chrome of the page it mirrors."
    )
