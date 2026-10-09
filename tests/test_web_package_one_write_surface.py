"""Writing a Data Package: ONE surface, reached from three places.

The form itself was already a single component — but it was mounted in three
chromes, and which one you got depended on where you noticed the package:

  * a full builder PAGE (`/admin/data-packages/new|{id}/edit`), from the
    Library's "+ New";
  * a right-side DRAWER over the admin grid, for both "+ New package" and the
    per-row "Edit";
  * a third copy of the same drawer opened from the Library's own package
    detail page, a READING page.

Plus the package's own admin page carried two more editors of its own — an
add-tables drawer and a share drawer, each writing directly.

So one object had four ways in, three looked like different products, and the
page whose job is "who does this actually reach" was also the page that changed
it. What this suite pins:

  * the builder returns you to the lens that sent you (`?from=`), against a
    whitelist, because that value lands in a `location.href`;
  * the drawer survives for exactly one case: mid-sentence on /admin/tables,
    assigning a table to a package that does not exist yet, where losing the
    page you are on is the whole cost;
  * the retired add-tables drawer's PICKER controls moved into the builder
    rather than dying with it — the consolidation must not cost the better
    picker;
  * the controls the shared field rules do not cover stay dressed in the
    shared sheet, not re-invented per page.
"""

from __future__ import annotations

import re
from pathlib import Path
STATIC = Path("app/web/static")

COMPONENT = STATIC / "js" / "components" / "package_drawer.js"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


class TestTheComponentExists:

    def test_the_create_response_carries_only_an_id_so_the_name_rides_along(self) -> None:
        """`POST /api/admin/data-packages` answers `{id}` and nothing else.

        A callback reading `pkg.name` off that body gets `undefined` — which is
        what the chip and the toast used to show ('Data Package "undefined"
        created'). The component must hand the caller what it SENT plus the id.
        """
        src = COMPONENT.read_text(encoding="utf-8")
        assert "var pkg = { id: created.id, name: name, slug: slug };" in src


class TestTheTablesLensKeepsTheEntryPointsAndDropsTheMarkup:

    def test_the_component_and_its_two_entry_points_stay(self, seeded_app) -> None:
        c = seeded_app["client"]
        html = c.get("/admin/tables", headers=_auth(seeded_app["admin_token"])).text
        assert "js/components/package_drawer.js" in html
        assert "css/package_drawer.css" in html
        # `?new_package=1` — the legacy catalog CTA lands here with it.
        assert "new_package" in html
        # The chip-input's "+ Create new" tail row, which must keep the host so
        # the new package comes back as a chip on the table being edited.
        assert "chip-create" in html
        assert "chipHost: host" in html


class TestThePackagePageReadsAndDoesNotWrite:

    def test_the_builder_hands_back_the_lens_that_sent_it(self, seeded_app) -> None:
        """`?from=` is request input that lands in a `location.href`, so it is
        resolved against a whitelist server-side. An unknown value must fall
        back, never be echoed."""
        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])
        assert '"/admin/data-packages"' in c.get("/admin/data-packages/new?from=admin", headers=auth).text
        assert '"/library"' in c.get("/admin/data-packages/new", headers=auth).text
        evil = c.get("/admin/data-packages/new?from=https://evil.example.com", headers=auth).text
        assert "evil.example.com" not in evil


class TestThePickerKeptWhatTheRetiredDrawerHad:
    """The add-tables drawer this change deleted had the better picker.

    It filtered ~500 registered tables by source, by query mode and by "in no
    package yet", and sorted them five ways; the builder's picker had a search
    box and a project › bucket tree. Consolidating onto one write surface must
    not quietly cost the controls that made composing a large package
    possible, so they moved into the builder.
    """

    def test_the_registry_endpoint_supplies_that_flag(self, seeded_app) -> None:
        c = seeded_app["client"]
        body = c.get("/api/admin/registry", headers=_auth(seeded_app["admin_token"])).json()
        for row in body["tables"]:
            assert "packaged" in row, f"{row['id']} carries no packaged flag"
            assert isinstance(row["packaged"], bool)


def _page_src() -> str:
    return (STATIC / "css" / "admin_data_packages.css").read_text(encoding="utf-8")


def _decommented() -> str:
    """The page source (markup + sheet) with CSS comments stripped.

    Not cosmetic: the narrow block's own comment explains why `display: none`
    is wrong there, and a naive substring check reads that prose as the
    declaration it warns about.
    """
    src = _page_src()
    return re.sub(r"/\*.*?\*/", "", src, flags=re.DOTALL)


def _narrow_block() -> str:
    """The `@container` block that drops the Category column."""
    src = _decommented()
    start = src.index("@container adp-table")
    return src[start : src.index("\n  }", start)]


class TestTheGridsTableStaysInsideThePage:
    """The five-column package table has to FIT its column, not just scroll.

    `.data-table-wrap` scrolls its own overflow (style-custom.css, #1707 A6),
    and that alone was not enough here. `.adp-row__desc` is `nowrap` +
    ellipsis, and under `table-layout: auto` a nowrap cell never ellipsises —
    the browser widens the COLUMN to the whole sentence instead. Measured at
    1440px: 1173px for the Package column, 1627px of table inside a 1204px
    box, "Shared with" cut in half and the Edit button 400px past the right
    edge, behind a nested scrollbar macOS does not paint until you are
    already scrolling.

    `table-layout: fixed` turns the ellipsis on and makes the <colgroup>
    binding — the same fix /admin/users, /admin/tables and the Library table
    already carry — with a `min-width` floor under it and the Actions column
    pinned for the widths below that floor.
    """

    def test_the_table_is_sized_by_its_colgroup_not_by_its_longest_sentence(
        self,
    ) -> None:
        src = _page_src()
        assert "table-layout: fixed" in src
        # The floor: fixed layout divides whatever width it is given, so
        # without one a narrow window shrinks Actions below its own button
        # instead of handing the overflow to the wrap. 720px is the FOUR
        # column floor — see the responsive test below for why five is not
        # what has to fit.
        assert "min-width: 720px" in src

    def test_a_narrow_table_drops_a_column_instead_of_scrolling(self) -> None:
        """Every cue for a cut table is a consolation prize. The reader came
        to read an index, not to scroll one sideways, so below the width where
        five columns fit the table gives up its least load-bearing column and
        goes on fitting — Category, the only decorative column here, which
        survives as a filter above the table and in full on the package's own
        page.

        A CONTAINER query, because what decides this is the width of the
        column the table sits in — the viewport minus a 200px sidebar that
        itself disappears at 820px. A viewport breakpoint would be a guess at
        that arithmetic, wrong on both sides of the sidebar's collapse."""
        src = _page_src()
        assert "container-type: inline-size" in src
        assert "@container adp-table (max-width: 900px)" in src

    def test_the_dropped_column_collapses_rather_than_leaves_the_row(self) -> None:
        """`display: none` on the cells shifts every cell after them one
        column left — the <colgroup> maps by position, so Shared with
        inherited the zeroed column (measured at 0px) and Actions took its
        32%. The cells have to stay in flow and give up what occupies space
        instead."""
        narrow = _narrow_block()
        assert "display: none" not in narrow.split(".adp-cell--cat > *")[0], (
            "the collapsed column uses `display: none` on its cells, which "
            "re-maps every column after it"
        )
        assert "font-size: 0" in narrow, (
            "the <th>'s label is a bare text node — `> * { display: none }` "
            "cannot reach it, so the header would still print 'Category'"
        )

    def test_both_width_sets_sum_to_a_hundred(self) -> None:
        """Under `table-layout: fixed` a colgroup summing to less than 100
        does NOT scale back up in proportion: Chrome hands the whole
        remainder to the LAST column — measured as 206px of Actions beside a
        107px 'Shared with' reading 'Not sh…'."""
        src = _decommented()
        wide = re.findall(r"\.adp-table \.adp-col--\w+ \{ width: (\d+)%", src)
        assert wide and sum(int(v) for v in wide[:5]) == 100, f"five-column set: {wide[:5]}"
        narrow = re.findall(r"width: (\d+)%", _narrow_block())
        # Category's own `width: 0` carries no unit and is excluded.
        assert narrow and sum(int(v) for v in narrow) == 100, f"four-column set: {narrow}"

    def test_the_chip_is_capped_by_its_cell_not_by_a_fraction_of_it(self) -> None:
        """`max-width: 60%` of a ~100px column was 41px of pill around 58px of
        text, so the words hung outside their own tint."""
        src = _page_src()
        chip = src[src.index("  .adp-chip {") : src.index("  .adp-chip svg")]
        assert "max-width: 100%" in chip
        assert "max-width: 60%" not in chip
