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
from src.ingest.markdown_sections import SECTION_VERSION
from src.net.ssrf_safe_client import SSRFGuardTransport, SSRFRejected
from src.ingest.source_sync import IncomingDocument, SourceChange, UnindexableDocument

_SITE = re.compile(r"[a-z0-9][a-z0-9-]*\.atlassian\.net")
_HOST = re.compile(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z][a-z0-9-]*")
_CONNECTION = re.compile(r"[A-Za-z0-9_-]{1,128}")
_CLOUD_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}", re.IGNORECASE)
_PAGE_ID = re.compile(r"[0-9]{1,32}")
_ATTACHMENT_ID = re.compile(r"(?:att)?[0-9]{1,32}")
_SUFFIX = re.compile(r"\.[a-z0-9]{1,16}")
_JSON_LIMIT = 16 * 1024 * 1024
_RICH_TEXT_MACROS = frozenset({"expand", "info", "note", "panel", "tip", "warning"})
_PLAIN_TEXT_MACROS = frozenset({"code", "noformat"})
_RENDER_VERSION = 2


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


def _site_origin(site_url: str) -> str:
    host = _host(site_url)
    if not _SITE.fullmatch(host) or site_url.rstrip("/") != f"https://{host}":
        raise ValueError("A Confluence Cloud site origin is required")
    return f"https://{host}"


def service_source_prefix(site_url: str, connection_id: str) -> str:
    return f"confluence-service:{_identifier(connection_id, _CONNECTION)}:{_host(_site_origin(site_url))}:"


def _stream_body(response: httpx.Response, limit: int) -> Iterator[bytes]:
    size = 0
    for chunk in response.iter_bytes(chunk_size=64 * 1024):
        size += len(chunk)
        if size > limit:
            raise ConfluenceSourceError("Confluence response exceeds its size limit")
        yield chunk


def _response_object(response: httpx.Response) -> dict[str, Any]:
    try:
        result = json.loads(b"".join(_stream_body(response, _JSON_LIMIT)))
    except ValueError:
        raise ConfluenceSourceError("Confluence returned an invalid response") from None
    if not isinstance(result, dict):
        raise ConfluenceSourceError("Confluence returned an invalid response")
    return result


def _segment(value: str) -> str:
    name = "".join(character for character in value if character.isprintable())
    return name.replace("/", "／").replace("\\", "＼").strip()[:160] or "Untitled"


def _render_storage(content: bytes) -> str:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(content.decode("utf-8"), "html.parser")
    for macro in reversed(soup.find_all("ac:structured-macro")):
        name = str(macro.get("ac:name") or "unknown")
        body = macro.find("ac:rich-text-body", recursive=False)
        plain = macro.find("ac:plain-text-body", recursive=False)
        label = macro.find("ac:parameter", {"ac:name": "title"})
        if name in _RICH_TEXT_MACROS and body is not None:
            macro.replace_with(*body.contents)
        elif name in _PLAIN_TEXT_MACROS and plain is not None:
            block = soup.new_tag("pre")
            block.string = plain.get_text()
            macro.replace_with(block)
        elif name == "status" and label is not None:
            macro.replace_with(label.get_text())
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
        return _hash(
            (
                self.path,
                self.title,
                self.version,
                self.modified_at.isoformat(),
                self.mime,
                profile,
                _RENDER_VERSION,
                SECTION_VERSION,
            )
        )


def _item(page: Mapping[str, Any], attachment: Mapping[str, Any] | None = None) -> _Item:
    page_id = _identifier(page.get("id"), _PAGE_ID)
    space_id = _identifier(page.get("spaceId"), _PAGE_ID)
    row = page if attachment is None else attachment
    try:
        version = row["version"]["number"]
        modified = datetime.fromisoformat(row["version"]["createdAt"])
    except (KeyError, TypeError, ValueError):
        raise ConfluenceSourceError("Confluence returned invalid version metadata") from None
    if type(version) is not int or version < 1 or modified.tzinfo is None:
        raise ConfluenceSourceError("Confluence returned invalid version metadata")
    attachment_id = None
    if attachment is not None:
        if attachment.get("pageId") != page_id:
            raise ConfluenceSourceError("Confluence attachment has a different parent page")
        attachment_id = _identifier(attachment.get("id"), _ATTACHMENT_ID)
    page_title, title = page.get("title"), row.get("title")
    if not isinstance(page_title, str) or not isinstance(title, str):
        raise ConfluenceSourceError("Confluence returned an invalid document title")
    return _Item(
        page_id,
        space_id,
        page_title,
        title,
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
        reader_account_id: str | None = None,
        cloud_id: str | None = None,
        previous_inventory: Mapping[str, str] | None = None,
        preparation_profile: str = "default",
        download_hosts: Collection[str] = (),
        download_transport: httpx.BaseTransport | None = None,
        prepare: DocumentPreparer = prepare_document,
    ) -> None:
        self._prepare = prepare
        self._site = _site_origin(site_url)
        if cloud_id is not None and (reader_account_id is not None or not _CLOUD_ID.fullmatch(cloud_id)):
            raise ValueError("Invalid Confluence service connection identity")
        if cloud_id is None and (
            reader_account_id is None or not re.fullmatch(r"[A-Za-z0-9:_-]{1,128}", reader_account_id)
        ):
            raise ValueError("Invalid Confluence reader account ID")
        self._cloud_id = cloud_id.lower() if cloud_id is not None else None
        self._api_path = f"/ex/confluence/{self._cloud_id}" if self._cloud_id else ""
        self._api_base = f"https://api.atlassian.com{self._api_path}" if self._cloud_id else self._site
        self._reader = reader_account_id
        self._prefix = (
            service_source_prefix(site_url, connection_id)
            if reader_account_id is None
            else f"confluence:{_identifier(connection_id, _CONNECTION)}:{_host(self._site)}:"
            f"{quote(reader_account_id, safe='')}:"
        )
        self._spaces = frozenset(_identifier(space_id, _PAGE_ID) for space_id in space_ids)
        if not self._spaces:
            raise ValueError("At least one Confluence space ID is required")
        if self._cloud_id is not None and len(self._spaces) != 1:
            raise ValueError("A Confluence service connection requires one space ID")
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

    def completed_checkpoint(self) -> tuple[str | None, Mapping[str, str]]:
        inventory = self._inventory
        if inventory is None:
            raise ConfluenceSourceError("Confluence inventory has not been fully read")
        return _hash(inventory), MappingProxyType(inventory)

    def verify_reader(self) -> None:
        if self._reader is None:
            return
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

    def verify_service_tenant(self) -> None:
        if self._cloud_id is None:
            raise ConfluenceSourceError("A Confluence service connection is required")
        try:
            with self._client.stream(
                "GET",
                f"{self._site}/_edge/tenant_info",
                auth=None,
                headers={"Accept": "application/json"},
                follow_redirects=False,
                timeout=30,
            ) as response:
                if response.status_code != 200:
                    raise ConfluenceSourceError("Confluence could not verify the site Cloud ID")
                cloud_id = _response_object(response).get("cloudId")
        except (httpx.HTTPError, SSRFRejected):
            raise ConfluenceSourceError("Confluence could not verify the site Cloud ID") from None
        if not isinstance(cloud_id, str) or cloud_id.lower() != self._cloud_id:
            raise ConfluenceSourceError("The Cloud ID does not match the Confluence site")

    def probe_service_space(self) -> None:
        space_id = next(iter(self._spaces))
        self._check_service_space(space_id)
        body, _ = self._json(f"/wiki/api/v2/spaces/{space_id}/pages", {"status": "current", "limit": "1"})
        rows = body.get("results")
        if not isinstance(rows, list) or any(
            not isinstance(row, dict) or row.get("spaceId") != space_id or row.get("status") != "current"
            for row in rows
        ):
            raise ConfluenceSourceError("Confluence returned an invalid inventory for the configured space")

    def _check_service_space(self, space_id: str) -> None:
        row, _ = self._json(f"/wiki/api/v2/spaces/{space_id}")
        if row.get("id") != space_id or row.get("status") != "current":
            raise ConfluenceSourceError("Confluence did not confirm the configured space")

    def _json(self, path: str, params: Mapping[str, str] | None = None) -> tuple[dict[str, Any], str | None]:
        try:
            return self._get_json(path, params)
        except (httpx.HTTPError, SSRFRejected):
            if self._cloud_id is None:
                raise
            raise ConfluenceSourceError("Confluence request failed") from None

    def _get_json(self, path: str, params: Mapping[str, str] | None) -> tuple[dict[str, Any], str | None]:
        with self._client.stream(
            "GET",
            self._api_base + path,
            params=params,
            headers={"Accept": "application/json"},
            follow_redirects=False,
            timeout=30,
        ) as response:
            if (
                response.status_code == 404
                and self._cloud_id is None
                and path.startswith("/wiki/api/v2/spaces/")
                and not (params and "cursor" in params)
            ):
                raise ConfluenceScopeUnavailable("Confluence space is unavailable to the connected reader")
            if response.status_code != 200:
                raise ConfluenceSourceError(f"Confluence inventory or document request returned {response.status_code}")
            result = _response_object(response)
            links = result.get("_links", {})
            if not isinstance(links, dict):
                raise ConfluenceSourceError("Confluence returned invalid response links")
            next_link = response.links.get("next", {}).get("url") or links.get("next")
            if next_link is not None and not isinstance(next_link, str):
                raise ConfluenceSourceError("Confluence returned an invalid pagination URL")
            return result, next_link

    def _rows(self, path: str, **params: str) -> Iterator[Mapping[str, Any]]:
        cursors: set[str] = set()
        while True:
            body, next_link = self._json(path, {**params, "limit": "100"})
            rows = body.get("results")
            if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
                raise ConfluenceSourceError("Confluence returned an invalid inventory")
            yield from rows
            if not next_link:
                return
            next_url = urljoin(self._api_base + path, next_link)
            parsed = urlsplit(next_url)
            cursor = parse_qs(parsed.query).get("cursor", [])
            allowed_paths = {path, self._api_path + path}
            if (
                _host(next_url) != urlsplit(self._api_base).hostname
                or parsed.path not in allowed_paths
                or len(cursor) != 1
            ):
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
                if self._cloud_id is not None:
                    self._check_service_space(space_id)
                for row in self._rows(f"/wiki/api/v2/spaces/{space_id}/pages", status="current"):
                    page = _item(row)
                    if page.space_id != space_id or row.get("status") != "current":
                        raise ConfluenceSourceError("Confluence returned a page outside its requested space or status")
                    if self._admits_page is not None and self._admits_page(row) is not True:
                        continue
                    self._include(items, page)
                    if self._cloud_id is not None:
                        continue
                    for attachment in self._rows(f"/wiki/api/v2/pages/{page.page_id}/attachments", status="current"):
                        suffix = Path(str(attachment.get("title") or "")).suffix.lower()
                        if attachment.get("status") != "current" or suffix[1:] not in TIER1_EXTENSIONS:
                            continue
                        self._include(items, _item(row, attachment))
                if self._cloud_id is not None:
                    self._check_service_space(space_id)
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
