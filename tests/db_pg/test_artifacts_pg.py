"""Artifacts metadata — repository contract, on Postgres.

PG-side by necessity, not by preference: every ``artifacts*`` table is
Postgres-only (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"), so Postgres is the only backend on which any of this can run
at all. Pattern follows ``tests/db_pg/test_issue_reports_pg.py``: a local
fixture runs the Alembic ladder to head against ``pg_engine`` and hands back
the repository instance directly.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head
from tests.db_pg.test_issue_reports_pg import REPO_ROOT  # same alembic bootstrap helper


def _upgrade(pg_engine) -> None:
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)


@pytest.fixture
def repo(pg_engine):
    _upgrade(pg_engine)
    with pg_engine.begin() as conn:
        for uid, email in (("u1", "a@example.com"), ("u2", "b@example.com")):
            conn.execute(
                sa.text("INSERT INTO users (id, email, created_at) VALUES (:id, :email, now()) ON CONFLICT DO NOTHING"),
                {"id": uid, "email": email},
            )
        for gid, name in (("g1", "Analysts"), ("g2", "Everyone")):
            conn.execute(
                sa.text(
                    "INSERT INTO user_groups (id, name, created_at) VALUES (:id, :name, now()) ON CONFLICT DO NOTHING"
                ),
                {"id": gid, "name": name},
            )

    from src.repositories.artifacts_pg import ArtifactsPgRepository

    return ArtifactsPgRepository(pg_engine)


def _mk(repo, **over):
    kwargs = {
        "owner_user_id": "u1",
        "title": "Q3",
        "visibility": "instance",
        "instance_audience": "shared",
        "reader_menu": True,
    }
    kwargs.update(over)
    return repo.create(**kwargs)


def _reserve(repo, pub_id, *, source_type="html", source_key=None, state=None, design_system_ref=None):
    with repo.engine.begin() as conn:
        n = repo.allocate_version_number(conn, pub_id)
        repo.reserve_version(
            conn,
            pub_id,
            n,
            author_user_id="u1",
            author_agent_id=None,
            title="T",
            note=None,
            base_version=None,
            source_type=source_type,
            html_key=f"artifacts/{pub_id}/v{n}/index.html",
            source_key=source_key,
            design_system_ref=design_system_ref,
        )
        if state is not None:
            repo.finalize_version(conn, pub_id, n, state=state, html_bytes=10, source_bytes=0, html_sha256="x")
    return n


# -- artifact row -----------------------------------------------------


def test_create_allocates_ids_and_first_number(repo):
    row = _mk(repo, title="Q3")
    assert len(row["id"]) >= 20 and row["share_id"] == row["id"] and row["next_version"] == 1
    assert row["head_version"] is None and row["status"] == "draft"
    with repo.engine.begin() as conn:
        n1 = repo.allocate_version_number(conn, row["id"])
        n2 = repo.allocate_version_number(conn, row["id"])
    assert (n1, n2) == (1, 2)


def test_create_round_trips_the_agent_context(repo):
    row = _mk(repo, created_by_agent_id="ag1", created_by_context={"delegated_by": "u2"})
    assert repo.get(row["id"])["created_by_context"] == {"delegated_by": "u2"}
    assert repo.get(row["id"])["created_by_agent_id"] == "ag1"


def test_get_by_share_id_and_rotation(repo):
    row = _mk(repo)
    assert repo.get_by_share_id(row["share_id"])["id"] == row["id"]
    new_share = repo.rotate_share_id(row["id"])
    assert new_share != row["share_id"]
    assert repo.get_by_share_id(row["share_id"]) is None
    assert repo.get_by_share_id(new_share)["id"] == row["id"]


def test_update_settings_whitelists_fields(repo):
    row = _mk(repo)
    assert row["comments_open"] is True and row["comments_visible"] is True
    updated = repo.update_settings(
        row["id"], title="Renamed", comments_open=False, comments_visible=False, reader_menu=False
    )
    assert updated["title"] == "Renamed" and updated["comments_open"] is False and updated["comments_visible"] is False
    assert updated["reader_menu"] is False
    with pytest.raises(ValueError):
        repo.update_settings(row["id"], next_version=99)


def test_reader_menu_hidden_defaults_to_empty_list(repo):
    row = _mk(repo)
    assert row["reader_menu_hidden"] == []


def test_create_accepts_an_explicit_reader_menu_hidden(repo):
    # The repository stores the list verbatim (canonicalization is the
    # service's job via ``normalize_reader_menu_hidden``, not the repo's).
    row = _mk(repo, reader_menu_hidden=["markdown", "versions"])
    assert row["reader_menu_hidden"] == ["markdown", "versions"]
    assert repo.get(row["id"])["reader_menu_hidden"] == ["markdown", "versions"]


def test_update_settings_round_trips_reader_menu_hidden(repo):
    row = _mk(repo)
    updated = repo.update_settings(row["id"], reader_menu_hidden=["chat", "about"])
    assert updated["reader_menu_hidden"] == ["chat", "about"]
    assert repo.get(row["id"])["reader_menu_hidden"] == ["chat", "about"]
    # Clearing back to the empty list (show everything) round-trips too.
    cleared = repo.update_settings(row["id"], reader_menu_hidden=[])
    assert cleared["reader_menu_hidden"] == []


def test_setting_a_password_bumps_the_epoch(repo):
    """The epoch is what invalidates already-issued unlock cookies, so it must
    move on BOTH set and clear — a cleared password that left old grants
    valid would be a silent downgrade."""
    row = _mk(repo)
    assert row["password_epoch"] == 0
    assert repo.update_settings(row["id"], password_hash="$argon2id$x")["password_epoch"] == 1
    assert repo.update_settings(row["id"], password_hash=None)["password_epoch"] == 2
    # A settings write that does not touch the password leaves the epoch alone.
    assert repo.update_settings(row["id"], title="t")["password_epoch"] == 2


def test_list_for_user_covers_owner_and_granted_groups(repo):
    mine = _mk(repo, owner_user_id="u1", title="Mine")
    theirs = _mk(repo, owner_user_id="u2", title="Theirs")
    shared = _mk(repo, owner_user_id="u2", title="Shared with me")
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO resource_grants (id, group_id, resource_type, resource_id) "
                "VALUES ('rg1', 'g1', 'artifact', :rid)"
            ),
            {"rid": shared["id"]},
        )
    ids = {r["id"] for r in repo.list_for_user("u1", group_ids=["g1"])}
    assert mine["id"] in ids and shared["id"] in ids and theirs["id"] not in ids
    # No groups at all -> owner rows only.
    assert {r["id"] for r in repo.list_for_user("u1", group_ids=[])} == {mine["id"]}
    # The title filter is applied on top, case-insensitively.
    assert [r["id"] for r in repo.list_for_user("u1", group_ids=["g1"], q="shared")] == [shared["id"]]


def test_list_all_and_status_filter(repo):
    a = _mk(repo, title="A")
    b = _mk(repo, title="B")
    repo.update_settings(b["id"], status="final")
    assert {r["id"] for r in repo.list_all()} == {a["id"], b["id"]}
    assert [r["id"] for r in repo.list_all(status="final")] == [b["id"]]


# -- versions ------------------------------------------------------------


def test_reserve_finalize_and_head(repo):
    row = _mk(repo, visibility="public", instance_audience="everyone")
    with repo.engine.begin() as conn:
        n = repo.allocate_version_number(conn, row["id"])
        repo.reserve_version(
            conn,
            row["id"],
            n,
            author_user_id="u1",
            author_agent_id=None,
            title="T",
            note=None,
            base_version=None,
            source_type="html",
            html_key=f"artifacts/{row['id']}/v{n}/index.html",
            source_key=None,
            design_system_ref=None,
        )
    assert repo.get_version(row["id"], n)["state"] == "reserved"
    with repo.engine.begin() as conn:
        repo.finalize_version(conn, row["id"], n, state="live", html_bytes=10, source_bytes=0, html_sha256="x")
        assert repo.recompute_head(conn, row["id"]) == n
    assert repo.get(row["id"])["head_version"] == n
    version = repo.get_version(row["id"], n)
    assert version["state"] == "live" and version["html_bytes"] == 10 and version["finalized_at"] is not None


def test_recompute_head_keeps_a_pin_but_falls_back_when_it_dies(repo):
    row = _mk(repo)
    v1 = _reserve(repo, row["id"], state="live")
    v2 = _reserve(repo, row["id"], state="live")
    repo.update_settings(row["id"], head_mode="pinned", head_version=v1)
    with repo.engine.begin() as conn:
        assert repo.recompute_head(conn, row["id"]) == v1
    with repo.engine.begin() as conn:
        repo.delete_version(conn, row["id"], v1)
        assert repo.recompute_head(conn, row["id"]) == v2


def test_recompute_head_is_none_without_a_live_version(repo):
    row = _mk(repo)
    _reserve(repo, row["id"])
    with repo.engine.begin() as conn:
        assert repo.recompute_head(conn, row["id"]) is None
    assert repo.get(row["id"])["head_version"] is None


def test_recompute_head_mirrors_the_head_versions_design_system(repo):
    row = _mk(repo, design_system_ref="stale@1")
    v1 = _reserve(repo, row["id"], state="live", design_system_ref="ds_a@1")
    v2 = _reserve(repo, row["id"], state="live")
    assert repo.get_version(row["id"], v1)["design_system_ref_state"] == "resolved"
    assert repo.get_version(row["id"], v2)["design_system_ref_state"] is None
    with repo.engine.begin() as conn:
        repo.recompute_head(conn, row["id"])
    assert repo.get(row["id"])["design_system_ref"] is None
    repo.update_settings(row["id"], head_mode="pinned", head_version=v1)
    with repo.engine.begin() as conn:
        repo.recompute_head(conn, row["id"])
    assert repo.get(row["id"])["design_system_ref"] == "ds_a@1"
    with repo.engine.begin() as conn:
        repo.delete_version(conn, row["id"], v1)
        repo.delete_version(conn, row["id"], v2)
        repo.recompute_head(conn, row["id"])
    assert repo.get(row["id"])["design_system_ref"] is None


def test_list_versions_filters_by_state(repo):
    row = _mk(repo)
    live = _reserve(repo, row["id"], state="live")
    second = _reserve(repo, row["id"], state="live")
    reserved = _reserve(repo, row["id"])
    assert [v["number"] for v in repo.list_versions(row["id"])] == [second, live]
    assert [v["number"] for v in repo.list_versions(row["id"], states=("live",))] == [second, live]
    assert reserved in [v["number"] for v in repo.list_versions(row["id"], states=("reserved",))]


def test_delete_version_returns_the_row_for_its_keys(repo):
    row = _mk(repo)
    n = _reserve(repo, row["id"], source_type="markdown", source_key="k/source.md", state="live")
    with repo.engine.begin() as conn:
        gone = repo.delete_version(conn, row["id"], n)
    assert gone["source_key"] == "k/source.md" and gone["html_key"].endswith("index.html")
    assert repo.get_version(row["id"], n) is None


def test_claim_expired_reserved_only_takes_stale_reservations(repo):
    row = _mk(repo)
    stale = _reserve(repo, row["id"])
    fresh = _reserve(repo, row["id"])
    live = _reserve(repo, row["id"], state="live")
    with repo.engine.begin() as conn:
        # The live version is aged too: only its state keeps it from the claim.
        conn.execute(
            sa.text(
                "UPDATE artifact_versions SET reserved_at = now() - interval '2 hours' "
                "WHERE artifact_id = :p AND number IN (:n, :live)"
            ),
            {"p": row["id"], "n": stale, "live": live},
        )
    cutoff = datetime.now(UTC) - timedelta(hours=1)
    numbers = {r["number"] for r in repo.claim_expired_reserved(cutoff)}
    assert numbers == {stale}
    assert repo.get_version(row["id"], stale) is None
    assert repo.get_version(row["id"], fresh)["state"] == "reserved"
    assert repo.get_version(row["id"], live)["state"] == "live"
    assert [d["object_key"] for d in repo.pending_blob_deletions()] == [f"artifacts/{row['id']}/v{stale}/index.html"]
    assert repo.claim_expired_reserved(cutoff) == []


def test_all_referenced_keys_spans_every_artifact(repo):
    a = _mk(repo)
    b = _mk(repo)
    na = _reserve(repo, a["id"], source_type="markdown", source_key="a/source.md", state="live")
    _reserve(repo, b["id"])
    keys = repo.all_referenced_keys()
    assert f"artifacts/{a['id']}/v{na}/index.html" in keys
    assert "a/source.md" in keys
    assert None not in keys


# -- deletion ------------------------------------------------------------


def test_delete_returns_keys_and_cascades(repo):
    row = _mk(repo, visibility="public", instance_audience="everyone", comments_open=False, reader_menu=False)
    with repo.engine.begin() as conn:
        n = repo.allocate_version_number(conn, row["id"])
        repo.reserve_version(
            conn,
            row["id"],
            n,
            author_user_id="u1",
            author_agent_id=None,
            title="T",
            note=None,
            base_version=None,
            source_type="markdown",
            html_key="k/index.html",
            source_key="k/source.md",
            design_system_ref=None,
        )
    keys = repo.delete(row["id"])
    assert sorted(keys) == ["k/index.html", "k/source.md"] and repo.get(row["id"]) is None


def test_delete_in_and_the_outbox_commit_together(repo):
    """The purge shape: row delete and blob-deletion rows in ONE transaction.

    That is the whole invariant of spec §6 — a crash in between can only
    orphan a blob (which reconcile finds), never leave a live row pointing at
    content that is already gone. ``delete`` cannot express it, because it
    owns its own transaction.
    """
    row = _mk(repo)
    number = _reserve(repo, row["id"], source_key=f"artifacts/{row['id']}/v1/source.md", state="live")
    version = repo.get_version(row["id"], number)
    with repo.engine.begin() as conn:
        keys = repo.delete_in(conn, row["id"])
        repo.enqueue_blob_deletions(conn, row["id"], keys)
    assert repo.get(row["id"]) is None
    assert sorted(keys) == sorted([version["html_key"], version["source_key"]])
    assert {p["object_key"] for p in repo.pending_blob_deletions()} == set(keys)


def test_delete_in_rolls_back_with_its_caller(repo):
    row = _mk(repo)
    _reserve(repo, row["id"], state="live")
    with pytest.raises(RuntimeError), repo.engine.begin() as conn:
        repo.delete_in(conn, row["id"])
        raise RuntimeError("the caller changed its mind")
    assert repo.get(row["id"]) is not None


def test_update_settings_in_writes_inside_the_callers_transaction(repo):
    row = _mk(repo)
    with repo.engine.begin() as conn:
        assert repo.update_settings_in(conn, row["id"], title="Renamed", head_mode="pinned") is None
        repo.update_settings_in(conn, row["id"])  # an empty patch is a no-op, not an error
    reread = repo.get(row["id"])
    assert reread["title"] == "Renamed" and reread["head_mode"] == "pinned"


def test_update_settings_in_shares_the_whitelist_and_the_epoch_coupling(repo):
    row = _mk(repo)
    with repo.engine.begin() as conn:
        repo.update_settings_in(conn, row["id"], password_hash="$argon2id$x")
    assert repo.get(row["id"])["password_epoch"] == 1
    with pytest.raises(ValueError), repo.engine.begin() as conn:
        repo.update_settings_in(conn, row["id"], next_version=99)


def test_blob_deletion_outbox_round_trip(repo):
    row = _mk(repo)
    with repo.engine.begin() as conn:
        repo.enqueue_blob_deletions(conn, row["id"], ["k/a.html", "k/b.md"])
    pending = repo.pending_blob_deletions()
    assert sorted(p["object_key"] for p in pending) == ["k/a.html", "k/b.md"]
    assert all(p["id"].startswith("pbd_") for p in pending)

    repo.mark_blob_deletion(pending[0]["id"], done=True, error=None)
    repo.mark_blob_deletion(pending[1]["id"], done=False, error="boom")
    still = repo.pending_blob_deletions()
    assert [p["object_key"] for p in still] == [pending[1]["object_key"]]
    assert still[0]["attempts"] == 1 and still[0]["last_error"] == "boom"


# -- grants --------------------------------------------------------------


def test_grants_are_set_read_and_removed(repo):
    row = _mk(repo)
    repo.set_grant(row["id"], "g1", "contribute")
    assert [(g["group_id"], g["level"]) for g in repo.grants_for(row["id"])] == [("g1", "contribute")]
    # Re-setting is an upsert, not a duplicate-key crash.
    repo.set_grant(row["id"], "g1", "manage")
    assert [g["level"] for g in repo.grants_for(row["id"])] == ["manage"]
    repo.remove_grant(row["id"], "g1")
    assert repo.grants_for(row["id"]) == []


def test_level_for_groups_returns_the_strongest(repo):
    row = _mk(repo)
    repo.set_grant(row["id"], "g1", "contribute")
    repo.set_grant(row["id"], "g2", "manage")
    assert repo.level_for_groups(row["id"], ["g1"]) == "contribute"
    assert repo.level_for_groups(row["id"], ["g1", "g2"]) == "manage"
    assert repo.level_for_groups(row["id"], []) is None
    assert repo.level_for_groups(row["id"], ["g9"]) is None


# -- counters ------------------------------------------------------------


def test_counter_is_atomic_and_bucketed(repo):
    with repo.engine.begin() as conn:
        assert repo.bump_counter(conn, "versions", "p1:u1", "2026-09-15") == 1
        assert repo.bump_counter(conn, "versions", "p1:u1", "2026-09-15") == 2
    assert repo.read_counter("versions", "p1:u1", "2026-09-15") == 2
    assert repo.read_counter("versions", "p1:u1", "2026-09-16") == 0


# -- usage ---------------------------------------------------------------


def test_usage_reports_per_owner_and_instance_totals(repo):
    mine = _mk(repo, owner_user_id="u1")
    theirs = _mk(repo, owner_user_id="u2")
    for pub in (mine, theirs):
        with repo.engine.begin() as conn:
            n = repo.allocate_version_number(conn, pub["id"])
            repo.reserve_version(
                conn,
                pub["id"],
                n,
                author_user_id="u1",
                author_agent_id=None,
                title="T",
                note=None,
                base_version=None,
                source_type="html",
                html_key="k/index.html",
                source_key=None,
                design_system_ref=None,
            )
            repo.finalize_version(conn, pub["id"], n, state="live", html_bytes=100, source_bytes=5, html_sha256="x")

    usage = repo.usage()
    by_owner = {o["owner_user_id"]: o for o in usage["owners"]}
    assert by_owner["u1"]["artifacts"] == 1 and by_owner["u1"]["versions"] == 1
    assert by_owner["u1"]["bytes"] == 105
    assert usage["instance"] == {"artifacts": 2, "versions": 2, "bytes": 210}


def test_usage_includes_live_page_versions_without_multiplying_homepage_totals(repo):
    mine = _mk(repo, owner_user_id="u1")
    theirs = _mk(repo, owner_user_id="u2")
    _reserve(repo, mine["id"], state="live")
    _reserve(repo, mine["id"], state="live")
    _reserve(repo, theirs["id"], state="live")
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO artifact_pages (id, artifact_id, title) VALUES (:id, :artifact_id, :title)"),
            [
                {"id": "usage-mine-a", "artifact_id": mine["id"], "title": "Research"},
                {"id": "usage-mine-b", "artifact_id": mine["id"], "title": "Plan"},
                {"id": "usage-theirs", "artifact_id": theirs["id"], "title": "Notes"},
            ],
        )
        conn.execute(sa.text("UPDATE artifact_pages SET trashed_at = now() WHERE id = 'usage-mine-b'"))
        for page, number, state, html_bytes, source_bytes in (
            ("usage-mine-a", 1, "live", 100, 5),
            ("usage-mine-a", 2, "live", 200, 7),
            ("usage-mine-a", 3, "reserved", 900, 99),
            ("usage-mine-b", 1, "live", 300, 9),
            ("usage-theirs", 1, "live", 400, 11),
        ):
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_page_versions "
                    "(page_id, number, state, title, html_key, source_key, html_bytes, source_bytes) "
                    "VALUES (:page, :number, :state, 'Page', :html_key, :source_key, :html_bytes, :source_bytes)"
                ),
                {
                    "page": page,
                    "number": number,
                    "state": state,
                    "html_key": f"{page}/v{number}/index.html",
                    "source_key": f"{page}/v{number}/source.md",
                    "html_bytes": html_bytes,
                    "source_bytes": source_bytes,
                },
            )
    usage = repo.usage()
    assert usage["owners"] == [
        {"owner_user_id": "u1", "artifacts": 1, "versions": 5, "bytes": 641},
        {"owner_user_id": "u2", "artifacts": 1, "versions": 2, "bytes": 421},
    ]
    assert usage["instance"] == {"artifacts": 2, "versions": 7, "bytes": 1062}


# -- wave 2: live-data settings, share generation, version queries --------


def test_new_artifact_starts_with_live_data_off(repo):
    """Every wave-2 column has a default that leaves an existing artifact
    exactly as it was published."""
    pub = _mk(repo)
    assert pub["data_mode"] == "none"
    assert pub["data_identity_user_id"] is None
    assert pub["refresh_min_interval_s"] == 3600
    assert pub["remote_allowed"] is False
    assert pub["readership_enabled"] is False
    assert pub["public_snapshot_allowed"] is False
    assert pub["share_generation"] == 0


def test_set_data_settings_writes_and_returns_the_fresh_row(repo):
    pub = _mk(repo)
    updated = repo.set_data_settings(
        pub["id"],
        data_mode="shared",
        data_identity_user_id="u2",
        refresh_min_interval_s=60,
        remote_allowed=True,
        readership_enabled=True,
        public_snapshot_allowed=True,
    )
    assert updated["data_mode"] == "shared"
    assert updated["data_identity_user_id"] == "u2"
    assert updated["refresh_min_interval_s"] == 60
    assert updated["remote_allowed"] is True
    assert updated["readership_enabled"] is True
    assert updated["public_snapshot_allowed"] is True


def test_set_data_settings_bumps_the_share_generation(repo):
    """A settings change must cut off the data tokens minted against the old
    settings immediately, not when they expire."""
    pub = _mk(repo)
    first = repo.set_data_settings(pub["id"], data_mode="viewer")
    assert first["share_generation"] == 1

    second = repo.set_data_settings(pub["id"], refresh_min_interval_s=120)
    assert second["share_generation"] == 2


def test_set_data_settings_refuses_an_unknown_field(repo):
    pub = _mk(repo)
    with pytest.raises(ValueError):
        repo.set_data_settings(pub["id"], nonsense=True)


def test_set_data_settings_cannot_reach_ordinary_settings(repo):
    """The two whitelists are separate on purpose: the data route has a
    different authority check, so it must not be a door onto `title` or
    `visibility`."""
    pub = _mk(repo)
    with pytest.raises(ValueError):
        repo.set_data_settings(pub["id"], visibility="public")
    assert repo.get(pub["id"])["visibility"] == "instance"


def test_update_settings_cannot_reach_data_settings(repo):
    pub = _mk(repo)
    with pytest.raises(ValueError):
        repo.update_settings(pub["id"], data_mode="shared")


def test_set_data_settings_with_no_fields_is_a_no_op(repo):
    pub = _mk(repo)
    unchanged = repo.set_data_settings(pub["id"])
    assert unchanged["share_generation"] == 0


def test_bump_share_generation_returns_the_new_value(repo):
    pub = _mk(repo)
    with repo.engine.begin() as conn:
        assert repo.bump_share_generation(conn, pub["id"]) == 1
        assert repo.bump_share_generation(conn, pub["id"]) == 2
    assert repo.get(pub["id"])["share_generation"] == 2


def test_rotating_the_share_id_burns_the_data_tokens_too(repo):
    """Rotation exists to cut off everyone holding the old URL; a data token
    minted under it must not outlive the rotation."""
    pub = _mk(repo)
    repo.rotate_share_id(pub["id"])
    assert repo.get(pub["id"])["share_generation"] == 1


def test_set_version_queries_attaches_the_manifest_to_one_version(repo):
    pub = _mk(repo)
    first = _reserve(repo, pub["id"], state="live")
    second = _reserve(repo, pub["id"], state="live")

    with repo.engine.begin() as conn:
        repo.set_version_queries(
            conn,
            pub["id"],
            first,
            queries_key=f"artifacts/{pub['id']}/v{first}/queries.json",
            queries_hash="qh-1",
        )

    assert repo.get_version(pub["id"], first)["queries_hash"] == "qh-1"
    assert repo.get_version(pub["id"], second)["queries_hash"] is None


def test_the_queries_blob_is_in_the_gc_keep_set_and_the_deletion_keys(repo):
    """Anything the reconcile pass does not see is an orphan it deletes, so
    queries.json has to be referenced both ways."""
    pub = _mk(repo)
    n = _reserve(repo, pub["id"], state="live")
    key = f"artifacts/{pub['id']}/v{n}/queries.json"
    with repo.engine.begin() as conn:
        repo.set_version_queries(conn, pub["id"], n, queries_key=key, queries_hash="qh-1")

    assert key in repo.all_referenced_keys()
    assert key in repo.delete(pub["id"])


@pytest.fixture
def page_service(repo, monkeypatch):
    from app.instance_config import artifacts_limits
    from src.artifacts.pages import ArtifactPagesService
    from src.artifacts.service import ArtifactsService
    from src.repositories.artifact_pages_pg import ArtifactPagesPgRepository
    from tests.artifacts.fakes import FakeObjectStore

    pages = ArtifactPagesPgRepository(repo.engine)
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: pages)
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: repo)
    from src.repositories.resource_grants_pg import ResourceGrantsPgRepository
    from src.repositories.user_group_members_pg import UserGroupMembersPgRepository
    from src.repositories.user_groups_pg import UserGroupsPgRepository

    monkeypatch.setattr("src.repositories.user_groups_repo", lambda: UserGroupsPgRepository(repo.engine))
    monkeypatch.setattr("src.repositories.user_group_members_repo", lambda: UserGroupMembersPgRepository(repo.engine))
    monkeypatch.setattr("src.repositories.resource_grants_repo", lambda: ResourceGrantsPgRepository(repo.engine))
    monkeypatch.setattr("app.artifacts.knowledge.enabled", lambda: True)
    service = ArtifactsService(
        repo=repo, comments_repo=None, store=FakeObjectStore(), limits=artifacts_limits(), config={}
    )
    return ArtifactPagesService(service, pages)


def test_page_limit_errors_name_server_config_and_give_no_delete_advice(page_service, repo):
    from src.artifacts.errors import QuotaExceeded, RetentionFull

    actor = {"id": "u1"}
    limits = page_service.artifacts.limits
    original = dict(limits)
    try:
        limits["max_live_versions"] = 1
        parent = _mk(repo)
        page = page_service.create(actor=actor, artifact_id=parent["id"], title="A", markdown="a")
        with pytest.raises(RetentionFull) as full:
            page_service.publish(
                actor=actor, artifact_id=parent["id"], page_id=page["id"], markdown="b", base_version=1
            )
        assert full.value.message == "this page has reached its version limit (1)"
        assert "/admin/server-config" in full.value.hint
        assert "max_live_versions" in full.value.hint
        assert "delete" not in full.value.hint
        limits["max_live_versions"] = original["max_live_versions"]
        limits["max_versions_per_day"] = 1
        other = _mk(repo)
        page = page_service.create(actor=actor, artifact_id=other["id"], title="B", markdown="a")
        with pytest.raises(QuotaExceeded) as quota:
            page_service.publish(
                actor=actor, artifact_id=other["id"], page_id=page["id"], markdown="b", base_version=1
            )
        assert "midnight UTC" in quota.value.hint
        assert "/admin/server-config" in quota.value.hint
        assert "max_versions_per_day" in quota.value.hint
    finally:
        limits.update(original)


def test_page_creation_crash_is_hidden_and_reconciled(page_service, repo):
    from src.artifacts.errors import NotFound, RetentionFull
    from tests.artifacts.fakes import FakeObjectStore

    parent = _mk(repo)
    actor = {"id": "u1"}
    maximum = page_service.artifacts.limits["max_live_versions"]
    page_service.artifacts.limits["max_live_versions"] = 0
    try:
        with pytest.raises(RetentionFull):
            page_service.create(actor=actor, artifact_id=parent["id"], title="Rejected", markdown="No reservation")
    finally:
        page_service.artifacts.limits["max_live_versions"] = maximum
    with repo.engine.connect() as conn:
        assert (
            conn.execute(
                sa.text("SELECT count(*) FROM artifact_pages WHERE artifact_id = :id AND kind = 'page'"), {"id": parent["id"]}
            ).scalar_one()
            == 0
        )
    live = page_service.create(actor=actor, artifact_id=parent["id"], title="Published", markdown="Keep this")

    class InterruptedStore(FakeObjectStore):
        def put_bytes(self, key, data, md5):
            super().put_bytes(key, data, md5)
            raise SystemExit("Worker interrupted during the first upload")

    store = InterruptedStore()
    store.objects.update(page_service.artifacts.store.objects)
    page_service.artifacts.store = store
    for title in ("Abandoned", "In flight"):
        with pytest.raises(SystemExit):
            page_service.create(actor=actor, artifact_id=parent["id"], title=title, markdown=title)
    with repo.engine.connect() as conn:
        pending = dict(
            conn.execute(
                sa.text("SELECT title, id FROM artifact_pages WHERE artifact_id = :id AND kind = 'page' AND head_version IS NULL"),
                {"id": parent["id"]},
            ).all()
        )
    assert [p["id"] for p in page_service.list(actor=actor, artifact_id=parent["id"])] == ["home", live["id"]]
    for page_id in pending.values():
        with pytest.raises(NotFound):
            page_service.read(actor=actor, artifact_id=parent["id"], page_id=page_id)
    legacy = page_service.repo.create(parent["id"], "Before reservation")
    with repo.engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE artifact_pages SET created_at = now() - interval '2 hours' WHERE artifact_id = :id"),
            {"id": parent["id"]},
        )
        conn.execute(
            sa.text("UPDATE artifact_page_versions SET reserved_at = now() - interval '2 hours' WHERE page_id = :id"),
            {"id": pending["Abandoned"]},
        )
    cutoff = datetime.now(UTC) - timedelta(hours=1)
    with repo.engine.begin() as publishing:
        page_service.repo.get(parent["id"], legacy["id"], conn=publishing, lock=True)
        expired = repo.claim_expired_reserved(cutoff)
        assert [row["page_id"] for row in expired] == [pending["Abandoned"]]
        assert page_service.repo.get(parent["id"], legacy["id"]) is not None
    assert repo.claim_expired_reserved(cutoff) == []
    assert page_service.repo.get(parent["id"], legacy["id"]) is None
    assert page_service.repo.get(parent["id"], pending["Abandoned"]) is None
    assert page_service.repo.get(parent["id"], pending["In flight"]) is not None
    assert page_service.read(actor=actor, artifact_id=parent["id"], page_id=live["id"])["content"] == "Keep this"
    assert {row["object_key"] for row in repo.pending_blob_deletions()} == {
        expired[0]["html_key"],
        expired[0]["source_key"],
    }


@pytest.mark.parametrize("status", ["draft", "final"])
def test_pages_have_independent_versions_and_preserve_live_objects(page_service, repo, monkeypatch, status):
    from app import switches
    from src.artifacts.errors import BaseNotHead

    original = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name, **kwargs: True if name == "artifact_settings_redesign" else original(name, **kwargs),
    )
    parent = _mk(repo)
    repo.update_settings(parent["id"], status=status)
    actor = {"id": "u1"}
    first = page_service.create(actor=actor, artifact_id=parent["id"], title="Research", markdown="# Research\nFirst")
    second = page_service.create(actor=actor, artifact_id=parent["id"], title="Plan", markdown="# Plan\nSecond")
    page_service.publish(
        actor=actor, artifact_id=parent["id"], page_id=first["id"], markdown="# Research\nRevised", base_version=1
    )
    page_service.publish(
        actor=actor, artifact_id=parent["id"], page_id=second["id"], markdown="# Plan\nRevised", base_version=1
    )
    with pytest.raises(BaseNotHead):
        page_service.publish(
            actor=actor, artifact_id=parent["id"], page_id=first["id"], markdown="Stale", base_version=1
        )
    assert (
        page_service.read(actor=actor, artifact_id=parent["id"], page_id=first["id"])["content"]
        == "# Research\nRevised"
    )
    assert page_service.read(actor=actor, artifact_id=parent["id"], page_id=second["id"])["version"] == 2
    assert repo.get(parent["id"])["head_version"] is None
    assert repo.get(parent["id"])["status"] == status
    assert set(page_service.artifacts.store.objects) <= repo.all_referenced_keys()


def test_page_upload_failure_keeps_head_and_enqueues_cleanup(page_service, repo):
    from src.artifacts.errors import StorageFailed

    parent = _mk(repo)
    actor = {"id": "u1"}
    page = page_service.create(actor=actor, artifact_id=parent["id"], title="Notes", markdown="Original")
    page_service.artifacts.store.fail_put = True
    with pytest.raises(StorageFailed):
        page_service.publish(actor=actor, artifact_id=parent["id"], page_id=page["id"], markdown="Lost", base_version=1)
    assert page_service.read(actor=actor, artifact_id=parent["id"], page_id=page["id"])["content"] == "Original"
    assert [v["number"] for v in page_service.versions(actor=actor, artifact_id=parent["id"], page_id=page["id"])] == [
        1
    ]
    queued = {row["object_key"] for row in repo.pending_blob_deletions()}
    assert queued == {
        f"artifacts/{parent['id']}/pages/{page['id']}/v2/index.html",
        f"artifacts/{parent['id']}/pages/{page['id']}/v2/source.md",
    }


def test_page_finalization_refuses_removed_page_and_revoked_owner(page_service, repo):
    from src.artifacts.errors import InsufficientLevel, NotFound
    from tests.artifacts.fakes import FakeObjectStore

    parent = _mk(repo)
    actor = {"id": "u1", "level": "owner"}
    page = page_service.create(actor=actor, artifact_id=parent["id"], title="Notes", markdown="Original")
    page_service.trash(actor=actor, artifact_id=parent["id"], page_id=page["id"])
    with pytest.raises(NotFound):
        page_service.read(actor=actor, artifact_id=parent["id"], page_id=page["id"])
    page_service.restore(actor=actor, artifact_id=parent["id"], page_id=page["id"])

    class RevokingStore(FakeObjectStore):
        def put_bytes(self, key, data, md5):
            super().put_bytes(key, data, md5)
            with repo.engine.begin() as conn:
                conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'u2' WHERE id = :id"), {"id": parent["id"]})

    store = RevokingStore()
    store.objects.update(page_service.artifacts.store.objects)
    page_service.artifacts.store = store
    with pytest.raises(InsufficientLevel):
        page_service.publish(
            actor=actor, artifact_id=parent["id"], page_id=page["id"], markdown="Unauthorized", base_version=1
        )
    assert page_service.read(actor={"id": "u2"}, artifact_id=parent["id"], page_id=page["id"])["content"] == "Original"


def test_agent_page_editor_grant_requires_live_scope_and_does_not_grant_management(page_service, repo, monkeypatch):
    from app.artifacts.access import effective_level
    from app.auth.session_principal import AgentPrincipal
    from src.artifacts.content_access import ArtifactContentAccess
    from src.artifacts.errors import InsufficientLevel
    from src.repositories.agents_pg import AgentsPgRepository
    from src.repositories.artifact_agent_content_grants_pg import ArtifactAgentContentGrantsPgRepository

    parent = _mk(repo)
    agents = AgentsPgRepository(repo.engine)
    agents.create(id="page-agent", owner_user_id="u2", name="Page writer", slug="page-writer")
    grants = ArtifactAgentContentGrantsPgRepository(repo.engine)
    monkeypatch.setattr("src.artifacts.content_access.artifact_agent_content_grants_repo", lambda: grants)
    monkeypatch.setattr("src.artifacts.content_access.agents_repo", lambda: agents)
    access = ArtifactContentAccess(page_service.artifacts)
    principal = AgentPrincipal(
        session_id="test",
        agent_id="page-agent",
        owner_user_id="u2",
        owner_email="b@example.com",
        intersection={"artifact": frozenset({parent["id"]})},
    )
    actor = {"id": "u2", "agent_id": "page-agent", "principal": principal}
    assert not access.may_edit(actor, parent)
    access.grant(actor={"id": "u1"}, artifact_id=parent["id"], agent_id="page-agent")
    page = page_service.create(actor=actor, artifact_id=parent["id"], title="Agent notes", markdown="Written by agent")
    assert page_service.read(actor=actor, artifact_id=parent["id"], page_id=page["id"])["content"] == "Written by agent"
    assert effective_level(principal, parent) == "read"
    for protected in ({"queries": []}, {"actions": []}, {"title": "Renamed"}, {"design_system_ref": "other@1"}):
        publish_args = {
            "actor": actor,
            "artifact_id": parent["id"],
            "content": {"markdown": "Body"},
            "note": None,
            "base_version": 1,
            "title": None,
            "design_system_ref": None,
            "in_version_txn": lambda conn, artifact_id, number: None,
            **protected,
        }
        with pytest.raises(InsufficientLevel):
            page_service.artifacts.submit_version(**publish_args)
    with pytest.raises(InsufficientLevel):
        access.grant(actor=actor, artifact_id=parent["id"], agent_id="page-agent")
    restricted = AgentPrincipal(
        session_id="test", agent_id="page-agent", owner_user_id="u2", owner_email="b@example.com", intersection={}
    )
    assert not access.may_edit({"id": "u2", "agent_id": "page-agent", "principal": restricted}, parent)
    access.revoke(actor={"id": "u1"}, artifact_id=parent["id"], agent_id="page-agent")
    with pytest.raises(InsufficientLevel):
        page_service.publish(
            actor=actor, artifact_id=parent["id"], page_id=page["id"], markdown="After revoke", base_version=1
        )


def test_html_page_keeps_companion_and_independent_versions(page_service, repo, monkeypatch):
    from src.artifacts.errors import BaseNotHead, InvalidContent

    monkeypatch.setattr("app.switches.switch_value", lambda name, **kwargs: True)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    page_service.artifacts.config = {"host": "reader.example"}
    parent = _mk(repo)
    actor = {"id": "u1"}
    for content in (
        {"html": "<h1>Missing</h1>"},
        {"html": "<h1>Both</h1>", "markdown": "Both", "markdown_source": "Both"},
        {"html": "<h1>Blank</h1>", "markdown_source": "  "},
    ):
        with pytest.raises(InvalidContent):
            page_service.create(actor=actor, artifact_id=parent["id"], title="Rejected", **content)
    html = '<html><head><style>h1{color:purple}</style></head><body><h1>Visual</h1><script>document.body.dataset.ready="yes"</script></body></html>'
    page = page_service.create(
        actor=actor, artifact_id=parent["id"], title="Visual", html=html, markdown_source="# Companion v1"
    )
    first = page_service.read(actor=actor, artifact_id=parent["id"], page_id=page["id"])
    assert (first["content"], first["source_type"], first["representation"], first["html_available"]) == (
        "# Companion v1",
        "html",
        "source_markdown",
        True,
    )
    raw = page_service.read(actor=actor, artifact_id=parent["id"], page_id=page["id"], representation="source_html")
    assert raw["content"] == html
    assert raw["representation"] == "source_html"
    assert "html_available" not in raw
    assert page["reader_url"] == f"https://reader.example/p/{parent['share_id']}/pages/{page['id']}"
    assert first["reader_url"] == f"{page['reader_url']}/v/1"
    page_service.publish(
        actor=actor,
        artifact_id=parent["id"],
        page_id=page["id"],
        html="<h1>Second</h1>",
        markdown_source="# Companion v2",
        base_version=1,
    )
    with pytest.raises(BaseNotHead):
        page_service.publish(
            actor=actor,
            artifact_id=parent["id"],
            page_id=page["id"],
            html=html,
            markdown_source="Stale",
            base_version=1,
        )
    assert (
        page_service.read(actor=actor, artifact_id=parent["id"], page_id=page["id"], version=1)["content"]
        == "# Companion v1"
    )
    assert page_service.read(actor=actor, artifact_id=parent["id"], page_id=page["id"])["content"] == "# Companion v2"
    assert [
        row["source_type"] for row in page_service.versions(actor=actor, artifact_id=parent["id"], page_id=page["id"])
    ] == ["html", "html"]


def test_html_page_rollout_refusal_keeps_markdown_publication(page_service, repo, monkeypatch):
    from src.artifacts.errors import ArtifactError

    monkeypatch.setattr("app.switches.switch_value", lambda name, **kwargs: name != "artifact_space_reader")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True})
    parent = _mk(repo)
    actor = {"id": "u1"}
    with pytest.raises(ArtifactError) as refused:
        page_service.create(
            actor=actor, artifact_id=parent["id"], title="Hidden", html="<h1>Hidden</h1>", markdown_source="Hidden"
        )
    assert refused.value.code == "artifact_space_reader_disabled"
    page = page_service.create(actor=actor, artifact_id=parent["id"], title="Notes", markdown="Existing Markdown")
    assert (
        page_service.read(actor=actor, artifact_id=parent["id"], page_id=page["id"])["content"] == "Existing Markdown"
    )


def test_home_page_answers_to_alias_and_canonical_id(page_service, repo, monkeypatch):
    from src.artifacts.errors import ArtifactError, InvalidContent, NotFound
    from src.artifacts.pages import home_page_id

    parent = _mk(repo)
    other = _mk(repo, title="Other")
    actor = {"id": "u1"}
    canonical = home_page_id(parent["id"])
    by_alias = page_service.get(actor=actor, artifact_id=parent["id"], page_id="home")
    by_canonical = page_service.get(actor=actor, artifact_id=parent["id"], page_id=canonical)
    assert by_alias == by_canonical
    assert (by_alias["id"], by_alias["canonical_id"], by_alias["kind"]) == ("home", canonical, "home")
    page = page_service.create(actor=actor, artifact_id=parent["id"], title="Notes", markdown="Body")
    assert (page["id"], page["canonical_id"], page["kind"]) == (page["id"], page["id"], "page")
    listed = page_service.list(actor=actor, artifact_id=parent["id"])
    assert listed[0] == by_alias
    assert page_service.versions(actor=actor, artifact_id=parent["id"], page_id="home") == page_service.versions(
        actor=actor, artifact_id=parent["id"], page_id=canonical
    )
    with pytest.raises(NotFound):
        page_service.get(actor=actor, artifact_id=parent["id"], page_id=home_page_id(other["id"]))
    with pytest.raises(InvalidContent):
        page_service.trash(actor=actor, artifact_id=parent["id"], page_id=canonical)
    monkeypatch.setattr("app.artifacts.knowledge.enabled", lambda: False)
    with pytest.raises(ArtifactError) as off:
        page_service.get(actor=actor, artifact_id=parent["id"], page_id=canonical)
    assert off.value.code == "artifact_knowledge_spaces_disabled"


def test_working_copy_page_target_maps_both_home_refs_to_the_home_sentinel(monkeypatch):
    from src.artifacts.pages import home_page_id
    from src.artifacts.working_copies import normalize_page_id

    class _NoPages:
        def get(self, artifact_id, page_id, **_):
            return None

        def alias_target(self, artifact_id, alias, **_):
            return None

    ap = "ap_" + "a" * 32
    monkeypatch.setattr("src.artifacts.pages.artifact_pages_repo", lambda: _NoPages())
    monkeypatch.setattr("app.artifacts.knowledge.enabled", lambda: True)
    assert normalize_page_id("home", "art1") is None
    assert normalize_page_id(home_page_id("art1"), "art1") is None
    assert normalize_page_id(ap, "art1") == ap
    assert normalize_page_id(home_page_id("art2"), "art1") == home_page_id("art2")
    monkeypatch.setattr("app.artifacts.knowledge.enabled", lambda: False)
    assert normalize_page_id("home", "art1") is None
    with pytest.raises(Exception) as off:
        normalize_page_id(home_page_id("art1"), "art1")
    assert off.value.__class__.__name__ == "NotFound"


def test_resolver_refuses_unknown_and_foreign_pages_and_gates_the_canonical_home(page_service, repo, monkeypatch):
    from src.artifacts.errors import NotFound
    from src.artifacts.page_links import PageLinkResolver
    from src.artifacts.pages import home_page_id, resolve_page

    parent = _mk(repo)
    other = _mk(repo, title="Other")
    actor = {"id": "u1"}
    page = page_service.create(actor=actor, artifact_id=parent["id"], title="Notes", markdown="Body")
    foreign = page_service.create(actor=actor, artifact_id=other["id"], title="Foreign", markdown="Body")
    assert resolve_page(parent, page["id"], repo=page_service.repo).kind == "page"
    for ref in ("nope", home_page_id(other["id"]), foreign["id"]):
        with pytest.raises(NotFound):
            resolve_page(parent, ref, repo=page_service.repo)
    monkeypatch.setattr("app.artifacts.knowledge.enabled", lambda: False)
    assert resolve_page(parent, "home", repo=page_service.repo).is_home
    with pytest.raises(NotFound):
        resolve_page(parent, home_page_id(parent["id"]), repo=page_service.repo)
    resolver = PageLinkResolver({**parent, "head_version": 1, "share_id": "s"}, base_url="https://r.example/p/s")
    assert resolver(home_page_id(parent["id"])) is None
    assert resolver("home") == "https://r.example/p/s"
