from __future__ import annotations

import itertools
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx
import pytest
import sqlalchemy as sa

from app.api.v2_cache import TTLCache
from connectors.sharepoint import content_delta, crawler, graph_client
from connectors.sharepoint.access.http import AccessHttp
from connectors.sharepoint.drive_paths import ITEM_REL_PATH_SELECT
from connectors.sharepoint.run_liveness import STALL_AFTER_S
from connectors.sharepoint.settings import SharePointSettings
from src.repositories import (
    corpus_file_sources_repo,
    extraction_runs_repo,
    sharepoint_acl_repo,
    source_connections_repo,
)
from src.sharepoint_access.store_types import UnverifiedBinding
from tests.db_pg.test_graph_audience import (  # noqa: F401
    _seed_collection,
    _seed_corpus_file,
    _seed_uploader,
    pg_env,
)

DRIVE = "b!drive"
SITE_ID = "contoso.sharepoint.com,site-guid,web-guid"
SETTINGS = SharePointSettings(tenant_id="t1", client_id="c1", private_key="pem", credential_source="vault")
DELTA = f"https://graph.microsoft.com/v1.0/drives/{DRIVE}/root/delta"
ITEM_PREFIX = f"/v1.0/drives/{DRIVE}/items/"


def _file(item_id: str, parent: str, ctag: str = "c1") -> dict:
    return {
        "id": item_id,
        "name": f"{item_id}.docx",
        "size": 10,
        "cTag": ctag,
        "file": {"mimeType": "application/octet-stream"},
        "parentReference": {
            "id": parent,
            "path": f"/drives/{DRIVE}/root:/{parent}",
        },
    }


class FakeGraph:
    def __init__(self) -> None:
        self.page: list[dict] = []
        self.downloads: list[str] = []
        self.next_cursor = f"{DELTA}?token=c1"
        self.delta_urls: list[str] = []
        self.items: dict[str, dict] = {}
        self.rel_path_lookups: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = urlsplit(str(request.url)).path
        if path == f"/v1.0/drives/{DRIVE}/root/delta":
            self.delta_urls.append(str(request.url))
            if request.url.params.get("token") == "latest":
                return httpx.Response(200, json={"value": [], "@odata.deltaLink": f"{DELTA}?token=seed"})
            return httpx.Response(200, json={"value": self.page, "@odata.deltaLink": self.next_cursor})
        if path.endswith("/content"):
            self.downloads.append(path.split("/items/")[1].split("/")[0])
            return httpx.Response(200, content=b"bytes")
        if path.startswith(ITEM_PREFIX):
            item_id = path.removeprefix(ITEM_PREFIX)
            if request.url.params.get("$select") == ITEM_REL_PATH_SELECT:
                self.rel_path_lookups.append(item_id)
            bodies = {
                "folder-a": {
                    "id": "folder-a",
                    "name": "folder-a",
                    "parentReference": {"id": "root", "path": f"/drives/{DRIVE}/root:"},
                },
                "folder-b": {
                    "id": "folder-b",
                    "name": "folder-b",
                    "parentReference": {"id": "root", "path": f"/drives/{DRIVE}/root:"},
                },
                "folder-c": {
                    "id": "folder-c",
                    "name": "folder-c",
                    "parentReference": {"id": "root", "path": f"/drives/{DRIVE}/root:"},
                },
                "folder-x": {
                    "id": "folder-x",
                    "name": "folder-x",
                    "parentReference": {"id": "folder-a", "path": f"/drives/{DRIVE}/root:/folder-a"},
                },
                "root": {"id": "root", "root": {}},
                **self.items,
            }
            return httpx.Response(200, json=bodies[item_id]) if item_id in bodies else httpx.Response(404)
        return httpx.Response(404)


class PgIngestor:
    def ingest(
        self,
        *,
        collection_id,
        stable_id,
        path,
        filename,
        markdown,
        source_sha256,
        image_count=0,
        source_url=None,
        modified_at=None,
        modified_by=None,
    ):
        file_id = f"f-{stable_id.removeprefix('graph:')}"
        _seed_corpus_file(corpus_id=collection_id, file_id=file_id, sha256=source_sha256, path=path)
        _link(file_id, collection_id, stable_id)
        return file_id, True

    def has_file(self, collection_id, stable_id):
        return corpus_file_sources_repo().resolve(collection_id, stable_id) is not None

    def rename(self, **_kwargs):
        return False

    def delete(self, collection_id, stable_id):
        file_id = corpus_file_sources_repo().resolve(collection_id, stable_id)
        if not file_id:
            return False
        from src.db_pg import get_engine

        with get_engine().begin() as conn:
            conn.execute(sa.text("DELETE FROM corpus_files WHERE id = :f"), {"f": file_id})
        return True


class FakePool:
    def __init__(self, *_args, **_kwargs) -> None:
        pass

    def start(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def repair(self) -> None:
        pass

    def convert(self, *_args, **_kwargs):
        return SimpleNamespace(ok=True, markdown="# converted", rescue="", image_count=0)


def _link(file_id: str, collection_id: str, stable_id: str) -> None:
    from src.db_pg import get_engine

    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO corpus_file_sources (corpus_file_id, corpus_id, source_stable_id) VALUES (:f, :c, :s)"
            ),
            {"f": file_id, "c": collection_id, "s": stable_id},
        )


def _rows(engine, sql: str) -> list[tuple]:
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(sa.text(sql))]


@pytest.fixture
def env(pg_env, monkeypatch):  # noqa: F811
    from src.repositories import sharepoint_acl_repo

    monkeypatch.setattr(content_delta, "_ROUTE_CACHE", TTLCache(maxsize=16, ttl_seconds=3600))
    _seed_uploader("uploader1")
    _seed_collection(collection_id="col_a", created_by="uploader1")
    source_connections_repo().create(
        id="conn1",
        name="conn1",
        source_type="sharepoint",
        config={"scopes": [{"source_scope_id": "folder-a", "drive_id": DRIVE, "collection_id": "col_a"}]},
    )
    sharepoint_acl_repo().ensure_drive("conn1", DRIVE, SITE_ID, "https://contoso.sharepoint.com/sites/x")
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE sp_drives SET delta_synced_at = now(), content_cursor = :c, requested_gen = 1, "
                "content_read_at = now() "
                "WHERE drive_id = :d"
            ),
            {"c": f"{DELTA}?token=c0", "d": DRIVE},
        )
    graph = FakeGraph()
    monkeypatch.setattr("src.sharepoint_access.read_model.current", lambda: "document")

    async def token(*_a, **_k):
        return "tok"

    monkeypatch.setattr(graph_client, "get_app_token", token)
    monkeypatch.setattr(
        graph_client,
        "_http_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(graph.handler), timeout=10),
    )
    monkeypatch.setattr(
        content_delta,
        "AccessHttp",
        lambda settings, **kw: AccessHttp(settings, transport=httpx.MockTransport(graph.handler), **kw),
    )
    monkeypatch.setattr(content_delta, "resolve_sharepoint_settings", lambda _c: SETTINGS)
    monkeypatch.setattr(content_delta, "_Ingestor", PgIngestor)
    monkeypatch.setattr(content_delta, "_ConvertProcessPool", FakePool)
    return graph


def test_new_file_in_scope_is_ingested_and_gets_an_unverified_binding(env, pg_env):  # noqa: F811
    env.page = [_file("item-new", "folder-a")]
    result = content_delta.run_content_delta("conn1", DRIVE)
    assert result["status"] == "done" and result["new"] == 1
    assert env.downloads == ["item-new"]
    assert _rows(pg_env, "SELECT corpus_file_id, item_id, parent_item_id, binding_state FROM sp_file_bindings") == [
        ("f-item-new", "item-new", "folder-a", "unverified")
    ]
    assert _rows(pg_env, "SELECT content_cursor, content_completed_gen, requested_gen FROM sp_drives") == [
        (f"{DELTA}?token=c1", 1, 2)
    ]


def test_a_run_and_a_deferral_are_logged_without_item_names(env, pg_env, caplog):  # noqa: F811
    env.page = [_file("item-new", "folder-a")]
    with caplog.at_level("INFO", logger="connectors.sharepoint"):
        content_delta.run_content_delta("conn1", DRIVE)
        extraction_runs_repo().start(connection_id="conn1", phase="walk")
        deferred = content_delta.run_content_delta("conn1", DRIVE)
    assert deferred["status"] == "deferred"
    events = [m for m in caplog.messages if m.startswith("sharepoint content delta: ")]
    for event in ("finished", "deferred"):
        assert any(f": {event} connection=conn1 drive={DRIVE} " in m for m in events), event
    assert not any("item-new" in m or "folder-a" in m for m in events)


def test_a_crawl_whose_last_checkpoint_is_older_than_the_stall_threshold_no_longer_defers_the_content_delta(
    env,  # noqa: F811
    pg_env,  # noqa: F811
    caplog,
):
    run_id = extraction_runs_repo().start(connection_id="conn1", phase="crawl")
    env.page = [_file("item-new", "folder-a")]
    assert content_delta.run_content_delta("conn1", DRIVE)["status"] == "deferred"
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE extraction_runs SET checkpoint_at = NULL WHERE id = :id"), {"id": run_id})
    assert content_delta.run_content_delta("conn1", DRIVE)["status"] == "deferred"
    with pg_env.begin() as conn:
        conn.execute(
            sa.text("UPDATE extraction_runs SET checkpoint_at = now() - make_interval(secs => :s) WHERE id = :id"),
            {"s": STALL_AFTER_S + 600, "id": run_id},
        )
    with caplog.at_level("WARNING", logger="connectors.sharepoint"):
        result = content_delta.run_content_delta("conn1", DRIVE)
    assert result["status"] == "done" and env.downloads == ["item-new"]
    assert any(
        f": stalled crawl ignored connection=conn1 drive={DRIVE} crawl_run={run_id} " in m for m in caplog.messages
    )


def test_a_failed_file_replay_stops_at_its_budget_starts_with_the_stalest_files_and_still_reads_the_feed(
    env,  # noqa: F811
    pg_env,  # noqa: F811
    monkeypatch,
    caplog,
):
    scopes = [{"source_scope_id": f"folder-{k}", "drive_id": DRIVE, "collection_id": "col_a"} for k in "ab"]
    source_connections_repo().update("conn1", config={"scopes": scopes})
    failed = {
        f"graph:{item_id}": {
            "state_key": f"{DRIVE}:folder-{folder}",
            "item": _file(item_id, f"folder-{folder}"),
            "path": f"{item_id}.docx",
            "attempts": 1,
            "error_class": "other",
            "last_failed_at": failed_at,
        }
        for item_id, folder, failed_at in [
            ("a1", "a", "2026-11-10T00:00:00Z"),
            ("b2", "b", "2026-11-05T00:00:00Z"),
            ("b1", "b", "2026-11-01T00:00:00Z"),
        ]
    }
    shard_key = f"sp-delta:{DRIVE}"
    crawler.save_state("conn1", {"ctags": {}, "failed_items": failed}, shard_key=shard_key)
    ticks = itertools.count()
    budget_s = 1.5
    monkeypatch.setattr(content_delta, "retry_replay_budget_s", lambda: budget_s)
    monkeypatch.setattr(
        content_delta,
        "_Deadline",
        lambda timeout_s: crawler._Deadline(
            timeout_s, clock=(lambda: float(next(ticks))) if timeout_s == budget_s else None
        ),
    )
    persisted_when_the_feed_starts: list[set[str]] = []
    read_feed = content_delta._read_feed

    async def recording_read_feed(run, cursor):
        persisted_when_the_feed_starts.append(set(crawler.load_state("conn1", shard_key=shard_key)["failed_items"]))
        return await read_feed(run, cursor)

    monkeypatch.setattr(content_delta, "_read_feed", recording_read_feed)
    env.page = [_file("item-new", "folder-a")]
    with caplog.at_level("INFO", logger="connectors.sharepoint"):
        result = content_delta.run_content_delta("conn1", DRIVE, retry_failed=True)
    assert result["status"] == "done"
    assert env.downloads == ["b1", "item-new"]
    assert persisted_when_the_feed_starts == [{"graph:a1", "graph:b2"}]
    assert any("replayed failed items" in m and "time_boxed=True" in m for m in caplog.messages)


def test_scope_routes_are_resolved_once_and_again_after_the_scope_changes(env, pg_env):  # noqa: F811
    content_delta.run_content_delta("conn1", DRIVE)
    assert env.rel_path_lookups == ["folder-a"]
    content_delta.run_content_delta("conn1", DRIVE)
    assert env.rel_path_lookups == ["folder-a"]
    source_connections_repo().update(
        "conn1",
        config={
            "scopes": [
                {
                    "source_scope_id": "folder-a",
                    "drive_id": DRIVE,
                    "collection_id": "col_a",
                    "excluded_subtrees": [{"kind": "folder", "item_id": "folder-x"}],
                }
            ]
        },
    )
    content_delta.run_content_delta("conn1", DRIVE)
    assert env.rel_path_lookups == ["folder-a", "folder-a", "folder-x"]


def test_file_moved_out_of_every_scope_is_deleted(env, pg_env):  # noqa: F811
    _seed_corpus_file(corpus_id="col_a", file_id="f-item-moved", path="folder-a/item-moved.md")
    _link("f-item-moved", "col_a", "graph:item-moved")
    crawler.save_state("conn1", {"ctags": {"graph:item-moved": "c0"}}, shard_key=f"sp-delta:{DRIVE}")
    env.page = [_file("item-moved", "folder-b")]
    result = content_delta.run_content_delta("conn1", DRIVE)
    assert result["status"] == "done" and result["deleted"] == 1
    assert env.downloads == []
    assert _rows(pg_env, "SELECT id FROM corpus_files") == []


def test_file_moved_into_another_scope_leaves_its_old_collection(env, pg_env):  # noqa: F811
    _seed_collection(collection_id="col_b", created_by="uploader1")
    source_connections_repo().update(
        "conn1",
        config={
            "scopes": [
                {"source_scope_id": "folder-a", "drive_id": DRIVE, "collection_id": "col_a"},
                {"source_scope_id": "folder-b", "drive_id": DRIVE, "collection_id": "col_b"},
            ]
        },
    )
    _seed_corpus_file(corpus_id="col_a", file_id="f-old-copy", path="folder-a/item-moved.md")
    _link("f-old-copy", "col_a", "graph:item-moved")
    env.page = [_file("item-moved", "folder-b")]

    result = content_delta.run_content_delta("conn1", DRIVE)

    assert result["status"] == "done" and result["new"] == 1 and result["deleted"] == 1
    assert _rows(pg_env, "SELECT corpus_id, id FROM corpus_files ORDER BY corpus_id") == [("col_b", "f-item-moved")]


def test_resent_row_with_unchanged_ctag_downloads_nothing(env, pg_env):  # noqa: F811
    env.page = [_file("item-new", "folder-a")]
    content_delta.run_content_delta("conn1", DRIVE)
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE sp_drives SET requested_gen = 5"))
    result = content_delta.run_content_delta("conn1", DRIVE)
    assert result["status"] == "done" and result["new"] == 0
    assert env.downloads == ["item-new"]


def test_changed_file_uses_current_scope_preparation_and_keeps_the_feed_cursor(env, pg_env, monkeypatch):  # noqa: F811
    source_connections_repo().update(
        "conn1",
        config={
            "scopes": [
                {
                    "source_scope_id": "folder-a",
                    "drive_id": DRIVE,
                    "collection_id": "col_a",
                    "preparation_profile": "docling-cpu",
                    "preparation_revision": "revision",
                }
            ]
        },
    )
    stable_id = "graph:item-updated"
    file_id = "f-item-updated"
    _seed_corpus_file(corpus_id="col_a", file_id=file_id, path="folder-a/item-updated.md")
    _link(file_id, "col_a", stable_id)
    state_key = f"sp-delta:{DRIVE}"
    crawler.save_state("conn1", {"ctags": {stable_id: "docling:revision\nc0"}}, shard_key=state_key)
    env.page = [_file("item-updated", "folder-a")]
    profiles: list[str] = []

    def convert(self, *args, preparation_profile="default", **kwargs):
        profiles.append(preparation_profile)
        return SimpleNamespace(ok=True, markdown="updated document", rescue="", image_count=0)

    def update(self, **kwargs):
        assert (kwargs["collection_id"], kwargs["stable_id"], kwargs["markdown"]) == (
            "col_a",
            stable_id,
            "updated document",
        )
        return file_id, False

    monkeypatch.setattr(FakePool, "convert", convert)
    monkeypatch.setattr(PgIngestor, "ingest", update)

    result = content_delta.run_content_delta("conn1", DRIVE)

    assert result["status"] == "done" and result["changed"] == 1
    assert profiles == ["docling-cpu"]
    assert env.delta_urls == [f"{DELTA}?token=c0"]
    assert env.downloads == ["item-updated"]
    assert crawler.load_state("conn1", shard_key=state_key)["ctags"][stable_id] == "docling:revision\nc1"


def test_file_in_an_excluded_subtree_is_not_ingested_without_a_path(env, pg_env):  # noqa: F811
    source_connections_repo().update(
        "conn1",
        config={
            "scopes": [
                {
                    "source_scope_id": "folder-a",
                    "drive_id": DRIVE,
                    "collection_id": "col_a",
                    "excluded_subtrees": [{"kind": "folder", "item_id": "folder-x"}],
                }
            ]
        },
    )
    row = _file("item-secret", "folder-x")
    row["parentReference"] = {"id": "folder-x"}
    env.page = [row]
    result = content_delta.run_content_delta("conn1", DRIVE)
    assert result["status"] == "done"
    assert env.downloads == []
    assert _rows(pg_env, "SELECT id FROM corpus_files") == []


def test_collection_mode_skips_the_content_stream(env, monkeypatch):
    monkeypatch.setattr("src.sharepoint_access.read_model.current", lambda: "collection")
    env.page = [_file("item-new", "folder-a")]
    assert content_delta.run_content_delta("conn1", DRIVE) == {"status": "skipped", "reason": "drive_not_managed"}
    assert env.downloads == [] and env.delta_urls == []


def test_first_activation_seeds_the_latest_cursor_and_asks_for_the_catch_up_once(env, pg_env):  # noqa: F811
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE sp_drives SET content_read_at = NULL"))
    seen = []
    first = content_delta.run_content_delta("conn1", DRIVE, on_activation=lambda: seen.append(1))
    second = content_delta.run_content_delta("conn1", DRIVE, on_activation=lambda: seen.append(1))
    assert first["status"] == second["status"] == "done"
    assert seen == [1]
    assert [u for u in env.delta_urls if "token=seed" in u] != []
    assert not any(u.endswith("token=c0") for u in env.delta_urls)
    assert _rows(pg_env, "SELECT content_read_at IS NOT NULL FROM sp_drives") == [(True,)]


def test_a_drive_prepared_for_its_first_listing_is_listed_from_its_start_without_a_catch_up(env, pg_env):  # noqa: F811
    with pg_env.begin() as conn:
        conn.execute(
            sa.text("UPDATE sp_drives SET content_cursor = :c, content_completed_gen = 0"),
            {"c": content_delta.first_listing_cursor(DRIVE)},
        )
    env.page = [_file("item-old", "folder-a")]
    seen = []
    result = content_delta.run_content_delta("conn1", DRIVE, on_activation=lambda: seen.append(1))
    assert result["status"] == "done" and result["new"] == 1
    assert seen == [] and env.downloads == ["item-old"]
    assert len(env.delta_urls) == 1 and "token=" not in env.delta_urls[0]
    assert _rows(pg_env, "SELECT content_cursor FROM sp_drives") == [(f"{DELTA}?token=c1",)]


def test_a_connection_never_deletes_a_file_another_connection_of_the_collection_tracks(env, pg_env):  # noqa: F811
    from src.repositories import sharepoint_acl_repo

    source_connections_repo().create(
        id="conn2",
        name="conn2",
        source_type="sharepoint",
        config={"scopes": [{"source_scope_id": "folder-b", "drive_id": DRIVE, "collection_id": "col_a"}]},
    )
    sharepoint_acl_repo().ensure_drive("conn2", DRIVE, SITE_ID, "https://contoso.sharepoint.com/sites/x")
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE sp_drives SET delta_synced_at = now(), content_cursor = :c, requested_gen = 1, "
                "content_read_at = now() WHERE connection_id = 'conn2'"
            ),
            {"c": f"{DELTA}?token=c0"},
        )
    env.page = [_file("item-shared", "folder-a")]
    assert content_delta.run_content_delta("conn1", DRIVE)["new"] == 1

    result = content_delta.run_content_delta("conn2", DRIVE)

    assert result["status"] == "done" and result["deleted"] == 0
    assert _rows(pg_env, "SELECT id FROM corpus_files") == [("f-item-shared",)]

    with pg_env.begin() as conn:
        conn.execute(sa.text("DELETE FROM corpus_files"))
        conn.execute(sa.text("UPDATE sp_drives SET requested_gen = 9 WHERE connection_id = 'conn1'"))
    assert content_delta.run_content_delta("conn1", DRIVE)["new"] == 1
    assert _rows(pg_env, "SELECT id FROM corpus_files") == [("f-item-shared",)]

    with pg_env.begin() as conn:
        conn.execute(sa.text("DELETE FROM sharepoint_crawl_items WHERE connection_id = 'conn1'"))
        conn.execute(sa.text("UPDATE sp_drives SET requested_gen = 9 WHERE connection_id = 'conn2'"))
    assert content_delta.run_content_delta("conn2", DRIVE)["deleted"] == 0
    assert _rows(pg_env, "SELECT id FROM corpus_files") == [("f-item-shared",)]


def _connect(pg_env, connection_id: str, scopes: list[dict]) -> None:  # noqa: F811
    if source_connections_repo().get(connection_id) is None:
        source_connections_repo().create(id=connection_id, name=connection_id, source_type="sharepoint", config={})
    source_connections_repo().update(connection_id, config={"scopes": scopes})
    sharepoint_acl_repo().ensure_drive(connection_id, DRIVE, SITE_ID, "https://contoso.sharepoint.com/sites/x")
    with pg_env.begin() as conn:
        conn.execute(
            sa.text(
                "UPDATE sp_drives SET delta_synced_at = now(), content_cursor = :c, requested_gen = 1, "
                "content_read_at = now() WHERE connection_id = :cid"
            ),
            {"c": f"{DELTA}?token=c0", "cid": connection_id},
        )


def _copy(collection_id: str, file_id: str, stable_id: str, bound_to: str | None, parent: str) -> None:
    _seed_corpus_file(corpus_id=collection_id, file_id=file_id, path=f"{parent}/{file_id}.md")
    _link(file_id, collection_id, stable_id)
    if bound_to:
        item_id = stable_id.removeprefix("graph:")
        sharepoint_acl_repo().upsert_unverified_bindings(bound_to, DRIVE, [UnverifiedBinding(file_id, item_id, parent)])


def _two_connections_over_one_collection(pg_env) -> None:  # noqa: F811
    _seed_collection(collection_id="col_b", created_by="uploader1")
    _connect(
        pg_env,
        "conn1",
        [
            {"source_scope_id": "folder-a", "drive_id": DRIVE, "collection_id": "col_a"},
            {"source_scope_id": "folder-b", "drive_id": DRIVE, "collection_id": "col_b"},
        ],
    )
    _connect(
        pg_env,
        "conn2",
        [
            {"source_scope_id": "folder-b", "drive_id": DRIVE, "collection_id": "col_a"},
            {"source_scope_id": "folder-c", "drive_id": DRIVE, "collection_id": "col_a"},
        ],
    )


@pytest.mark.parametrize("other_copy_bound_to", ["conn2", None])
def test_a_sync_keeps_the_copy_another_connection_indexed_into_a_shared_collection(
    env,
    pg_env,  # noqa: F811
    other_copy_bound_to,
):
    _two_connections_over_one_collection(pg_env)
    _copy("col_b", "f-42-b", "graph:item-42", "conn1", "folder-b")
    _copy("col_a", "f-42-a", "graph:item-42", other_copy_bound_to, "folder-b")
    crawler.save_state("conn1", {"ctags": {"graph:item-42": "c0"}}, shard_key=f"sp-delta:{DRIVE}")
    env.page = [_file("item-42", "folder-c")]

    result = content_delta.run_content_delta("conn1", DRIVE)

    assert result["status"] == "done" and result["deleted"] == 1
    assert _rows(pg_env, "SELECT corpus_id, id FROM corpus_files ORDER BY corpus_id") == [("col_a", "f-42-a")]


def test_a_file_that_leaves_every_scope_leaves_every_collection(env, pg_env):  # noqa: F811
    _two_connections_over_one_collection(pg_env)
    _copy("col_b", "f-42-b", "graph:item-42", "conn1", "folder-b")
    _copy("col_a", "f-42-a", "graph:item-42", "conn2", "folder-b")
    crawler.save_state("conn1", {"ctags": {"graph:item-42": "c0"}}, shard_key=f"sp-delta:{DRIVE}")
    env.items["folder-z"] = {
        "id": "folder-z",
        "name": "folder-z",
        "parentReference": {"id": "root", "path": f"/drives/{DRIVE}/root:"},
    }
    env.page = [_file("item-42", "folder-z")]

    assert content_delta.run_content_delta("conn1", DRIVE)["status"] == "done"
    assert content_delta.run_content_delta("conn2", DRIVE)["status"] == "done"

    assert _rows(pg_env, "SELECT id FROM corpus_files") == []


def test_reconcile_removes_a_bound_file_no_connection_has_a_ctag_for(env, pg_env):  # noqa: F811
    _copy("col_a", "f-gone", "graph:item-gone", "conn1", "folder-c")
    env.items["item-gone"] = {
        "id": "item-gone",
        "name": "item-gone.docx",
        "file": {},
        "parentReference": {"id": "folder-c", "path": f"/drives/{DRIVE}/root:/folder-c"},
    }
    with pg_env.begin() as conn:
        conn.execute(sa.text("UPDATE sp_drives SET content_cursor = NULL"))
    env.page = []

    result = content_delta.run_content_delta("conn1", DRIVE)

    assert result["reconciled_deleted"] == 1
    assert _rows(pg_env, "SELECT id FROM corpus_files") == []


def test_a_peer_does_not_cover_a_file_in_a_subtree_it_excludes(env, pg_env):  # noqa: F811
    _connect(
        pg_env,
        "conn2",
        [
            {
                "source_scope_id": "folder-b",
                "drive_id": DRIVE,
                "collection_id": "col_a",
                "excluded_subtrees": [{"kind": "folder", "item_id": "folder-private"}],
            }
        ],
    )
    env.items["folder-private"] = {
        "id": "folder-private",
        "name": "folder-private",
        "parentReference": {"id": "folder-b", "path": f"/drives/{DRIVE}/root:/folder-b"},
    }
    _copy("col_a", "f-legacy", "graph:item-legacy", None, "folder-a")
    crawler.save_state("conn1", {"ctags": {"graph:item-legacy": "c0"}}, shard_key=f"sp-delta:{DRIVE}")
    env.page = [_file("item-legacy", "folder-private")]

    result = content_delta.run_content_delta("conn1", DRIVE)

    assert result["deleted"] == 1
    assert _rows(pg_env, "SELECT id FROM corpus_files") == []
