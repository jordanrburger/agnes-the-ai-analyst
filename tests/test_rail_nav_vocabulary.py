"""Marketplace, Data Packages and Memory — the rail entry points Wave 0 dropped.

Wave 0 (2026-08) folded the standalone Marketplace, Data Packages and Memory
pages into ``/library``'s own bands (``?scope=available``,
``?section=data_package``, ``?section=memory_domain``) and, along with the
page, dropped the rail ROW that used to point at each — leaving a caller who
did not already know the query string with no way to find any of the three.

This suite pins their return as three siblings of Library in
``.rail-nav-bottom``, rendered through the SAME navigation model in both the
rail and topbar presentations (no ``nav_style`` branch — a per-item
conditional would be a second navigation model, exactly what this design
avoids), each with its own icon, and with query-string-aware active state so
a Library section deep link lights its own row and never Library's.

The three rows themselves later moved behind the ``rail_library_bands``
switch (default OFF — a production fix: they were rendering unconditionally
for every signed-in caller on every instance). This file still pins the
rows' OWN behavior when an instance turns them on, so the autouse fixture
below flips the switch for every test here; the off-by-default posture (the
Library row absorbing all four "on" states, no row ids in the markup at
all) is covered separately by ``tests/test_rail_library_bands_flag.py``.
"""

from __future__ import annotations

import re

import pytest

ITEMS = (
    ("Marketplace", "/library?scope=available", "nav-marketplace"),
    ("Data Packages", "/library?section=data_package", "nav-data-packages"),
    ("Memory", "/library?section=memory_domain", "nav-memory"),
)

LIBRARY_ID = "nav-artefacts"


@pytest.fixture(autouse=True)
def _rail_library_bands_on(monkeypatch):
    """This whole file exercises the three rows as rendered content, so it
    needs the switch that gates them ON (`app/switches.py::rail_library_bands`,
    default off) — autouse so every test class here gets it regardless of
    whether it also requests `monkeypatch` itself for `AGNES_NAV_STYLE`."""
    monkeypatch.setenv("AGNES_RAIL_LIBRARY_BANDS", "1")


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _rail(html: str) -> str:
    return html.split('<nav class="rail', 1)[1].split("</nav>", 1)[0]


def _row(rail: str, row_id: str) -> str:
    """The full `<a ...>...</a>` element carrying `id="{row_id}"`."""
    m = re.search(rf'<a\b[^>]*id="{row_id}"[^>]*>.*?</a>', rail, re.DOTALL)
    assert m, f"row id={row_id!r} not found in rail:\n{rail}"
    return m.group(0)


def _is_on(row: str) -> bool:
    m = re.search(r'class="([^"]*)"', row)
    assert m, f"row has no class attribute: {row}"
    return "on" in m.group(1).split()


def _get_library(seeded_app, path: str):
    return seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]))


class TestThreeEntriesPresent:
    """Both nav_style presentations render the same three rows."""

    @pytest.mark.parametrize("nav_style", [None, "topbar"])
    def test_all_three_present_with_href_icon_and_label(self, seeded_app, monkeypatch, nav_style):
        if nav_style:
            monkeypatch.setenv("AGNES_NAV_STYLE", nav_style)
        resp = _get_library(seeded_app, "/library")
        assert resp.status_code == 200, resp.text
        rail = _rail(resp.text)

        icons = set()
        for label, href, row_id in ITEMS:
            row = _row(rail, row_id)
            assert f'href="{href}"' in row, f"{label} row has the wrong href:\n{row}"
            assert "<svg" in row, f"{label} row has no icon"
            assert f'<span class="rail-i-label">{label}</span>' in row, f"{label} row has the wrong label"
            svg = re.search(r"<svg.*?</svg>", row, re.DOTALL).group(0)
            icons.add(svg)

        # Each of the three carries its OWN icon, not a copy-pasted one.
        assert len(icons) == 3, "Marketplace / Data Packages / Memory must not share one icon"

    @pytest.mark.parametrize("nav_style", [None, "topbar"])
    def test_grouped_beside_library_in_rail_nav_bottom(self, seeded_app, monkeypatch, nav_style):
        """Same group as Library — `.rail-nav-bottom` — and positioned right
        next to it, ahead of Agents, so the grouping itself reads as
        "Library's siblings", not standalone destinations."""
        if nav_style:
            monkeypatch.setenv("AGNES_NAV_STYLE", nav_style)
        resp = _get_library(seeded_app, "/library")
        rail = _rail(resp.text)
        bottom = rail.split('class="rail-nav rail-nav-bottom"', 1)[1]
        bottom = bottom.split('class="rail-admin"', 1)[0]  # up to the Admin group

        positions = [
            bottom.index(f'id="{LIBRARY_ID}"'),
            bottom.index('id="nav-marketplace"'),
            bottom.index('id="nav-data-packages"'),
            bottom.index('id="nav-memory"'),
        ]
        if 'href="/agents"' in bottom:
            positions.append(bottom.index('href="/agents"'))
        assert positions == sorted(positions), "Marketplace/Data Packages/Memory are not grouped beside Library"


class TestNoVocabularyBranchOnNavStyle:
    """Decision from the spec: one navigation model, not two — the three
    items must render identically regardless of `nav_style`, never gated
    behind it."""

    def test_items_render_the_same_regardless_of_nav_style(self, seeded_app, monkeypatch):
        rail_default = _rail(_get_library(seeded_app, "/library").text)
        monkeypatch.setenv("AGNES_NAV_STYLE", "topbar")
        rail_topbar = _rail(_get_library(seeded_app, "/library").text)
        for _label, _href, row_id in ITEMS:
            row_default = _row(rail_default, row_id)
            row_topbar = _row(rail_topbar, row_id)
            assert row_default == row_topbar, f"{row_id} markup differs between nav_style presentations"


class TestActiveStateReadsTheQueryString:
    """`/library?section=data_package` must light Data Packages, not
    Library — the existing `.rail-i on` logic only ever compared PATH, which
    would have lit Library for all four cases."""

    def _actives(self, seeded_app, path: str) -> set[str]:
        rail = _rail(_get_library(seeded_app, path).text)
        actives = set()
        for row_id in (LIBRARY_ID, "nav-marketplace", "nav-data-packages", "nav-memory"):
            if _is_on(_row(rail, row_id)):
                actives.add(row_id)
        return actives

    def test_bare_library_lights_only_library(self, seeded_app):
        assert self._actives(seeded_app, "/library") == {LIBRARY_ID}

    def test_scope_available_lights_only_marketplace(self, seeded_app):
        assert self._actives(seeded_app, "/library?scope=available") == {"nav-marketplace"}

    def test_section_data_package_lights_only_data_packages(self, seeded_app):
        assert self._actives(seeded_app, "/library?section=data_package") == {"nav-data-packages"}

    def test_section_memory_domain_lights_only_memory(self, seeded_app):
        assert self._actives(seeded_app, "/library?section=memory_domain") == {"nav-memory"}

    @pytest.mark.parametrize(
        "path",
        [
            "/library",
            "/library?scope=available",
            "/library?section=data_package",
            "/library?section=memory_domain",
        ],
    )
    def test_never_more_than_one_active_at_once(self, seeded_app, path):
        assert len(self._actives(seeded_app, path)) == 1, f"{path} lit more than one row"
