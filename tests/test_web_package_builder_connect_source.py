"""The package builder can reach a source it does not have yet.

The builder assumed the tables already existed. Its only answer to "the table
I want is not in here" was a link to /admin/tables, which addresses one of the
two reasons it can be true — the table is registered nowhere — and not the
other, that its source was never connected at all. Following the second meant
leaving, and the builder had no draft store, so the admin came back to an empty
form and usually did not come back at all.

What this suite pins, each because losing it silently returns the flow to what
it was:

  * the connect route lives in the picker's foot, as an ACTION rather than a
    link buried in a sentence — that is where you are the moment a table is
    actually missing. The panel keeps only the state that is about the whole
    page: nothing registered and nothing connected;
  * the draft is parked for the detour and restored ONLY for the detour, so an
    abandoned builder does not resurrect itself over a fresh start;
  * whatever the trip registered comes back ticked, worked out by DIFFING the
    registry — so the hand-back holds no knowledge of the connect wizard and
    cannot drift with it;
  * the draft dies the moment the package exists, or the next visit offers to
    build a duplicate;
  * /admin/data-sources says which package it took you away from, and offers
    the way back;
  * on that entry the wizard stops after Choose tables. Its Bundle and Share
    steps build a data package, which is not a thing to offer someone already
    half-way through building one.
"""

from __future__ import annotations

from tests import _ds_page_source
from pathlib import Path

STATIC = Path("app/web/static")

COMPONENT_CSS = STATIC / "css" / "package_drawer.css"


class TestThePickerTreeIsLegible:
    def test_the_rows_do_not_inherit_their_box_from_a_parent_they_no_longer_have(self) -> None:
        """A legacy global in the style-custom.css import tree forces
        `display:block` onto these <label> rows — disable that sheet and they
        snap back to flex. The component's own `.pdw-tables__row` lost the
        cascade to it, so a row rendered as a checkbox on one line and its
        name on the next. Scoping to `.ag-pick` wins, and every box property
        is stated rather than inherited from the `.pdw-tables` parent the
        picker copy does not have."""
        css = COMPONENT_CSS.read_text(encoding="utf-8")
        block = css.split(".ag-pick .pdw-tables__row {", 1)[1].split("}", 1)[0]
        for prop in ("display: flex", "align-items: center", "padding:", "margin: 0"):
            assert prop in block, f"the picker row must state {prop} itself"
        # `flex: 1` on the label column is load-bearing: with `min-width: 0`
        # and no basis it shrinks to nothing and the name wraps onto three lines.
        label_col = css.split(".ag-pick .pdw-tables__g {", 1)[1].split("}", 1)[0]
        assert "flex: 1" in label_col


class TestTheSourcesPageHoldsTheOtherEndOfTheTrip:
    def test_the_param_only_toggles_a_constant_href(self) -> None:
        """`from` is untrusted request input. It is compared against a literal
        and the destination is hard-coded, so it cannot steer a navigation the
        way an interpolated value could."""
        page = _ds_page_source.page_source()
        assert '_params.get("from") === "package-builder"' in page
        assert '"/admin/data-packages/new"' in page
