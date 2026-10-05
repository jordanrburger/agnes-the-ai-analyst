from __future__ import annotations

import pytest

from tests.remote._client import brief, json_or_none
from tests.remote._seed import PAYROLL_ROWS, SALES_ROWS, UNGRANTED_ROWS

pytestmark = pytest.mark.remote

PERSONAS = ("admin", "analyst_a", "analyst_b", "viewer")
TABLES = ("T1_granted", "T2_ungranted", "T3_private")
SURFACES = ("catalog_v1", "catalog_v2", "sample", "query")
DENIED_STATUSES = (403, 404)
ROW_COUNTS = {"T1_granted": SALES_ROWS, "T2_ungranted": UNGRANTED_ROWS, "T3_private": PAYROLL_ROWS}
CATALOG_PATHS = {"catalog_v1": "/api/catalog/tables", "catalog_v2": "/api/v2/catalog"}


def expected_visible(persona: str, table: str) -> bool:
    if persona == "admin":
        return True
    return persona == "analyst_a" and table == "T1_granted"


@pytest.fixture(scope="module")
def catalog_ids(persona_clients):
    cache: dict[tuple[str, str], set[str] | str] = {}

    def lookup(persona: str, surface: str) -> set[str] | str:
        key = (persona, surface)
        if key not in cache:
            response = persona_clients[persona].get(CATALOG_PATHS[surface])
            if response.status_code != 200:
                cache[key] = brief(response)
            else:
                tables = (json_or_none(response) or {}).get("tables") or []
                cache[key] = {str(t.get("id")) for t in tables if isinstance(t, dict)}
        return cache[key]

    return lookup


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("table", TABLES)
@pytest.mark.parametrize("persona", PERSONAS)
def test_visibility(persona, table, surface, persona_clients, seeded_tables, catalog_ids):
    table_id = seeded_tables.by_label()[table]
    visible = expected_visible(persona, table)
    cell = f"W2A decision table {persona} x {table} x {surface} (expected {'visible' if visible else 'hidden'})"
    client = persona_clients[persona]
    if surface in CATALOG_PATHS:
        ids = catalog_ids(persona, surface)
        assert isinstance(ids, set), f"{cell}: catalog request failed; {ids}"
        listed = table_id in ids
        assert listed is visible, f"{cell}: listed={listed}"
        return
    if surface == "sample":
        response = client.get(f"/api/v2/sample/{table_id}", params={"n": 1})
    else:
        response = client.post("/api/query", json={"sql": f"SELECT count(*) FROM {table_id}"})
    if not visible:
        assert response.status_code in DENIED_STATUSES, f"{cell}: must be refused; {brief(response)}"
        return
    finding = " (C2-F1/BUG-1: collection tables granted via a package are refused on /api/query)"
    suffix = finding if surface == "query" and persona != "admin" else ""
    assert response.status_code == 200, f"{cell}: must be readable{suffix}; {brief(response)}"
    if surface == "query":
        rows = (json_or_none(response) or {}).get("rows")
        assert rows == [[ROW_COUNTS[table]]], f"{cell}: count(*) must be {ROW_COUNTS[table]}, got {rows}"
