from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from connectors.sharepoint import crawler, graph_client
from connectors.sharepoint import folder_reindex as fr
from connectors.sharepoint.folder_reindex import FeedingScope, FolderRefusal, RefusalReason, ResolvedFolder
from tests import test_sharepoint_crawler
from tests.helpers.read_scope import collection_scope
from tests.test_sharepoint_crawler import (
    FakeIngestor,
    FakeSourceConnectionsRepo,
    _connection,
    _content_response,
    _drive_scope,
    _FakeSettings,
    _file_item,
    _install_graph,
    _item_parent,
    _seed_documents,
)

crawl_env = test_sharepoint_crawler.crawl_env

DRIVE = "b!drive1"


def _folder(scope_id: str, rel_root: str | None, *, connection_id: str = "conn1", **extra: Any) -> FeedingScope:
    scope = {"source_scope_id": scope_id, "drive_id": DRIVE, "collection_id": "col1", **extra}
    if rel_root is not None:
        scope["rel_root"] = rel_root
    return FeedingScope({"id": connection_id}, scope)


def _drive(scope_id: str = DRIVE) -> FeedingScope:
    return FeedingScope({"id": "conn1"}, {"source_scope_id": scope_id, "collection_id": "col1"})


class TestOwningScope:
    def test_the_deepest_stored_root_wins(self):
        outer, inner = _folder("01OUT", "Projects"), _folder("01IN", "Projects/Aurora", connection_id="conn2")
        assert fr.owning_scope([outer, inner, _drive()], "Projects/Aurora/Data Room") is inner
        assert fr.owning_scope([outer, inner], "Projects/Borealis") is outer

    def test_the_match_is_by_whole_segments_and_ignores_case(self):
        aurora = _folder("01IN", "Projects/Aurora")
        assert fr.owning_scope([aurora, _drive()], "projects/aurora/x") is aurora
        assert fr.owning_scope([aurora, _drive()], "Projects/Aurora2") == _drive()

    def test_two_scopes_with_the_same_root_are_ambiguous(self):
        result = fr.owning_scope([_folder("01A", "HR"), _folder("01B", "HR", connection_id="conn2")], "HR/x")
        assert result == FolderRefusal(RefusalReason.AMBIGUOUS_SCOPE)

    def test_a_folder_scope_without_a_stored_root_leaves_the_answer_open(self):
        assert fr.owning_scope([_folder("01A", None), _drive()], "HR") is None

    def test_a_drive_scope_owns_what_no_folder_scope_holds(self):
        assert fr.owning_scope([_folder("01A", "HR"), _drive()], "Finance") == _drive()

    @pytest.mark.parametrize(
        "feeds",
        [[_drive(), _drive("b!drive2")], [_drive(), FeedingScope({"id": "c"}, {"source_scope_id": "host,site,web"})]],
    )
    def test_several_drives_or_a_site_are_ambiguous(self, feeds):
        assert fr.owning_scope(feeds, "Finance") == FolderRefusal(RefusalReason.AMBIGUOUS_SCOPE)

    def test_nothing_that_could_hold_the_folder_is_not_found(self):
        assert fr.owning_scope([_folder("01A", "HR")], "Finance") == FolderRefusal(RefusalReason.NOT_FOUND)


def test_destinations_put_the_folders_own_collection_first_then_zones_below_it():
    routes = {DRIVE: [("Projects/Aurora/Private", "zone1"), ("Other", "zone2")]}
    assert fr.destination_collections("Projects/Aurora", DRIVE, "col1", routes) == ("col1", "zone1")
    assert fr.destination_collections("Projects/Aurora/Private/x", DRIVE, "col1", routes) == ("zone1",)


@pytest.mark.parametrize("raw", ["", "/", "a/../b", "./a"])
def test_a_path_with_no_folder_or_a_dot_segment_is_refused(raw):
    assert fr.normalize_rel_path(raw) is None


def test_a_path_is_normalised_to_slash_separated_segments():
    assert fr.normalize_rel_path(" /Projects//Aurora/ ") == "Projects/Aurora"


def _wire(monkeypatch, connections, handler):
    repo = FakeSourceConnectionsRepo(connections[0])
    monkeypatch.setattr(repo, "list", lambda: connections)
    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: repo)
    monkeypatch.setattr(fr, "resolve_sharepoint_settings", lambda connection: _FakeSettings())
    return _install_graph(monkeypatch, handler)


def _folder_body(item_id: str, name: str, parent: str) -> dict:
    body = {**_item_parent(item_id, name, parent), "folder": {"childCount": 1}}
    body["parentReference"]["driveId"] = DRIVE
    return body


class TestResolveFolder:
    def test_a_stored_root_is_checked_once_and_the_folder_probed_once(self, crawl_env, monkeypatch):
        scopes = [_drive_scope(source_scope_id=f"01S{i}", drive_id=DRIVE, rel_root=f"Room {i}") for i in range(50)]

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/items/01S7"):
                return httpx.Response(200, json=_item_parent("01S7", "Room 7", ""))
            return httpx.Response(200, json=_folder_body("01F", "Deals", "/Room 7"))

        seen = _wire(monkeypatch, [_connection(scopes)], handler)

        resolved = asyncio.run(
            fr.resolve_folder("col1", "Room 7/Deals", read_scope=collection_scope(None), can_access=lambda _c: True)
        )

        assert resolved == ResolvedFolder(
            connection_id="conn1",
            scope_id="01S7",
            drive_id=DRIVE,
            folder_item_id="01F",
            collection_id="col1",
            rel_path="Room 7/Deals",
            destination_collection_ids=("col1",),
        )
        assert len(seen) == 2
        assert "/items/01S7" in seen[0]
        assert "/root:/Room%207/Deals" in seen[1]

    def test_a_new_folder_at_a_moved_roots_old_path_is_not_reached_through_that_scope(self, crawl_env, monkeypatch):
        connection = _connection([_drive_scope(source_scope_id="01S", drive_id=DRIVE, rel_root="Old")])

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/items/01S"):
                return httpx.Response(200, json=_item_parent("01S", "New", ""))
            return httpx.Response(200, json=_folder_body("01X", "Deals", "/Old"))

        seen = _wire(monkeypatch, [connection], handler)

        refused = asyncio.run(
            fr.resolve_folder("col1", "Old/Deals", read_scope=collection_scope(None), can_access=lambda _c: True)
        )

        assert refused == FolderRefusal(RefusalReason.NOT_FOUND)
        assert not any("/root:/" in url for url in seen)

    def test_a_stale_root_is_refreshed_from_graph_and_the_probe_retried(self, crawl_env, monkeypatch):
        connection = _connection([_drive_scope(source_scope_id="01S", drive_id=DRIVE, rel_root="Old")])
        probes: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/items/01S"):
                return httpx.Response(200, json=_item_parent("01S", "New", ""))
            probes.append(request.url.path)
            if "/root:/Old/" in request.url.path:
                return httpx.Response(404, json={})
            return httpx.Response(200, json=_folder_body("01F", "Deals", "/New"))

        _wire(monkeypatch, [connection], handler)

        assert isinstance(
            asyncio.run(
                fr.resolve_folder("col1", "Old/Deals", read_scope=collection_scope(None), can_access=lambda _c: True)
            ),
            FolderRefusal,
        )
        assert connection["config"]["scopes"][0]["rel_root"] == "New"
        resolved = asyncio.run(
            fr.resolve_folder("col1", "New/Deals", read_scope=collection_scope(None), can_access=lambda _c: True)
        )
        assert isinstance(resolved, ResolvedFolder) and resolved.rel_path == "New/Deals"

    def test_a_reader_who_cannot_read_every_destination_is_refused(self, crawl_env, monkeypatch):
        connection = _connection([_drive_scope()])
        _wire(
            monkeypatch, [connection], lambda request: httpx.Response(200, json=_folder_body("01F", "Q1", "/Reports"))
        )
        monkeypatch.setattr(crawler, "_zone_routes_for_scope", _zone_routes({DRIVE: [("Reports/Q1/Board", "zonecol")]}))

        refused = asyncio.run(
            fr.resolve_folder("col1", "Reports/Q1", read_scope=collection_scope(None), can_access=lambda c: c == "col1")
        )

        assert refused == FolderRefusal(RefusalReason.FORBIDDEN)

    def test_an_anonymised_source_is_refused_before_any_graph_call(self, crawl_env, monkeypatch):
        seen = _wire(monkeypatch, [_connection([_drive_scope(anonymize=True)])], lambda request: httpx.Response(500))
        refused = asyncio.run(
            fr.resolve_folder("col1", "Reports", read_scope=collection_scope(None), can_access=lambda _c: True)
        )
        assert refused == FolderRefusal(RefusalReason.ANONYMIZED_SCOPE)
        assert seen == []

    def test_a_file_path_is_not_a_folder(self, crawl_env, monkeypatch):
        _wire(
            monkeypatch,
            [_connection([_drive_scope()])],
            lambda request: httpx.Response(200, json=_item_parent("01X", "a.pdf", "/Reports")),
        )
        refused = asyncio.run(
            fr.resolve_folder("col1", "Reports/a.pdf", read_scope=collection_scope(None), can_access=lambda _c: True)
        )
        assert refused == FolderRefusal(RefusalReason.NOT_FOUND)


def _zone_routes(routes):
    async def _routes(transport, connection, scope):
        return routes

    return _routes


def _payload(**overrides: Any) -> dict:
    payload = {
        "connection_id": "conn1",
        "scope_id": DRIVE,
        "drive_id": DRIVE,
        "folder_item_id": "01AUR",
        "collection_id": "col1",
        "rel_path": "Projects/Aurora",
        "destination_collection_ids": ["col1"],
    }
    payload.update(overrides)
    return payload


def _reindex_handler(items, *, folder_name="Aurora"):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/content"):
            return _content_response()
        if path.endswith("/items/01AUR"):
            return httpx.Response(200, json=_item_parent("01AUR", folder_name, "/Projects"))
        if path.endswith("/delta"):
            return httpx.Response(200, json={"value": items, "@odata.deltaLink": f"{request.url}&t=1"})
        return httpx.Response(404, json={})

    return handler


@pytest.fixture
def reindex_env(crawl_env, monkeypatch):
    saved: list = []
    monkeypatch.setattr(crawler, "save_state", lambda *args, **kwargs: saved.append(args))
    monkeypatch.setattr(crawler, "_maybe_stream_facts_extraction", lambda *args, **kwargs: None)
    monkeypatch.setattr(fr, "resolve_sharepoint_settings", lambda connection: _FakeSettings())
    connection = _connection([_drive_scope()])
    monkeypatch.setattr("src.repositories.source_connections_repo", lambda: FakeSourceConnectionsRepo(connection))
    return {"saved": saved, "connection": connection}


AURORA = "/drives/b!drive1/root:/Projects/Aurora"


class TestRunFolderReindex:
    def test_new_files_are_indexed_and_no_crawl_state_is_written(self, reindex_env, monkeypatch):
        _install_graph(monkeypatch, _reindex_handler([_file_item("new1", parent_path=AURORA)]))

        result = fr.run_folder_reindex(_payload(), read_scope=collection_scope(None), can_access=lambda _c: True)

        assert result["files_indexed"] == 1
        assert FakeIngestor.instances[-1].ingested[0]["path"] == "Projects/Aurora/brief.docx"
        assert reindex_env["saved"] == []

    def test_current_preparation_ctag_skips_ocr_on_folder_reindex(self, reindex_env, monkeypatch):
        reindex_env["connection"]["config"]["scopes"][0].update(
            preparation_profile="docling-cpu", preparation_revision="recipe-revision"
        )
        _seed_documents("col1", {"known": "Projects/Aurora/brief.docx"})

        def matches(collection: str, stable_id: str, ctag: str) -> bool:
            return (collection, stable_id, ctag) == ("col1", "graph:known", "docling:recipe-revision\nunchanged")

        monkeypatch.setattr(crawler, "stored_ctag_matcher", lambda _connection: matches)
        seen = _install_graph(
            monkeypatch, _reindex_handler([_file_item("known", ctag="unchanged", parent_path=AURORA)])
        )

        result = fr.run_folder_reindex(_payload(), read_scope=collection_scope(None), can_access=lambda _c: True)

        assert result["files_unchanged"] == 1
        assert result["files_indexed"] == 0
        assert not any(url.endswith("/content") for url in seen)
        assert reindex_env["saved"] == []

    def test_a_file_deleted_in_the_folder_is_removed_and_nothing_outside_it(self, reindex_env, monkeypatch):
        _seed_documents("col1", {"gone": "Projects/Aurora/old.docx", "outside": "Projects/Borealis/x.docx"})
        _install_graph(monkeypatch, _reindex_handler([_file_item("kept", parent_path=AURORA)]))

        result = fr.run_folder_reindex(_payload(), read_scope=collection_scope(None), can_access=lambda _c: True)

        assert result["files_removed"] == 1
        assert "graph:outside" in FakeIngestor._collection_of
        assert "graph:gone" not in FakeIngestor._collection_of

    def test_a_folder_that_moved_since_the_request_fails_the_job(self, reindex_env, monkeypatch):
        _install_graph(monkeypatch, _reindex_handler([], folder_name="Aurora (old)"))
        with pytest.raises(fr.FolderReindexFailed, match="folder_moved"):
            fr.run_folder_reindex(_payload(), read_scope=collection_scope(None), can_access=lambda _c: True)

    def test_a_folder_whose_destinations_changed_since_the_request_fails_the_job(self, reindex_env, monkeypatch):
        _install_graph(monkeypatch, _reindex_handler([]))
        with pytest.raises(fr.FolderReindexFailed, match="destinations_changed"):
            fr.run_folder_reindex(
                _payload(destination_collection_ids=["col1", "zonecol"]),
                read_scope=collection_scope(None),
                can_access=lambda _c: True,
            )

    def test_a_requester_who_lost_access_meanwhile_fails_the_job(self, reindex_env, monkeypatch):
        _install_graph(monkeypatch, _reindex_handler([]))
        with pytest.raises(fr.FolderReindexFailed, match="access_revoked"):
            fr.run_folder_reindex(_payload(), read_scope=collection_scope(None), can_access=lambda _c: False)

    def test_a_listing_sharepoint_refuses_fails_the_job_instead_of_looking_clean(self, reindex_env, monkeypatch):
        listing = _reindex_handler([])

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/delta"):
                return httpx.Response(403, json={"error": {"code": "accessDenied"}})
            return listing(request)

        _install_graph(monkeypatch, handler)
        with pytest.raises(fr.FolderReindexListingRefused):
            fr.run_folder_reindex(_payload(), read_scope=collection_scope(None), can_access=lambda _c: True)

    def test_a_folder_no_longer_under_its_scopes_root_fails_the_job(self, reindex_env, monkeypatch):
        reindex_env["connection"]["config"]["scopes"] = [
            _drive_scope(source_scope_id="01S", drive_id=DRIVE, rel_root="Projects")
        ]
        listing = _reindex_handler([])

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/items/01S"):
                return httpx.Response(200, json=_item_parent("01S", "Projects", "/Archive"))
            return listing(request)

        _install_graph(monkeypatch, handler)
        with pytest.raises(fr.FolderReindexFailed, match="folder_moved"):
            fr.run_folder_reindex(
                _payload(scope_id="01S"), read_scope=collection_scope(None), can_access=lambda _c: True
            )

    def test_an_anonymised_scope_is_refused(self, reindex_env, monkeypatch):
        reindex_env["connection"]["config"]["scopes"][0]["anonymize"] = True
        with pytest.raises(fr.FolderReindexFailed, match="scope_gone"):
            fr.run_folder_reindex(_payload(), read_scope=collection_scope(None), can_access=lambda _c: True)


HOST = "agnes.sharepoint.com"
LINK = f"https://{HOST}/:f:/s/team/EabcDEF"


def _link_handler(shared: dict | None, *, drive_host: str = HOST):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == f"/v1.0/drives/{DRIVE}":
            return httpx.Response(200, json={"webUrl": f"https://{drive_host}/sites/team/Shared Documents"})
        if path.startswith("/v1.0/shares/"):
            return httpx.Response(200, json=shared) if shared is not None else httpx.Response(403, json={})
        return httpx.Response(404, json={})

    return handler


class TestResolveLink:
    def test_a_link_to_a_brand_new_folder_resolves_by_graph_alone(self, crawl_env, monkeypatch):
        seen = _wire(
            monkeypatch,
            [_connection([_drive_scope()])],
            _link_handler(_folder_body("01NEW", "Fresh", "/Projects")),
        )

        resolved = asyncio.run(
            fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True)
        )

        assert isinstance(resolved, ResolvedFolder)
        assert (resolved.rel_path, resolved.folder_item_id) == ("Projects/Fresh", "01NEW")
        assert any(f"/shares/{fr.share_token(LINK)}/driveItem" in url for url in seen)

    @pytest.mark.parametrize(
        "link",
        [
            "http://agnes.sharepoint.com/:f:/s/team/x",
            "https://user:pw@agnes.sharepoint.com/:f:/s/team/x",
            "https://agnes.sharepoint.com:8443/x",
            "https://agnes.sharepoint.com:bad/x",
            "https://intranet.example.com/sites/team/Shared Documents/Projects",
            "Projects/Aurora",
        ],
    )
    def test_a_value_that_is_not_a_plain_https_link_never_reaches_graph(self, crawl_env, monkeypatch, link):
        seen = _wire(monkeypatch, [_connection([_drive_scope()])], lambda request: httpx.Response(500))
        assert asyncio.run(
            fr.resolve_link("col1", link, read_scope=collection_scope(None), can_access=lambda _c: True)
        ) == FolderRefusal(RefusalReason.NOT_FOUND)
        assert seen == []

    def test_a_link_on_another_host_is_never_sent_to_shares(self, crawl_env, monkeypatch):
        seen = _wire(
            monkeypatch,
            [_connection([_drive_scope()])],
            _link_handler(_folder_body("01NEW", "Fresh", "/Projects"), drive_host="other.sharepoint.com"),
        )
        refused = asyncio.run(
            fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True)
        )
        assert refused == FolderRefusal(RefusalReason.NOT_FOUND)
        assert not any("/shares/" in url for url in seen)

    def test_a_link_to_a_file_is_not_a_folder(self, crawl_env, monkeypatch):
        _wire(monkeypatch, [_connection([_drive_scope()])], _link_handler(_item_parent("01F", "a.pdf", "/Projects")))
        assert isinstance(
            asyncio.run(fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True)),
            FolderRefusal,
        )

    def test_a_link_graph_will_not_resolve_is_refused(self, crawl_env, monkeypatch):
        _wire(monkeypatch, [_connection([_drive_scope()])], _link_handler(None))
        assert asyncio.run(
            fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True)
        ) == FolderRefusal(RefusalReason.NOT_FOUND)

    def test_a_link_to_a_folder_outside_every_scope_of_the_collection_is_refused(self, crawl_env, monkeypatch):
        scope = _drive_scope(source_scope_id="01HR", drive_id=DRIVE, rel_root="HR")
        _wire(monkeypatch, [_connection([scope])], _link_handler(_folder_body("01FIN", "Q1", "/Finance")))
        assert asyncio.run(
            fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True)
        ) == FolderRefusal(RefusalReason.NOT_FOUND)

    def test_a_link_into_a_later_connections_drive_resolves_through_that_connection(self, crawl_env, monkeypatch):
        other_drive = "b!drive2"
        first = _connection([_drive_scope()])
        second = {**_connection([_drive_scope(source_scope_id=other_drive)]), "id": "conn2"}
        shared = {
            **_folder_body("01NEW", "Fresh", "/Projects"),
            "parentReference": {"driveId": other_drive, "path": f"/drives/{other_drive}/root:/Projects"},
        }

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path in (f"/v1.0/drives/{DRIVE}", f"/v1.0/drives/{other_drive}"):
                return httpx.Response(200, json={"webUrl": f"https://{HOST}/sites/team/Shared Documents"})
            if request.url.path.startswith("/v1.0/shares/"):
                return httpx.Response(200, json=shared)
            return httpx.Response(404, json={})

        _wire(monkeypatch, [first, second], handler)

        resolved = asyncio.run(
            fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True)
        )

        assert isinstance(resolved, ResolvedFolder)
        assert (resolved.connection_id, resolved.drive_id, resolved.rel_path) == (
            "conn2",
            other_drive,
            "Projects/Fresh",
        )

    def test_a_link_picks_the_deepest_scope_whichever_connection_is_listed_first(self, crawl_env, monkeypatch):
        outer = _connection([_drive_scope(source_scope_id="01PRJ", drive_id=DRIVE, rel_root="Projects")])
        inner = {
            **_connection([_drive_scope(source_scope_id="01FIN", drive_id=DRIVE, rel_root="Projects/Finance")]),
            "id": "conn2",
        }
        links = _link_handler(_folder_body("01Q1", "Q1", "/Projects/Finance"))
        roots = {"01PRJ": _item_parent("01PRJ", "Projects", ""), "01FIN": _item_parent("01FIN", "Finance", "/Projects")}

        def handler(request: httpx.Request) -> httpx.Response:
            scope_id = request.url.path.rsplit("/", 1)[-1]
            if "/items/" in request.url.path and scope_id in roots:
                return httpx.Response(200, json=roots[scope_id])
            return links(request)

        _wire(monkeypatch, [outer, inner], handler)

        resolved = asyncio.run(
            fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True)
        )

        assert isinstance(resolved, ResolvedFolder)
        assert (resolved.connection_id, resolved.scope_id, resolved.rel_path) == (
            "conn2",
            "01FIN",
            "Projects/Finance/Q1",
        )

    def test_one_failing_connection_does_not_stop_a_later_one_from_resolving_the_link(self, crawl_env, monkeypatch):
        other_drive = "b!drive2"
        first = _connection([_drive_scope()])
        second = {**_connection([_drive_scope(source_scope_id=other_drive)]), "id": "conn2"}
        shared = {
            **_folder_body("01NEW", "Fresh", "/Projects"),
            "parentReference": {"driveId": other_drive, "path": f"/drives/{other_drive}/root:/Projects"},
        }

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == f"/v1.0/drives/{DRIVE}":
                return httpx.Response(400, json={"error": {"code": "invalidRequest"}})
            if request.url.path == f"/v1.0/drives/{other_drive}":
                return httpx.Response(200, json={"webUrl": f"https://{HOST}/sites/team/Shared Documents"})
            if request.url.path.startswith("/v1.0/shares/"):
                return httpx.Response(200, json=shared)
            return httpx.Response(404, json={})

        _wire(monkeypatch, [first, second], handler)

        resolved = asyncio.run(
            fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True)
        )

        assert isinstance(resolved, ResolvedFolder) and resolved.connection_id == "conn2"

    def test_an_outage_on_one_connection_outranks_a_refusal_from_another(self, crawl_env, monkeypatch):
        first = _connection([_drive_scope(source_scope_id="01PRJ", drive_id=DRIVE, rel_root="Projects")])
        second = {**_connection([_drive_scope(source_scope_id="01HR", drive_id=DRIVE, rel_root="HR")]), "id": "conn2"}
        calls = {"drive": 0}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == f"/v1.0/drives/{DRIVE}":
                calls["drive"] += 1
                if calls["drive"] == 1:
                    return httpx.Response(400, json={"error": {"code": "invalidRequest"}})
                return httpx.Response(200, json={"webUrl": f"https://{HOST}/sites/team/Shared Documents"})
            if request.url.path.endswith("/items/01HR"):
                return httpx.Response(200, json=_item_parent("01HR", "HR", ""))
            if request.url.path.startswith("/v1.0/shares/"):
                return httpx.Response(200, json=_folder_body("01NEW", "Fresh", "/Finance"))
            return httpx.Response(404, json={})

        _wire(monkeypatch, [first, second], handler)

        with pytest.raises(graph_client.SharePointGraphError):
            asyncio.run(fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True))

    def test_sharepoint_failing_the_drive_lookup_is_an_outage_not_a_refusal(self, crawl_env, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == f"/v1.0/drives/{DRIVE}":
                return httpx.Response(400, json={"error": {"code": "invalidRequest"}})
            return httpx.Response(404, json={})

        _wire(monkeypatch, [_connection([_drive_scope()])], handler)
        with pytest.raises(graph_client.SharePointGraphError):
            asyncio.run(fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: True))

    def test_a_reader_who_cannot_read_a_destination_is_refused(self, crawl_env, monkeypatch):
        _wire(monkeypatch, [_connection([_drive_scope()])], _link_handler(_folder_body("01NEW", "Fresh", "/Projects")))
        assert asyncio.run(
            fr.resolve_link("col1", LINK, read_scope=collection_scope(None), can_access=lambda _c: False)
        ) == FolderRefusal(RefusalReason.FORBIDDEN)


def test_legacy_folder_results_preserve_collection_counters_and_fail_closed_in_document_mode():
    from src.sharepoint_access.scope import ReadScope

    payload = {"rel_path": "A"}
    legacy = {"files_seen": 9, "files_indexed": 3, "files_unchanged": 4, "files_failed": 1, "files_removed": 1}
    collection = collection_scope(None)
    document = ReadScope({"id": "reader"}, None, True, False, known_readable=frozenset({"col1"}))
    assert collection.folder_result_projection(payload, legacy) == {"path": "A", "counts": legacy}
    assert document.folder_result_projection(payload, legacy) == {
        "counts": {key: 0 for key in legacy},
        "permission_check": "waiting",
    }
