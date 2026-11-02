"""One tab strip, four pages — pinned on the STYLESHEETS, not on a screenshot.

Four copies of one look had drifted apart, which is why People and Access did
not match Data while using the same component:

  * `.tab-strip` in `style-custom.css`, on LEGACY tokens (`--primary`,
    `--text-secondary`, `--border`) — People and Access;
  * `.tab-flow__item` in `admin_page.css`, on `--ds-` tokens — Data;
  * a page-local rewrite in `library.html` re-underlining a pill segmented
    control — Library.

The third is the tell: the Library's block opens by explaining that its tabs
should be "underlined rather than pilled", which is a description of the
component it was not using. A component nobody can reach from their page gets
rewritten in place, and then there are four.

There is now one definition, in the global component sheet — global because
Library is not an admin page and cannot reach `admin_page.css`. The flow
variant keeps its arrows and its divider; those are connectors, not items.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

CSS = Path(__file__).resolve().parents[1] / "app" / "web" / "static"
COMPONENTS = CSS / "css" / "components.css"
TEMPLATES = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"


def _blocks(text: str, selector: str) -> list[str]:
    """Every rule block whose SELECTOR list mentions `selector`.

    Comments are stripped first. Without that, the prose explaining where a
    rule went ("its rules moved to components.css") reads as part of the next
    block's selector, and the check reports a rule that is not there — which
    is how a guard ends up failing for a reason that has nothing to do with
    what it guards.
    """
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    out = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
        if selector in m.group(1):
            out.append(m.group(0))
    return out


class TestEveryStripUsesIt:
    @pytest.mark.parametrize(
        "template,marker",
        [
            ("_admin_tabs.html", "tab-strip__item tab-flow__item"),
        ],
    )
    def test_the_strip_carries_the_shared_classes(self, template, marker):
        assert marker in (TEMPLATES / template).read_text()
