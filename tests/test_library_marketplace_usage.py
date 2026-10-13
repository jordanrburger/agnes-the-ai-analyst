"""Marketplace listings carry usage numbers (browse QA walk, 2026-09-24): a
client asked that every listing show title, one-line description and usage.
The 30-day numbers used to exist only on the detail page's telemetry chip.

The rows read the SAME bulk rollup `GET /api/marketplace/items` renders its
cards from — one read per source per page, never one per row.
"""

from __future__ import annotations

import uuid

import pytest


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _skill(name: str) -> tuple[str, str]:
    from src.db import get_system_db
    from src.repositories.store_entities import StoreEntitiesRepository

    eid = uuid.uuid4().hex
    repo = StoreEntitiesRepository(get_system_db())
    repo.create(
        id=eid,
        owner_user_id="admin1",
        owner_username="admin",
        type="skill",
        name=name,
        description=f"{name} description",
        category="Productivity",
        version="1.0.0",
        visibility_status="approved",
    )
    return eid, repo.get(eid)["synthetic_name"]


@pytest.fixture
def stats_spy(monkeypatch):
    """Replace the rollup read with a counting fake."""
    import src.repositories as repos

    calls: list[str] = []
    table: dict[str, dict[str, dict]] = {"flea": {}, "curated": {}}

    class _Reports:
        def invocation_stats(self, source):
            calls.append(source)
            return table[source]

    monkeypatch.setattr(repos, "reports_repo", lambda: _Reports())
    return calls, table


def test_usage_text_matches_the_detail_chip_wording():
    from app.library_model import usage_text

    assert usage_text(3, 42, 7) == "3 active · 42 calls · 7 installed"
    assert usage_text(1, 1, 0) == "1 active · 1 call · 0 installed"
    assert usage_text(0, 0, 0) == "No usage yet"


def test_marketplace_rows_show_usage_in_table_and_grid(seeded_app, monkeypatch, stats_spy):
    monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")
    calls, table = stats_spy
    _, used_name = _skill("Usage Skill A")
    _skill("Usage Skill B")
    _skill("Usage Skill C")
    table["flea"][used_name] = {"invocations_30d": 42, "distinct_users_30d": 3}

    page = seeded_app["client"].get("/marketplace?tab=community", headers=_auth(seeded_app["admin_token"])).text
    assert 'data-usage="3 active · 42 calls · 0 installed"' in page
    assert 'data-usage="No usage yet"' in page
    # Table view: a Usage column with the same sentence in the row's cell.
    assert '<th scope="col" class="lib-cell-usage" title="Last 30 days">Usage</th>' in page
    assert '<span class="lib-usage">3 active · 42 calls · 0 installed</span>' in page
    # Grid view projects the card from the row and prints the usage line.
    assert "row.dataset.usage" in page
    # Bulk, not per row: one rollup read for the flea source however many rows.
    assert calls.count("flea") == 1


def test_non_marketplace_destination_has_no_usage_column(seeded_app, monkeypatch, stats_spy):
    monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")
    page = seeded_app["client"].get("/memory", headers=_auth(seeded_app["admin_token"])).text
    assert ">Usage</th>" not in page


def test_failed_usage_read_prints_nothing_rather_than_zeros(seeded_app, monkeypatch):
    import src.repositories as repos

    monkeypatch.setenv("AGNES_NAMED_BROWSE_DESTINATIONS", "1")

    class _Broken:
        def invocation_stats(self, source):
            raise RuntimeError("rollup down")

    monkeypatch.setattr(repos, "reports_repo", lambda: _Broken())
    _skill("Usage Skill Broken")
    page = seeded_app["client"].get("/marketplace?tab=community", headers=_auth(seeded_app["admin_token"])).text
    assert "Usage Skill Broken" in page
    assert "data-usage=" not in page


def test_installed_only_template_carries_usage(monkeypatch):
    """An agent template reached only through the caller's install (not the
    entity sweep) still gets its usage (Devin Review on #2844)."""
    import src.repositories as repos
    from app.library_model import _attach_marketplace_usage

    class _Reports:
        def invocation_stats(self, source):
            return {"tpl-by-x": {"invocations_30d": 5, "distinct_users_30d": 2}}

    monkeypatch.setattr(repos, "reports_repo", lambda: _Reports())
    rows = [{"id": "a", "_usage_key": ("flea", "tpl-by-x", 3)}]
    _attach_marketplace_usage(rows)
    assert rows[0]["usage_text"] == "2 active · 5 calls · 3 installed"
    assert "_usage_key" not in rows[0]


def test_installed_fallback_rows_are_keyed_for_usage():
    from pathlib import Path

    src = (Path(__file__).resolve().parents[1] / "app" / "library_model.py").read_text()
    fallback = src.split('origin_label="From the marketplace"', 1)[1].split("except Exception", 1)[0]
    assert '_usage_key"] = (' in fallback and 'inst.get("synthetic_name")' in fallback
