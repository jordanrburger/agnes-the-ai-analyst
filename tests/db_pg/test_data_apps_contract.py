"""Cross-engine contract tests for the data_apps repository.

Parametrises over [DuckDB impl, Postgres impl]. The same calls go to
both; the same return shapes must come back. Any divergence is a bug in
whichever side is wrong (DuckDB is the contract authority).

Follows the pattern established in ``test_memory_domains_contract.py``.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest
import sqlalchemy as sa
from tests._system_db import migrated_system_db

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# repo construction helpers — one per backend
# ---------------------------------------------------------------------------


def _make_duckdb_repo(tmp_path):
    from src.repositories.data_apps import DataAppsRepository

    conn = migrated_system_db(str(tmp_path / "duck.duckdb"))
    return DataAppsRepository(conn), conn


def _make_pg_repo(pg_engine_at_head, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine_at_head.url))
    from src import db_pg

    db_pg.dispose()
    db_pg.get_engine()

    from src.repositories.data_apps_pg import DataAppsPgRepository

    return DataAppsPgRepository(db_pg.get_engine()), None


@pytest.fixture(params=["duckdb", "pg"])
def repo(request, tmp_path, monkeypatch):
    """Yields a data_apps repo bound to either DuckDB or PG."""
    backend = request.param
    if backend == "duckdb":
        repo, conn = _make_duckdb_repo(tmp_path)
        yield repo
        if conn is not None:
            conn.close()
    else:
        pg_engine_at_head = request.getfixturevalue("pg_engine_at_head")
        repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
        yield repo


@pytest.fixture
def backend(request):
    return request.node.callspec.params["repo"]


# ---------------------------------------------------------------------------
# contract tests — same calls, same answers from both engines
# ---------------------------------------------------------------------------


def test_create_then_get_consistent(repo):
    aid = repo.create(slug="sales-dash", name="Sales dashboard", owner_user_id="u1")
    row = repo.get(aid)
    assert row is not None
    assert aid.startswith("app_")
    assert row["id"] == aid
    assert row["slug"] == "sales-dash"
    assert row["name"] == "Sales dashboard"
    assert row["owner_user_id"] == "u1"
    assert row["state"] == "created"
    assert row["repo_mode"] == "internal"
    assert row["sleep_mode"] == "recreate"
    assert row["idle_timeout_s"] == 1800


def test_get_by_slug_consistent(repo):
    aid = repo.create(slug="x", name="X", owner_user_id="u1")
    found = repo.get_by_slug("x")
    assert found is not None
    assert found["id"] == aid
    assert repo.get_by_slug("nope") is None


def test_slug_unique_raises(repo):
    repo.create(slug="dup", name="A", owner_user_id="u1")
    with pytest.raises((duckdb.ConstraintException, sa.exc.IntegrityError)):
        repo.create(slug="dup", name="B", owner_user_id="u2")


def test_list_filters_by_owner_and_state(repo):
    a = repo.create(slug="a", name="A", owner_user_id="u1")
    repo.create(slug="b", name="B", owner_user_id="u2")
    repo.set_state(a, "running")

    by_owner = repo.list(owner_user_id="u1")
    assert {r["id"] for r in by_owner} == {a}

    by_state = repo.list(state="running")
    assert {r["id"] for r in by_state} == {a}

    assert len(repo.list(limit=1000)) == 2


def test_list_filters_by_a_list_of_owners_and_pages(repo):
    a = repo.create(slug="oa", name="A", owner_user_id="u1")
    b = repo.create(slug="ob", name="B", owner_user_id="u2")
    repo.create(slug="oc", name="C", owner_user_id="u3")

    assert {r["id"] for r in repo.list(owner_user_ids=["u1", "u2"])} == {a, b}
    assert repo.list(owner_user_ids=[]) == []
    first = repo.list(owner_user_ids=["u1", "u2"], limit=1)
    rest = repo.list(owner_user_ids=["u1", "u2"], limit=1, offset=1)
    assert {r["id"] for r in first + rest} == {a, b}
    assert len(first) == len(rest) == 1


def test_set_state_and_record_deploy(repo):
    aid = repo.create(slug="s", name="S", owner_user_id="u1")
    repo.set_state(aid, "deploying", detail="building image")
    row = repo.get(aid)
    assert row["state"] == "deploying"
    assert row["state_detail"] == "building image"

    repo.record_deploy(aid, "abc123")
    row = repo.get(aid)
    assert row["deployed_sha"] == "abc123"
    assert row["last_deploy_at"] is not None


def test_touch_last_request(repo):
    aid = repo.create(slug="t", name="T", owner_user_id="u1")
    assert repo.get(aid)["last_request_at"] is None
    repo.touch_last_request(aid)
    assert repo.get(aid)["last_request_at"] is not None


def test_clear_error_only_flips_a_matching_error(repo):
    aid = repo.create(slug="ce", name="CE", owner_user_id="u1")
    repo.set_state(aid, "error", "container not listening")
    assert repo.clear_error(aid, "deploy failed") is False
    assert repo.get(aid)["state"] == "error"
    assert repo.clear_error(aid, "container not listening") is True
    row = repo.get(aid)
    assert row["state"] == "running"
    assert not row["state_detail"]
    repo.set_state(aid, "stopped")
    assert repo.clear_error(aid, "container not listening") is False
    assert repo.get(aid)["state"] == "stopped"


def test_list_idle_consistent(repo, backend):
    aid = repo.create(slug="i", name="I", owner_user_id="u1")
    repo.set_state(aid, "running")

    if backend == "duckdb":
        repo.conn.execute(
            "UPDATE data_apps SET last_request_at = now() - INTERVAL 2 HOUR WHERE id = ?",
            [aid],
        )
    else:
        with repo._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE data_apps SET last_request_at = now() - INTERVAL '2 hours' WHERE id = :id"),
                {"id": aid},
            )

    assert [r["id"] for r in repo.list_idle(older_than_s=3600)] == [aid]
    assert repo.list_idle(older_than_s=3600 * 3) == []


def test_update_whitelist(repo):
    aid = repo.create(slug="w", name="W", owner_user_id="u1")
    assert repo.update(aid, mem_limit="2g", service_token_id="t1") is True
    row = repo.get(aid)
    assert row["mem_limit"] == "2g"
    assert row["service_token_id"] == "t1"

    with pytest.raises(ValueError):
        repo.update(aid, state="running")


def test_delete_round_trip(repo):
    aid = repo.create(slug="ghost", name="Ghost", owner_user_id="u1")
    assert repo.delete(aid) is True
    assert repo.get(aid) is None
    assert repo.delete(aid) is False


def test_trashed_rows_are_hidden_unless_asked(repo, backend):
    aid = repo.create(slug="binned", name="Binned", owner_user_id="u1")
    assert repo.get_by_slug("binned", include_trashed=True)["id"] == aid
    assert [r["slug"] for r in repo.list(include_trashed=True)] == ["binned"]
    if backend == "duckdb":
        assert repo.list(trashed_only=True) == []
        return
    assert repo.trash(aid, "u2") is True
    assert repo.trash(aid, "u2") is False
    assert repo.get_by_slug("binned") is None
    assert repo.list() == []
    assert [r["slug"] for r in repo.list(trashed_only=True)] == ["binned"]
    row = repo.get_by_slug("binned", include_trashed=True)
    assert row["trashed_by"] == "u2" and row["trashed_at"] is not None
    assert repo.restore(aid) is True
    assert repo.get_by_slug("binned")["trashed_at"] is None


def test_draft_lifecycle(repo):
    p = repo.create(slug="cp", name="CP", owner_user_id="u1")
    d = repo.create_draft(parent_app_id=p, slug="cp--i", branch="i", owner_user_id="u1")
    got = repo.get(d)
    assert bool(got["is_draft"]) is True  # duckdb bool vs pg bool
    assert got["parent_app_id"] == p
    assert got["draft_branch"] == "i"
    assert [r["id"] for r in repo.list_drafts(p)] == [d]
    assert "cp--i" not in {r["slug"] for r in repo.list(include_drafts=False)}


# ---------------------------------------------------------------------------
# linked (externally-hosted) data apps — v108
# ---------------------------------------------------------------------------


def test_upsert_linked_insert_then_update(repo):
    row1 = repo.upsert_linked(
        slug="kbc-sales",
        source_ref="conn1:app1",
        name="Sales",
        description="orig",
        external_url="https://example.com/app1",
    )
    assert row1["repo_mode"] == "linked"
    assert bool(row1["managed"]) is True
    assert row1["external_url"] == "https://example.com/app1"
    assert row1["source_ref"] == "conn1:app1"
    assert row1["state"] == "linked"

    # second upsert with the same source_ref updates in place (no new row)
    row2 = repo.upsert_linked(
        slug="kbc-sales",
        source_ref="conn1:app1",
        name="Sales v2",
        description="new",
        external_url="https://example.com/app1b",
    )
    assert row2["id"] == row1["id"]
    assert row2["name"] == "Sales v2"
    assert row2["external_url"] == "https://example.com/app1b"
    assert len(repo.list_linked()) == 1


def test_description_override_survives_resync(repo):
    repo.upsert_linked(
        slug="kbc-a",
        source_ref="c:a",
        name="A",
        description="synced",
        external_url="https://example.com/a",
    )
    assert repo.set_description_override("kbc-a", "admin desc") is True
    row = repo.get_by_slug("kbc-a")
    assert repo.effective_description(row) == "admin desc"

    # a re-sync changes the synced description but the admin override still wins
    repo.upsert_linked(
        slug="kbc-a",
        source_ref="c:a",
        name="A",
        description="synced-2",
        external_url="https://example.com/a2",
    )
    row = repo.get_by_slug("kbc-a")
    assert row["description"] == "synced-2"
    assert row["description_override"] == "admin desc"
    assert repo.effective_description(row) == "admin desc"


def test_effective_description_falls_back_to_synced(repo):
    repo.upsert_linked(
        slug="kbc-b",
        source_ref="c:b",
        name="B",
        description="synced only",
        external_url="https://example.com/b",
    )
    row = repo.get_by_slug("kbc-b")
    assert repo.effective_description(row) == "synced only"


def test_soft_delete_missing_linked_scoped_per_source(repo):
    repo.upsert_linked(
        slug="a1", source_ref="conn1:a1", name="A1", description="", external_url="https://example.com/a1"
    )
    repo.upsert_linked(
        slug="a2", source_ref="conn1:a2", name="A2", description="", external_url="https://example.com/a2"
    )
    repo.upsert_linked(
        slug="b1", source_ref="conn2:b1", name="B1", description="", external_url="https://example.com/b1"
    )

    # conn1 reconcile keeps only a1 → a2 hidden; conn2's b1 untouched
    hidden = repo.soft_delete_missing_linked(source_ref_prefix="conn1:", keep_source_refs=["conn1:a1"])
    assert hidden == 1

    active = {r["slug"] for r in repo.list_linked()}
    assert active == {"a1", "b1"}

    all_including = {r["slug"] for r in repo.list_linked(include_hidden=True)}
    assert all_including == {"a1", "a2", "b1"}


def test_reappearing_linked_app_relinks_losslessly(repo):
    repo.upsert_linked(
        slug="r1", source_ref="conn1:r1", name="R1", description="", external_url="https://example.com/r1"
    )
    repo.set_description_override("r1", "kept")
    repo.soft_delete_missing_linked(source_ref_prefix="conn1:", keep_source_refs=[])
    assert {r["slug"] for r in repo.list_linked()} == set()

    # app reappears in Keboola → re-upsert reactivates the SAME row + keeps override
    row = repo.upsert_linked(
        slug="r1", source_ref="conn1:r1", name="R1", description="back", external_url="https://example.com/r1"
    )
    assert row["state"] == "linked"
    assert row["description_override"] == "kept"
    assert {r["slug"] for r in repo.list_linked()} == {"r1"}


def test_an_empty_override_clears_rather_than_falls_through(repo):
    """`effective_description` keys on IS NOT NULL, not truthiness: an empty
    override is a deliberate "no description", and the old `or` chain read it
    as unset and returned the synced text instead (Devin Review on #2549).
    `None` still means no override."""
    repo.upsert_linked(
        slug="kbc-d", source_ref="c:d", name="D", description="synced", external_url="https://example.com/d"
    )
    assert repo.effective_description(repo.get_by_slug("kbc-d")) == "synced"

    assert repo.set_description_override("kbc-d", "") is True
    assert repo.effective_description(repo.get_by_slug("kbc-d")) == ""

    assert repo.set_description_override("kbc-d", None) is True
    assert repo.effective_description(repo.get_by_slug("kbc-d")) == "synced"


def test_create_linked_unmanaged_has_no_provenance(repo):
    """An operator-linked app (#2345): `managed=False`, `source_ref=None`.
    Both halves matter — `managed` is what keeps a sync sweep off it, and a
    NULL (not '') `source_ref` is what keeps two hand-linked rows from looking
    like the same provenance."""
    app_id = repo.create_linked(
        slug="legacy-bi",
        name="Legacy BI",
        external_url="https://bi.example.com/",
        source_ref=None,
        owner_user_id="u1",
        managed=False,
    )
    row = repo.get(app_id)
    assert row["repo_mode"] == "linked"
    assert row["state"] == "linked"
    assert bool(row["managed"]) is False
    assert row["source_ref"] is None
    assert row["owner_user_id"] == "u1"
    # It is a linked app like any other as far as reads go.
    assert {r["slug"] for r in repo.list_linked()} == {"legacy-bi"}
    # A second one does not collide on the empty provenance.
    repo.create_linked(
        slug="team-wiki",
        name="Wiki",
        external_url="https://wiki.example.com/",
        source_ref=None,
        owner_user_id="u1",
        managed=False,
    )
    assert repo.get_by_source_ref("") is None
    assert len(repo.list_linked()) == 2


def test_soft_delete_never_touches_an_unmanaged_linked_row(repo):
    """The sweep retires rows whose UPSTREAM app disappeared. An operator's
    link has no upstream, so it must be out of the sweep's reach even when its
    `source_ref` would match the prefix — the scope is `managed`, not the
    prefix alone (the prefix is per-connection, and a hand-linked row is not
    any connection's to retire)."""
    repo.upsert_linked(
        slug="synced", source_ref="conn1:a", name="Synced", description="", external_url="https://example.com/a"
    )
    repo.create_linked(
        slug="hand-linked",
        name="Hand linked",
        external_url="https://example.com/manual",
        # Deliberately inside conn1's prefix: proves the guard is `managed`,
        # not merely "an operator row happens to have no source_ref".
        source_ref="conn1:manual",
        owner_user_id="u1",
        managed=False,
    )

    hidden = repo.soft_delete_missing_linked(source_ref_prefix="conn1:", keep_source_refs=[])
    assert hidden == 1, "only the sync-owned row is retired"
    assert {r["slug"] for r in repo.list_linked()} == {"hand-linked"}
    assert repo.get_by_slug("hand-linked")["state"] == "linked"


def test_create_linked_still_defaults_to_managed(repo):
    """The ingest reconciler calls `create_linked` without `managed=`; its rows
    must stay sync-owned or the sweep stops retiring anything."""
    repo.create_linked(slug="ingested", name="I", external_url="https://example.com/i", source_ref="conn9:i")
    assert bool(repo.get_by_slug("ingested")["managed"]) is True


def test_data_identity_default_and_set(repo, backend):
    """`data_identity` is a Postgres-only column (A3: revision 0113, no DuckDB
    ladder step). Both backends READ as 'owner' by default through the
    shared helper; only Postgres can WRITE it, DuckDB refuses typed."""
    from src.data_apps.identity import data_identity_of
    from src.repository_errors import RequiresPostgresBackend

    repo.create(slug="ident", name="I", owner_user_id="u1")
    assert data_identity_of(repo.get_by_slug("ident")) == "owner"

    if backend == "pg":
        assert repo.get_by_slug("ident")["data_identity"] == "owner"  # the column itself, with its default
        assert repo.set_data_identity("ident", "viewer") is True
        assert repo.get_by_slug("ident")["data_identity"] == "viewer"
        assert data_identity_of(repo.get_by_slug("ident")) == "viewer"
        assert repo.set_data_identity("nope", "viewer") is False
        with pytest.raises(ValueError):
            repo.set_data_identity("ident", "everyone")
        assert repo.set_data_identity("ident", "service_account:svc1") is True
        assert data_identity_of(repo.get_by_slug("ident")) == "service_account"
        assert [r["slug"] for r in repo.list_for_service_account("svc1")] == ["ident"]
        assert repo.list_for_service_account("svc2") == []
    else:
        assert "data_identity" not in repo.get_by_slug("ident")
        with pytest.raises(RequiresPostgresBackend) as exc:
            repo.set_data_identity("ident", "viewer")
        assert exc.value.feature == "data_app.data_identity"
        with pytest.raises(RequiresPostgresBackend):
            repo.list_for_service_account("svc1")


def test_size_default_and_set(repo, backend):
    from src.data_apps import sizes
    from src.repository_errors import RequiresPostgresBackend

    repo.create(slug="sized", name="Sized", owner_user_id="u1")
    assert sizes.resolve(repo.get_by_slug("sized"))[0] == "small"

    if backend == "pg":
        assert repo.get_by_slug("sized")["size"] is None
        assert repo.set_size("sized", "large") is True
        assert repo.get_by_slug("sized")["size"] == "large"
        assert sizes.resolve(repo.get_by_slug("sized")) == ("large", sizes.SIZES["large"])
        assert repo.set_size("sized", None) is True
        assert repo.get_by_slug("sized")["size"] is None
        assert repo.set_size("nope", "large") is False
        with pytest.raises(ValueError):
            repo.set_size("sized", "huge")
    else:
        assert "size" not in repo.get_by_slug("sized")
        with pytest.raises(RequiresPostgresBackend) as exc:
            repo.set_size("sized", "large")
        assert exc.value.feature == "data_app.size"


def test_size_check_constraint_rejects_unknown_value(repo, backend):
    if backend != "pg":
        pytest.skip("size is a Postgres-only column")
    import sqlalchemy as sa
    from sqlalchemy import exc as sa_exc

    repo.create(slug="ck", name="Ck", owner_user_id="u1")
    with pytest.raises(sa_exc.IntegrityError):
        with repo._engine.begin() as conn:
            conn.execute(sa.text("UPDATE data_apps SET size = 'huge' WHERE slug = 'ck'"))


def test_files_cache_ttl_s_default_and_set(repo, backend):
    """`files_cache_ttl_s` is a Postgres-only column (A3: revision 0336, no
    DuckDB ladder step). Both backends read it absent/`0` by default (treated
    as no-cache by `src.data_apps.files.serving_headers`); only Postgres can
    WRITE it, DuckDB refuses typed."""
    from src.repository_errors import RequiresPostgresBackend

    repo.create(slug="cached", name="Cached", owner_user_id="u1")

    if backend == "pg":
        assert repo.get_by_slug("cached")["files_cache_ttl_s"] == 0
        assert repo.set_files_cache_ttl_s("cached", 300) is True
        assert repo.get_by_slug("cached")["files_cache_ttl_s"] == 300
        assert repo.set_files_cache_ttl_s("nope", 300) is False
    else:
        assert "files_cache_ttl_s" not in repo.get_by_slug("cached")
        with pytest.raises(RequiresPostgresBackend) as exc:
            repo.set_files_cache_ttl_s("cached", 300)
        assert exc.value.feature == "data_app.files_cache_ttl_s"


def test_stop_paused_after_s_default_and_set(repo, backend):
    from src.repository_errors import RequiresPostgresBackend

    repo.create(slug="paused", name="Paused", owner_user_id="u1")

    if backend == "pg":
        assert repo.get_by_slug("paused")["stop_paused_after_s"] is None
        assert repo.set_stop_paused_after_s("paused", 3600) is True
        assert repo.get_by_slug("paused")["stop_paused_after_s"] == 3600
        assert repo.set_stop_paused_after_s("paused", None) is True
        assert repo.get_by_slug("paused")["stop_paused_after_s"] is None
        assert repo.set_stop_paused_after_s("nope", 3600) is False
    else:
        assert "stop_paused_after_s" not in repo.get_by_slug("paused")
        with pytest.raises(RequiresPostgresBackend) as exc:
            repo.set_stop_paused_after_s("paused", 3600)
        assert exc.value.feature == "data_app.stop_paused_after_s"


def test_data_package_ids_default_and_set(repo, backend):
    """`data_package_ids` is a Postgres-only column (A3: revision 0123, no
    DuckDB ladder step). Both backends READ as `[]` by default through the
    shared helper; only Postgres can WRITE it, DuckDB refuses typed."""
    from src.data_apps.packages import declared_package_ids_of
    from src.repository_errors import RequiresPostgresBackend

    repo.create(slug="pkgs", name="P", owner_user_id="u1")
    assert declared_package_ids_of(repo.get_by_slug("pkgs")) == []

    if backend == "pg":
        assert repo.get_by_slug("pkgs")["data_package_ids"] == []  # the column itself, with its default
        assert repo.set_data_package_ids("pkgs", ["pkg_aaa", "pkg_bbb"]) is True
        row = repo.get_by_slug("pkgs")
        assert row["data_package_ids"] == ["pkg_aaa", "pkg_bbb"]
        assert declared_package_ids_of(row) == ["pkg_aaa", "pkg_bbb"]
        assert repo.set_data_package_ids("nope", ["pkg_aaa"]) is False
        with pytest.raises(ValueError):
            repo.set_data_package_ids("pkgs", "not-a-list")
        with pytest.raises(ValueError):
            repo.set_data_package_ids("pkgs", [1, 2])
    else:
        assert "data_package_ids" not in repo.get_by_slug("pkgs")
        with pytest.raises(RequiresPostgresBackend) as exc:
            repo.set_data_package_ids("pkgs", ["pkg_aaa"])
        assert exc.value.feature == "data_app.data_package_ids"


def test_transfer_owner_moves_the_app_and_its_drafts(repo):
    parent = repo.create(slug="tp", name="TP", owner_user_id="u1")
    draft = repo.create_draft(parent_app_id=parent, slug="tp--i", branch="i", owner_user_id="u1")
    other = repo.create(slug="other", name="Other", owner_user_id="u1")
    assert repo.transfer_owner(parent, "u2") == 2
    assert repo.get(parent)["owner_user_id"] == "u2"
    assert repo.get(draft)["owner_user_id"] == "u2"
    assert repo.get(other)["owner_user_id"] == "u1"
