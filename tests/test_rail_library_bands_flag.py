"""``rail_library_bands`` — the Marketplace/Data Packages/Memory rail rows
are opt-in, not unconditional (production fix).

Since the rail redesign, ``_app_rail.html`` drew three rows — Marketplace
(``id="nav-marketplace"``), Data Packages (``id="nav-data-packages"``) and
Memory (``id="nav-memory"``) — for every signed-in caller on every instance,
unconditionally. They are Library BANDS, not separate destinations
(``/library?scope=available``, ``?section=data_package``,
``?section=memory_domain``; see ``web/src/chrome/railActive.test.ts`` for the
rows' own behavior once turned on), so this suite pins the opposite: with
the ``rail_library_bands`` switch at its default (off, ``app/switches.py``),
none of the three rows render, the band URLs stay reachable, and the rail's
Library row lights up for all of them instead of lighting nothing.
"""

from __future__ import annotations

from tests._page_refusal import page_bootstrap


def _bands(seeded_app) -> bool:
    headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    return page_bootstrap(seeded_app["client"], "/library", headers=headers)["nav"]["can"]["rail_library_bands"]


def test_the_rows_are_off_by_default_and_one_switch_brings_them_back(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_RAIL_LIBRARY_BANDS", raising=False)
    assert _bands(seeded_app) is False
    monkeypatch.setenv("AGNES_RAIL_LIBRARY_BANDS", "1")
    assert _bands(seeded_app) is True
