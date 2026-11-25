from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx

from src.corpus_allowlist import MAX_UPLOAD_BYTES, TIER1_EXTENSIONS
from src.ingest.document_preparation import DocumentPreparer, prepare_document
from src.ingest.source_sync import IncomingDocument
from src.net.ssrf_safe_client import PrivateNetworks, SSRFGuardTransport


class DominoSourceError(ValueError):
    pass


@dataclass(frozen=True)
class DominoScope:
    origin: str
    data_source: str
    view: str
    form: str
    mode: str
    title_field: str
    body_field: str
    business_key_field: str | None = None
    metadata_fields: tuple[str, ...] = ()
    include_attachments: bool = True


def _origin(value: str) -> str:
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.password is not None:
        raise DominoSourceError("Domino requires an HTTPS origin")
    if url.path not in ("", "/") or url.query or url.fragment or "\\" in value or any(ord(c) <= 32 for c in value):
        raise DominoSourceError("Domino requires an HTTPS origin without a path")
    return str(httpx.URL(value)).rstrip("/")


def _text(value: object, description: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DominoSourceError(f"Missing or invalid Domino {description}")
    return value.strip()


def _segment(value: object) -> str:
    name = _text(value, "path component")
    if name in (".", "..") or any(c in "/\\%" or ord(c) < 32 or ord(c) == 127 for c in name):
        raise DominoSourceError("Unsupported Domino path component")
    return quote(name, safe="")


def _unid(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Fa-f0-9]{32}", value):
        raise DominoSourceError("Missing or invalid Domino document UNID")
    return value.upper()


def _object(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise DominoSourceError("Malformed Domino response")
    return value


def _body(value: object) -> str:
    if isinstance(value, dict):
        if value.get("type") != "text/markdown" or value.get("encoding") != "PLAIN":
            raise DominoSourceError("Unsupported Domino rich text format")
        value = value.get("content")
    return _text(value, "body")


def _chunks(response: httpx.Response, limit: int) -> Iterator[bytes]:
    response.raise_for_status()
    size = 0
    for block in response.iter_bytes(64 * 1024):
        size += len(block)
        if size > limit:
            raise DominoSourceError("Domino response exceeds the byte limit")
        yield block


class DominoReader:
    def __init__(
        self,
        scope: DominoScope,
        *,
        credential_origin: str,
        token: str,
        expected_subject: str,
        transport: httpx.BaseTransport | None = None,
        prepare: DocumentPreparer = prepare_document,
        private_networks: PrivateNetworks = "refuse",
        page_size: int = 100,
    ) -> None:
        self.origin = _origin(scope.origin)
        if self.origin != _origin(credential_origin):
            raise DominoSourceError("Domino credential belongs to a different origin")
        if not 1 <= page_size <= 1000:
            raise DominoSourceError("Domino page size must be between 1 and 1000")
        self.scope = scope
        self.view = _segment(scope.view)
        if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
            raise DominoSourceError("Invalid Domino delegated access token")
        self.token = token
        self.expected_subject = _text(expected_subject, "delegated reader identity")
        self.transport = transport
        self.prepare = prepare
        self.private_networks = private_networks
        self.page_size = page_size

    def _get(self, client: httpx.Client, route: str, **params: Any) -> Any:
        with client.stream("GET", route, params=params) as response:
            return json.loads(b"".join(_chunks(response, 16 * 1024 * 1024)))

    def documents(self) -> Iterator[IncomingDocument]:
        try:
            yield from self._documents()
            return
        except httpx.HTTPStatusError as exc:
            detail = f"Domino returned HTTP {exc.response.status_code}"
        except httpx.HTTPError:
            detail = "Domino could not complete the authorized request"
        raise DominoSourceError(detail)

    def _documents(self) -> Iterator[IncomingDocument]:
        transport = self.transport or SSRFGuardTransport(https_only=True, private_networks=self.private_networks)
        with httpx.Client(
            base_url=self.origin + "/api/v1/",
            transport=transport,
            headers={"Authorization": "Bearer " + self.token},
            follow_redirects=False,
            trust_env=False,
            timeout=30,
        ) as client:
            identity = _object(self._get(client, "userinfo"))
            if identity.get("sub") != self.expected_subject:
                raise DominoSourceError("Delegated Domino token identifies a different reader")
            seen_unids: set[str] = set()
            seen_records: set[str] = set()
            start = 0
            while True:
                rows = self._get(
                    client,
                    f"lists/{self.view}",
                    dataSource=self.scope.data_source,
                    start=start,
                    count=self.page_size,
                    documents="false",
                    meta="true",
                )
                if not isinstance(rows, list) or len(rows) > self.page_size:
                    raise DominoSourceError("Unexpected Domino view page")
                if not rows:
                    return
                for row in rows:
                    unid = _unid(_object(row).get("@unid"))
                    if unid in seen_unids:
                        raise DominoSourceError("Duplicate Domino view row during pagination")
                    seen_unids.add(unid)
                    yield from self._record(client, unid, seen_records)
                start += len(rows)

    def _record(self, client: httpx.Client, unid: str, seen_records: set[str]) -> Iterator[IncomingDocument]:
        params = {
            "dataSource": self.scope.data_source,
            "mode": self.scope.mode,
            "richTextAs": "markdown",
            "meta": "true",
        }
        route = f"document/{unid}"
        try:
            row = _object(self._get(client, route, **params))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (403, 404):
                return
            raise
        if _text(row.get("Form"), "form") != self.scope.form:
            return
        meta = _object(row.get("@meta"))
        if _unid(meta.get("unid")) != unid:
            raise DominoSourceError("Domino document identity changed during reading")
        revision = _text(meta.get("revision"), "revision")
        key_field = self.scope.business_key_field
        key = "business:" + _text(row.get(key_field), "business key") if key_field else "unid:" + unid
        source_id = (
            "domino:"
            + hashlib.sha256(
                json.dumps([self.origin, self.scope.data_source, key], ensure_ascii=False).encode()
            ).hexdigest()
        )
        if source_id in seen_records:
            raise DominoSourceError("Multiple visible Domino records have the same business key")
        seen_records.add(source_id)
        title = _text(row.get(self.scope.title_field), "title")
        name = re.sub(r"[\x00-\x1f\x7f/\\]", "_", title)[:180].strip(". ") or unid
        body = _body(row.get(self.scope.body_field))
        lines = [f"# {title}", ""]
        for field in self.scope.metadata_fields:
            raw = row.get(field)
            value = (
                ", ".join(_text(v, "metadata value") for v in raw)
                if isinstance(raw, list)
                else _text(raw, "metadata value")
            )
            lines.append(f"{field}: {value}")
        if self.scope.metadata_fields:
            lines.append("")
        lines.append(body)
        markdown = "\n".join(lines)
        changed = datetime.fromisoformat(_text(meta.get("lastmodified"), "modification time"))
        if changed.tzinfo is None:
            raise DominoSourceError("Domino modification time lacks a timezone")
        source_url = (
            self.origin
            + "/api/v1/"
            + route
            + "?"
            + urlencode({"dataSource": self.scope.data_source, "mode": self.scope.mode})
        )
        parent = IncomingDocument(
            source_id,
            source_id.split(":")[1] + "/" + name + ".md",
            name + ".md",
            markdown,
            source_url=source_url,
            modified_at=changed,
        )
        pending = [parent]
        remaining = MAX_UPLOAD_BYTES - len(markdown.encode())
        if remaining < 0:
            raise DominoSourceError("Domino record exceeds the byte limit")
        if self.scope.include_attachments:
            for attachment in self._attachments(client, unid, source_id, changed, source_url):
                remaining -= len(attachment.markdown.encode())
                if remaining < 0:
                    raise DominoSourceError("Domino record exceeds the byte limit")
                pending.append(attachment)
        current = _object(self._get(client, route, **params))
        if current != row:
            current_meta = _object(current.get("@meta"))
            fields = ["Form", self.scope.body_field, self.scope.title_field, *self.scope.metadata_fields]
            if key_field:
                fields.append(key_field)
            if (
                _unid(current_meta.get("unid")) != unid
                or current_meta.get("revision") != revision
                or any(current.get(field) != row.get(field) for field in fields)
            ):
                raise DominoSourceError("Domino document changed during preparation")
        yield from pending

    def _attachments(
        self, client: httpx.Client, unid: str, source_id: str, modified_at: datetime, source_url: str
    ) -> Iterator[IncomingDocument]:
        params = {"dataSource": self.scope.data_source}
        manifest = _object(self._get(client, f"attachmentnames/{unid}", **params))
        names = manifest.get("Files")
        if not isinstance(names, list):
            raise DominoSourceError("Domino attachment inventory is incomplete")
        seen = set()
        remaining = MAX_UPLOAD_BYTES
        for name in names:
            encoded = _segment(name)
            if encoded in seen:
                raise DominoSourceError("Duplicate Domino attachment")
            seen.add(encoded)
            extension = Path(name).suffix.lower()
            if extension.lstrip(".") not in TIER1_EXTENSIONS:
                raise DominoSourceError("Unsupported Domino attachment format")
            with TemporaryDirectory(prefix="agnes-domino-") as tmp:
                filename = Path(tmp) / ("attachment" + extension)
                with client.stream("GET", f"attachments/{unid}/{encoded}", params=params) as response:
                    with filename.open("wb") as destination:
                        destination.writelines(_chunks(response, remaining))
                    remaining -= filename.stat().st_size
                    mime = response.headers.get("Content-Type", "application/octet-stream")
                digest = None
                if extension == ".xlsx":
                    with filename.open("rb") as original:
                        digest = hashlib.file_digest(original, "sha256").hexdigest()
                result = self.prepare(filename, mime, source_path=name)
            markdown = _text(result.markdown, "attachment text")
            yield IncomingDocument(
                source_id + ":attachment:" + encoded,
                source_id.split(":")[1] + "/attachments/" + name,
                name,
                markdown,
                source_url=source_url,
                modified_at=modified_at,
                image_count=result.image_count,
                source_sha256=digest,
                workbook_evidence=result.workbook_evidence,
            )
