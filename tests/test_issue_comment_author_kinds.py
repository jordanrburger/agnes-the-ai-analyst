"""The three author kinds, and the two sets derived from them.

Nothing constrains ``issue_comments.author_kind`` at the database level, so
``COMMENT_AUTHOR_KINDS`` is the only authority over what may be stored. It had
none until 2026-09-22: its last reader was replaced and it became documentation
that nothing checked, which is how a fourth value gets added to one place and
silently accepted nowhere. These are cheap and they are what make it an
authority again.

The third kind exists because three parties share a report's thread, not two:
the reporter, an administrator of THIS instance (on a customer-run one, the
customer's own staff), and whoever answers on the support tracker. One word for
the last two badged a tracker agent's reply **Admin** to a reporter who has no
account on anything that person administers.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from src.models.issue_reports import (
    COMMENT_AUTHOR_KINDS,
    OUTBOUND_AUTHOR_KINDS,
    OUTBOUND_AUTHOR_KINDS_SQL,
    WIRE_AUTHOR_KINDS,
)

PAGES_JS = Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "issue_pages.js"


def test_every_kind_the_wire_maps_to_is_a_kind_that_can_be_stored():
    """The receiver translates rather than re-derives, so what it produces has
    to land inside the stored vocabulary. Without this, a new wire word could
    map to a value no page, query or index knows about."""
    assert set(WIRE_AUTHOR_KINDS.values()) <= set(COMMENT_AUTHOR_KINDS)


def test_every_kind_the_queue_may_send_is_a_kind_that_can_be_stored():
    assert set(OUTBOUND_AUTHOR_KINDS) <= set(COMMENT_AUTHOR_KINDS)


def test_the_tracker_side_kind_is_never_sent_back_to_the_tracker():
    """`support` means the comment ARRIVED from the tracker. Sending it back
    would put the tracker's own words on its own ticket twice."""
    assert "support" in COMMENT_AUTHOR_KINDS
    assert "support" not in OUTBOUND_AUTHOR_KINDS


def test_the_sql_fragment_names_exactly_the_sendable_kinds():
    """The fragment is what the queue query, the overtake guard and the
    partial index all carry. Composed from the tuple so a fourth kind is one
    edit rather than three, and asserted here so the composition cannot drift
    into something the planner reads differently."""
    assert OUTBOUND_AUTHOR_KINDS_SQL == "author_kind IN ('reporter', 'admin')"
    assert set(re.findall(r"'([a-z_]+)'", OUTBOUND_AUTHOR_KINDS_SQL)) == set(OUTBOUND_AUTHOR_KINDS)


def test_the_page_has_a_badge_and_a_side_for_every_kind():
    """The badge and the alignment come from one table in `issue_pages.js`. A
    kind missing from it renders as "Other", which is correct for a value the
    page has never heard of and wrong for one this repo defines."""
    src = PAGES_JS.read_text(encoding="utf-8")
    table = src[src.index("var COMMENT_FACETS = {") : src.index("var UNKNOWN_FACET")]
    for kind in COMMENT_AUTHOR_KINDS:
        assert re.search(rf"^\s+{kind}: {{", table, re.MULTILINE), f"{kind} has no facet"


def test_the_internal_table_describes_every_kind_to_the_sql_writer():
    """`agnes_issue_comments` is queryable in the product, and the column
    description is what the SQL-writing layer reads. Listing two of three
    kinds answered "show me support's replies" with a filter matching
    nothing."""
    from connectors.internal.access import INTERNAL_TABLES

    described = next(
        t.column_descriptions["author_kind"] for t in INTERNAL_TABLES if t.registry_id == "agnes_issue_comments"
    )
    for kind in COMMENT_AUTHOR_KINDS:
        assert kind in described, f"{kind} is not described to the SQL writer"


def test_the_kinds_are_json_safe_identifiers():
    """They cross a wire, land in a URL-free JSON payload and are interpolated
    into SQL by `OUTBOUND_AUTHOR_KINDS_SQL`. A value needing an escape in any
    of the three is a value this vocabulary should not hold."""
    for kind in COMMENT_AUTHOR_KINDS:
        assert re.fullmatch(r"[a-z_]+", kind), kind
        assert json.dumps(kind) == f'"{kind}"'
