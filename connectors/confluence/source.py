from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import Any
from urllib.parse import parse_qs, quote, urljoin, urlsplit

import httpx

from src.corpus_allowlist import MAX_UPLOAD_BYTES, TIER1_EXTENSIONS
from src.ingest.document_preparation import DocumentPreparer, prepare_document
from src.net.ssrf_safe_client import SSRFGuardTransport
from src.ingest.source_sync import IncomingDocument, SourceChange, UnindexableDocument

_SITE = re.compile(r"[a-z0-9][a-z0-9-]*\.atlassian\.net")
_HOST = re.compile(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z][a-z0-9-]*")
_CONNECTION = re.compile(r"[A-Za-z0-9_-]{1,128}")
_PAGE_ID = re.compile(r"[0-9]{1,32}")
_ATTACHMENT_ID = re.compile(r"(?:att)?[0-9]{1,32}")
_SUFFIX = re.compile(r"\.[a-z0-9]{1,16}")
_JSON_LIMIT = 16 * 1024 * 1024
_RICH_TEXT_MACROS = frozenset({"expand", "info", "note", "panel", "tip", "warning"})


class ConfluenceSourceError(RuntimeError):
    pass


class ConfluenceScopeUnavailable(ConfluenceSourceError):
    pass


def _hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _identifier(value: object, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ConfluenceSourceError("Confluence returned an invalid document or space ID")
    return value


def _host(url: str) -> str:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.netloc != parsed.hostname:
        raise ConfluenceSourceError("Confluence URLs must use HTTPS without credentials or a port")
    return parsed.hostname


def _stream_body(response: httpx.Response, limit: int) -> Iterator[bytes]:
    size = 0
    for chunk in response.iter_bytes(chunk_size=64 * 1024):
        size += len(chunk)
        if size > limit:
            raise ConfluenceSourceError("Confluence response exceeds its size limit")
        yield chunk


def _segment(value: str) -> str:
    name = "".join(character for character in value if character.isprintable())
    return name.replace("/", "／").replace("\\", "＼").strip()[:160] or "Untitled"


def _render_storage(content: bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(content.decode("utf-8"), "html.parser")
    for macro in reversed(soup.find_all("ac:structured-macro")):
        name = str(macro.get("ac:name") or "unknown")
        body = macro.find("ac:rich-text-body", recursive=False)
        if name in _RICH_TEXT_MACROS and body is not None:
            macro.replace_with(*body.contents)
        else:
            placeholder = soup.new_tag("p")
            placeholder.string = f"[Confluence macro unavailable: {_segment(name)}]"
            macro.replace_with(placeholder)
    return str(soup)


@dataclass(frozen=True)
class _Item:
    page_id: str
    space_id: str
    page_title: str
    title: str
    version: int
    modified_at: datetime
    attachment_id: str | None
    mime: str

    @property
    def path(self) -> str:
        page = f"{self.space_id}/{_segment(self.page_title)} [{self.page_id}]"
        if self.attachment_id:
            return f"{page}/Attachments/{_segment(self.title)} [{self.attachment_id}]"
        return page

    def fingerprint(self, profile: str) -> str:
        return _hash((self.path, self.title, self.version, self.modified_at.isoformat(), self.mime, profile))


def _item(page: Mapping[str, Any], attachment: Mapping[str, Any] | None = None) -> _Item:
    page_id = _identifier(page["id"], _PAGE_ID)
    space_id = _identifier(page["spaceId"], _PAGE_ID)
    row = page if attachment is None else attachment
    version = row["version"]["number"]
    modified = datetime.fromisoformat(row["version"]["createdAt"])
    if type(version) is not int or version < 1 or modified.tzinfo is None:
        raise ConfluenceSourceError("Confluence returned invalid version metadata")
    attachment_id = None
    if attachment is not None:
        if attachment.get("pageId") != page_id:
            raise ConfluenceSourceError("Confluence attachment has a different parent page")
        attachment_id = _identifier(attachment["id"], _ATTACHMENT_ID)
    return _Item(
        page_id,
        space_id,
        str(page["title"]),
        str(row["title"]),
        version,
        modified,
        attachment_id,
        "text/html" if attachment is None else str(attachment.get("mediaType") or "application/octet-stream"),
    )


class ConfluenceDocumentSource:
    def __init__(
        self,
        client: httpx.Client,
        site_url: str,
        connection_id: str,
        space_ids: Collection[str],
        admits_page: Callable[[Mapping[str, Any]], bool] | None = None,
        *,
        reader_account_id: str,
        previous_inventory: Mapping[str, str] | None = None,
        preparation_profile: str = "default",
        download_hosts: Collection[str] = (),
        download_transport: httpx.BaseTransport | None = None,
        prepare: DocumentPreparer = prepare_document,
    ) -> None:
        self._prepare = prepare
        host = _host(site_url)
        if not _SITE.fullmatch(host) or site_url.rstrip("/") != f"https://{host}":
            raise ValueError("A Confluence Cloud site origin is required")
        self._site = f"https://{host}"
        if not re.fullmatch(r"[A-Za-z0-9:_-]{1,128}", reader_account_id):
            raise ValueError("Invalid Confluence reader account ID")
        self._reader = reader_account_id
        self._prefix = f"confluence:{_identifier(connection_id, _CONNECTION)}:{host}:{quote(self._reader, safe='')}:"
        self._spaces = frozenset(_identifier(space_id, _PAGE_ID) for space_id in space_ids)
        if not self._spaces:
            raise ValueError("At least one Confluence space ID is required")
        self._client = client
        self._admits_page = admits_page
        self._previous = dict(previous_inventory or {})
        if any(not key.startswith(self._prefix) for key in self._previous):
            raise ValueError("Confluence inventory belongs to a different connection or reader")
        self._profile = preparation_profile
        self._download_hosts = frozenset(download_hosts)
        if any(not _HOST.fullmatch(download_host) for download_host in self._download_hosts):
            raise ValueError("Attachment download allowlist requires exact hostnames")
        self._download_transport = download_transport
        self._inventory: dict[str, str] | None = None
        self._items: dict[str, _Item] = {}

    @property
    def inventory(self) -> Mapping[str, str]:
        if self._inventory is None:
            raise ConfluenceSourceError("Confluence inventory has not been fully read")
        return MappingProxyType(self._inventory)

    def completed_checkpoint(self) -> tuple[str | None, Mapping[str, str]]:
        inventory = self.inventory
        return _hash(dict(inventory)), inventory

    def verify_reader(self) -> None:
        identity, _ = self._json("/wiki/rest/api/user/current")
        if identity.get("accountId") != self._reader:
            raise ConfluenceSourceError("Confluence credential belongs to a different reader")

    def origin_id(self, stable_id: str) -> str:
        if not stable_id.startswith(self._prefix):
            raise ValueError("Confluence document belongs to a different connection or reader")
        return f"confluence:{urlsplit(self._site).hostname}:{stable_id.removeprefix(self._prefix)}"

    def _key(self, item: _Item) -> str:
        kind = "page" if item.attachment_id is None else "attachment"
        return f"{self._prefix}{kind}:{item.attachment_id or item.page_id}"

    def _json(self, path: str, params: Mapping[str, str] | None = None) -> tuple[dict[str, Any], str | None]:
        with self._client.stream(
            "GET",
            self._site + path,
            params=params,
            headers={"Accept": "application/json"},
            follow_redirects=False,
            timeout=30,
        ) as response:
            if (
                response.status_code == 404
                and path.startswith("/wiki/api/v2/spaces/")
                and not (params and "cursor" in params)
            ):
                raise ConfluenceScopeUnavailable("Confluence space is unavailable to the connected reader")
            if response.status_code != 200:
                raise ConfluenceSourceError(f"Confluence inventory or document request returned {response.status_code}")
            result = json.loads(b"".join(_stream_body(response, _JSON_LIMIT)))
            if not isinstance(result, dict):
                raise ConfluenceSourceError("Confluence returned an invalid response")
            next_link = response.links.get("next", {}).get("url")
            return result, next_link or result.get("_links", {}).get("next")

    def _rows(self, path: str, **params: str) -> Iterator[Mapping[str, Any]]:
        cursors: set[str] = set()
        while True:
            body, next_link = self._json(path, {**params, "limit": "100"})
            rows = body["results"]
            if not isinstance(rows, list):
                raise ConfluenceSourceError("Confluence returned an invalid inventory")
            yield from rows
            if not next_link:
                return
            next_url = urljoin(self._site + path, next_link)
            parsed = urlsplit(next_url)
            cursor = parse_qs(parsed.query).get("cursor", [])
            if _host(next_url) != urlsplit(self._site).hostname or parsed.path != path or len(cursor) != 1:
                raise ConfluenceSourceError("Confluence returned an invalid pagination URL")
            if cursor[0] in cursors:
                raise ConfluenceSourceError("Confluence repeated a pagination cursor")
            cursors.add(cursor[0])
            params["cursor"] = cursor[0]

    def changes(self, cursor: str | None) -> Iterator[SourceChange]:
        self._inventory = None
        self._items = {}
        self.verify_reader()
        items: dict[str, _Item] = {}
        for space_id in sorted(self._spaces):
            try:
                for row in self._rows(f"/wiki/api/v2/spaces/{space_id}/pages", status="current"):
                    page = _item(row)
                    if page.space_id != space_id or row.get("status") != "current":
                        raise ConfluenceSourceError("Confluence returned a page outside its requested space or status")
                    if self._admits_page is not None and self._admits_page(row) is not True:
                        continue
                    self._include(items, page)
                    for attachment in self._rows(f"/wiki/api/v2/pages/{page.page_id}/attachments", status="current"):
                        suffix = Path(str(attachment.get("title") or "")).suffix.lower()
                        if attachment.get("status") != "current" or suffix[1:] not in TIER1_EXTENSIONS:
                            continue
                        self._include(items, _item(row, attachment))
            except ConfluenceScopeUnavailable:
                continue
        self.verify_reader()
        self._items = items
        inventory = {key: item.fingerprint(self._profile) for key, item in items.items()}
        for key in sorted(self._previous.keys() - inventory.keys()):
            yield SourceChange(key, deleted=True)
        for key in sorted(inventory):
            if inventory[key] != self._previous.get(key):
                yield SourceChange(key, fingerprint=inventory[key])
        self.verify_reader()
        self._inventory = inventory

    def _include(self, items: dict[str, _Item], item: _Item) -> None:
        key = self._key(item)
        if key in items:
            raise ConfluenceSourceError("Confluence listed a document more than once during inventory")
        items[key] = item

    def _page(self, entry: _Item, *, with_body: bool = False) -> Mapping[str, Any]:
        params = {"body-format": "storage"} if with_body else None
        row, _ = self._json(f"/wiki/api/v2/pages/{entry.page_id}", params)
        page = _item(row)
        if (
            page.page_id != entry.page_id
            or page.space_id != entry.space_id
            or page.page_title != entry.page_title
            or row.get("status") != "current"
            or (self._admits_page is not None and self._admits_page(row) is not True)
        ):
            raise ConfluenceSourceError("Confluence page changed scope or access during sync")
        return row

    def _download_attachment(self, entry: _Item, path: Path | None) -> None:
        url = f"{self._site}/wiki/rest/api/content/{entry.page_id}/child/attachment/{entry.attachment_id}/download"
        with self._client.stream(
            "GET", url, params={"version": entry.version}, follow_redirects=False, timeout=30
        ) as response:
            if response.status_code == 200:
                if path is not None:
                    with path.open("wb") as output:
                        output.writelines(_stream_body(response, MAX_UPLOAD_BYTES))
                return
            if response.status_code != 302 or "Location" not in response.headers:
                raise ConfluenceSourceError(f"Confluence attachment request returned {response.status_code}")
            target = urljoin(url, response.headers["Location"])
        if _host(target) not in self._download_hosts:
            raise ConfluenceSourceError("Confluence attachment download host is outside the allowlist")
        transport = self._download_transport or SSRFGuardTransport(https_only=True)
        with httpx.Client(transport=transport, trust_env=False) as binary_client:
            with binary_client.stream("GET", target, follow_redirects=False, timeout=30) as binary:
                if binary.status_code != 200:
                    raise ConfluenceSourceError(f"Confluence attachment download returned {binary.status_code}")
                if path is not None:
                    with path.open("wb") as output:
                        output.writelines(_stream_body(binary, MAX_UPLOAD_BYTES))

    def _attachment_current(self, entry: _Item, page: Mapping[str, Any]) -> bool:
        attachment, _ = self._json(f"/wiki/api/v2/attachments/{entry.attachment_id}")
        return attachment.get("status") == "current" and _item(page, attachment) == entry

    def validate_cached(self, stable_id: str) -> None:
        entry = self._items[stable_id]
        page = self._page(entry, with_body=entry.attachment_id is None)
        current = self._attachment_current(entry, page) if entry.attachment_id else _item(page) == entry
        if not current:
            raise ConfluenceSourceError("Confluence document changed during inventory verification")
        if entry.attachment_id:
            self._download_attachment(entry, None)
        elif not isinstance(page["body"]["storage"]["value"], str):
            raise ConfluenceSourceError("Confluence returned invalid page storage content")
        self.verify_reader()

    def download(self, stable_id: str) -> IncomingDocument:
        self.verify_reader()
        entry = self._items[stable_id]
        page = self._page(entry, with_body=entry.attachment_id is None)
        with TemporaryDirectory(prefix="agnes-confluence-") as directory:
            suffix = Path(entry.title).suffix.lower() if entry.attachment_id else ".html"
            path = Path(directory) / ("document" + (suffix if _SUFFIX.fullmatch(suffix) else ""))
            if entry.attachment_id:
                if not self._attachment_current(entry, page):
                    raise ConfluenceSourceError("Confluence attachment changed during sync")
                self._download_attachment(entry, path)
                with path.open("rb") as binary:
                    digest = hashlib.file_digest(binary, "sha256").hexdigest()
            else:
                if _item(page) != entry:
                    raise ConfluenceSourceError("Confluence page changed during sync")
                storage = page["body"]["storage"]["value"]
                if not isinstance(storage, str):
                    raise ConfluenceSourceError("Confluence returned invalid page storage content")
                content = storage.encode("utf-8")
                digest = hashlib.sha256(content).hexdigest()
                path.write_text(_render_storage(content), encoding="utf-8")
            prepared = self._prepare(path, entry.mime, source_path=entry.path)
        current = self._page(entry)
        if entry.attachment_id:
            if not self._attachment_current(entry, current):
                raise ConfluenceSourceError("Confluence attachment changed during sync")
        elif _item(current) != entry:
            raise ConfluenceSourceError("Confluence page changed during sync")
        self.verify_reader()
        if not prepared.markdown.strip():
            raise UnindexableDocument("The source document has no prepared text")
        source_url = f"{self._site}/wiki/pages/viewpage.action?pageId={entry.page_id}"
        if entry.attachment_id:
            source_url = f"{self._site}/wiki/download/attachments/{entry.page_id}/{quote(entry.title, safe='')}?version={entry.version}"
        return IncomingDocument(
            stable_id,
            entry.path,
            _segment(entry.title),
            prepared.markdown,
            source_url=source_url,
            modified_at=entry.modified_at,
            image_count=prepared.image_count,
            source_sha256=digest,
            table_evidence=prepared.table_evidence if entry.attachment_id else None,
        )
