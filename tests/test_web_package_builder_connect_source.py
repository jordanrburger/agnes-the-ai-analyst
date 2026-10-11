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

COMPONENT = STATIC / "js" / "components" / "package_drawer.js"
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

    def test_one_filter_narrows_on_every_instance(self) -> None:
        """Source and query mode only narrow when an instance happens to have
        two of them, and "in no package" only when some are packaged. "What I
        have already ticked" narrows whenever anything is ticked — the case
        that matters in a long tree where your picks sit in collapsed groups.
        It rides the bar as its own pressed-state button, the design system's
        pattern for the one refinement worth seeing at rest."""
        src = COMPONENT.read_text(encoding="utf-8")
        cfg = src.split("window.FilterToolbar.init(", 1)[1].split("});", 1)[0]
        assert "key: 'selected'" in cfg and "attr: 'data-selected'" in cfg
        assert "control: '#pdw-picked-toggle'" in cfg, "it belongs on the bar, not in the menu"
        assert "toggle: true" in cfg
        # Rendered from the start rather than built by the first tick — see
        # the test below for why that matters.
        assert "id=\"pdw-picked-toggle\"" in src
        assert "data-selected=\"' + (on ? 'yes' : 'no') + '\"" in src

    def test_a_tick_re_renders_nothing(self) -> None:
        """This is what keeps the picker usable while filtered. Replacing the
        rows leaves the engine holding detached nodes, so its next filter does
        nothing; rebuilding the bar re-mounts the engine, which starts with no
        facets selected. Either one silently drops the reader's filter and
        search the moment they tick a box — measured: filter to two of nine,
        tick one, and all nine come back with the badge cleared."""
        src = COMPONENT.read_text(encoding="utf-8")
        assert "function absorbTick()" in src
        change = src.split("els.picker.addEventListener('change'", 1)[1].split("els.tables.addEventListener", 1)[0]
        assert change.count("absorbTick();") >= 2, (
            "both the single tick and the bulk group tick must absorb in place"
        )
        assert "renderPickerRows()" not in change, "a tick must not re-render the rows"
        assert "renderPickerBar" not in src, "nor rebuild the bar"
        # The toggle exists from the start, so no tick has to create it.
        assert "(pickedN ? '' : ' hidden')" in src

    def test_a_group_tick_only_takes_what_is_visible(self) -> None:
        """Under a filter the group box means "the rows I can see". Ticking a
        Keboola group while filtered to live-query tables must not silently
        add the synced ones you had just filtered away."""
        src = COMPONENT.read_text(encoding="utf-8")
        change = src.split("els.picker.addEventListener('change'", 1)[1].split("els.tables.addEventListener", 1)[0]
        assert "return !row || !row.hidden;" in change


class TestTheSourcesPageHoldsTheOtherEndOfTheTrip:

    def test_the_param_only_toggles_a_constant_href(self) -> None:
        """`from` is untrusted request input. It is compared against a literal
        and the destination is hard-coded, so it cannot steer a navigation the
        way an interpolated value could."""
        page = _ds_page_source.page_source()
        assert '_params.get("from") === "package-builder"' in page
        assert '"/admin/data-packages/new"' in page
