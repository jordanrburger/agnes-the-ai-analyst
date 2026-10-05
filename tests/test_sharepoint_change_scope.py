from __future__ import annotations

import asyncio
from typing import Any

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

    monkeypatch.setattr(change_scope, "_graph_token", _token)

    def install(*pages: Any) -> _FakeGraph:
        fake = _FakeGraph(list(pages))
        monkeypatch.setattr(change_scope.graph_client, "get_drive_delta_page", fake)
        return fake

    return install


def _assess(connection: dict[str, Any]) -> change_scope.DriveAssessment:
    return asyncio.run(change_scope.assess_drive(connection, DRIVE))


class TestItemsTouchFolders:
    def test_ancestor_chain_through_the_scope_folder_is_in_scope(self):
        items = [_item("ROOT", root={}), _item(FOLDER, "ROOT"), _item("SUB", FOLDER), _item("FILE", "SUB")]
        assert change_scope.items_touch_folders(items, {FOLDER}) == change_scope.IN_SCOPE

    def test_file_directly_under_the_scope_folder_is_in_scope(self):
        assert change_scope.items_touch_folders([_item("FILE", FOLDER)], {FOLDER}) == change_scope.IN_SCOPE

    def test_chain_outside_the_scope_is_out_of_scope(self):
        items = [_item("ROOT", root={}), _item("OTHER", "ROOT"), _item("FILE", "OTHER")]
        assert change_scope.items_touch_folders(items, {FOLDER}) == change_scope.OUT_OF_SCOPE

    def test_a_deletion_cannot_be_attributed_and_stays_unknown(self):
        items = [_item("GONE", "SOMEWHERE", deleted={"state": "deleted"})]
        assert change_scope.items_touch_folders(items, {FOLDER}) == change_scope.UNKNOWN

    def test_a_deletion_directly_under_the_scope_folder_is_in_scope(self):
        items = [_item("GONE", FOLDER, deleted={"state": "deleted"})]
        assert change_scope.items_touch_folders(items, {FOLDER}) == change_scope.IN_SCOPE

    def test_in_scope_wins_over_unknown(self):
        items = [_item("GONE", "SOMEWHERE", deleted={}), _item(FOLDER, "ROOT")]
        assert change_scope.items_touch_folders(items, {FOLDER}) == change_scope.IN_SCOPE

    def test_no_items_is_unknown(self):
        assert change_scope.items_touch_folders([], {FOLDER}) == change_scope.UNKNOWN


class TestNotificationDriveId:
    def test_resolved_from_the_recorded_subscription(self):
        notification = {"subscriptionId": "sub-1", "resource": "drives/other/root"}
        assert change_scope.notification_drive_id(_connection(), notification) == DRIVE

    def test_falls_back_to_the_resource_path(self):
        assert change_scope.notification_drive_id(_connection(), {"resource": "drives/b!abc/root"}) == "b!abc"
        assert change_scope.notification_drive_id(_connection(), {"resource": "/drives/b!abc/root"}) == "b!abc"

    def test_unknown_subscription_and_hostile_resource_resolve_to_nothing(self):
        for resource in ("drives/../../etc/root", "sites/x/lists/y", "drives/a/b/root", "", None, 7):
            assert change_scope.notification_drive_id(_connection(), {"resource": resource}) is None
        assert change_scope.notification_drive_id(_connection(), {"subscriptionId": "nope"}) is None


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
