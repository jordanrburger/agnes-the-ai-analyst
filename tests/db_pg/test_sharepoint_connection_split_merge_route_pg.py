"""PG-only HTTP round-trip tests for split-merge
(``POST /api/admin/sharepoint/connections/{id}/splits/merge``) — folding
several sibling SharePoint connections (a manually split site) back into
one.

There is no DuckDB half to parametrize against (PG-first ratchet, A3) — the
DuckDB-side typed 501 lives in
``tests/test_admin_sharepoint.py::TestSplitMergeFailsCleanOnDuckDB``.
State-union algorithm correctness (collision tie-breaks) is covered
directly by ``tests/db_pg/test_sharepoint_connection_merge_pg.py``; this
file proves the ROUTE'S OWN orchestration — auth, validation, the
precondition refusals, scope/collection/run-history folding end to end, and
that a repeat call converges.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from threading import Event

import pytest
import sqlalchemy as sa

from tests._wait import wait_until
from tests.db_pg._parity_sweep_util import build_seeded_client

BASE = "/api/admin/sharepoint/connections"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _pg_client(tmp_path, monkeypatch, pg_engine):
    client, token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
    return client, token


def _create_connection(client, token, *, name="corp-sharepoint") -> str:
    resp = client.post(
        "/api/admin/source-connections",
        json={
            "name": name,
            "source_type": "sharepoint",
            "config": {"tenant_id": "tenant-1", "client_id": "client-1"},
        },
        headers=_auth(token),
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _seed_collection(pg_engine, corpus_id: str, name: str) -> None:
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("INSERT INTO file_corpora (id, slug, name, created_by) VALUES (:id, :slug, :name, :by)"),
            {"id": corpus_id, "slug": corpus_id, "name": name, "by": "admin1"},
        )


def _seed_file(pg_engine, *, file_id: str, corpus_id: str, path: str | None = None) -> None:
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_files (id, corpus_id, filename, sha256, processing_status, path) "
                "VALUES (:id, :corpus_id, :filename, 'sha1', 'indexed', :path)"
            ),
            {"id": file_id, "corpus_id": corpus_id, "filename": f"{file_id}.md", "path": path},
        )


def _set_scopes(conn_id: str, scopes: list) -> None:
    from src.repositories import source_connections_repo

    row = source_connections_repo().get(conn_id)
    source_connections_repo().update(conn_id, config={**(row.get("config") or {}), "scopes": scopes})


def _scope(*, source_scope_id: str, collection_id: str, display_path: str, drive_id: str | None = None) -> dict:
    return {
        "source_scope_id": source_scope_id,
        "display_path": display_path,
        "collection_id": collection_id,
        "anonymize": False,
        "access_mode": "manual",
        "drive_id": drive_id,
    }


def _put_crawl_state(pg_engine, connection_id: str, payload: dict) -> None:
    from src.repositories import sharepoint_state_repo

    sharepoint_state_repo().put(connection_id, "crawl", payload)


class TestSplitMergeRoute:
    @pytest.mark.parametrize("method", ["PUT", "DELETE"])
    def test_source_connection_mutation_with_one_worker_connection(self, tmp_path, monkeypatch, pg_engine, method):
        from src import db_pg
        from src.repositories import source_connections_repo

        monkeypatch.setenv("AGNES_PG_POOL_SIZE", "3")
        monkeypatch.setenv("AGNES_PG_MAX_OVERFLOW", "0")
        monkeypatch.setenv("AGNES_PG_POOL_TIMEOUT_S", "1")
        monkeypatch.setattr(db_pg, "_reserved_loop", None)

        async def reserve_for_app_loop():
            db_pg.reserve_connections_for_running_loop()

        asyncio.run(reserve_for_app_loop())
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        connection_id = _create_connection(client, token)
        endpoint = f"/api/admin/source-connections/{connection_id}"
        repo = source_connections_repo()
        if method == "PUT":
            result = client.put(
                endpoint, json={"config": {"tenant_id": "edited", "client_id": "client-1"}}, headers=_auth(token)
            )
            assert result.status_code == 200, result.text
            assert repo.get(connection_id)["config"]["tenant_id"] == "edited"
        else:
            result = client.delete(endpoint, headers=_auth(token))
            assert result.status_code == 204, result.text
            assert repo.get(connection_id) is None

    def test_connection_delete_releases_fold_lock_before_graph_cleanup(self, tmp_path, monkeypatch, pg_engine):
        from app import roles
        from connectors.sharepoint import directory_subscriptions, settings
        from connectors.sharepoint.access import walk
        from src.repositories import file_corpora_repo, sharepoint_directory_sync_repo, source_connections_repo

        monkeypatch.setattr(roles, "active_roles", lambda: frozenset(roles.Role))
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        deleting = _create_connection(client, token, name="cleanup-source")
        editing = _create_connection(client, token, name="other-source")
        _seed_collection(pg_engine, "col_unshared", "Unshared")
        _set_scopes(
            deleting, [_scope(source_scope_id="unshared", collection_id="col_unshared", display_path="Unshared")]
        )
        now = datetime.now(timezone.utc)
        directory = sharepoint_directory_sync_repo()
        directory.request_read(deleting, ["users"], now)
        directory.store_subscription(
            deleting, "users", subscription_id="remote-subscription", expires_at=now, client_state_fp="fingerprint"
        )
        started = Event()
        proceed = Event()
        removed = []

        @asynccontextmanager
        async def access_http(_settings):
            yield object()

        async def delete_subscription(_http, subscription_id):
            started.set()
            assert proceed.wait(10)
            removed.append(subscription_id)

        monkeypatch.setattr(settings, "resolve_sharepoint_settings", lambda _connection: object())
        monkeypatch.setattr(walk, "access_http", access_http)
        monkeypatch.setattr(directory_subscriptions, "delete_subscription", delete_subscription)
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(client.delete, f"/api/admin/source-connections/{deleting}", headers=_auth(token))
            try:
                assert started.wait(10)
                observed = source_connections_repo().get(deleting)
                edited = client.put(
                    f"/api/admin/source-connections/{editing}",
                    json={"config": {"tenant_id": "other-tenant", "client_id": "client-1"}},
                    headers=_auth(token),
                )
                assert edited.status_code == 200, edited.text
                assert observed is None
            finally:
                proceed.set()
            deleted = pending.result(timeout=10)
        assert deleted.status_code == 204, deleted.text
        assert directory.rows(deleting) == {}
        assert file_corpora_repo().get("col_unshared", include_deleted=True)["deleted_at"] is not None
        assert removed == ["remote-subscription"]

    @pytest.mark.parametrize("endpoint", ["collections/consolidate", "splits/merge"])
    def test_folds_with_one_worker_connection(self, tmp_path, monkeypatch, pg_engine, endpoint):
        from src import db_pg
        from src.repositories import source_connections_repo

        monkeypatch.setenv("AGNES_PG_POOL_SIZE", "3")
        monkeypatch.setenv("AGNES_PG_MAX_OVERFLOW", "0")
        monkeypatch.setenv("AGNES_PG_POOL_TIMEOUT_S", "1")
        monkeypatch.setattr(db_pg, "_reserved_loop", None)

        async def reserve_for_app_loop():
            db_pg.reserve_connections_for_running_loop()

        asyncio.run(reserve_for_app_loop())
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        owner = _create_connection(client, token, name="pool-owner")
        sibling = _create_connection(client, token, name="pool-sibling")
        _seed_collection(pg_engine, "col_original", "Original")
        _seed_collection(pg_engine, "col_destination", "Destination")
        _seed_file(pg_engine, file_id="original-file", corpus_id="col_original", path="plan.md")
        _set_scopes(owner, [_scope(source_scope_id="scope", collection_id="col_original", display_path="Original")])
        payload = {
            "collections/consolidate": {"target_collection_id": "col_destination"},
            "splits/merge": {"sibling_ids": [sibling], "target": {"collection_id": "col_destination"}},
        }[endpoint]

        response = client.post(f"{BASE}/{owner}/{endpoint}", json={**payload, "dry_run": False}, headers=_auth(token))

        assert response.status_code == 200, response.text
        assert response.json()["files_moved"] == 1
        assert source_connections_repo().get(owner)["config"]["scopes"][0]["collection_id"] == "col_destination"
        with pg_engine.connect() as conn:
            assert (
                conn.scalar(sa.text("SELECT corpus_id FROM corpus_files WHERE id = 'original-file'"))
                == "col_destination"
            )

    def test_final_marker_preserves_a_scope_removed_after_routing(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import source_connections_repo

        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        owner = _create_connection(client, token, name="scope-edit-owner")
        sibling = _create_connection(client, token, name="scope-edit-sibling")
        _seed_collection(pg_engine, "col_original", "Original")
        _seed_collection(pg_engine, "col_sibling", "Sibling")
        _seed_collection(pg_engine, "col_destination", "Destination")
        _seed_file(pg_engine, file_id="original-file", corpus_id="col_original", path="plan.md")
        _set_scopes(owner, [_scope(source_scope_id="keep", collection_id="col_original", display_path="Original")])
        _set_scopes(sibling, [_scope(source_scope_id="remove", collection_id="col_sibling", display_path="Sibling")])
        repo = source_connections_repo()

        def routes_published():
            config = repo.get(owner)["config"]
            return config.get("split_merge", {}).get("status") == "in_progress" and {
                scope["source_scope_id"] for scope in config["scopes"]
            } == {"keep", "remove"}

        with ThreadPoolExecutor(max_workers=1) as executor:
            with pg_engine.begin() as transaction:
                transaction.execute(
                    sa.text("SELECT id FROM source_connections WHERE id = :id FOR NO KEY UPDATE"), {"id": sibling}
                )
                merge = executor.submit(
                    client.post,
                    f"{BASE}/{owner}/splits/merge",
                    json={"sibling_ids": [sibling], "target": {"collection_id": "col_destination"}, "dry_run": False},
                    headers=_auth(token),
                )
                wait_until(routes_published, timeout=10)
                removed = client.delete(
                    f"{BASE}/{owner}/scopes", params={"source_scope_id": "remove"}, headers=_auth(token)
                )
                assert removed.status_code == 200, removed.text
                assert removed.json()["collection_kept"] is True
            success = merge.result(timeout=10)
            assert success.status_code == 200, success.text

        config = repo.get(owner)["config"]
        assert config["split_merge"]["status"] == "done"
        assert [scope["source_scope_id"] for scope in config["scopes"]] == ["keep"]
        assert config["retired_scope_collections"]["remove"] == {
            "collection_id": "col_destination",
            "auto_deleted": False,
        }

    def test_cannot_delete_an_unfinished_merge_participant(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import source_connections_repo

        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        owner = _create_connection(client, token, name="delete-merge-owner")
        sibling = _create_connection(client, token, name="delete-merge-sibling")
        repo = source_connections_repo()
        repo.config_transform_key(owner, "split_merge", lambda _: {"status": "in_progress", "sibling_ids": [sibling]})
        repo.config_transform_key(sibling, "merged_into", lambda _: {"connection_id": owner})

        endpoint = f"/api/admin/source-connections/{sibling}"
        refused = client.delete(endpoint, headers=_auth(token))
        assert refused.status_code == 409, refused.text
        assert refused.json()["detail"] == {"error": "sharepoint_merge_in_progress", "connection_id": owner}
        assert repo.get(sibling)["config"]["merged_into"]["connection_id"] == owner

        repo.config_transform_key(owner, "split_merge", lambda marker: {**marker, "status": "done"})
        deleted = client.delete(endpoint, headers=_auth(token))
        assert deleted.status_code == 204, deleted.text
        assert repo.get(sibling) is None

    @pytest.mark.parametrize(
        ("first_endpoint", "second_endpoint"),
        [
            ("collections/consolidate", "splits/merge"),
            ("splits/merge", "collections/consolidate"),
            ("splits/merge", "splits/merge"),
        ],
    )
    def test_overlapping_merges_cannot_route_the_same_scopes_to_different_targets(
        self, tmp_path, monkeypatch, pg_engine, first_endpoint, second_endpoint
    ):
        from src.repositories import source_connections_repo

        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        owner = _create_connection(client, token, name="concurrent-origin")
        first_sibling = _create_connection(client, token, name="concurrent-first-sibling")
        second_sibling = _create_connection(client, token, name="concurrent-second-sibling")
        _seed_collection(pg_engine, "col_original", "Original")
        _seed_collection(pg_engine, "col_first", "First")
        _seed_collection(pg_engine, "col_second", "Second")
        _seed_file(pg_engine, file_id="original-file", corpus_id="col_original", path="plan.md")
        _set_scopes(owner, [_scope(source_scope_id="scope", collection_id="col_original", display_path="Original")])

        def post(endpoint, destination, sibling):
            payload = {
                "collections/consolidate": {"target_collection_id": destination},
                "splits/merge": {"sibling_ids": [sibling], "target": {"collection_id": destination}},
            }[endpoint]
            return client.post(f"{BASE}/{owner}/{endpoint}", json={**payload, "dry_run": False}, headers=_auth(token))

        def first_waits_for_collection():
            with pg_engine.connect() as conn:
                return conn.scalar(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM pg_stat_activity WHERE datname = current_database() "
                        "AND wait_event_type = 'Lock' AND query LIKE 'SELECT id FROM file_corpora WHERE id = ANY(%')"
                    )
                )

        with ThreadPoolExecutor(max_workers=2) as executor:
            with pg_engine.begin() as transaction:
                transaction.execute(sa.text("SELECT id FROM file_corpora WHERE id = 'col_original' FOR UPDATE"))
                first = executor.submit(post, first_endpoint, "col_first", first_sibling)
                wait_until(first_waits_for_collection, timeout=10)
                second = executor.submit(post, second_endpoint, "col_second", second_sibling).result(timeout=5)
                assert second.status_code == 409, second.text
                assert second.json()["detail"]["error"] == "sharepoint_merge_in_progress"

                endpoint = f"/api/admin/source-connections/{owner}"
                for mutation in (
                    client.put(endpoint, json={"config": {"tenant_id": "tempted"}}, headers=_auth(token)),
                    client.delete(endpoint, headers=_auth(token)),
                ):
                    assert mutation.status_code == 409, mutation.text
                    assert mutation.json()["detail"] == {"error": "sharepoint_merge_in_progress"}
            success = first.result(timeout=10)
            assert success.status_code == 200, success.text

        assert {scope["collection_id"] for scope in source_connections_repo().get(owner)["config"]["scopes"]} == {
            "col_first"
        }
        with pg_engine.connect() as conn:
            assert conn.scalar(sa.text("SELECT corpus_id FROM corpus_files WHERE id = 'original-file'")) == "col_first"

    def test_partial_merge_reuses_its_destination_and_refuses_a_different_one(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import sharepoint_collection_consolidation_repo, source_connections_repo

        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        owner = _create_connection(client, token, name="resume-owner")
        sibling = _create_connection(client, token, name="resume-sibling")
        duplicate = _create_connection(client, token, name="resume-duplicate")
        outsider = _create_connection(client, token, name="resume-outsider")
        outsider_sibling = _create_connection(client, token, name="resume-outsider-sibling")
        _seed_collection(pg_engine, "col_original", "Original")
        _seed_collection(pg_engine, "col_sibling", "Sibling")
        _seed_collection(pg_engine, "col_duplicate", "Duplicate")
        _seed_collection(pg_engine, "col_destination", "Original Destination")
        _seed_collection(pg_engine, "col_wrong", "Wrong Destination")
        _seed_file(pg_engine, file_id="original-file", corpus_id="col_original", path="plan.md")
        _seed_file(pg_engine, file_id="sibling-file", corpus_id="col_sibling", path="notes.md")
        _set_scopes(owner, [_scope(source_scope_id="owner", collection_id="col_original", display_path="Original")])
        _set_scopes(sibling, [_scope(source_scope_id="sibling", collection_id="col_sibling", display_path="Sibling")])
        _set_scopes(
            duplicate, [_scope(source_scope_id="sibling", collection_id="col_duplicate", display_path="Duplicate")]
        )
        _set_scopes(
            outsider, [_scope(source_scope_id="outsider", collection_id="col_destination", display_path="Outsider")]
        )
        repo = source_connections_repo()
        repo.update(
            owner,
            config={
                **repo.get(owner)["config"],
                "split_merge": {
                    "status": "in_progress",
                    "sibling_ids": [sibling, duplicate],
                    "target_collection_id": "col_destination",
                    "target_name": "Original Destination",
                },
            },
        )
        sharepoint_collection_consolidation_repo().consolidate(
            source_ids=["col_original", "col_sibling"], target_id="col_destination"
        )

        blocked = client.post(
            f"{BASE}/{sibling}/collections/consolidate",
            json={"target_collection_id": "col_wrong", "dry_run": False},
            headers=_auth(token),
        )
        assert blocked.status_code == 409, blocked.text
        assert blocked.json()["detail"]["error"] == "sharepoint_merge_in_progress"

        for endpoint, body in (
            ("collections/consolidate", {"target_collection_id": "col_wrong"}),
            ("splits/merge", {"sibling_ids": [outsider_sibling], "target": {"collection_id": "col_wrong"}}),
        ):
            consumed = client.post(
                f"{BASE}/{outsider}/{endpoint}",
                json={**body, "dry_run": False},
                headers=_auth(token),
            )
            assert consumed.status_code == 409, consumed.text
            assert consumed.json()["detail"] == {"error": "sharepoint_merge_in_progress", "connection_id": owner}

        route = f"{BASE}/{owner}/splits/merge"
        payload = {"sibling_ids": [duplicate, sibling], "dry_run": False}
        changed = client.post(route, json={**payload, "target": {"collection_id": "col_wrong"}}, headers=_auth(token))
        assert changed.status_code == 409, changed.text
        assert changed.json()["detail"]["error"] == "sharepoint_merge_target_changed"

        resumed = client.post(route, json={**payload, "target": {"name": "Original Destination"}}, headers=_auth(token))
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["target"]["id"] == "col_destination"
        assert [row["connection_id"] for row in resumed.json()["siblings"]] == [sibling, duplicate]
        assert repo.get(owner)["config"]["split_merge"]["status"] == "done"
        assert repo.get(owner)["config"]["scopes"] == [
            _scope(source_scope_id="owner", collection_id="col_destination", display_path="Original"),
            _scope(source_scope_id="sibling", collection_id="col_destination", display_path="Sibling"),
        ]
        assert repo.get(sibling)["config"]["merged_into"]["connection_id"] == owner
        with pg_engine.connect() as conn:
            assert conn.scalars(sa.text("SELECT corpus_id FROM corpus_files ORDER BY id")).all() == [
                "col_destination",
                "col_destination",
            ]

    def test_cloning_partial_merge_participants_preserves_recovery(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import source_connections_repo

        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        owner = _create_connection(client, token, name="clone-merge-owner")
        sibling = _create_connection(client, token, name="clone-merge-sibling")
        _seed_collection(pg_engine, "col_destination", "Destination")
        repo = source_connections_repo()
        connection_settings = [repo.get(source)["config"] for source in (owner, sibling)]
        progress = {"status": "in_progress", "sibling_ids": [sibling], "target_collection_id": "col_destination"}
        repo.config_patch(owner, {"split_merge": progress})
        repo.config_patch(sibling, {"merged_into": {"connection_id": owner}})

        clone_ids = []
        for name, source in (("owner", owner), ("sibling", sibling)):
            clone = client.post(f"{BASE}/{source}/clone", json={"name": f"cloned-{name}"}, headers=_auth(token))
            assert clone.status_code == 201, clone.text
            clone_ids.append(clone.json()["id"])

        resumed = client.post(
            f"{BASE}/{owner}/splits/merge",
            json={"sibling_ids": [sibling], "target": {"collection_id": "col_destination"}, "dry_run": False},
            headers=_auth(token),
        )
        assert resumed.status_code == 200, resumed.text
        assert resumed.json()["target"]["id"] == "col_destination"
        assert repo.get(owner)["config"]["split_merge"]["status"] == "done"
        assert repo.get(sibling)["config"]["merged_into"]["connection_id"] == owner
        assert [repo.get(clone_id)["config"] for clone_id in clone_ids] == connection_settings

    @pytest.mark.parametrize("endpoint", ["collections/consolidate", "splits/merge"])
    def test_reader_managed_destination_blocks_preview_and_execution(self, tmp_path, monkeypatch, pg_engine, endpoint):
        from src.repositories import document_reader_access_repo, file_corpora_repo, source_connections_repo

        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="merge-reserved-target")
        sibling = _create_connection(client, token, name="merge-reserved-sibling")
        _seed_collection(pg_engine, "col_original", "Original")
        _seed_collection(pg_engine, "col_reserved", "Reserved")
        _seed_file(pg_engine, file_id="original-file", corpus_id="col_original", path="plan.md")
        _set_scopes(target, [_scope(source_scope_id="s-t", collection_id="col_original", display_path="T")])
        assert document_reader_access_repo().reserve_collection("reader-managed-source", "col_reserved")
        before = source_connections_repo().get(target)
        payload = {
            "collections/consolidate": {"target_collection_id": "col_reserved"},
            "splits/merge": {"sibling_ids": [sibling], "target": {"collection_id": "col_reserved"}},
        }[endpoint]
        route = f"{BASE}/{target}/{endpoint}"
        expected = [{"collection_id": "col_reserved", "connection_id": "reader-managed-source"}]

        preview = client.post(route, json=payload, headers=_auth(token))
        assert preview.status_code == 200, preview.text
        assert preview.json()["blocking"] == expected
        result = client.post(route, json={**payload, "dry_run": False}, headers=_auth(token))
        assert result.status_code == 409, result.text
        assert result.json()["detail"] == {"error": "collection_referenced_by_other_connection", "blocking": expected}
        assert source_connections_repo().get(target) == before
        assert file_corpora_repo().get("col_original")["id"] == "col_original"
        with pg_engine.connect() as connection:
            assert connection.scalar(sa.text("SELECT corpus_id FROM corpus_files WHERE id = 'original-file'")) == (
                "col_original"
            )

    def test_404_for_unknown_target(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        r = client.post(
            f"{BASE}/does-not-exist/splits/merge",
            json={"sibling_ids": ["x"], "target": {"name": "Merged"}},
            headers=_auth(token),
        )
        assert r.status_code == 404

    def test_requires_admin(self, tmp_path, monkeypatch, pg_engine):
        client, _ = _pg_client(tmp_path, monkeypatch, pg_engine)
        r = client.post(f"{BASE}/nope/splits/merge", json={"sibling_ids": ["x"], "target": {"name": "y"}})
        assert r.status_code == 401

    def test_both_sibling_selectors_is_400(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        conn_id = _create_connection(client, token, name="merge-both-selectors")
        r = client.post(
            f"{BASE}/{conn_id}/splits/merge",
            json={"sibling_ids": ["x"], "all_split_siblings": True, "target": {"name": "y"}},
            headers=_auth(token),
        )
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "both_sibling_ids_and_all_split_siblings"

    def test_neither_sibling_selector_is_400(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        conn_id = _create_connection(client, token, name="merge-no-selector")
        r = client.post(f"{BASE}/{conn_id}/splits/merge", json={"target": {"name": "y"}}, headers=_auth(token))
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "sibling_ids_or_all_split_siblings_required"

    def test_both_target_fields_is_400(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        conn_id = _create_connection(client, token, name="merge-both-target")
        r = client.post(
            f"{BASE}/{conn_id}/splits/merge",
            json={"sibling_ids": ["x"], "target": {"collection_id": "c1", "name": "y"}},
            headers=_auth(token),
        )
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "target_field_required"

    def test_missing_target_is_400(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        conn_id = _create_connection(client, token, name="merge-missing-target")
        r = client.post(f"{BASE}/{conn_id}/splits/merge", json={"sibling_ids": ["x"]}, headers=_auth(token))
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "target_field_required"

    def test_sibling_ids_including_target_is_400(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        conn_id = _create_connection(client, token, name="merge-self-sibling")
        r = client.post(
            f"{BASE}/{conn_id}/splits/merge",
            json={"sibling_ids": [conn_id], "target": {"name": "y"}},
            headers=_auth(token),
        )
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "sibling_ids_includes_target"

    def test_unknown_sibling_id_is_404(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        conn_id = _create_connection(client, token, name="merge-unknown-sibling")
        r = client.post(
            f"{BASE}/{conn_id}/splits/merge",
            json={"sibling_ids": ["nope"], "target": {"name": "y"}},
            headers=_auth(token),
        )
        assert r.status_code == 404

    def test_no_split_siblings_found_is_400(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        conn_id = _create_connection(client, token, name="merge-lonely — part 1/1")
        r = client.post(
            f"{BASE}/{conn_id}/splits/merge",
            json={"all_split_siblings": True, "target": {"name": "y"}},
            headers=_auth(token),
        )
        assert r.status_code == 400
        assert r.json()["detail"]["error"] == "no_siblings_found"

    def test_dry_run_reports_scopes_state_and_collections_without_writing(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="merge-dry-target")
        sib1 = _create_connection(client, token, name="merge-dry-sib1")
        _seed_collection(pg_engine, "col_target", "Target")
        _seed_collection(pg_engine, "col_sib1", "Sib1")
        _seed_file(pg_engine, file_id="ft", corpus_id="col_target", path="t.docx")
        _seed_file(pg_engine, file_id="f1", corpus_id="col_sib1", path="s1.docx")
        _set_scopes(target, [_scope(source_scope_id="s-t", collection_id="col_target", display_path="T")])
        _set_scopes(sib1, [_scope(source_scope_id="s-1", collection_id="col_sib1", display_path="S1")])
        _put_crawl_state(pg_engine, sib1, {"delta_links": {"drive:a": "u1"}})

        r = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"sibling_ids": [sib1], "target": {"collection_id": "col_target"}},
            headers=_auth(token),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["dry_run"] is True
        assert body["target"]["id"] == "col_target"
        assert len(body["siblings"]) == 1
        sib_out = body["siblings"][0]
        assert sib_out["connection_id"] == sib1
        assert sib_out["scopes_moved"] == 1
        assert sib_out["state"]["crawl"]["delta_links_carried"] == 1
        assert body["blocking"] == []

        # Nothing written: scopes/collections/state all unchanged.
        from src.repositories import sharepoint_state_repo, source_connections_repo

        assert source_connections_repo().get(target)["config"]["scopes"] == [
            _scope(source_scope_id="s-t", collection_id="col_target", display_path="T")
        ]
        assert sharepoint_state_repo().get(target, "crawl") is None
        with pg_engine.connect() as conn:
            corpus_ids = sorted(conn.execute(sa.text("SELECT corpus_id FROM corpus_files")).scalars().all())
        assert corpus_ids == ["col_sib1", "col_target"]

    def test_real_merge_folds_scopes_state_collections_and_runs(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="merge-real-target")
        sib1 = _create_connection(client, token, name="merge-real-sib1")
        sib2 = _create_connection(client, token, name="merge-real-sib2")
        _seed_collection(pg_engine, "col_target", "Target")
        _seed_collection(pg_engine, "col_sib1", "Sib1")
        _seed_collection(pg_engine, "col_sib2", "Sib2")
        _seed_file(pg_engine, file_id="ft", corpus_id="col_target", path="t.docx")
        _seed_file(pg_engine, file_id="f1", corpus_id="col_sib1", path="s1.docx")
        _seed_file(pg_engine, file_id="f2", corpus_id="col_sib2", path="s2.docx")
        _set_scopes(target, [_scope(source_scope_id="s-t", collection_id="col_target", display_path="T")])
        _set_scopes(sib1, [_scope(source_scope_id="s-1", collection_id="col_sib1", display_path="S1")])
        _set_scopes(sib2, [_scope(source_scope_id="s-2", collection_id="col_sib2", display_path="S2")])
        _put_crawl_state(pg_engine, sib1, {"delta_links": {"drive:a": "u1"}, "ctags": {"graph:1": "c1"}})
        _put_crawl_state(pg_engine, sib2, {"delta_links": {"drive:b": "u2"}})

        from src.repositories import extraction_runs_repo

        run_id = extraction_runs_repo().start(connection_id=sib1)
        extraction_runs_repo().finish(run_id, status="done")

        r = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"sibling_ids": [sib1, sib2], "target": {"collection_id": "col_target"}, "dry_run": False},
            headers=_auth(token),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["dry_run"] is False
        assert body["target"]["id"] == "col_target"
        by_sibling = {s["connection_id"]: s for s in body["siblings"]}
        assert by_sibling[sib1]["runs_repointed"] == 1
        assert by_sibling[sib2]["runs_repointed"] == 0

        from src.repositories import extraction_runs_repo as er_repo
        from src.repositories import sharepoint_crawl_items_repo, sharepoint_state_repo, source_connections_repo

        # Run history re-pointed, with provenance kept.
        run = er_repo().get(run_id)
        assert run["connection_id"] == target
        assert run["progress"]["merged_from"] == sib1

        # Crawl state unioned onto the target. `ctags` (and its two
        # siblings) live in the per-file table after the split, not the
        # blob — see migration 0110_sharepoint_crawl_items.
        target_state = sharepoint_state_repo().get(target, "crawl")
        assert target_state["delta_links"] == {"drive:a": "u1", "drive:b": "u2"}
        assert sharepoint_crawl_items_repo().get_all(target, "crawl")["ctags"] == {"graph:1": "c1"}
        # Siblings' own state rows are left untouched.
        assert sharepoint_state_repo().get(sib1, "crawl") == {
            "delta_links": {"drive:a": "u1"},
            "ctags": {"graph:1": "c1"},
        }

        # Scopes moved onto the target, all repointed to the target collection.
        target_scopes = source_connections_repo().get(target)["config"]["scopes"]
        assert {s["source_scope_id"] for s in target_scopes} == {"s-t", "s-1", "s-2"}
        assert {s["collection_id"] for s in target_scopes} == {"col_target"}

        # Siblings marked merged-away, scopes cleared, never deleted.
        sib1_row = source_connections_repo().get(sib1)
        assert sib1_row["config"]["scopes"] == []
        assert sib1_row["config"]["merged_into"]["connection_id"] == target
        assert sib1_row["source_type"] == "sharepoint"  # still exists

        # Collections folded into the target.
        with pg_engine.connect() as conn:
            corpus_ids = sorted(conn.execute(sa.text("SELECT corpus_id FROM corpus_files")).scalars().all())
            deleted_at = dict(
                conn.execute(
                    sa.text("SELECT id, deleted_at FROM file_corpora WHERE id IN ('col_sib1', 'col_sib2')")
                ).all()
            )
        assert corpus_ids == ["col_target", "col_target", "col_target"]
        assert deleted_at["col_sib1"] is not None
        assert deleted_at["col_sib2"] is not None

    def test_repeat_call_after_success_is_refused_as_already_merged(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="merge-repeat-target")
        sib1 = _create_connection(client, token, name="merge-repeat-sib1")
        _seed_collection(pg_engine, "col_target", "Target")
        _seed_collection(pg_engine, "col_sib1", "Sib1")
        _set_scopes(target, [_scope(source_scope_id="s-t", collection_id="col_target", display_path="T")])
        _set_scopes(sib1, [_scope(source_scope_id="s-1", collection_id="col_sib1", display_path="S1")])

        r1 = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"sibling_ids": [sib1], "target": {"collection_id": "col_target"}, "dry_run": False},
            headers=_auth(token),
        )
        assert r1.status_code == 200, r1.text

        r2 = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"sibling_ids": [sib1], "target": {"collection_id": "col_target"}, "dry_run": False},
            headers=_auth(token),
        )
        assert r2.status_code == 409
        assert r2.json()["detail"]["error"] == "sibling_already_merged"

    def test_refuses_when_a_sibling_has_a_running_crawl_job(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="merge-running-target")
        sib1 = _create_connection(client, token, name="merge-running-sib1")
        _seed_collection(pg_engine, "col_target", "Target")
        _seed_collection(pg_engine, "col_sib1", "Sib1")
        _set_scopes(target, [_scope(source_scope_id="s-t", collection_id="col_target", display_path="T")])
        _set_scopes(sib1, [_scope(source_scope_id="s-1", collection_id="col_sib1", display_path="S1")])

        from src.repositories import jobs_repo

        jobs_repo().enqueue("corpus-extraction", {"connection_id": sib1})

        r = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"sibling_ids": [sib1], "target": {"collection_id": "col_target"}, "dry_run": False},
            headers=_auth(token),
        )
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "crawl_or_facts_running"
        assert sib1 in r.json()["detail"]["jobs"]

    def test_refuses_when_a_sibling_carries_acl_zones(self, tmp_path, monkeypatch, pg_engine):
        from src.repositories import source_connections_repo

        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="merge-aclzones-target")
        sib1 = _create_connection(client, token, name="merge-aclzones-sib1")
        _seed_collection(pg_engine, "col_target", "Target")
        _seed_collection(pg_engine, "col_sib1", "Sib1")
        _set_scopes(target, [_scope(source_scope_id="s-t", collection_id="col_target", display_path="T")])
        _set_scopes(sib1, [_scope(source_scope_id="s-1", collection_id="col_sib1", display_path="S1")])
        sib1_row = source_connections_repo().get(sib1)
        source_connections_repo().update(
            sib1, config={**sib1_row["config"], "acl_zones": [{"zone_item_id": "z1", "status": "active"}]}
        )

        r = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"sibling_ids": [sib1], "target": {"collection_id": "col_target"}, "dry_run": False},
            headers=_auth(token),
        )
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "acl_zones_present"

    def test_refuses_when_a_sibling_mirrors_a_different_audience_than_the_target(
        self, tmp_path, monkeypatch, pg_engine
    ):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="merge-audience-target")
        sib1 = _create_connection(client, token, name="merge-audience-sib1")
        _seed_collection(pg_engine, "col_target", "Target")
        _seed_collection(pg_engine, "col_sib1", "Sib1")
        _set_scopes(
            target,
            [
                {
                    **_scope(source_scope_id="s-t", collection_id="col_target", display_path="T"),
                    "access_mode": "mirrored",
                    "audience_classes": [{"name": "internal", "group_ids": ["g1"]}],
                }
            ],
        )
        _set_scopes(
            sib1,
            [
                {
                    **_scope(source_scope_id="s-1", collection_id="col_sib1", display_path="S1"),
                    "access_mode": "mirrored",
                    "audience_classes": [{"name": "internal", "group_ids": ["g2"]}],
                }
            ],
        )

        r = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"sibling_ids": [sib1], "target": {"collection_id": "col_target"}, "dry_run": False},
            headers=_auth(token),
        )
        assert r.status_code == 409
        assert r.json()["detail"]["error"] == "audience_class_conflict"

    def test_all_split_siblings_resolves_by_naming_convention(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="Big Site — part 1/2")
        sib1 = _create_connection(client, token, name="Big Site — part 2/2")
        unrelated = _create_connection(client, token, name="Unrelated Site")
        _seed_collection(pg_engine, "col_target", "Target")
        _seed_collection(pg_engine, "col_sib1", "Sib1")
        _set_scopes(target, [_scope(source_scope_id="s-t", collection_id="col_target", display_path="T")])
        _set_scopes(sib1, [_scope(source_scope_id="s-1", collection_id="col_sib1", display_path="S1")])

        r = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"all_split_siblings": True, "target": {"collection_id": "col_target"}},
            headers=_auth(token),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert [s["connection_id"] for s in body["siblings"]] == [sib1]
        assert unrelated not in [s["connection_id"] for s in body["siblings"]]

    def test_duplicate_scope_across_siblings_is_deduped_not_doubled(self, tmp_path, monkeypatch, pg_engine):
        client, token = _pg_client(tmp_path, monkeypatch, pg_engine)
        target = _create_connection(client, token, name="merge-dedupe-target")
        sib1 = _create_connection(client, token, name="merge-dedupe-sib1")
        _seed_collection(pg_engine, "col_target", "Target")
        _set_scopes(
            target,
            [_scope(source_scope_id="dup", collection_id="col_target", display_path="Dup", drive_id="d1")],
        )
        _set_scopes(
            sib1,
            [_scope(source_scope_id="dup", collection_id="col_target", display_path="Dup (sib1)", drive_id="d1")],
        )

        r = client.post(
            f"{BASE}/{target}/splits/merge",
            json={"sibling_ids": [sib1], "target": {"collection_id": "col_target"}, "dry_run": False},
            headers=_auth(token),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["siblings"][0]["scopes_moved"] == 0
        assert body["siblings"][0]["scopes_deduped"] == ["dup"]

        from src.repositories import source_connections_repo

        target_scopes = source_connections_repo().get(target)["config"]["scopes"]
        assert len(target_scopes) == 1
        assert target_scopes[0]["display_path"] == "Dup"
