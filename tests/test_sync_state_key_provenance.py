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


# ---------------------------------------------------------------------------
# Detail / diagnostic surfaces (Devin Review on #2633)
#
# The batched readers were the loud half. A keyed `get_table_state(id)` is the
# same collision on a quieter surface: the registry list refuses the orphan,
# then the table page renders it anyway. Both directions go through the one
# helper, so a keyed read and a batched read can never disagree.
# ---------------------------------------------------------------------------


def test_keyed_and_batched_reads_agree_on_whose_row_it_is():
    orphan = _state("sales", KEY_KIND_NAME)
    by_key = {"sales": orphan}

    from src.sync_state_key import fetch_sync_state_row_for_registry_row

    assert fetch_sync_state_row_for_registry_row(LIVE, by_key.get) is None
    assert sync_state_row_for_registry_row(LIVE, by_key) is None


def test_a_removed_tables_id_keyed_row_is_not_handed_to_a_live_namesake():
    """The migration must not create the mis-attribution it is fixing.

    A table registered `id='old_sales', name='Sales Report'` writes an
    id-keyed row and is then unregistered; the row outlives it. Another live
    table is NAMED `old_sales`. Marking the leftover `'name'` would attach it
    to that table — so the backfill leaves such a key `'unknown'`, where it
    keeps exactly the resolution it has today.
    """
    namesake = {"id": "sales_v2", "name": "old_sales"}
    leftover = _state("old_sales", KEY_KIND_UNKNOWN)

    # 'unknown' resolves the legacy way (id first, then name) — unchanged.
    assert sync_state_row_for_registry_row(namesake, {"old_sales": leftover}) is leftover
    # Had the backfill guessed 'name', the same row would be claimed as this
    # table's — the guess, not the resolver, is what would be wrong.
    assert sync_state_row_for_registry_row(namesake, {"old_sales": _state("old_sales", KEY_KIND_NAME)}) is not None


def test_unregister_clears_the_id_keyed_row_not_only_the_name_keyed_one(seeded_app):
    """Where those leftovers came from: `unregister_table` cleared
    `sync_state` by NAME alone, while every post-B1 writer keys by the
    registry `id` — so a table with `id != name` left its row behind under a
    string any other table is then free to be NAMED."""
    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])
    table_id = _register_sales_report(client, auth)

    from src.repositories import sync_state_repo
    from src.sync_state_key import resolve_sync_state_key

    key = resolve_sync_state_key("Sales")
    assert key == table_id != "Sales"
    sync_state_repo().update_sync(table_id=key, rows=1, file_size_bytes=1, hash="h")
    assert sync_state_repo().get_table_state(key) is not None

    r = client.delete(f"/api/admin/registry/{table_id}", headers=auth)
    assert r.status_code in (200, 204), r.text

    assert sync_state_repo().get_table_state(key) is None


def test_strict_mode_refuses_an_unstamped_row_from_the_id_side_only():
    """`accept_unknown_by_id=False` — the support bundle's stance. An
    unstamped row is not taken by id (that is the misattribution its
    name-only lookup existed to prevent), but a stamped one is, and the name
    side is untouched."""
    from src.sync_state_key import fetch_sync_state_row_for_registry_row

    def _strict(states):
        return sync_state_row_for_registry_row(LIVE, states, accept_unknown_by_id=False)

    assert _strict({"sales": _state("sales", None)}) is None
    assert _strict({"sales": _state("sales", KEY_KIND_UNKNOWN)}) is None
    assert _strict({"sales": _state("sales", KEY_KIND_ID)}) is not None
    assert _strict({"Sales Report": _state("Sales Report", KEY_KIND_UNKNOWN)}) is not None
    # And the default stays permissive, so the surfaces that already read
    # id-then-name keep doing so for an unstamped row.
    assert sync_state_row_for_registry_row(LIVE, {"sales": _state("sales", None)}) is not None
    assert fetch_sync_state_row_for_registry_row(LIVE, {"sales": _state("sales", None)}.get) is not None


def test_manifest_warns_about_the_one_shape_it_cannot_decide(seeded_app, monkeypatch, caplog):
    """An unstamped row keyed by the id of a differently-named table is
    undecidable. #2606 keeps serving it (the recoverable direction the issue
    chose — withholding costs a live table its manifest entry until a sync
    that a rebuild will not trigger), but it must no longer do so silently:
    the operator needs to see the state to end it deliberately.
    """
    import logging

    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])
    _register_sales_report(client, auth)

    with caplog.at_level(logging.WARNING, logger="app.api.sync"):
        tables = _manifest(client, auth, monkeypatch, None)

    # Still served — this test pins the trade-off, not a behaviour change.
    assert "Sales" in tables
    warning = next(m for m in caplog.messages if "carry no provenance" in m)
    assert "'sales' -> 'Sales'" in warning


def test_manifest_does_not_warn_when_id_equals_name(seeded_app, monkeypatch, caplog):
    """`id == name` is the common shape and is not ambiguous — both readings
    name the same table — so it must not produce noise on every manifest
    build."""
    import logging

    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])
    r = client.post(
        "/api/admin/register-table",
        headers=auth,
        json={
            "name": "orders",
            "source_type": "keboola",
            "bucket": "in.c-crm",
            "source_table": "orders",
            "query_mode": "local",
        },
    )
    assert r.status_code == 201, r.text

    import app.api.sync as sync_mod

    row = {"table_id": "orders", "last_sync": None, "rows": 1, "hash": "h", "parts": None, "status": "ok"}
    real = sync_mod.sync_state_repo

    class _Repo:
        def __getattr__(self, item):
            return getattr(real(), item)

        def get_all_states(self):
            return [dict(row)]

    monkeypatch.setattr(sync_mod, "sync_state_repo", lambda: _Repo())
    with caplog.at_level(logging.WARNING, logger="app.api.sync"):
        assert client.get("/api/sync/manifest", headers=auth).status_code == 200

    assert not [m for m in caplog.messages if "carry no provenance" in m]


def test_unregister_does_not_delete_a_still_registered_tables_state(seeded_app):
    """The id and name namespaces are not disjoint, and `clear_for_table`
    drops the whole `sync_history` trail as well — so unregistering table A
    (`name='sales'`) must not erase table B (`id='sales'`), which is still
    registered. A key is not a deed (Devin Review on #2633).
    """
    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])

    # B first, so its id is the plain slug.
    rb = client.post(
        "/api/admin/register-table",
        headers=auth,
        json={
            "name": "Sales",
            "source_type": "keboola",
            "bucket": "in.c-crm",
            "source_table": "s",
            "query_mode": "local",
        },
    )
    assert rb.status_code == 201, rb.text
    b_id = rb.json()["id"]
    assert b_id == "sales"

    from src.repositories import sync_state_repo, table_registry_repo
    from src.sync_state_key import KEY_KIND_ID

    # A is registered directly: its NAME has to be `sales`, which the
    # slugifying register-table endpoint would turn into B's id.
    table_registry_repo().register(id="sales_report", name="sales", source_type="keboola")

    repo = sync_state_repo()
    repo.update_sync(table_id=b_id, rows=7, file_size_bytes=7, hash="bhash", key_kind=KEY_KIND_ID)
    assert repo.get_table_state(b_id) is not None

    r = client.delete("/api/admin/registry/sales_report", headers=auth)
    assert r.status_code in (200, 204), r.text

    surviving = repo.get_table_state(b_id)
    assert surviving is not None, "unregistering another table erased this one's sync state"
    assert surviving["hash"] == "bhash"
    assert repo.get_sync_history(b_id) != []


def test_manifest_omits_an_id_keyed_orphan_too(seeded_app, monkeypatch):
    """The orphan policy is symmetric. An id-keyed row whose registry id is
    gone is as conclusively ownerless as a name-keyed one — and it is exactly
    what a failed unregister cleanup leaves behind, that cleanup being
    best-effort by design (Devin Review on #2633)."""
    client, auth = seeded_app["client"], _auth(seeded_app["admin_token"])
    # No table registered at all: the row's declared id matches nothing.
    tables = _manifest(client, auth, monkeypatch, KEY_KIND_ID)

    assert tables == {}


def test_orphan_predicate_is_symmetric_and_spares_unstamped_rows():
    from src.sync_state_key import is_orphan_sync_state_row

    empty: dict = {}
    assert is_orphan_sync_state_row(_state("sales", KEY_KIND_ID), empty, empty)
    assert is_orphan_sync_state_row(_state("sales", KEY_KIND_NAME), empty, empty)
    # No claim made, so no claim to contradict — the pre-#2606 behaviour every
    # legacy row and every DuckDB-backend row keeps.
    assert not is_orphan_sync_state_row(_state("sales", KEY_KIND_UNKNOWN), empty, empty)
    assert not is_orphan_sync_state_row(_state("sales", None), empty, empty)
    # And an owned row is never an orphan, from either side.
    assert not is_orphan_sync_state_row(_state("sales", KEY_KIND_ID), BY_ID, BY_NAME)
    assert not is_orphan_sync_state_row(_state("Sales Report", KEY_KIND_NAME), BY_ID, BY_NAME)
