from __future__ import annotations

import hashlib
import json
import re
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO

import httpx

from src.corpus_allowlist import MAX_UPLOAD_BYTES, TIER1_EXTENSIONS
from src.ingest.document_preparation import DocumentPreparer, prepare_document
from src.ingest.markdown_sections import SECTION_VERSION
from src.ingest.source_sync import IncomingDocument, SourceChange, UnindexableDocument

_API = "https://www.googleapis.com/drive/v3"
_FOLDER = "application/vnd.google-apps.folder"
_WORKSPACE = "application/vnd.google-apps."
_NATIVE = {
    f"{_WORKSPACE}document": ("text/markdown", ".md"),
    f"{_WORKSPACE}presentation": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
    f"{_WORKSPACE}spreadsheet": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
}
_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_FIELDS = "id,name,mimeType,version,modifiedTime,parents,trashed,driveId,inheritedPermissionsDisabled,capabilities(canDownload,canListChildren)"
_MAX_METADATA_BYTES = 4 * 1024 * 1024
_MAX_EXPORT_BYTES = 10 * 1024 * 1024


class DriveSyncError(RuntimeError):
    pass


class DriveFileUnavailable(DriveSyncError):
    pass


class DriveCursorExpired(DriveSyncError):
    pass


def _identifier(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise DriveSyncError("Invalid Google Drive identifier")
    return value


def _path_component(name: str) -> str:
    return name.replace("/", "／").replace("\\", "＼").replace("\n", " ").replace("\r", " ").strip()


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    mime: str
    version: str
    modified_at: datetime
    parents: tuple[str, ...]
    can_download: bool
    can_list_children: bool
    trashed: bool
    drive_id: str | None
    inherited_permissions_disabled: bool

    @classmethod
    def from_payload(cls, item: Mapping[str, Any]) -> DriveFile:
        return cls(
            id=_identifier(item["id"]),
            name=item["name"],
            mime=item["mimeType"],
            version=item["version"],
            modified_at=datetime.fromisoformat(item["modifiedTime"]),
            parents=tuple(_identifier(parent) for parent in item.get("parents", ())),
            can_download=item.get("capabilities", {}).get("canDownload") is True,
            can_list_children=item.get("capabilities", {}).get("canListChildren") is True,
            trashed=item.get("trashed") is True,
            drive_id=item.get("driveId"),
            inherited_permissions_disabled=item.get("inheritedPermissionsDisabled") is True,
        )


@dataclass(frozen=True)
class InventoryFile:
    file: DriveFile
    ancestors: tuple[DriveFile, ...]

    @property
    def path(self) -> str:
        folder_names = [_path_component(folder.name) or folder.id for folder in self.ancestors]
        return "/".join((*folder_names, f"{_path_component(self.file.name) or self.file.id} [{self.file.id}]"))

    def fingerprint(self, profile: str) -> str:
        payload = json.dumps([self.file.version, self.path, profile, SECTION_VERSION], ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class GoogleDriveSource:
    """Reconcile a folder or shared drive using an authenticated client and a reader admission check."""

    def __init__(
        self,
        client: httpx.Client,
        *,
        connection_id: str,
        reader_permission_id: str,
        admit: Callable[[DriveFile], bool] | None = None,
        known_files: Mapping[str, str],
        root_id: str | None = None,
        drive_id: str | None = None,
        prepare: DocumentPreparer = prepare_document,
        profile: str = "default",
    ) -> None:
        if root_id is None and drive_id is None:
            raise ValueError("Select a Google Drive folder or shared drive")
        root = root_id if root_id is not None else drive_id
        assert root is not None
        self._client = client
        self._root = _identifier(root)
        self._drive_id = _identifier(drive_id) if drive_id is not None else None
        self._reader = _identifier(reader_permission_id)
        self._prefix = f"google-drive:{_identifier(connection_id)}:{self._reader}:"
        if any(not key.startswith(self._prefix) for key in known_files):
            raise ValueError("Google Drive manifest belongs to a different connection or reader")
        self._admit = admit
        self._known = dict(known_files)
        self._prepare = prepare
        self._profile = profile
        self._files: dict[str, InventoryFile] = {}
        self.next_cursor: str | None = None
        self.next_manifest: dict[str, str] | None = None

    def _read(
        self,
        endpoint: str,
        params: Mapping[str, str],
        limit: int,
        output: BinaryIO | None,
        digest: Any = None,
    ) -> None:
        with self._client.stream("GET", f"{_API}/{endpoint}", params=params, follow_redirects=False) as response:
            if response.status_code == 410 and endpoint == "changes":
                raise DriveCursorExpired("Google Drive change checkpoint has expired")
            if response.status_code == 404 and endpoint.startswith("files/"):
                raise DriveFileUnavailable("Google Drive file is unavailable to the connected reader")
            if response.status_code != 200:
                raise DriveSyncError(f"Google Drive request failed with HTTP {response.status_code}")
            if output is None:
                return
            size = 0
            for block in response.iter_bytes(chunk_size=64 * 1024):
                size += len(block)
                if size > limit:
                    raise DriveSyncError(f"Google Drive response exceeds {limit} bytes")
                output.write(block)
                if digest is not None:
                    digest.update(block)

    def _get(self, endpoint: str, params: Mapping[str, str]) -> dict[str, Any]:
        result = BytesIO()
        self._read(endpoint, params, _MAX_METADATA_BYTES, result)
        payload = json.loads(result.getvalue())
        if not isinstance(payload, dict):
            raise DriveSyncError("Invalid Google Drive metadata response")
        return payload

    def _get_file(self, item_id: str) -> DriveFile:
        item = DriveFile.from_payload(self._get(f"files/{item_id}", {"fields": _FIELDS, "supportsAllDrives": "true"}))
        if item_id != "root" and item.id != item_id:
            raise DriveSyncError("Google Drive returned an unexpected file")
        return item

    def _pages(self, endpoint: str, params: dict[str, str]) -> Iterator[dict[str, Any]]:
        seen = {params["pageToken"]} if "pageToken" in params else set()
        while True:
            page = self._get(endpoint, params)
            yield page
            token = page.get("nextPageToken")
            if not token:
                return
            if token in seen:
                raise DriveSyncError("Repeated Google Drive page token")
            seen.add(token)
            params = {**params, "pageToken": token}

    def _readable(self, item: DriveFile) -> bool:
        return not item.trashed and (self._admit is None or self._admit(item) is True)

    def verify_reader(self) -> None:
        user = self._get("about", {"fields": "user(permissionId)"})["user"]
        if user.get("permissionId") != self._reader:
            raise DriveSyncError("Google Drive credential belongs to a different reader")

    def _root_is_listed(self, root: DriveFile) -> bool:
        if self._root == "root":
            return True
        if root.id == self._drive_id:
            pages = self._pages("drives", {"fields": "nextPageToken,drives(id)", "pageSize": "100"})
            return any(drive["id"] == root.id for page in pages for drive in page["drives"])
        escaped_name = root.name.replace("\\", "\\\\").replace("'", "\\'")
        params = {
            "q": f"mimeType = '{_FOLDER}' and name = '{escaped_name}' and trashed = false",
            "fields": "nextPageToken,incompleteSearch,files(id)",
            "pageSize": "1000",
            "corpora": "user",
            "spaces": "drive",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if self._drive_id:
            params.update(corpora="drive", driveId=self._drive_id)
        for page in self._pages("files", params):
            if page.get("incompleteSearch"):
                raise DriveSyncError("Google Drive did not complete the scoped inventory")
            if any(folder["id"] == root.id for folder in page["files"]):
                return True
        return False

    def origin_id(self, stable_id: str) -> str:
        if not stable_id.startswith(self._prefix):
            raise ValueError("Google Drive document belongs to a different connection or reader")
        return "google-drive:" + _identifier(stable_id.removeprefix(self._prefix))

    def _inventory(self, root: DriveFile) -> dict[str, InventoryFile]:
        if root.mime != _FOLDER or root.drive_id != self._drive_id:
            raise DriveSyncError("Selected Google Drive scope does not match the requested folder or drive")
        files: dict[str, InventoryFile] = {}
        observed: dict[str, DriveFile] = {}
        pending: deque[tuple[DriveFile, tuple[DriveFile, ...]]] = deque()
        if self._readable(root) and root.can_list_children and self._root_is_listed(root):
            pending.append((root, ()))
        seen_folders = {root.id}
        while pending:
            parent, ancestors = pending.popleft()
            lineage = (*ancestors, parent)
            params = {
                "q": f"'{parent.id}' in parents and trashed = false",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
                "spaces": "drive",
                "pageSize": "100",
                "fields": f"nextPageToken,incompleteSearch,files({_FIELDS})",
            }
            if self._drive_id:
                params.update(corpora="drive", driveId=self._drive_id)
            for page in self._pages("files", params):
                if page.get("incompleteSearch"):
                    raise DriveSyncError("Google Drive did not complete the scoped inventory")
                for raw in page["files"]:
                    item = DriveFile.from_payload(raw)
                    if observed.setdefault(item.id, item) != item:
                        raise DriveSyncError("Google Drive returned conflicting inventory entries for one file")
                    if parent.id not in item.parents or item.drive_id != self._drive_id or not self._readable(item):
                        continue
                    if item.mime == _FOLDER:
                        if item.can_list_children and item.id not in seen_folders:
                            pending.append((item, lineage))
                            seen_folders.add(item.id)
                    elif item.can_download and self._format(item) is not None:
                        files[self._prefix + item.id] = InventoryFile(item, lineage)
        return files

    @staticmethod
    def _format(item: DriveFile) -> tuple[str, str] | None:
        if item.mime.startswith(_WORKSPACE):
            return _NATIVE.get(item.mime)
        suffix = Path(item.name).suffix.lower()
        if suffix[1:] in TIER1_EXTENSIONS:
            return item.mime, suffix
        return None

    def _changes(self, cursor: str) -> tuple[set[str], str]:
        params = {
            "pageToken": cursor,
            "fields": "nextPageToken,newStartPageToken,changes(fileId)",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
            "includeRemoved": "true",
            "spaces": "drive",
            "pageSize": "1000",
        }
        if self._drive_id:
            params["driveId"] = self._drive_id
        changed: set[str] = set()
        for page in self._pages("changes", params):
            changed.update(
                self._prefix + _identifier(change["fileId"])
                for change in page.get("changes", [])
                if change.get("fileId")
            )
            if checkpoint := page.get("newStartPageToken"):
                return changed, checkpoint
        raise DriveSyncError("Google Drive did not return a completed change checkpoint")

    def _start_checkpoint(self) -> str:
        params = {"supportsAllDrives": "true"}
        if self._drive_id:
            params["driveId"] = self._drive_id
        return self._get("changes/startPageToken", params)["startPageToken"]

    def changes(self, cursor: str | None) -> Iterator[SourceChange]:
        self._files = {}
        self.next_cursor = None
        self.next_manifest = None
        self.verify_reader()
        try:
            root = self._get_file(self._root)
        except DriveFileUnavailable:
            self.verify_reader()
            for deleted in sorted(self._known):
                yield SourceChange(deleted, deleted=True)
            self.verify_reader()
            self.next_manifest = {}
            return
        try:
            changed, checkpoint = self._changes(cursor) if cursor is not None else (set(), self._start_checkpoint())
        except DriveCursorExpired:
            changed, checkpoint = set(), self._start_checkpoint()
        self._files = self._inventory(root)
        manifest = {key: item.fingerprint(self._profile) for key, item in self._files.items()}
        self.verify_reader()
        for deleted in sorted(self._known.keys() - manifest.keys()):
            yield SourceChange(deleted, deleted=True)
        for key in sorted(manifest):
            if key in changed or manifest[key] != self._known.get(key):
                yield SourceChange(key, fingerprint=manifest[key])
        self.verify_reader()
        self.next_cursor = checkpoint
        self.next_manifest = manifest

    def completed_checkpoint(self) -> tuple[str | None, Mapping[str, str]]:
        if self.next_manifest is None:
            raise DriveSyncError("Google Drive inventory has not completed")
        return self.next_cursor, dict(self.next_manifest)

    def _validate_revision(self, record: InventoryFile) -> None:
        if not self._root_is_listed(record.ancestors[0]):
            raise DriveSyncError("Google Drive scope is no longer listed for the connected reader")
        for prior in (*record.ancestors, record.file):
            current = self._get_file(prior.id)
            if current != prior or not self._readable(current):
                raise DriveSyncError("Google Drive revision or access changed during preparation")

    def validate_cached(self, stable_id: str) -> None:
        record = self._files[stable_id]
        self._validate_revision(record)
        fmt = self._format(record.file)
        if fmt is None:
            raise DriveSyncError("Google Drive file format is unsupported")
        endpoint, params, limit = self._content_route(record.file, fmt[0])
        self._read(endpoint, params, limit, None)
        self.verify_reader()

    @staticmethod
    def _content_route(item: DriveFile, mime: str) -> tuple[str, dict[str, str], int]:
        if item.mime in _NATIVE:
            return f"files/{item.id}/export", {"mimeType": mime}, _MAX_EXPORT_BYTES
        return f"files/{item.id}", {"alt": "media", "supportsAllDrives": "true"}, MAX_UPLOAD_BYTES

    def download(self, stable_id: str) -> IncomingDocument:
        record = self._files[stable_id]
        item = record.file
        self.verify_reader()
        self._validate_revision(record)
        fmt = self._format(item)
        if fmt is None:
            raise DriveSyncError("Google Drive file format is unsupported")
        mime, suffix = fmt
        endpoint, params, limit = self._content_route(item, mime)
        digest = hashlib.sha256()
        with TemporaryDirectory(prefix="agnes-drive-") as directory:
            local = Path(directory) / f"input{suffix}"
            with local.open("wb") as output:
                self._read(endpoint, params, limit, output, digest)
            converted = self._prepare(local, mime, source_path=record.path)
        self._validate_revision(record)
        self.verify_reader()
        if not converted.markdown.strip():
            raise UnindexableDocument("The source document has no prepared text")
        return IncomingDocument(
            stable_id=stable_id,
            path=record.path,
            filename=_path_component(item.name) or item.id,
            markdown=converted.markdown,
            source_url=f"https://drive.google.com/open?id={item.id}",
            modified_at=item.modified_at,
            image_count=converted.image_count,
            source_sha256=digest.hexdigest(),
            table_evidence=converted.table_evidence if item.mime not in _NATIVE else None,
        )
