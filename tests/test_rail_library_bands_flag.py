"""``rail_library_bands`` — the Marketplace/Data Packages/Memory rail rows
are opt-in, not unconditional (production fix).

Since the rail redesign, ``_app_rail.html`` drew three rows — Marketplace
(``id="nav-marketplace"``), Data Packages (``id="nav-data-packages"``) and
Memory (``id="nav-memory"``) — for every signed-in caller on every instance,
unconditionally. They are Library BANDS, not separate destinations
(``/library?scope=available``, ``?section=data_package``,
``?section=memory_domain``; see ``tests/test_rail_nav_vocabulary.py`` for the
rows' own behavior once turned on), so this suite pins the opposite: with
the ``rail_library_bands`` switch at its default (off, ``app/switches.py``),
none of the three rows render, the band URLs stay reachable, and the rail's
Library row lights up for all of them instead of lighting nothing.
"""

from __future__ import annotations

import re

ROW_IDS = ("nav-marketplace", "nav-data-packages", "nav-memory")
LIBRARY_ID = "nav-artefacts"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _get_library(seeded_app, path: str = "/library"):
    return seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]))


def _rail(html: str) -> str:
    return html.split('<nav class="rail', 1)[1].split("</nav>", 1)[0]


def _row(rail: str, row_id: str) -> str:
    """The full `<a ...>...</a>` element carrying `id="{row_id}"`, or None."""
    m = re.search(rf'<a\b[^>]*id="{row_id}"[^>]*>.*?</a>', rail, re.DOTALL)
    return m.group(0) if m else None


def _is_on(row: str) -> bool:
    m = re.search(r'class="([^"]*)"', row)
    assert m, f"row has no class attribute: {row}"
    return "on" in m.group(1).split()


class TestFlagOffByDefault:
    """The default posture: no admin/env override, no rows."""

    def test_default_render_carries_none_of_the_three_ids(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_RAIL_LIBRARY_BANDS", raising=False)
        resp = _get_library(seeded_app)
        assert resp.status_code == 200, resp.text
        rail = _rail(resp.text)
        for row_id in ROW_IDS:
            assert f'id="{row_id}"' not in rail, f"{row_id} rendered while rail_library_bands is off"

    def test_library_row_still_renders(self, seeded_app, monkeypatch):
        """Hiding the three siblings must not take Library itself down with them."""
        monkeypatch.delenv("AGNES_RAIL_LIBRARY_BANDS", raising=False)
        rail = _rail(_get_library(seeded_app).text)
        assert _row(rail, LIBRARY_ID) is not None


class TestFlagOnRestoresTheRows:
    """The documented override path: AGNES_RAIL_LIBRARY_BANDS=1."""

    def test_env_override_restores_all_three(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_RAIL_LIBRARY_BANDS", "1")
        rail = _rail(_get_library(seeded_app).text)
        for row_id in ROW_IDS:
            row = _row(rail, row_id)
            assert row is not None, f"{row_id} missing although rail_library_bands=1"

    def test_off_then_on_is_a_clean_flip(self, seeded_app, monkeypatch):
        """Same request, same caller — only the switch differs."""
        monkeypatch.delenv("AGNES_RAIL_LIBRARY_BANDS", raising=False)
        rail_off = _rail(_get_library(seeded_app).text)
        assert all(_row(rail_off, row_id) is None for row_id in ROW_IDS)

        monkeypatch.setenv("AGNES_RAIL_LIBRARY_BANDS", "1")
        rail_on = _rail(_get_library(seeded_app).text)
        assert all(_row(rail_on, row_id) is not None for row_id in ROW_IDS)


class TestLibraryAbsorbsTheBandHighlightWhenOff:
    """`/library?section=data_package` (and the other two band URLs) must
    still light SOMETHING while their own row is hidden — the Library row,
    not nothing. This is the opposite of `_on_library`'s behavior once the
    switch is on (tests/test_rail_nav_vocabulary.py::TestActiveStateReadsTheQueryString),
    where Library stays unlit so the caller's own band row can claim "on"."""

    def _library_row(self, seeded_app, path: str):
        rail = _rail(_get_library(seeded_app, path).text)
        row = _row(rail, LIBRARY_ID)
        assert row is not None, f"{LIBRARY_ID} not found for {path}"
        return row

    def test_bare_library_lights_library(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_RAIL_LIBRARY_BANDS", raising=False)
        assert _is_on(self._library_row(seeded_app, "/library"))

    def test_section_data_package_lights_library_when_off(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_RAIL_LIBRARY_BANDS", raising=False)
        assert _is_on(self._library_row(seeded_app, "/library?section=data_package"))

    def test_section_memory_domain_lights_library_when_off(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_RAIL_LIBRARY_BANDS", raising=False)
        assert _is_on(self._library_row(seeded_app, "/library?section=memory_domain"))

    def test_scope_available_lights_library_when_off(self, seeded_app, monkeypatch):
        monkeypatch.delenv("AGNES_RAIL_LIBRARY_BANDS", raising=False)
        assert _is_on(self._library_row(seeded_app, "/library?scope=available"))

    def test_section_data_package_does_not_light_library_once_on(self, seeded_app, monkeypatch):
        """Sanity check on the flip side, so this file alone proves the gate
        actually branches on the switch rather than always lighting Library."""
        monkeypatch.setenv("AGNES_RAIL_LIBRARY_BANDS", "1")
        assert not _is_on(self._library_row(seeded_app, "/library?section=data_package"))
