from __future__ import annotations

import asyncio
from typing import Any, ClassVar

import pytest

from connectors.sharepoint import change_scope
from connectors.sharepoint.graph_client import SharePointGraphError

DRIVE = "b!drive-one"
FOLDER = "01FOLDERSCOPE"
CURSOR = "https://graph.microsoft.com/v1.0/drives/b!drive-one/root/delta(token='cursor-1')"
NEXT_CURSOR = "https://graph.microsoft.com/v1.0/drives/b!drive-one/root/delta(token='cursor-2')"


def _connection(scopes: list[dict[str, Any]] | None = None, cursor: str | None = CURSOR) -> dict[str, Any]:
    extraction: dict[str, Any] = {}
    if cursor:
        extraction["webhook_delta_cursors"] = {DRIVE: cursor}
    return {
        "id": "conn-1",
        "config": {
            "scopes": scopes
            if scopes is not None
            else [{"source_scope_id": FOLDER, "drive_id": DRIVE, "collection_id": "c1"}],
            "extraction": extraction,
            "webhook_subscriptions": [
                {"drive_id": DRIVE, "subscription_id": "sub-1", "expires_at": None, "client_state_hash": None}
            ],
        },
    }


def _item(item_id: str, parent_id: str | None = None, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"id": item_id}
    if parent_id is not None:
        item["parentReference"] = {"id": parent_id}
    item.update(extra)
    return item


class _FakeGraph:
    def __init__(self, pages: list[Any]) -> None:
        self.pages = list(pages)
        self.calls: list[str | None] = []

    async def __call__(self, access_token: str, drive_id: str, link: str | None = None) -> dict[str, Any]:
        self.calls.append(link)
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        return page


@pytest.fixture
def graph(monkeypatch):
    async def _token(connection):
        return "tok"

    async def _no_item(access_token, drive_id, item_id):
        raise SharePointGraphError("lookup not expected", status_code=404)

    monkeypatch.setattr(change_scope, "_graph_token", _token)
    monkeypatch.setattr(change_scope.graph_client, "get_drive_item", _no_item)

    def install(*pages: Any) -> _FakeGraph:
        fake = _FakeGraph(list(pages))
        monkeypatch.setattr(change_scope.graph_client, "get_drive_delta_page", fake)
        return fake

    return install


def _assess(connection: dict[str, Any]) -> change_scope.DriveAssessment:
    return asyncio.run(change_scope.assess_drive(connection, DRIVE))


class _FakeItems:
    def __init__(self, bodies: dict[str, Any]) -> None:
        self.bodies = bodies
        self.calls: list[str] = []

    async def __call__(self, access_token: str, drive_id: str, item_id: str) -> dict[str, Any]:
        self.calls.append(item_id)
        body = self.bodies[item_id]
        if isinstance(body, Exception):
            raise body
        return body


@pytest.fixture
def items_graph(monkeypatch):
    def install(bodies: dict[str, Any] | None = None) -> _FakeItems:
        fake = _FakeItems(bodies or {})
        monkeypatch.setattr(change_scope.graph_client, "get_drive_item", fake)
        return fake

    return install


def _classify(items: list[dict[str, Any]], folder_ids: set | None = None) -> str:
    return asyncio.run(change_scope.classify_items("tok", DRIVE, items, folder_ids or {FOLDER}))


ROOT_BODY = {"id": "ROOT", "root": {}}


class TestClassifyItems:
    def test_ancestor_chain_through_the_scope_folder_is_in_scope(self, items_graph):
        fake = items_graph()
        items = [_item("ROOT", root={}), _item(FOLDER, "ROOT"), _item("SUB", FOLDER), _item("FILE", "SUB")]
        assert _classify(items) == change_scope.IN_SCOPE
        assert fake.calls == []

    def test_file_directly_under_the_scope_folder_is_in_scope(self, items_graph):
        items_graph()
        assert _classify([_item("FILE", FOLDER)]) == change_scope.IN_SCOPE

    def test_chain_outside_the_scope_is_out_of_scope(self, items_graph):
        fake = items_graph()
        items = [_item("ROOT", root={}), _item("OTHER", "ROOT"), _item("FILE", "OTHER")]
        assert _classify(items) == change_scope.OUT_OF_SCOPE
        assert fake.calls == []

    def test_a_deeply_nested_file_alone_is_in_scope(self, items_graph):
        fake = items_graph(
            {
                "SUB2": {"id": "SUB2", "parentReference": {"id": "SUB1"}},
                "SUB1": {"id": "SUB1", "parentReference": {"id": FOLDER}},
            }
        )
        assert _classify([_item("FILE", "SUB2")]) == change_scope.IN_SCOPE
        assert fake.calls == ["SUB2", "SUB1"]

    def test_ancestors_listed_in_the_delta_save_lookups(self, items_graph):
        fake = items_graph()
        items = [_item("FILE", "SUB2"), _item("SUB2", "SUB1"), _item("SUB1", FOLDER)]
        assert _classify(items) == change_scope.IN_SCOPE
        assert fake.calls == []

    def test_a_nested_file_outside_the_scope_is_out_of_scope(self, items_graph):
        items_graph(
            {
                "SUB2": {"id": "SUB2", "parentReference": {"id": "SUB1"}},
                "SUB1": {"id": "SUB1", "parentReference": {"id": "ROOT"}},
                "ROOT": ROOT_BODY,
            }
        )
        assert _classify([_item("FILE", "SUB2")]) == change_scope.OUT_OF_SCOPE

    def test_lookups_are_shared_across_items(self, items_graph):
        fake = items_graph(
            {
                "SUB": {"id": "SUB", "parentReference": {"id": "ROOT"}},
                "ROOT": ROOT_BODY,
            }
        )
        assert _classify([_item("A", "SUB"), _item("B", "SUB")]) == change_scope.OUT_OF_SCOPE
        assert fake.calls == ["SUB", "ROOT"]

    def test_the_lookup_cap_makes_it_unknown(self, items_graph, monkeypatch):
        monkeypatch.setattr(change_scope, "MAX_ANCESTOR_LOOKUPS", 1)
        items_graph(
            {
                "SUB2": {"id": "SUB2", "parentReference": {"id": "SUB1"}},
                "SUB1": {"id": "SUB1", "parentReference": {"id": FOLDER}},
            }
        )
        assert _classify([_item("FILE", "SUB2")]) == change_scope.UNKNOWN

    def test_the_depth_cap_makes_it_unknown(self, items_graph, monkeypatch):
        monkeypatch.setattr(change_scope, "MAX_ANCESTOR_DEPTH", 1)
        items_graph(
            {
                "SUB2": {"id": "SUB2", "parentReference": {"id": "SUB1"}},
                "SUB1": {"id": "SUB1", "parentReference": {"id": "ROOT"}},
                "ROOT": ROOT_BODY,
            }
        )
        assert _classify([_item("FILE", "SUB2")]) == change_scope.UNKNOWN

    def test_a_failed_lookup_makes_it_unknown(self, items_graph):
        items_graph({"SUB": SharePointGraphError("gone", status_code=404)})
        assert _classify([_item("FILE", "SUB")]) == change_scope.UNKNOWN

    def test_an_item_without_a_parent_is_unknown(self, items_graph):
        items_graph()
        assert _classify([_item("FILE")]) == change_scope.UNKNOWN

    def test_a_deletion_under_an_out_of_scope_folder_is_out_of_scope(self, items_graph):
        items_graph({"SOMEWHERE": {"id": "SOMEWHERE", "parentReference": {"id": "ROOT"}}, "ROOT": ROOT_BODY})
        items = [_item("GONE", "SOMEWHERE", deleted={"state": "deleted"})]
        assert _classify(items) == change_scope.OUT_OF_SCOPE

    def test_a_deletion_whose_parent_is_gone_is_unknown(self, items_graph):
        items_graph({"SOMEWHERE": SharePointGraphError("gone", status_code=404)})
        items = [_item("GONE", "SOMEWHERE", deleted={"state": "deleted"})]
        assert _classify(items) == change_scope.UNKNOWN

    def test_a_deletion_directly_under_the_scope_folder_is_in_scope(self, items_graph):
        items_graph()
        assert _classify([_item("GONE", FOLDER, deleted={"state": "deleted"})]) == change_scope.IN_SCOPE

    def test_in_scope_wins_over_unknown(self, items_graph):
        items_graph({"SOMEWHERE": SharePointGraphError("gone", status_code=404)})
        items = [_item("GONE", "SOMEWHERE", deleted={}), _item(FOLDER, "ROOT")]
        assert _classify(items) == change_scope.IN_SCOPE

    def test_no_items_is_unknown(self, items_graph):
        items_graph()
        assert _classify([]) == change_scope.UNKNOWN


class TestNotificationDriveId:
    def test_resolved_from_the_recorded_subscription(self):
        notification = {"subscriptionId": "sub-1", "resource": "drives/other/root"}
        assert change_scope.notification_drive_id(_connection(), notification) == DRIVE

    def test_an_unrecorded_subscription_resolves_to_nothing_whatever_the_resource_says(self):
        notification = {"subscriptionId": "nope", "resource": f"drives/{DRIVE}/root"}
        assert change_scope.notification_drive_id(_connection(), notification) is None
        assert change_scope.notification_drive_id(_connection(), {"resource": f"drives/{DRIVE}/root"}) is None

    def test_malformed_fields_resolve_to_nothing(self):
        for subscription_id in (None, 7, ["sub-1"], {"a": 1}):
            assert change_scope.notification_drive_id(_connection(), {"subscriptionId": subscription_id}) is None


class TestAssessDrive:
    def test_whole_drive_scope_never_asks_graph(self, graph):
        fake = graph()
        scopes = [{"source_scope_id": DRIVE, "collection_id": "c1"}]
        result = _assess(_connection(scopes))
        assert result.verdict == change_scope.IN_SCOPE
        assert fake.calls == []

    def test_site_scope_cannot_be_ruled_out(self, graph):
        fake = graph()
        scopes = [{"source_scope_id": "host,guid,guid", "collection_id": "c1"}]
        result = _assess(_connection(scopes))
        assert result.verdict == change_scope.UNKNOWN
        assert fake.calls == []

    def test_drive_without_any_scope_is_out_of_scope(self, graph):
        fake = graph()
        scopes = [{"source_scope_id": FOLDER, "drive_id": "b!another", "collection_id": "c1"}]
        result = _assess(_connection(scopes))
        assert result.verdict == change_scope.OUT_OF_SCOPE
        assert fake.calls == []

    def test_first_notification_seeds_the_cursor_and_stays_unknown(self, graph):
        fake = graph({"value": [], "@odata.deltaLink": NEXT_CURSOR})
        result = _assess(_connection(cursor=None))
        assert result.verdict == change_scope.UNKNOWN
        assert result.cursor == NEXT_CURSOR
        assert fake.calls == [None]

    def test_out_of_scope_edit_advances_the_cursor(self, graph):
        fake = graph({"value": [_item("ROOT", root={}), _item("OTHER", "ROOT")], "@odata.deltaLink": NEXT_CURSOR})
        result = _assess(_connection())
        assert result.verdict == change_scope.OUT_OF_SCOPE
        assert result.cursor == NEXT_CURSOR
        assert fake.calls == [CURSOR]

    def test_in_scope_edit_on_a_later_page(self, graph):
        fake = graph(
            {"value": [_item("OTHER", "ROOT")], "@odata.nextLink": "https://graph.microsoft.com/v1.0/next"},
            {"value": [_item(FOLDER, "ROOT")], "@odata.deltaLink": NEXT_CURSOR},
        )
        result = _assess(_connection())
        assert result.verdict == change_scope.IN_SCOPE
        assert result.cursor == NEXT_CURSOR
        assert fake.calls == [CURSOR, "https://graph.microsoft.com/v1.0/next"]

    def test_empty_delta_after_a_notification_is_unknown(self, graph):
        graph({"value": [], "@odata.deltaLink": NEXT_CURSOR})
        result = _assess(_connection())
        assert result.verdict == change_scope.UNKNOWN
        assert result.cursor == NEXT_CURSOR

    def test_graph_failure_is_unknown_and_keeps_the_cursor(self, graph):
        graph(SharePointGraphError("boom", status_code=500))
        result = _assess(_connection())
        assert result.verdict == change_scope.UNKNOWN
        assert result.cursor is None

    def test_expired_cursor_reseeds_and_stays_unknown(self, graph):
        fake = graph(
            SharePointGraphError("gone", status_code=410),
            {"value": [], "@odata.deltaLink": NEXT_CURSOR},
        )
        result = _assess(_connection())
        assert result.verdict == change_scope.UNKNOWN
        assert result.cursor == NEXT_CURSOR
        assert fake.calls == [CURSOR, None]

    def test_unbounded_paging_is_cut_off_and_reseeded(self, graph, monkeypatch):
        monkeypatch.setattr(change_scope, "MAX_DELTA_PAGES", 2)
        page = {"value": [_item("OTHER", "ROOT")], "@odata.nextLink": "https://graph.microsoft.com/v1.0/next"}
        fake = graph(page, page, page, {"value": [], "@odata.deltaLink": NEXT_CURSOR})
        result = _assess(_connection())
        assert result.verdict == change_scope.UNKNOWN
        assert result.cursor == NEXT_CURSOR
        assert fake.calls[-1] is None

    def test_a_seed_that_needs_two_pages_yields_the_delta_link(self, graph):
        fake = graph(
            {"value": [], "@odata.nextLink": "https://graph.microsoft.com/v1.0/seed-2"},
            {"value": [], "@odata.deltaLink": NEXT_CURSOR},
        )
        result = _assess(_connection(cursor=None))
        assert result.verdict == change_scope.UNKNOWN
        assert result.cursor == NEXT_CURSOR
        assert fake.calls == [None, "https://graph.microsoft.com/v1.0/seed-2"]

    def test_a_seed_that_never_ends_yields_no_cursor(self, graph, monkeypatch):
        monkeypatch.setattr(change_scope, "MAX_DELTA_PAGES", 1)
        page = {"value": [], "@odata.nextLink": "https://graph.microsoft.com/v1.0/seed-2"}
        graph(page, page, page)
        result = _assess(_connection(cursor=None))
        assert result.verdict == change_scope.UNKNOWN
        assert result.cursor is None

    def test_a_seed_with_a_refused_next_link_yields_no_cursor(self, graph):
        graph(
            {"value": [], "@odata.nextLink": "https://evil.example.com/v1.0/seed-2"},
            SharePointGraphError("delta link does not point at Microsoft Graph"),
        )
        result = _assess(_connection(cursor=None))
        assert result.cursor is None

    def test_a_delta_link_off_graph_is_refused_by_the_transport(self):
        from connectors.sharepoint import graph_client

        with pytest.raises(SharePointGraphError):
            asyncio.run(graph_client.get_drive_delta_page("tok", DRIVE, "https://evil.example.com/v1.0/x"))

    def test_a_nested_change_alone_is_in_scope_through_ancestor_lookups(self, graph, monkeypatch):
        fake = graph({"value": [_item("FILE", "SUB")], "@odata.deltaLink": NEXT_CURSOR})
        items = _FakeItems({"SUB": {"id": "SUB", "parentReference": {"id": FOLDER}}})
        monkeypatch.setattr(change_scope.graph_client, "get_drive_item", items)
        result = _assess(_connection())
        assert result.verdict == change_scope.IN_SCOPE
        assert result.cursor == NEXT_CURSOR
        assert items.calls == ["SUB"]
        assert fake.calls == [CURSOR]

    def test_a_non_graph_cursor_is_never_followed(self, graph):
        fake = graph({"value": [], "@odata.deltaLink": NEXT_CURSOR})
        result = _assess(_connection(cursor="https://evil.example.com/v1.0/drives/x/root/delta"))
        assert result.verdict == change_scope.UNKNOWN
        assert fake.calls == [None]


class TestCursorHelpers:
    def test_cursors_are_read_from_the_extraction_block(self):
        assert change_scope.stored_cursors(_connection()) == {DRIVE: CURSOR}
        assert change_scope.stored_cursors({"config": {"extraction": {"webhook_delta_cursors": "junk"}}}) == {}
        assert change_scope.stored_cursors({"config": None}) == {}


class TestAncestryResolver:
    DRIVE_ROOT: ClassVar[str] = "ROOT"
    PARENTS: ClassVar[dict[str, str]] = {"SUB": FOLDER, "FILE": "SUB", "OTHER": "ROOT", "DEEP": "OTHER", FOLDER: "ROOT"}

    @staticmethod
    def _http(handler):
        import httpx

        from connectors.sharepoint.access.http import AccessHttp
        from connectors.sharepoint.settings import SharePointSettings

        settings = SharePointSettings(tenant_id="t", client_id="c", private_key="pem", credential_source="vault")
        return AccessHttp(settings, transport=httpx.MockTransport(handler))

    @pytest.fixture(autouse=True)
    def _token(self, monkeypatch):
        async def token(*_a, **_k):
            return "tok"

        monkeypatch.setattr(change_scope.graph_client, "get_app_token", token)

    @pytest.mark.parametrize(
        ("item", "expected"),
        [(FOLDER, True), ("SUB", True), ("FILE", True), ("OTHER", False), ("DEEP", False), ("MISSING", None)],
    )
    def test_pure_core_matches_the_change_scope_walker(self, item, expected):
        from connectors.sharepoint.access import ancestry

        assert ancestry.in_scope(item, self.PARENTS, {FOLDER}, self.DRIVE_ROOT) is expected
        assert ancestry.left_the_scope(item, self.PARENTS, {FOLDER}, self.DRIVE_ROOT) is (expected is False)

    def test_folder_map_answers_without_a_graph_call(self):
        from connectors.sharepoint.access import ancestry

        calls: list[str] = []

        def handler(request):
            calls.append(str(request.url))
            raise AssertionError("no Graph call expected")

        async def go():
            async with self._http(handler) as http:
                source = ancestry.ParentSource(http, DRIVE, {"SUB": FOLDER, "DEEP": "SUB"})
                return (
                    await source.in_scope("DEEP", {FOLDER}, whole_drive=False),
                    await source.nearest_acl_root("DEEP", {"SUB"}),
                )

        assert asyncio.run(go()) == (True, "SUB")
        assert calls == []

    def test_lookups_resolve_gone_moved_out_and_unknown_items(self):
        import httpx

        from connectors.sharepoint.access import ancestry

        bodies = {
            "ROOTISH": {"id": "ROOTISH", "root": {}, "parentReference": {"driveId": DRIVE}},
            "TOP": {"id": "TOP", "parentReference": {"driveId": DRIVE, "id": "ROOTISH"}},
            "LEAF": {"id": "LEAF", "parentReference": {"driveId": DRIVE, "id": "TOP"}},
            "INSIDE": {"id": "INSIDE", "parentReference": {"driveId": DRIVE, "id": FOLDER}},
            "MOVED": {"id": "MOVED", "parentReference": {"driveId": "other-drive", "id": "X"}},
        }

        def handler(request):
            item = request.url.path.rsplit("/", 1)[-1]
            if item in bodies:
                return httpx.Response(200, json=bodies[item])
            return httpx.Response(404 if item == "GONE" else 403, json={})

        async def go():
            async with self._http(handler) as http:
                source = ancestry.ParentSource(http, DRIVE, {FOLDER: "ROOTISH"})
                return [
                    await source.left_the_scope("LEAF", {FOLDER}, whole_drive=False),
                    await source.left_the_scope("INSIDE", {FOLDER}, whole_drive=False),
                    await source.left_the_scope("GONE", {FOLDER}, whole_drive=False),
                    await source.left_the_scope("MOVED", {FOLDER}, whole_drive=True),
                    await source.left_the_scope("DENIED", {FOLDER}, whole_drive=False),
                    await source.left_the_scope("LEAF", {FOLDER}, whole_drive=True),
                ]

        assert asyncio.run(go()) == [True, False, True, True, False, False]

    def test_lookup_budget_fails_safe(self):
        import httpx

        from connectors.sharepoint.access import ancestry

        def handler(request):
            item = request.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"id": item, "parentReference": {"driveId": DRIVE, "id": item + "x"}})

        async def go():
            async with self._http(handler) as http:
                source = ancestry.ParentSource(http, DRIVE, {}, max_lookups=3)
                return (
                    await source.in_scope("A", {FOLDER}, whole_drive=False),
                    await source.left_the_scope("A", {FOLDER}, whole_drive=False),
                )

        assert asyncio.run(go()) == (None, False)
