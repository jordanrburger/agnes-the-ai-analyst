from io import BytesIO
from types import SimpleNamespace

import httpx
import openpyxl
import pytest

from connectors.google_drive.document_source import DriveSyncError, GoogleDriveSource
from src.ingest.document_preparation import preparation_with_table_evidence, prepare_document
from src.ingest.source_sync import sync_documents


FOLDER = "application/vnd.google-apps.folder"
GOOGLE_DOC = "application/vnd.google-apps.document"
GOOGLE_SHEET = "application/vnd.google-apps.spreadsheet"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def item(item_id, name, mime, *, parents=(), version="1"):
    return {
        "id": item_id,
        "name": name,
        "mimeType": mime,
        "parents": list(parents),
        "version": version,
        "modifiedTime": "2026-11-24T11:30:00Z",
        "capabilities": {"canDownload": True, "canListChildren": mime == FOLDER},
    }


class DriveFixture:
    def __init__(self):
        self.root = item("source-root", "Source", FOLDER)
        self.child = item("doc", "Sample", GOOGLE_DOC, parents=("source-root",))
        self.refused = item("refused", "Restricted", GOOGLE_DOC, parents=("source-root",))
        self.requests = []
        self.incomplete_inventory = False
        self.root_status = 200
        self.export_status = 200
        self.xlsx = None
        self.reader = "alice"
        self.root_listed = True

    def __call__(self, request):
        assert request.url.host == "www.googleapis.com"
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/about"):
            return httpx.Response(200, json={"user": {"permissionId": self.reader}})
        if path.endswith("/files") and request.url.params["q"].startswith("mimeType"):
            return httpx.Response(200, json={"files": [self.root] if self.root_listed else []})
        if path.endswith("changes/startPageToken"):
            return httpx.Response(200, json={"startPageToken": "first"})
        if path.endswith("/changes"):
            if request.url.params["pageToken"] == "first":
                return httpx.Response(200, json={"changes": [], "nextPageToken": "page-2"})
            assert request.url.params["pageToken"] == "page-2"
            return httpx.Response(200, json={"changes": [], "newStartPageToken": "last"})
        if path.endswith("/files"):
            assert request.url.params["q"] == "'source-root' in parents and trashed = false"
            if self.incomplete_inventory:
                return httpx.Response(200, json={"files": [], "incompleteSearch": True})
            children = [self.refused] if self.child is None else [self.child, self.refused]
            if "pageToken" not in request.url.params:
                return httpx.Response(200, json={"files": [children[0]], "nextPageToken": "files-2"})
            return httpx.Response(200, json={"files": children[1:]})
        if path.endswith("/doc/export"):
            if self.child["mimeType"] == GOOGLE_SHEET:
                assert request.url.params["mimeType"] == XLSX
                return httpx.Response(self.export_status, content=self.xlsx)
            assert request.url.params["mimeType"] == "text/markdown"
            return httpx.Response(self.export_status, content=b"# Text\n\nSample")
        if path.endswith("/doc") and request.url.params.get("alt") == "media":
            assert self.child["mimeType"] == XLSX
            return httpx.Response(self.export_status, content=self.xlsx)
        if path.endswith("/source-root") and self.root_status != 200:
            return httpx.Response(self.root_status)
        metadata = {"source-root": self.root, "doc": self.child}
        return httpx.Response(200, json=metadata[path.rsplit("/", 1)[-1]])


class RecordingSink:
    def __init__(self):
        self.saved = []
        self.deleted = []

    def ingest(self, collection_id, document):
        self.saved.append(document)
        return SimpleNamespace(outcome="added")

    def delete(self, collection_id, stable_id):
        self.deleted.append(stable_id)
        return True


def make_source(client, *, known=None, admit=None, reader="alice"):
    return GoogleDriveSource(
        client,
        connection_id="fixture",
        reader_permission_id=reader,
        root_id="source-root",
        admit=admit or (lambda file: file.id != "refused"),
        known_files=known or {},
        prepare=preparation_with_table_evidence(prepare_document),
    )


def test_drive_indexes_native_document_and_reconciles_scoped_removal():
    drive = DriveFixture()
    sink = RecordingSink()
    with httpx.Client(transport=httpx.MockTransport(drive)) as client:
        source = make_source(client)
        result = sync_documents(source, "demo", sink=sink)
        assert result.added == 1 and not result.failed
        assert source.next_cursor == "first"
        assert source.next_manifest and len(source.next_manifest) == 1
        doc = sink.saved[0]
        assert doc.stable_id == "google-drive:fixture:alice:doc"
        assert doc.markdown == "# Text\n\nSample"
        assert doc.path == "Source/Sample [doc]"
        assert any(request.url.path.endswith("/changes/startPageToken") for request in drive.requests)
        assert all("/refused" not in request.url.path for request in drive.requests)

        drive.child = None
        current = make_source(client, known=source.next_manifest)
        result = sync_documents(current, "demo", source.next_cursor, sink=sink)
        assert result.deleted == 1
        assert sink.deleted == [doc.stable_id]
        assert current.next_cursor == "last"
        assert current.completed_checkpoint() == ("last", {})


@pytest.mark.parametrize("mime", [GOOGLE_SHEET, XLSX])
def test_drive_preserves_exact_evidence_only_for_original_xlsx(mime):
    drive = DriveFixture()
    name = "Invoices" if mime == GOOGLE_SHEET else "Invoices.xlsx"
    drive.child = item("doc", name, mime, parents=("source-root",))
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Invoices"
    sheet.append(["Invoice", "Amount"])
    sheet.append(["INV-1", 12])
    buffer = BytesIO()
    workbook.save(buffer)
    drive.xlsx = buffer.getvalue()
    sink = RecordingSink()
    with httpx.Client(transport=httpx.MockTransport(drive)) as client:
        assert sync_documents(make_source(client), "demo", sink=sink).added == 1
    [document] = sink.saved
    assert "INV-1" in document.markdown
    assert (document.table_evidence is not None) is (mime == XLSX)


def test_drive_does_not_turn_an_incomplete_inventory_into_deletions():
    drive = DriveFixture()
    drive.incomplete_inventory = True
    sink = RecordingSink()
    with httpx.Client(transport=httpx.MockTransport(drive)) as client:
        source = make_source(client, known={"google-drive:fixture:alice:doc": "old"})
        with pytest.raises(DriveSyncError, match="complete the scoped inventory"):
            sync_documents(source, "demo", "first", sink=sink)
        with pytest.raises(DriveSyncError, match="inventory has not completed"):
            source.completed_checkpoint()
        assert not sink.deleted


def test_drive_rechecks_access_to_document_and_ancestors_after_conversion():
    drive = DriveFixture()
    scope_reads = 0

    def admit(file):
        nonlocal scope_reads
        if file.id == "source-root":
            scope_reads += 1
        return file.id != "refused" and scope_reads < 3

    sink = RecordingSink()
    with httpx.Client(transport=httpx.MockTransport(drive)) as client:
        source = make_source(client, admit=admit)
        result = sync_documents(source, "demo", sink=sink)
        assert "revision or access changed" in result.failed["google-drive:fixture:alice:doc"]
        assert not sink.saved
        assert result.cursor is None


def test_unavailable_root_removes_imports_only_on_confirmed_not_found():
    drive = DriveFixture()
    known = {"google-drive:fixture:alice:doc": "v1"}
    with httpx.Client(transport=httpx.MockTransport(drive)) as client:
        drive.root_status = 503
        with pytest.raises(DriveSyncError, match="503"):
            list(make_source(client, known=known).changes("first"))

        drive.root_status = 404
        source = make_source(client, known=known)
        [change] = list(source.changes("first"))
        assert change.stable_id == "google-drive:fixture:alice:doc"
        assert change.deleted
        assert source.completed_checkpoint() == (None, {})


def test_two_drive_readers_reconcile_their_own_projection_and_reject_foreign_inventory():
    alice = DriveFixture()
    bob = DriveFixture()
    bob.reader = "bob"
    sink = RecordingSink()
    with (
        httpx.Client(transport=httpx.MockTransport(alice)) as alice_client,
        httpx.Client(transport=httpx.MockTransport(bob)) as bob_client,
    ):
        first = make_source(alice_client)
        other = make_source(bob_client, reader="bob")
        for source in (first, other):
            assert sync_documents(source, "demo", sink=sink).added == 1
        left, right = sink.saved
        assert left.stable_id != right.stable_id
        assert first.origin_id(left.stable_id) == other.origin_id(right.stable_id) == "google-drive:doc"
        with pytest.raises(ValueError, match="different connection or reader"):
            make_source(bob_client, reader="bob", known=first.next_manifest)
        with pytest.raises(DriveSyncError, match="different reader"):
            list(make_source(bob_client).changes(None))

        bob.root_listed = False
        revoked = make_source(bob_client, reader="bob", known=other.next_manifest)
        assert sync_documents(revoked, "demo", "first", sink=sink).deleted == 1
        assert sink.deleted == [right.stable_id]
        replay = make_source(alice_client, known=first.next_manifest)
        assert list(replay.changes("first")) == []
        assert replay.completed_checkpoint()[1] == first.next_manifest
        replay.validate_cached(left.stable_id)
        alice.export_status = 403
        with pytest.raises(DriveSyncError, match="HTTP 403"):
            replay.validate_cached(left.stable_id)
