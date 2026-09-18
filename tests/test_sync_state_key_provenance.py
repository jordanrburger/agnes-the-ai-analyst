"""#2606: `sync_state.table_id` carries its own provenance.

The key holds EITHER a `table_registry.id` OR a bare table name, and nothing
on the row said which. The two meanings collide whenever one table's NAME
equals a different table's ID:

    registry:   id='sales'            name='Sales Report'   (live, never synced)
    sync_state: table_id='sales'                            (an unregistered
                                                             table literally
                                                             named 'sales',
                                                             on a source that
                                                             is now gone)

Every reader resolved ids before names, so the orphan's row answered for the
live table: the manifest advertised `Sales Report` carrying the orphan's hash
and a parquet stem that does not exist, `/api/admin/registry` reported the
orphan's status as that table's, and the distribution mirror queued the
orphan's object under it.

`key_kind` is the provenance. These tests pin the resolution rules in both
directions, the collision itself, and the "legacy rows behave exactly as
before" guarantee that keeps this off a flag day.
"""

from __future__ import annotations

from src.sync_state_key import (
    KEY_KIND_ID,
    KEY_KIND_NAME,
    KEY_KIND_UNKNOWN,
    registry_row_for_sync_state_row,
    resolve_sync_state_key_and_kind,
    sync_state_row_for_registry_row,
)

# The collision, as one pair of fixtures every test below reuses.
LIVE = {"id": "sales", "name": "Sales Report", "query_mode": "local"}
BY_ID = {LIVE["id"]: LIVE}
BY_NAME = {LIVE["name"]: LIVE}


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _state(table_id: str, kind: str | None) -> dict:
    row = {"table_id": table_id, "hash": "orphanhash", "rows": 1}
    if kind is not None:
        row["key_kind"] = kind
    return row


# ---------------------------------------------------------------------------
# Writer side: the resolver reports which branch it took
# ---------------------------------------------------------------------------


def test_resolver_reports_id_branch():
    assert resolve_sync_state_key_and_kind("Sales Report", LIVE) == ("sales", KEY_KIND_ID)


def test_resolver_reports_name_branch():
    assert resolve_sync_state_key_and_kind("sales", None) == ("sales", KEY_KIND_NAME)


def test_resolver_reports_name_branch_for_a_registry_row_without_an_id():
    """A malformed registry row (no `id`) takes the fallback, and says so."""
    assert resolve_sync_state_key_and_kind("sales", {"name": "sales"}) == ("sales", KEY_KIND_NAME)


# ---------------------------------------------------------------------------
# Reader side: sync_state row -> registry row
# ---------------------------------------------------------------------------


def test_name_keyed_orphan_does_not_resolve_onto_a_live_tables_id():
    """The bug. `sales` is the live table's ID and the orphan's NAME."""
    assert registry_row_for_sync_state_row(_state("sales", KEY_KIND_NAME), BY_ID, BY_NAME) is None


def test_id_keyed_row_resolves_to_its_table():
    assert registry_row_for_sync_state_row(_state("sales", KEY_KIND_ID), BY_ID, BY_NAME) is LIVE


def test_id_keyed_row_never_falls_back_to_the_name_index():
    """An id-keyed row whose table was unregistered is an orphan, not a
    match on some other table that happens to be NAMED that."""
    other = {"id": "legacy_sales", "name": "sales"}
    assert registry_row_for_sync_state_row(_state("sales", KEY_KIND_ID), {}, {"sales": other}) is None


def test_name_keyed_row_resolves_through_the_name_index():
    """The legitimate name-keyed case: the table was registered AFTER its
    sync_state row was written, so the row is keyed by the name it then had."""
    late = {"id": "late_id", "name": "sales"}
    assert registry_row_for_sync_state_row(_state("sales", KEY_KIND_NAME), {}, {"sales": late}) is late


def test_unknown_row_keeps_the_legacy_id_first_resolution():
    """A row written before the column existed — and every row on the frozen
    DuckDB app-state backend, which reads back with no `key_kind` at all."""
    assert registry_row_for_sync_state_row(_state("sales", KEY_KIND_UNKNOWN), BY_ID, BY_NAME) is LIVE
    assert registry_row_for_sync_state_row(_state("sales", None), BY_ID, BY_NAME) is LIVE


# ---------------------------------------------------------------------------
# Reader side: registry row -> sync_state row (the same collision, reversed)
# ---------------------------------------------------------------------------


def test_registry_row_does_not_pick_up_a_name_keyed_orphan():
    states = {"sales": _state("sales", KEY_KIND_NAME)}
    assert sync_state_row_for_registry_row(LIVE, states) is None


def test_registry_row_picks_up_its_own_id_keyed_row():
    own = _state("sales", KEY_KIND_ID)
    assert sync_state_row_for_registry_row(LIVE, {"sales": own}) is own


def test_registry_row_still_finds_a_legacy_name_keyed_row_of_its_own():
    """`_build_manifest_for_user` / `_read_registry` look up id first, name
    second precisely so a pre-B1 row keyed by the table's own NAME is not
    lost. That fallback survives — it is only narrowed."""
    legacy = _state("Sales Report", KEY_KIND_NAME)
    assert sync_state_row_for_registry_row(LIVE, {"Sales Report": legacy}) is legacy


def test_registry_row_ignores_an_id_keyed_row_found_under_its_name():
    """The reverse refusal: a row that declares itself id-keyed is some
    other table's, whatever this table is called."""
    foreign = _state("Sales Report", KEY_KIND_ID)
    assert sync_state_row_for_registry_row(LIVE, {"Sales Report": foreign}) is None


def test_registry_row_accepts_an_unknown_row_from_either_direction():
    assert sync_state_row_for_registry_row(LIVE, {"sales": _state("sales", None)}) is not None
    assert sync_state_row_for_registry_row(LIVE, {"Sales Report": _state("Sales Report", None)}) is not None


def test_registry_row_with_id_equal_to_name_resolves_once():
    """id == name is the common shape; neither refusal may reject it."""
    plain = {"id": "orders", "name": "orders"}
    for kind in (KEY_KIND_ID, KEY_KIND_NAME, KEY_KIND_UNKNOWN):
        assert sync_state_row_for_registry_row(plain, {"orders": _state("orders", kind)}) is not None


# ---------------------------------------------------------------------------
# The reported repro, end to end through the manifest
# ---------------------------------------------------------------------------


def _register_sales_report(client, auth) -> str:
    """Register the live table of the issue's repro: a display name that
    slugs to an id DIFFERENT from itself (`Sales` -> `sales`), where that id
    is also the bare name an unrelated, unregistered table already goes by.
    """
    r = client.post(
        "/api/admin/register-table",
        headers=auth,
        json={
            "name": "Sales",
            "source_type": "keboola",
            "bucket": "in.c-crm",
            "source_table": "sales",
            "query_mode": "local",
        },
    )
    assert r.status_code == 201, r.text
    table_id = r.json()["id"]
    assert (table_id, "Sales") == ("sales", "Sales") and table_id != "Sales"
    return table_id


def _manifest(client, auth, monkeypatch, orphan_kind):
    """GET the manifest with ONE sync_state row on the instance: the orphan's,
    keyed `sales`. `key_kind` is injected at the repo boundary because the
    column is Postgres-only (A3) — the DuckDB app-state backend these tests
    run on has nowhere to store it, which is exactly the `'unknown'` case one
    of the callers below pins.
    """
    import app.api.sync as sync_mod

    orphan = {
        "table_id": "sales",
        "last_sync": None,
        "rows": 99,
        "file_size_bytes": 7,
        "uncompressed_size_bytes": 7,
        "columns": 1,
        "hash": "orphanhash",
        "parts": None,
        "status": "ok",
        "error": None,
    }
    if orphan_kind is not None:
        orphan["key_kind"] = orphan_kind

    real = sync_mod.sync_state_repo

    class _Repo:
        def __getattr__(self, item):
            return getattr(real(), item)

        def get_all_states(self):
            return [dict(orphan)]

    monkeypatch.setattr(sync_mod, "sync_state_repo", lambda: _Repo())
    r = client.get("/api/sync/manifest", headers=auth)
    assert r.status_code == 200, r.text
    return r.json()["tables"]


def test_manifest_does_not_serve_an_orphan_under_a_live_tables_identity(seeded_app, monkeypatch):
    """The issue's repro: a name-keyed row from a disconnected source must
    not be advertised as the live `Sales`, whose parquet it is not."""
    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])
    _register_sales_report(client, auth)

    tables = _manifest(client, auth, monkeypatch, KEY_KIND_NAME)

    assert "Sales" not in tables
    # And the orphan is not served under its own bare name either — its
    # provenance is gone, so nothing about it is manifestable.
    assert "sales" not in tables


def test_manifest_still_serves_the_live_tables_own_row(seeded_app, monkeypatch):
    """The recoverable direction must stay open: once the live table syncs,
    its id-keyed row is served normally, under its parquet stem."""
    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])
    _register_sales_report(client, auth)

    tables = _manifest(client, auth, monkeypatch, KEY_KIND_ID)

    assert tables["Sales"]["hash"] == "orphanhash"
    assert "sales" not in tables


def test_manifest_keeps_legacy_behaviour_for_a_row_without_provenance(seeded_app, monkeypatch):
    """No flag day. A row with no `key_kind` — every legacy row, and every
    row on the DuckDB app-state backend — resolves id-first exactly as it did
    before #2606, mis-advertisement included. Only a row that CAN say what it
    is gets the new treatment."""
    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])
    _register_sales_report(client, auth)

    tables = _manifest(client, auth, monkeypatch, None)

    assert "Sales" in tables
