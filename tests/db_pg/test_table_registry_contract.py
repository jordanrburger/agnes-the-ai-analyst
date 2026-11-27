"""Cross-engine contract test for the table_registry repository.

Pins ``count_non_internal`` on both backends — the single repo method that
backs the dashboard headline "total tables" counter (app/web/router.py
dashboard) and the /catalog empty-state hint (app/web/router.py catalog).
Both handlers previously did a raw ``conn.execute`` on the DuckDB-typed
connection, so on Postgres-backed deployments the count silently read off an
empty DuckDB table. Parametrising over both backends through the repo
factory makes that drift impossible.

The contract: COUNT(*) FROM table_registry WHERE
COALESCE(source_type, '') != 'internal' — i.e. exclude ``source_type='internal``
rows, but count NULL / empty-string source_type as non-internal.
"""

from __future__ import annotations

import pytest
from tests._system_db import migrated_system_db


def _make_duckdb_repo(tmp_path):
    # Route through `_open_duckdb` (rather than bare `duckdb.connect`) so the
    # session timezone is pinned to UTC — `tests/test_duckdb_session_tz.py`
    # regression guard catches any new bare connect under `tests/db_pg/`.
    from src.repositories.table_registry import TableRegistryRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return {
        "registry": TableRegistryRepository(conn),
        "conn": conn,
        "backend": "duckdb",
    }


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    import src.db_pg as db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.table_registry_pg import TableRegistryPgRepository

    eng = db_pg.get_engine()
    return {
        "registry": TableRegistryPgRepository(eng),
        "engine": eng,
        "backend": "pg",
    }


@pytest.fixture(params=["duckdb", "pg"], ids=["duck", "pg"])
def repos(request, tmp_path, monkeypatch):
    if request.param == "duckdb":
        bundle = _make_duckdb_repo(tmp_path)
        yield bundle
        bundle["conn"].close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        bundle = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield bundle


def _seed(repos: dict, id: str, name: str, source_type=None) -> None:
    """Seed a table_registry row via the repo's own register() upsert so the
    test exercises real write semantics on both backends."""
    repos["registry"].register(id=id, name=name, source_type=source_type)


class TestGetByName:
    def test_returns_row_when_name_matches(self, repos):
        _seed(repos, "mat_001", "Orders Daily", source_type="bigquery")
        row = repos["registry"].get_by_name("Orders Daily")
        assert row is not None
        assert row["id"] == "mat_001"
        assert row["name"] == "Orders Daily"

    def test_returns_none_when_name_absent(self, repos):
        _seed(repos, "mat_002", "Sales Weekly", source_type="bigquery")
        assert repos["registry"].get_by_name("nonexistent") is None

    def test_name_differs_from_id(self, repos):
        """id != name: get_by_name must hit WHERE name = ?, not WHERE id = ?."""
        _seed(repos, "tbl_id", "human_readable_name", source_type="keboola")
        assert repos["registry"].get_by_name("human_readable_name") is not None
        assert repos["registry"].get_by_name("tbl_id") is None


class TestListNameIndex:
    def test_empty_registry(self, repos):
        assert repos["registry"].list_name_index() == []

    def test_pairs_every_row_id_with_its_name(self, repos):
        _seed(repos, "t-b", "Beta", source_type="keboola")
        _seed(repos, "t-a", "alpha", source_type="bigquery")
        _seed(repos, "t-i", "Agnes Internal", source_type="internal")
        index = repos["registry"].list_name_index()
        assert sorted(index) == [("t-a", "alpha"), ("t-b", "Beta"), ("t-i", "Agnes Internal")]
        assert {row_id for row_id, _ in index} == {r["id"] for r in repos["registry"].list_all()}


class TestGetMany:
    def test_returns_only_the_requested_rows(self, repos):
        _seed(repos, "t-a", "alpha", source_type="keboola")
        _seed(repos, "t-b", "beta", source_type="collection")
        _seed(repos, "t-c", "gamma", source_type="bigquery")
        rows = repos["registry"].get_many(["t-b", "t-a", "t-missing"])
        assert [(r["id"], r["source_type"]) for r in rows] == [("t-a", "keboola"), ("t-b", "collection")]
        assert repos["registry"].get_many([]) == []


class TestCountNonInternal:
    def test_empty_registry_is_zero(self, repos):
        assert repos["registry"].count_non_internal() == 0

    def test_excludes_internal_rows(self, repos):
        _seed(repos, "t-keboola", "Keboola Table", source_type="keboola")
        _seed(repos, "t-bq", "BigQuery Table", source_type="bigquery")
        _seed(repos, "t-internal", "Agnes Internal", source_type="internal")

        # 3 rows registered, one is internal → counter is 2.
        assert repos["registry"].count_non_internal() == 2

    def test_null_source_type_counts_as_non_internal(self, repos):
        _seed(repos, "t-null", "No Source Type", source_type=None)
        _seed(repos, "t-internal", "Agnes Internal", source_type="internal")

        # NULL source_type is COALESCE'd to '' which != 'internal' → counted.
        assert repos["registry"].count_non_internal() == 1

    def test_returns_int(self, repos):
        _seed(repos, "t-x", "X", source_type="jira")
        result = repos["registry"].count_non_internal()
        assert isinstance(result, int)
        assert result == 1


class TestDeleteInternalExcept:
    """Pins ``delete_internal_except`` — backs
    ``connectors.internal.registry.ensure_internal_tables_registered``'s
    stale-row eviction (a renamed internal table's old id must not linger
    in /catalog forever). Previously a raw ``DELETE ... WHERE source_type =
    'internal' AND id NOT IN (...)`` on the DuckDB-typed conn, silently
    no-op on Postgres-backed deployments."""

    def test_deletes_internal_rows_not_in_keep_list(self, repos):
        _seed(repos, "agnes_sessions", "Sessions", source_type="internal")
        _seed(repos, "agnes_old_name", "Old Telemetry", source_type="internal")

        removed = repos["registry"].delete_internal_except(["agnes_sessions"])
        assert removed == 1
        assert repos["registry"].get("agnes_old_name") is None
        assert repos["registry"].get("agnes_sessions") is not None

    def test_leaves_non_internal_rows_alone(self, repos):
        _seed(repos, "t-keboola", "Keboola Table", source_type="keboola")
        _seed(repos, "agnes_old_name", "Old Telemetry", source_type="internal")

        removed = repos["registry"].delete_internal_except([])
        assert removed == 1
        assert repos["registry"].get("t-keboola") is not None
        assert repos["registry"].get("agnes_old_name") is None

    def test_noop_when_all_internal_rows_are_kept(self, repos):
        _seed(repos, "agnes_sessions", "Sessions", source_type="internal")
        _seed(repos, "agnes_telemetry", "Telemetry", source_type="internal")

        removed = repos["registry"].delete_internal_except(["agnes_sessions", "agnes_telemetry"])
        assert removed == 0
        assert repos["registry"].get("agnes_sessions") is not None
        assert repos["registry"].get("agnes_telemetry") is not None


# NOTE: mark_semantic_draft_pending / clear_semantic_draft_pending
# (semantic-phase5 wave 2's auto-draft sweep dedup flag) are PG-only (A3
# PG-first ratchet — table_registry.semantic_draft_pending_at is a
# Postgres-only column with no DuckDB sibling), so they are not part of
# this dual-backend contract. See tests/db_pg/test_table_registry_pg.py
# for their PG-only-shaped coverage.


def _seed_dependants(repos: dict, table_id: str) -> None:
    """Give ``table_id`` one ``data_package_tables`` row and one
    ``resource_grants`` row, written straight to the tables so the contracts
    below are about the delete methods alone.

    Both parents are seeded too, keyed off ``table_id`` so two tables can
    each have their own: DuckDB enforces
    ``data_package_tables.package_id -> data_packages(id)`` and
    ``resource_grants.group_id -> user_groups(id)``.
    """
    pkg = f"pkg-{table_id}"
    grp = f"grp-{table_id}"
    grant = f"grant-{table_id}"
    if repos["backend"] == "duckdb":
        conn = repos["conn"]
        conn.execute("INSERT INTO data_packages (id, slug, name) VALUES (?, ?, ?)", [pkg, pkg, "Pkg"])
        conn.execute("INSERT INTO data_package_tables (package_id, table_id) VALUES (?, ?)", [pkg, table_id])
        conn.execute("INSERT INTO user_groups (id, name) VALUES (?, ?)", [grp, f"Analysts {table_id}"])
        conn.execute(
            "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, resource_id_table) "
            "VALUES (?, ?, 'table', ?, ?)",
            [grant, grp, table_id, table_id],
        )
        return

    import sqlalchemy as sa

    with repos["engine"].begin() as conn:
        conn.execute(
            sa.text("INSERT INTO data_packages (id, slug, name) VALUES (:p, :p, 'Pkg')"),
            {"p": pkg},
        )
        conn.execute(
            sa.text("INSERT INTO data_package_tables (package_id, table_id) VALUES (:p, :t)"),
            {"p": pkg, "t": table_id},
        )
        conn.execute(
            sa.text("INSERT INTO user_groups (id, name) VALUES (:g, :n)"),
            {"g": grp, "n": f"Analysts {table_id}"},
        )
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id, resource_id_table) "
                "VALUES (:gr, :g, 'table', :t, :t)"
            ),
            {"gr": grant, "g": grp, "t": table_id},
        )


def _seed_profile(repos: dict, table_id: str) -> None:
    if repos["backend"] == "duckdb":
        repos["conn"].execute(
            "INSERT INTO table_profiles (table_id, profile, profiled_at) VALUES (?, '{}', current_timestamp)",
            [table_id],
        )
        return

    import sqlalchemy as sa

    with repos["engine"].begin() as conn:
        conn.execute(
            sa.text("INSERT INTO table_profiles (table_id, profile) VALUES (:t, CAST('{}' AS JSONB))"), {"t": table_id}
        )


def _count(repos: dict, sql: str, table_id: str) -> int:
    if repos["backend"] == "duckdb":
        return int(repos["conn"].execute(sql.replace(":t", "?"), [table_id]).fetchone()[0])

    import sqlalchemy as sa

    with repos["engine"].connect() as conn:
        return int(conn.execute(sa.text(sql), {"t": table_id}).scalar_one())


class TestUnregisterCascade:
    """Pins ``unregister``'s dependant cleanup on both backends.

    The two engines disagreed in opposite directions before this: DuckDB
    declares ``data_package_tables.table_id REFERENCES table_registry(id)``
    with no ``ON DELETE``, so deleting a packaged table raised a constraint
    violation (a raw 500 out of ``DELETE /api/admin/registry/{id}``);
    Postgres declares no FK on that column and quietly kept the orphan
    junction row. ``resource_grants`` was the mirror image — a real
    ``ON DELETE CASCADE`` on PG, no enforcement at all on DuckDB.
    """

    def test_removes_the_registry_row(self, repos):
        _seed(repos, "orders", "Orders", source_type="keboola")
        _seed_dependants(repos, "orders")

        repos["registry"].unregister("orders")

        assert repos["registry"].get("orders") is None

    def test_removes_the_data_package_membership(self, repos):
        _seed(repos, "orders", "Orders", source_type="keboola")
        _seed_dependants(repos, "orders")

        repos["registry"].unregister("orders")

        assert _count(repos, "SELECT COUNT(*) FROM data_package_tables WHERE table_id = :t", "orders") == 0

    def test_removes_the_tables_grants(self, repos):
        _seed(repos, "orders", "Orders", source_type="keboola")
        _seed_dependants(repos, "orders")

        repos["registry"].unregister("orders")

        assert (
            _count(
                repos,
                "SELECT COUNT(*) FROM resource_grants WHERE resource_type = 'table' AND resource_id = :t",
                "orders",
            )
            == 0
        )

    def test_leaves_another_tables_dependants_alone(self, repos):
        _seed(repos, "orders", "Orders", source_type="keboola")
        _seed(repos, "customers", "Customers", source_type="keboola")
        _seed_dependants(repos, "customers")

        repos["registry"].unregister("orders")

        assert repos["registry"].get("customers") is not None
        assert _count(repos, "SELECT COUNT(*) FROM data_package_tables WHERE table_id = :t", "customers") == 1
        assert (
            _count(
                repos,
                "SELECT COUNT(*) FROM resource_grants WHERE resource_type = 'table' AND resource_id = :t",
                "customers",
            )
            == 1
        )

    def test_removes_the_profile_of_the_deleted_table_only(self, repos):
        _seed(repos, "in.crm.orders", "orders", source_type="keboola")
        _seed(repos, "orders", "orders_archive", source_type="keboola")
        _seed_profile(repos, "in.crm.orders")
        _seed_profile(repos, "orders")

        repos["registry"].unregister("in.crm.orders")

        assert _count(repos, "SELECT COUNT(*) FROM table_profiles WHERE table_id = :t", "in.crm.orders") == 0
        assert _count(repos, "SELECT COUNT(*) FROM table_profiles WHERE table_id = :t", "orders") == 1

    def test_unregistering_an_unknown_id_is_a_no_op(self, repos):
        _seed(repos, "orders", "Orders", source_type="keboola")
        _seed_dependants(repos, "orders")

        repos["registry"].unregister("nope")

        assert repos["registry"].get("orders") is not None
        assert _count(repos, "SELECT COUNT(*) FROM data_package_tables WHERE table_id = :t", "orders") == 1


class TestUnregisterReportsWhatItRemoved:
    """``unregister`` returns the counts it cleaned up, so the caller can
    put them in the audit record.

    The cascade revokes ``resource_grants`` — an access-control change — and
    the audit row for ``unregister_table`` said nothing about it. Precedent
    for the shape: ``app/api/marketplaces.py``'s plugin-disable logs
    ``revoked_grants`` alongside the action.
    """

    def test_reports_both_counts(self, repos):
        _seed(repos, "orders", "Orders", source_type="keboola")
        _seed_dependants(repos, "orders")

        assert repos["registry"].unregister("orders") == {
            "package_memberships_removed": 1,
            "grants_revoked": 1,
        }

    def test_reports_zeroes_for_a_table_with_no_dependants(self, repos):
        _seed(repos, "orders", "Orders", source_type="keboola")

        assert repos["registry"].unregister("orders") == {
            "package_memberships_removed": 0,
            "grants_revoked": 0,
        }

    def test_reports_zeroes_for_an_unknown_id(self, repos):
        assert repos["registry"].unregister("nope") == {
            "package_memberships_removed": 0,
            "grants_revoked": 0,
        }


class TestDeleteInternalExceptCascade:
    """``delete_internal_except`` is the second door into the same delete.

    It removed ``table_registry`` rows with no dependant cleanup at all — so
    an internal table that had been added to a data package hit the very
    same DuckDB foreign key ``unregister`` was just fixed for, and left the
    very same orphan junction row on Postgres.
    """

    def test_removes_the_dropped_rows_package_memberships(self, repos):
        _seed(repos, "agnes_sessions", "Sessions", source_type="internal")
        _seed(repos, "agnes_old_name", "Old Telemetry", source_type="internal")
        _seed_dependants(repos, "agnes_old_name")

        assert repos["registry"].delete_internal_except(["agnes_sessions"]) == 1

        assert _count(repos, "SELECT COUNT(*) FROM data_package_tables WHERE table_id = :t", "agnes_old_name") == 0

    def test_revokes_the_dropped_rows_grants(self, repos):
        _seed(repos, "agnes_sessions", "Sessions", source_type="internal")
        _seed(repos, "agnes_old_name", "Old Telemetry", source_type="internal")
        _seed_dependants(repos, "agnes_old_name")

        repos["registry"].delete_internal_except(["agnes_sessions"])

        assert (
            _count(
                repos,
                "SELECT COUNT(*) FROM resource_grants WHERE resource_type = 'table' AND resource_id = :t",
                "agnes_old_name",
            )
            == 0
        )

    def test_leaves_a_kept_rows_dependants_alone(self, repos):
        _seed(repos, "agnes_sessions", "Sessions", source_type="internal")
        _seed(repos, "agnes_old_name", "Old Telemetry", source_type="internal")
        _seed_dependants(repos, "agnes_sessions")
        _seed_dependants(repos, "agnes_old_name")

        repos["registry"].delete_internal_except(["agnes_sessions"])

        assert _count(repos, "SELECT COUNT(*) FROM data_package_tables WHERE table_id = :t", "agnes_sessions") == 1
        assert (
            _count(
                repos,
                "SELECT COUNT(*) FROM resource_grants WHERE resource_type = 'table' AND resource_id = :t",
                "agnes_sessions",
            )
            == 1
        )


class TestDeleteForCorpusCascade:
    """``delete_for_corpus`` is the third door — the one behind
    ``DELETE /api/collections/{id}`` (``app/api/collections.py``).

    A collection table added to a data package hit the identical DuckDB
    foreign key (a raw 500 out of the collection delete, with the parquet
    files already unlinked) / Postgres orphan row.
    """

    def _seed_corpus_table(self, repos, table_id, corpus_id="col_1"):
        repos["registry"].register(
            id=table_id,
            name=table_id,
            source_type="collection",
            bucket=corpus_id,
        )

    def test_removes_the_dropped_rows_package_memberships(self, repos):
        self._seed_corpus_table(repos, "col_1_doc")
        _seed_dependants(repos, "col_1_doc")

        assert repos["registry"].delete_for_corpus("col_1") == ["col_1_doc"]

        assert _count(repos, "SELECT COUNT(*) FROM data_package_tables WHERE table_id = :t", "col_1_doc") == 0

    def test_revokes_the_dropped_rows_grants(self, repos):
        self._seed_corpus_table(repos, "col_1_doc")
        _seed_dependants(repos, "col_1_doc")

        repos["registry"].delete_for_corpus("col_1")

        assert (
            _count(
                repos,
                "SELECT COUNT(*) FROM resource_grants WHERE resource_type = 'table' AND resource_id = :t",
                "col_1_doc",
            )
            == 0
        )

    def test_leaves_another_corpus_dependants_alone(self, repos):
        self._seed_corpus_table(repos, "col_1_doc", corpus_id="col_1")
        self._seed_corpus_table(repos, "col_2_doc", corpus_id="col_2")
        _seed_dependants(repos, "col_2_doc")

        repos["registry"].delete_for_corpus("col_1")

        assert repos["registry"].get("col_2_doc") is not None
        assert _count(repos, "SELECT COUNT(*) FROM data_package_tables WHERE table_id = :t", "col_2_doc") == 1
        assert (
            _count(
                repos,
                "SELECT COUNT(*) FROM resource_grants WHERE resource_type = 'table' AND resource_id = :t",
                "col_2_doc",
            )
            == 1
        )

    def test_empty_corpus_is_still_a_no_op(self, repos):
        assert repos["registry"].delete_for_corpus("col_nonexistent") == []


class TestReassignCollectionTables:
    def _seed(self, repos, table_id, corpus_id="col_1", source_type="collection"):
        repos["registry"].register(id=table_id, name=table_id, source_type=source_type, bucket=corpus_id)

    def test_repoints_only_rows_still_filed_under_the_source(self, repos):
        self._seed(repos, "col_1_a")
        self._seed(repos, "col_1_b")
        self._seed(repos, "col_9_c", corpus_id="col_9")

        moved = repos["registry"].reassign_collection_tables(["col_1_a", "col_9_c"], "col_1", "col_2")

        assert moved == ["col_1_a"]
        assert repos["registry"].get("col_1_a")["bucket"] == "col_2"
        assert repos["registry"].get("col_1_b")["bucket"] == "col_1"
        assert repos["registry"].get("col_9_c")["bucket"] == "col_9"

    def test_leaves_a_non_collection_row_alone(self, repos):
        self._seed(repos, "keb_a", source_type="keboola")

        assert repos["registry"].reassign_collection_tables(["keb_a"], "col_1", "col_2") == []
        assert repos["registry"].get("keb_a")["bucket"] == "col_1"

    def test_keeps_the_rows_dependants(self, repos):
        self._seed(repos, "col_1_a")
        _seed_dependants(repos, "col_1_a")

        repos["registry"].reassign_collection_tables(["col_1_a"], "col_1", "col_2")

        assert _count(repos, "SELECT COUNT(*) FROM data_package_tables WHERE table_id = :t", "col_1_a") == 1
        assert (
            _count(
                repos,
                "SELECT COUNT(*) FROM resource_grants WHERE resource_type = 'table' AND resource_id = :t",
                "col_1_a",
            )
            == 1
        )

    def test_empty_id_list_is_a_no_op(self, repos):
        assert repos["registry"].reassign_collection_tables([], "col_1", "col_2") == []


class TestPoliciedRowRegisterInvariant:
    """``register()`` is a blind ``ON CONFLICT (id) DO UPDATE`` upsert, and it
    does not touch ``access_policy_sql`` — so before this invariant existed,
    ANY caller re-registering an existing *policied* id (the boot-time
    internal-table refresh, a connector's auto-discovery, a collection file
    re-ingest) silently reset ``server_only`` to its ``False`` default and
    left the row policied AND distributable: exactly the state the API-level
    interlock ``access_policy_requires_undistributed``
    (``app/api/admin.py``) forbids, reached by writing through the repository
    instead of the API.

    The invariant, on BOTH backends: an upsert onto a policied row may never
    make it distributable. An unspecified ``server_only`` preserves the
    stored value; an explicit attempt to distribute is refused with
    ``PoliciedRowDistributionError``. Unpolicied rows behave exactly as
    before.
    """

    POLICY = "SELECT * FROM invoices WHERE list_contains($user_groups, cost_center)"

    def _seed_policied(self, repos, table_id, *, query_mode="materialized", server_only=True):
        repos["registry"].register(
            id=table_id,
            name=table_id,
            source_type="keboola",
            query_mode=query_mode,
            server_only=server_only,
        )
        repos["registry"].set_access_policy(
            table_id,
            sql=self.POLICY,
            note="cost-centre scoping",
            updated_by="admin@example.com",
        )

    def test_reregister_with_default_args_keeps_server_only_and_policy(self, repos):
        self._seed_policied(repos, "pol_default")

        # The defect: a caller that knows nothing about policies re-registers
        # the row (deterministic id) with query_mode='local' and no
        # server_only — the row must stay undistributed.
        repos["registry"].register(
            id="pol_default",
            name="pol_default",
            source_type="keboola",
            query_mode="local",
        )

        row = repos["registry"].get("pol_default")
        assert bool(row["server_only"]) is True
        assert row["access_policy_sql"] == self.POLICY

    def test_reregister_with_explicit_server_only_false_is_refused(self, repos):
        from src.repository_errors import PoliciedRowDistributionError

        self._seed_policied(repos, "pol_explicit")

        with pytest.raises(PoliciedRowDistributionError):
            repos["registry"].register(
                id="pol_explicit",
                name="pol_explicit",
                source_type="keboola",
                query_mode="local",
                server_only=False,
            )

        row = repos["registry"].get("pol_explicit")
        assert bool(row["server_only"]) is True
        assert row["access_policy_sql"] == self.POLICY
        assert row["query_mode"] == "materialized", "the refused upsert must not have landed"

    def test_reregister_of_a_policied_remote_row_as_local_is_refused(self, repos):
        """The other undistributed shape: query_mode='remote', server_only
        false. Moving it to 'local' distributes it, so it is refused rather
        than silently rewritten."""
        from src.repository_errors import PoliciedRowDistributionError

        self._seed_policied(repos, "pol_remote", query_mode="remote", server_only=False)

        with pytest.raises(PoliciedRowDistributionError):
            repos["registry"].register(
                id="pol_remote",
                name="pol_remote",
                source_type="bigquery",
                query_mode="local",
            )

        row = repos["registry"].get("pol_remote")
        assert row["query_mode"] == "remote"
        assert row["access_policy_sql"] == self.POLICY

    def test_reregister_of_a_policied_remote_row_stays_writable(self, repos):
        """A policied row is not frozen — an upsert that keeps it
        undistributed still lands."""
        self._seed_policied(repos, "pol_edit", query_mode="remote", server_only=False)

        repos["registry"].register(
            id="pol_edit",
            name="Renamed",
            source_type="bigquery",
            query_mode="remote",
        )

        row = repos["registry"].get("pol_edit")
        assert row["name"] == "Renamed"
        assert row["access_policy_sql"] == self.POLICY

    def test_unpolicied_row_still_resets_server_only_to_the_default(self, repos):
        """No policy, no new behavior: the upsert keeps its pre-existing
        last-writer-wins semantics."""
        repos["registry"].register(
            id="plain",
            name="plain",
            source_type="keboola",
            query_mode="local",
            server_only=True,
        )

        repos["registry"].register(id="plain", name="plain", source_type="keboola", query_mode="local")

        assert bool(repos["registry"].get("plain")["server_only"]) is False

    def test_unpolicied_row_registers_distributable_freely(self, repos):
        repos["registry"].register(
            id="plain2",
            name="plain2",
            source_type="keboola",
            query_mode="local",
            server_only=False,
        )
        row = repos["registry"].get("plain2")
        assert bool(row["server_only"]) is False
        assert not (row["access_policy_sql"] or "")


class TestRetirement:
    def test_retiring_round_trips_on_pg_and_is_refused_on_duckdb(self, repos):
        from datetime import UTC, datetime

        from src.repositories import RequiresPostgresBackend

        registry = repos["registry"]
        _seed(repos, "old_t", "old_t")
        _seed(repos, "new_t", "new_t")
        registry.set_retirement("old_t", None, None, None)
        assert registry.list_retired() == []
        if repos["backend"] == "duckdb":
            with pytest.raises(RequiresPostgresBackend):
                registry.set_retirement("old_t", datetime.now(UTC), "new_t", "moved")
            assert registry.get("old_t")["retired_at"] is None
            return
        registry.set_retirement("old_t", datetime.now(UTC), "new_t", "moved")
        [row] = registry.list_retired()
        assert (row["id"], row["replaced_by"], row["retired_note"], row["successor_registered"]) == (
            "old_t",
            "new_t",
            "moved",
            True,
        )
        registry.set_retirement("old_t", None, None, None)
        assert registry.list_retired() == []


class TestEnforcementModeOverride:
    def _bq(self, repos, table_id="bq_t"):
        repos["registry"].register(id=table_id, name=table_id, source_type="bigquery", query_mode="remote")

    def test_a_fresh_row_inherits(self, repos):
        self._bq(repos)
        assert repos["registry"].get("bq_t")["enforcement_mode"] is None
        assert repos["registry"].list_by_source("bigquery")[0]["enforcement_mode"] is None
        assert next(r for r in repos["registry"].list_all() if r["id"] == "bq_t")["enforcement_mode"] is None

    def test_clearing_is_accepted_on_both_backends(self, repos):
        self._bq(repos)
        repos["registry"].set_enforcement_mode("bq_t", None)
        assert repos["registry"].get("bq_t")["enforcement_mode"] is None

    def test_setting_round_trips_on_pg_and_is_refused_on_duckdb(self, repos):
        from src.repositories import RequiresPostgresBackend

        self._bq(repos)
        if repos["backend"] == "duckdb":
            with pytest.raises(RequiresPostgresBackend):
                repos["registry"].set_enforcement_mode("bq_t", "passthrough")
            assert repos["registry"].get("bq_t")["enforcement_mode"] is None
            return
        repos["registry"].set_enforcement_mode("bq_t", "passthrough")
        assert repos["registry"].get("bq_t")["enforcement_mode"] == "passthrough"
        repos["registry"].set_enforcement_mode("bq_t", "service")
        assert repos["registry"].get("bq_t")["enforcement_mode"] == "service"

    def test_reregistering_keeps_the_override(self, repos):
        if repos["backend"] == "duckdb":
            pytest.skip("the override is Postgres-only")
        self._bq(repos)
        repos["registry"].set_enforcement_mode("bq_t", "passthrough")
        self._bq(repos)
        assert repos["registry"].get("bq_t")["enforcement_mode"] == "passthrough"

    def test_the_column_refuses_an_unknown_value(self, repos):
        if repos["backend"] == "duckdb":
            pytest.skip("the override is Postgres-only")
        import sqlalchemy as sa

        self._bq(repos)
        with pytest.raises(sa.exc.IntegrityError):
            with repos["engine"].begin() as conn:
                conn.execute(sa.text("UPDATE table_registry SET enforcement_mode = 'mirror' WHERE id = 'bq_t'"))

    def test_register_writes_the_override_with_the_row(self, repos):
        from src.repositories import RequiresPostgresBackend

        registry = repos["registry"]
        if repos["backend"] == "duckdb":
            with pytest.raises(RequiresPostgresBackend):
                registry.register(
                    id="bq_t", name="bq_t", source_type="bigquery", query_mode="remote", enforcement_mode="passthrough"
                )
            assert registry.get("bq_t") is None
            return
        registry.register(
            id="bq_t", name="bq_t", source_type="bigquery", query_mode="remote", enforcement_mode="passthrough"
        )
        assert registry.get("bq_t")["enforcement_mode"] == "passthrough"
        registry.register(id="bq_t", name="bq_t", source_type="bigquery", query_mode="remote", enforcement_mode=None)
        assert registry.get("bq_t")["enforcement_mode"] is None

    def test_register_with_an_explicit_inherit_is_accepted_on_both_backends(self, repos):
        repos["registry"].register(
            id="bq_t", name="bq_t", source_type="bigquery", query_mode="remote", enforcement_mode=None
        )
        assert repos["registry"].get("bq_t")["enforcement_mode"] is None

    def test_a_refused_override_leaves_no_row(self, repos):
        if repos["backend"] == "duckdb":
            pytest.skip("the override is Postgres-only")
        import sqlalchemy as sa

        with pytest.raises(sa.exc.IntegrityError):
            repos["registry"].register(
                id="bq_t", name="bq_t", source_type="bigquery", query_mode="remote", enforcement_mode="mirror"
            )
        assert repos["registry"].get("bq_t") is None


@pytest.mark.parametrize("other", ["keboola", "data_app", None])
def test_a_non_bigquery_upsert_cannot_take_over_a_bigquery_row(repos, other):
    from src.repository_errors import BigQueryRegistryIdTaken

    repo = repos["registry"]
    repo.register(
        id="bq.fin.ue", name="ue", source_type="bigquery", bucket="fin", source_table="ue", query_mode="remote"
    )

    with pytest.raises(BigQueryRegistryIdTaken) as exc:
        repo.register(id="bq.fin.ue", name="ue", source_type=other, query_mode="local")

    assert exc.value.table_id == "bq.fin.ue"
    row = repo.get("bq.fin.ue")
    assert row["source_type"] == "bigquery"
    assert row["query_mode"] == "remote"


def test_a_bigquery_row_may_still_be_rewritten_as_bigquery_and_others_as_anything(repos):
    repo = repos["registry"]
    repo.register(
        id="bq.fin.ue", name="ue", source_type="bigquery", bucket="fin", source_table="ue", query_mode="remote"
    )
    repo.register(
        id="bq.fin.ue", name="ue2", source_type="bigquery", bucket="fin", source_table="ue", query_mode="remote"
    )
    repo.register(id="kb_t", name="kb_t", source_type="keboola", query_mode="local")
    repo.register(id="kb_t", name="kb_t", source_type="bigquery", bucket="fin", source_table="t", query_mode="remote")

    assert repo.get("bq.fin.ue")["name"] == "ue2"
    assert repo.get("kb_t")["source_type"] == "bigquery"


def test_a_bigquery_row_written_after_the_prior_read_is_not_overwritten(repos, monkeypatch):
    if repos["backend"] != "pg":
        pytest.skip("the race needs a second writer; DuckDB app-state is single-writer")
    import sqlalchemy as sa

    import src.repositories.table_registry_pg as registry_pg
    from src.repository_errors import BigQueryRegistryIdTaken

    real_guard = registry_pg._policy_guarded_server_only
    second_writer = sa.create_engine(repos["engine"].url, poolclass=sa.pool.NullPool)

    def a_bigquery_row_lands_meanwhile(**kwargs):
        with second_writer.begin() as other:
            other.execute(
                sa.text(
                    "INSERT INTO table_registry (id, name, source_type, bucket, source_table, query_mode) "
                    "VALUES ('bq.fin.ue', 'ue', 'bigquery', 'fin', 'ue', 'remote')"
                )
            )
        return real_guard(**kwargs)

    monkeypatch.setattr(registry_pg, "_policy_guarded_server_only", a_bigquery_row_lands_meanwhile)

    with pytest.raises(BigQueryRegistryIdTaken):
        repos["registry"].register(id="bq.fin.ue", name="ue", source_type="data_app", query_mode="local")

    second_writer.dispose()
    assert repos["registry"].get("bq.fin.ue")["source_type"] == "bigquery"
