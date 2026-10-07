"""The `/_legacy<path>` mirror prefix, and what the chrome should make of it.

Project: Agnes — platform for analyzing structured data with extraction,
  facts, and semantic search; operates offline, in-app.
Module: app/web/legacy_mirror.py
Deps:   none
Tested: tests/test_legacy_mirror_chrome.py

Every page flipped to React keeps its Jinja rendering at `/_legacy<path>` so
the two can be compared side by side. The comparison is only worth anything if
the chrome around them matches: the navigation derives its active item from
`request.url.path`, so on the mirror every highlight went dark and the section
tab strip disappeared — the parity reviewer saw a different page, not a
different renderer.

`canonical_chrome_path` strips the prefix for *nav-state derivation only*. The
browser URL is untouched, so a rollback, a bookmark and the parity gates can
all still address the mirror directly.
"""

from __future__ import annotations

from typing import Final

LEGACY_MIRROR_PREFIX: Final = "/_legacy"


def canonical_chrome_path(path: str) -> str:
    """The path the navigation should light up for — the mirror's twin, or `path`."""
    if path == LEGACY_MIRROR_PREFIX:
        return "/"
    if path.startswith(LEGACY_MIRROR_PREFIX + "/"):
        return path[len(LEGACY_MIRROR_PREFIX) :]
    return path


def is_legacy_mirror_path(path: str) -> bool:
    return canonical_chrome_path(path) != path
