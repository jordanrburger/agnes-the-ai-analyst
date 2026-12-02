from __future__ import annotations

import hashlib
from collections import Counter
from io import BytesIO

import httpx
import pytest
from openpyxl import Workbook

from connectors.sharepoint import delegated_document_source as source
from src.ingest.document_preparation import preparation_with_table_evidence, prepare_document
from src.ingest.workbook_evidence import WorkbookEvidence

_GRAPH = "https://graph.microsoft.com/v1.0"
_SITE = "example.sharepoint.com"
_DRIVE = "b!fixture-library"
_TENANT = "00000000-0000-0000-0000-000000000001"
_READER = "00000000-0000-0000-0000-000000000002"
_OTHER_READER = "00000000-0000-0000-0000-000000000003"
_BOOK_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _file_bytes() -> bytes:
    book = Workbook()
    sheet = book.active
    assert sheet is not None
    sheet.title = "Records"
    sheet.append(["ID", "Amount"])
    sheet.append(["00047", 12.50])
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


class Graph:
    def __init__(self) -> None:
        self.reader = _READER
        self.payload = _file_bytes()
        self.items = {
            item_id: self._item(item_id, name, parent_id)
            for item_id, name, parent_id in (
                ("root", "Library", None),
                ("scope", "Reports", "root"),
                ("nested", "Quarterly", "scope"),
                ("record", "Budget.xlsx", "nested"),
            )
        }
        self.scope_listings = 0
        self.root_visible = True
        self.next_page = f"{_GRAPH}/drives/{_DRIVE}/items/scope/children?$skiptoken=fixture"
        self.redirect_host = "fixture.files.1drv.com"
        self.download_allowed = True
        self.requests: Counter[tuple[str, str]] = Counter()

    def _item(self, item_id: str, name: str, parent_id: str | None) -> dict:
        item: dict = {
            "id": item_id,
            "name": name,
            "eTag": f'"{{{item_id}}},3"',
            "lastModifiedDateTime": "2026-11-01T10:00:00Z",
            "webUrl": f"https://{_SITE}/sites/reports/documents/{name}",
            "sharepointIds": {"tenantId": _TENANT, "siteUrl": f"https://{_SITE}/sites/reports"},
        }
        item.update({"parentReference": {"driveId": _DRIVE, "id": parent_id}} if parent_id else {"root": {}})
        item.update(
            {"file": {"mimeType": _BOOK_TYPE}, "size": len(self.payload)} if name.endswith(".xlsx") else {"folder": {}}
        )
        return item

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.route), headers={"Authorization": "Bearer local-reader"})

    def content_transport(self) -> httpx.BaseTransport:
        return httpx.MockTransport(self.route)

    def route(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        self.requests[host, path] += 1
        if host == "fixture.files.1drv.com":
            assert "authorization" not in request.headers
            if request.headers.get("Range"):
                assert request.headers["Range"] == "bytes=0-0"
                return httpx.Response(206, headers={"Content-Range": f"bytes 0-0/{len(self.payload)}"}, content=b"P")
            return httpx.Response(200, content=self.payload)
        assert host == "graph.microsoft.com" and request.headers["Authorization"] == "Bearer local-reader"
        if path == "/v1.0/me":
            return httpx.Response(200, json={"id": self.reader})
        prefix = f"/v1.0/drives/{_DRIVE}/items/"
        assert path.startswith(prefix)
        item_id, _, action = path.removeprefix(prefix).partition("/")
        if action == "content":
            if not self.download_allowed:
                return httpx.Response(403)
            return httpx.Response(302, headers={"Location": f"https://{self.redirect_host}/fixture?signature=download"})
        if action == "children":
            if item_id == "root":
                rows = [self.items["scope"]] if self.root_visible else []
            elif item_id == "scope" and not request.url.params.get("$skiptoken"):
                self.scope_listings += 1
                return httpx.Response(200, json={"value": [], "@odata.nextLink": self.next_page})
            elif item_id == "scope":
                rows = [self.items["nested"]]
            else:
                assert item_id == "nested"
                rows = [item for item in self.items.values() if item.get("file")]
            return httpx.Response(200, json={"value": rows})
        return httpx.Response(200, json=self.items[item_id])


def _source(
    client: httpx.Client, known_files: dict[str, str] | None = None, **limits
) -> source.DelegatedSharePointSource:
    return source.DelegatedSharePointSource(
        client,
        connection_id="fixture",
        tenant_id=_TENANT,
        site_host=_SITE,
        drive_id=_DRIVE,
        folder_id="scope",
        reader_object_id=_READER,
        known_files=known_files or {},
        prepare=preparation_with_table_evidence(prepare_document),
        **limits,
    )


def test_delegated_walk_downloads_and_revalidates_every_discovered_revision(monkeypatch):
    graph = Graph()
    monkeypatch.setattr(source, "_download_transport", graph.content_transport)
    with graph.client() as client:
        connector = _source(client)
        (change,) = connector.changes(None)
        document = connector.download(change.stable_id)
        cursor, inventory = connector.completed_checkpoint()
        assert cursor is None and inventory == {change.stable_id: change.fingerprint}
        assert graph.scope_listings == 2
        assert graph.requests["fixture.files.1drv.com", "/fixture"] == 2
        assert document.source_sha256 == hashlib.sha256(graph.payload).hexdigest()
        assert document.path == "Reports/Quarterly/Budget.xlsx"
        assert document.source_url == f"https://{_SITE}/sites/reports/documents/Budget.xlsx"
        assert isinstance(document.table_evidence, WorkbookEvidence)
        assert document.table_evidence.sheets[0].rows[0].cells[0].value == "00047"

        cached = _source(client, dict(inventory))
        assert list(cached.changes(None)) == []
        assert cached.completed_checkpoint() == (None, inventory)
        assert graph.requests["fixture.files.1drv.com", "/fixture"] == 3

        del graph.items["record"]
        removed = _source(client, dict(inventory))
        (tombstone,) = removed.changes(None)
        assert tombstone.stable_id == change.stable_id and tombstone.deleted
        assert removed.completed_checkpoint() == (None, {})


@pytest.mark.parametrize("condition", ["different_reader", "link_only", "foreign_page", "wrong_route", "remote_item"])
def test_delegated_walk_refuses_unverified_reader_or_hierarchy(condition):
    graph = Graph()
    if condition == "different_reader":
        graph.reader = _OTHER_READER
    elif condition == "link_only":
        graph.root_visible = False
    elif condition == "foreign_page":
        graph.next_page = "https://elsewhere.example/v1.0/me?$skiptoken=fixture"
    elif condition == "wrong_route":
        graph.next_page = f"{_GRAPH}/drives/{_DRIVE}/items/root/children?$skiptoken=fixture"
    else:
        graph.items["record"]["remoteItem"] = {"id": "external"}
    with graph.client() as client:
        connector = _source(client)
        with pytest.raises(source.DelegatedSharePointError):
            list(connector.changes(None))
        with pytest.raises(source.DelegatedSharePointError, match="has not completed"):
            connector.completed_checkpoint()
    assert not any(path.endswith("/content") for _, path in graph.requests)


@pytest.mark.parametrize("change_during_run", ["revocation", "new_file"])
def test_delegated_checkpoint_rechecks_inventory_and_permissions_after_preparation(monkeypatch, change_during_run):
    graph = Graph()
    monkeypatch.setattr(source, "_download_transport", graph.content_transport)
    with graph.client() as client:
        connector = _source(client)
        (change,) = connector.changes(None)
        connector.download(change.stable_id)
        if change_during_run == "revocation":
            graph.download_allowed = False
            expected = "content is unavailable"
        else:
            graph.items["added"] = graph._item("added", "Additional.xlsx", "nested")
            expected = "inventory changed during preparation"
        with pytest.raises(source.DelegatedSharePointError, match=expected):
            connector.completed_checkpoint()


@pytest.mark.parametrize("limits", [{"maximum_file_bytes": 1}, {"unsupported_extensions": frozenset({"xlsx"})}])
def test_delegated_source_refuses_content_excluded_by_the_original_scope_limits(limits):
    graph = Graph()
    with graph.client() as client:
        connector = _source(client, **limits)
        with pytest.raises(source.DelegatedSharePointError, match="file the pilot cannot prepare"):
            list(connector.changes(None))
    assert not any(path.endswith("/content") for _, path in graph.requests)
