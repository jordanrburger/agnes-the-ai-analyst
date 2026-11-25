from __future__ import annotations

import hashlib
import json
import re
import time
from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, BinaryIO
from urllib.parse import SplitResult, urlsplit

import httpx

from connectors.sharepoint.graph_client import GRAPH_BASE
from src.corpus_allowlist import MAX_UPLOAD_BYTES, TIER1_EXTENSIONS
from src.ingest.document_preparation import DocumentPreparer, prepare_document
from src.ingest.source_sync import IncomingDocument, SourceChange, UnindexableDocument
from src.net.ssrf_safe_client import SSRFGuardTransport, SSRFRejected
from src.source_links import safe_source_url

_GRAPH_HOST = "graph.microsoft.com"
_GRAPH_PATH = "/v1.0"
_ID = re.compile(r"(?!\.+$)[A-Za-z0-9!_.=-]{1,256}")
_GUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
_SITE_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.sharepoint\.com")
_FIELDS = (
    "id,name,eTag,lastModifiedDateTime,parentReference,file,folder,root,remoteItem,package,"
    "deleted,pendingOperations,malware,webUrl,size,sharepointIds"
)
_MAX_METADATA_BYTES = 4 * 1024 * 1024
_MAX_PAGES = 512
_MAX_ITEMS = 1_024
_MAX_FILES = 500
_MAX_DEPTH = 24
_MAX_SECONDS = 230


class DelegatedSharePointError(RuntimeError):
    pass


def _identifier(value: object) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise DelegatedSharePointError("SharePoint returned an invalid item identifier")
    return value


def _guid(value: object) -> str:
    if not isinstance(value, str) or not _GUID.fullmatch(value.lower()):
        raise DelegatedSharePointError("SharePoint returned an invalid directory identity")
    return value.lower()


def _text(value: object, limit: int) -> str:
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= limit
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise DelegatedSharePointError("SharePoint returned invalid item metadata")
    return value


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DelegatedSharePointError("SharePoint returned an invalid object")
    return value


def _https(value: object) -> SplitResult:
    url = _text(value, 8192)
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.port not in (None, 443)
            or parts.username is not None
            or parts.password is not None
            or parts.fragment
            or "\\" in url
        ):
            raise ValueError
    except ValueError:
        raise DelegatedSharePointError("SharePoint returned an invalid HTTPS destination") from None
    return parts


def _next_page(value: object, path: str) -> str:
    parts = _https(value)
    if parts.hostname != _GRAPH_HOST or parts.path != f"{_GRAPH_PATH}{path}" or not parts.query:
        raise DelegatedSharePointError("SharePoint pagination left its selected folder")
    return f"{GRAPH_BASE}{path}?{parts.query}"


def _download_transport() -> httpx.BaseTransport:
    return SSRFGuardTransport(https_only=True, require_global=True, trust_env=False)


@dataclass(frozen=True)
class _Item:
    id: str
    parent_id: str | None
    name: str
    revision: str
    modified_at: datetime
    url: str | None
    size: int | None
    mime: str | None

    @property
    def folder(self) -> bool:
        return self.mime is None


@dataclass(frozen=True)
class _Document:
    item: _Item
    ancestors: tuple[_Item, ...]

    @property
    def path(self) -> str:
        return "/".join((*[folder.name for folder in self.ancestors], self.item.name))

    def fingerprint(self, profile: str) -> str:
        identity = [(node.id, node.name) for node in self.ancestors]
        payload = [self.item.id, self.item.revision, self.item.name, self.item.url, identity, profile]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class DelegatedSharePointSource:
    def __init__(
        self,
        client: httpx.Client,
        *,
        connection_id: str,
        tenant_id: str,
        site_host: str,
        drive_id: str,
        folder_id: str,
        reader_object_id: str,
        known_files: Mapping[str, str],
        prepare: DocumentPreparer = prepare_document,
        profile: str = "default",
        maximum_file_bytes: int = MAX_UPLOAD_BYTES,
        unsupported_extensions: frozenset[str] = frozenset(),
    ) -> None:
        if not _SITE_HOST.fullmatch(site_host):
            raise ValueError("Select a SharePoint Online site host")
        if not 0 < maximum_file_bytes <= MAX_UPLOAD_BYTES:
            raise ValueError("SharePoint document size limit is invalid")
        self._client = client
        self._site_host = site_host
        self._tenant_id = _guid(tenant_id)
        self._drive_id = _identifier(drive_id)
        self._folder_id = _identifier(folder_id)
        self._reader_id = _guid(reader_object_id)
        identity = [connection_id, self._tenant_id, self._drive_id, self._folder_id, self._reader_id]
        namespace = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        self._prefix = f"sharepoint-delegated:{namespace}:"
        if any(not key.startswith(self._prefix) for key in known_files):
            raise ValueError("SharePoint inventory belongs to a different scope or reader")
        self._known = dict(known_files)
        self._prepare = prepare
        self._profile = profile
        self._maximum_file_bytes = maximum_file_bytes
        self._unsupported_extensions = unsupported_extensions
        self._files: dict[str, _Document] = {}
        self._downloaded: set[str] = set()
        self._checked: set[str] = set()
        self._manifest: dict[str, str] | None = None
        self._first_walk: dict[str, _Item] | None = None
        self._changes_finished = False
        self._deadline = time.monotonic() + _MAX_SECONDS

    def _check_time(self) -> None:
        if time.monotonic() >= self._deadline:
            raise DelegatedSharePointError("SharePoint inventory exceeded its time limit")

    def _json(self, url: str, params: Mapping[str, str] | None = None) -> dict[str, Any]:
        self._check_time()
        body = bytearray()
        try:
            with self._client.stream("GET", url, params=params, follow_redirects=False) as response:
                if response.status_code != 200:
                    raise DelegatedSharePointError(
                        f"SharePoint could not verify the reader's scope (HTTP {response.status_code})"
                    )
                for block in response.iter_bytes(64 * 1024):
                    self._check_time()
                    body.extend(block)
                    if len(body) > _MAX_METADATA_BYTES:
                        raise DelegatedSharePointError("SharePoint response exceeded its metadata limit")
        except (httpx.HTTPError, SSRFRejected):
            raise DelegatedSharePointError("SharePoint could not verify the reader's scope") from None
        try:
            return _object(json.loads(body))
        except (ValueError, RecursionError):
            raise DelegatedSharePointError("SharePoint returned invalid metadata") from None

    def _verify_reader(self) -> None:
        if _guid(self._json(f"{GRAPH_BASE}/me", {"$select": "id"}).get("id")) != self._reader_id:
            raise DelegatedSharePointError("SharePoint reader does not match the enrolled identity")

    def _item_path(self, item_id: str) -> str:
        return f"/drives/{self._drive_id}/items/{item_id}"

    def _citation(self, value: object) -> str | None:
        parts = _https(value)
        if parts.hostname != self._site_host:
            raise DelegatedSharePointError("SharePoint item is outside the enrolled site")
        if parts.query and "/_layouts/" in parts.path.casefold():
            return None
        return safe_source_url(parts._replace(query="").geturl())

    def _parse_item(self, raw: dict[str, Any]) -> _Item:
        if any(
            raw.get(key) is not None for key in ("remoteItem", "package", "deleted", "pendingOperations", "malware")
        ):
            raise DelegatedSharePointError(
                "SharePoint inventory contains an item with unsupported or uncertain content"
            )
        sharepoint = _object(raw.get("sharepointIds"))
        if (
            _guid(sharepoint.get("tenantId")) != self._tenant_id
            or _https(sharepoint.get("siteUrl")).hostname != self._site_host
        ):
            raise DelegatedSharePointError("SharePoint item is outside the enrolled tenant or site")
        root = raw.get("root")
        if root is not None:
            _object(root)
        parent = _object(raw.get("parentReference")) if root is None else None
        if parent is not None and parent.get("driveId") != self._drive_id:
            raise DelegatedSharePointError("SharePoint item is outside the enrolled drive")
        name = _text(raw.get("name"), 255)
        if name.startswith(".") or "/" in name or "\\" in name or name != name.strip():
            raise DelegatedSharePointError("SharePoint inventory contains an unsupported item name")
        try:
            modified_at = datetime.fromisoformat(_text(raw.get("lastModifiedDateTime"), 64))
            if modified_at.utcoffset() is None:
                raise ValueError
        except ValueError:
            raise DelegatedSharePointError("SharePoint item has no verified revision timestamp") from None
        file, folder = raw.get("file"), raw.get("folder")
        if (file is None) == (folder is None) or (parent is None and file is not None):
            raise DelegatedSharePointError("SharePoint inventory contains an item with unknown content type")
        if folder is not None:
            _object(folder)
        size: int | None = None
        mime: str | None = None
        if file is not None:
            mime = _text(_object(file).get("mimeType"), 255)
            size = raw.get("size")
            suffix = Path(name).suffix.lower().lstrip(".")
            if (
                suffix not in TIER1_EXTENSIONS
                or suffix == "xlsm"
                or suffix in self._unsupported_extensions
                or type(size) is not int
                or not 0 < size <= self._maximum_file_bytes
            ):
                raise DelegatedSharePointError("SharePoint inventory contains a file the pilot cannot prepare")
        return _Item(
            id=_identifier(raw.get("id")),
            parent_id=_identifier(parent.get("id")) if parent is not None else None,
            name=name,
            revision=_text(raw.get("eTag"), 512),
            modified_at=modified_at,
            url=self._citation(raw.get("webUrl")),
            size=size,
            mime=mime,
        )

    def _get_item(self, item_id: str) -> _Item:
        item = self._parse_item(self._json(f"{GRAPH_BASE}{self._item_path(item_id)}", {"$select": _FIELDS}))
        if item.id != item_id:
            raise DelegatedSharePointError("SharePoint returned a different document identity")
        return item

    def _children(self, parent_id: str, pages: set[str]) -> Iterator[dict[str, Any]]:
        path = f"{self._item_path(parent_id)}/children"
        url: str | None = f"{GRAPH_BASE}{path}"
        params: Mapping[str, str] | None = {"$select": _FIELDS, "$top": "200"}
        while url is not None:
            if url in pages or len(pages) >= _MAX_PAGES:
                raise DelegatedSharePointError("SharePoint pagination repeated or exceeded its limit")
            pages.add(url)
            page = self._json(url, params)
            rows = page.get("value")
            if not isinstance(rows, list) or len(rows) > _MAX_ITEMS:
                raise DelegatedSharePointError("SharePoint returned an incomplete folder listing")
            yield from (_object(row) for row in rows)
            link = page.get("@odata.nextLink")
            url = None if link is None else _next_page(link, path)
            params = None

    def _anchor(self, pages: set[str]) -> dict[str, _Item]:
        root = current = self._get_item(self._folder_id)
        known = {root.id: root}
        if not root.folder:
            raise DelegatedSharePointError("SharePoint scope is no longer a folder")
        while current.parent_id is not None:
            parent = self._get_item(current.parent_id)
            if not parent.folder or parent.id in known or len(known) >= _MAX_DEPTH:
                raise DelegatedSharePointError("SharePoint could not verify the folder's ancestry")
            matched = False
            for row in self._children(parent.id, pages):
                if row.get("id") != current.id:
                    continue
                if matched or self._parse_item(row) != current:
                    raise DelegatedSharePointError("SharePoint folder ancestry changed during enumeration")
                matched = True
            if not matched:
                raise DelegatedSharePointError("SharePoint folder is no longer listed for this reader")
            known[parent.id] = parent
            current = parent
        return known

    def _walk(self) -> tuple[dict[str, _Item], dict[str, _Document]]:
        pages: set[str] = set()
        items = self._anchor(pages)
        files: dict[str, _Document] = {}
        pending: deque[tuple[_Item, tuple[_Item, ...]]] = deque([(items[self._folder_id], ())])
        while pending:
            folder, ancestors = pending.popleft()
            lineage = (*ancestors, folder)
            for raw in self._children(folder.id, pages):
                item = self._parse_item(raw)
                if item.parent_id != folder.id or item.id in items or len(items) >= _MAX_ITEMS:
                    raise DelegatedSharePointError("SharePoint inventory contains an ambiguous hierarchy")
                items[item.id] = item
                if item.folder:
                    if len(lineage) >= _MAX_DEPTH:
                        raise DelegatedSharePointError("SharePoint folder hierarchy exceeded its depth limit")
                    pending.append((item, lineage))
                else:
                    if len(files) >= _MAX_FILES:
                        raise DelegatedSharePointError("SharePoint inventory exceeded its document limit")
                    files[self._prefix + item.id] = _Document(item, lineage)
        return items, files

    def changes(self, cursor: str | None) -> Iterator[SourceChange]:
        self._files = {}
        self._downloaded, self._checked = set(), set()
        self._first_walk = self._manifest = None
        self._changes_finished = False
        self._deadline = time.monotonic() + _MAX_SECONDS
        self._verify_reader()
        self._first_walk, self._files = self._walk()
        inventory = {key: file.fingerprint(self._profile) for key, file in self._files.items()}
        for stable_id in sorted(self._known.keys() - inventory.keys()):
            yield SourceChange(stable_id, deleted=True)
        for key, fingerprint in sorted(inventory.items()):
            if self._known.get(key) != fingerprint:
                yield SourceChange(key, fingerprint=fingerprint)
        self._changes_finished = True

    def _validate_revision(self, document: _Document) -> None:
        if self._get_item(document.item.id) != document.item:
            raise DelegatedSharePointError("SharePoint document revision or access changed during preparation")

    def _download_destination(self, value: str) -> str:
        parts = _https(value)
        host = parts.hostname or ""
        if host != self._site_host and not host.endswith(".files.1drv.com"):
            raise DelegatedSharePointError("SharePoint returned an unexpected download host")
        return parts.geturl()

    def _read_bytes(self, response: httpx.Response, size: int, output: BinaryIO | None) -> str | None:
        if output is None:
            if response.status_code == 206:
                if response.headers.get("Content-Range") != f"bytes 0-0/{size}":
                    raise DelegatedSharePointError("SharePoint did not confirm the expected document size")
                if len(next(response.iter_bytes(2), b"")) != 1:
                    raise DelegatedSharePointError("SharePoint returned an invalid document byte range")
                return None
            elif response.status_code != 200:
                raise DelegatedSharePointError("SharePoint content is unavailable to the connected reader")
            if response.headers.get("Content-Length") == str(size):
                if not next(response.iter_bytes(1024), b""):
                    raise DelegatedSharePointError("SharePoint did not return readable document content")
                return None
        if response.status_code != 200:
            raise DelegatedSharePointError("SharePoint content is unavailable to the connected reader")
        digest = hashlib.sha256()
        received = 0
        for block in response.iter_bytes(64 * 1024):
            self._check_time()
            received += len(block)
            if received > size:
                raise DelegatedSharePointError("SharePoint document exceeded its verified size")
            if output is not None:
                output.write(block)
                digest.update(block)
        if received != size:
            raise DelegatedSharePointError("SharePoint did not return the full verified document")
        return digest.hexdigest() if output is not None else None

    def _read_content(self, item: _Item, output: BinaryIO | None) -> str | None:
        self._check_time()
        assert item.size is not None
        url = f"{GRAPH_BASE}{self._item_path(item.id)}/content"
        try:
            with self._client.stream(
                "GET", url, headers={"Accept-Encoding": "identity"}, follow_redirects=False
            ) as response:
                if response.status_code != 302:
                    return self._read_bytes(response, item.size, output)
                target = self._download_destination(response.headers.get("Location", ""))
            headers = {"Accept-Encoding": "identity"}
            if output is None:
                headers["Range"] = "bytes=0-0"
            self._check_time()
            request = httpx.Request("GET", target, headers=headers, extensions={"timeout": httpx.Timeout(20).as_dict()})
            with _download_transport() as transport:
                response = transport.handle_request(request)
                try:
                    return self._read_bytes(response, item.size, output)
                finally:
                    response.close()
        except (httpx.HTTPError, SSRFRejected):
            raise DelegatedSharePointError("SharePoint content is unavailable to the connected reader") from None

    def validate_cached(self, stable_id: str) -> None:
        if stable_id in self._checked:
            return
        document = self._files[stable_id]
        self._validate_revision(document)
        self._read_content(document.item, None)
        self._validate_revision(document)
        self._checked.add(stable_id)

    def download(self, stable_id: str) -> IncomingDocument:
        document = self._files[stable_id]
        self._validate_revision(document)
        item = document.item
        assert item.mime is not None
        with TemporaryDirectory(prefix="agnes-sharepoint-reader-") as directory:
            path = Path(directory) / f"input{Path(item.name).suffix.lower()}"
            with path.open("wb") as output:
                digest = self._read_content(item, output)
            assert digest is not None
            prepared = self._prepare(path, item.mime, source_path=document.path)
        self._validate_revision(document)
        if not prepared.markdown.strip():
            raise UnindexableDocument("SharePoint document has no prepared text")
        self._downloaded.add(stable_id)
        return IncomingDocument(
            stable_id=stable_id,
            path=document.path,
            filename=item.name,
            markdown=prepared.markdown,
            source_url=item.url,
            modified_at=item.modified_at,
            image_count=prepared.image_count,
            source_sha256=digest,
            workbook_evidence=prepared.workbook_evidence,
        )

    def completed_checkpoint(self) -> tuple[str | None, Mapping[str, str]]:
        if not self._changes_finished or self._first_walk is None:
            raise DelegatedSharePointError("SharePoint inventory has not completed")
        if self._manifest is None:
            self._verify_reader()
            self._checked.clear()
            inventory = {key: doc.fingerprint(self._profile) for key, doc in self._files.items()}
            for stable_id, fingerprint in inventory.items():
                if stable_id not in self._downloaded and fingerprint != self._known.get(stable_id):
                    raise DelegatedSharePointError(
                        "SharePoint inventory has a changed document that was not downloaded"
                    )
                self.validate_cached(stable_id)
            items, files = self._walk()
            if items != self._first_walk or files != self._files:
                raise DelegatedSharePointError("SharePoint inventory changed during preparation")
            self._verify_reader()
            self._manifest = inventory
        return None, dict(self._manifest)
