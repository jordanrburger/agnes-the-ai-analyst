from __future__ import annotations

import re
from collections.abc import Iterable, Iterator
from itertools import groupby
from datetime import UTC, datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

from src.ingest.source_sync import IncomingDocument, SourceChange


class LoaderDocument(Protocol):
    page_content: str
    metadata: dict[str, Any]


class Loader(Protocol):
    def lazy_load(self) -> Iterable[LoaderDocument]: ...


class MissingDocumentId(ValueError):
    pass


class DuplicateDocumentId(ValueError):
    pass


class UnsafeDeletion(ValueError):
    pass


_UNSAFE_FILENAME = re.compile(r"[\x00-\x1f\x7f/\\]+")
MAX_TITLE_CHARS = 120


class LangChainSource:
    def __init__(
        self,
        loader: Loader,
        collection_id: str,
        prefix: str,
        *,
        id_key: str = "source",
        title_key: str | None = None,
        modified_key: str | None = None,
        max_delete_share: float = 0.5,
        guard_floor: int = 10,
        allow_mass_delete: bool = False,
    ) -> None:
        if not prefix or ":" in prefix:
            raise ValueError("prefix must be non-empty and must not contain ':'")
        self._loader = loader
        self._prefix = f"{prefix}:"
        self._id_key = id_key
        self._title_key = title_key
        self._modified_key = modified_key
        self._max_delete_share = max_delete_share
        self._guard_floor = guard_floor
        self._allow_mass_delete = allow_mass_delete
        self._collection_id = collection_id
        self._pending: dict[str, IncomingDocument] = {}

    def changes(self, cursor: str | None) -> Iterator[SourceChange]:
        from src.repositories import corpus_file_sources_repo

        stored = corpus_file_sources_repo().stable_ids(self._collection_id, self._prefix)
        seen: set[str] = set()
        for document in self._documents():
            if document.stable_id in seen:
                raise DuplicateDocumentId(document.stable_id)
            seen.add(document.stable_id)
            self._pending[document.stable_id] = document
            yield SourceChange(document.stable_id)
        if seen:
            gone = sorted(stored - seen)
            if self._refuses(len(stored), len(gone)):
                raise UnsafeDeletion(
                    f"{len(gone)} of {len(stored)} stored documents under {self._prefix} are missing from the listing"
                )
            for stable_id in gone:
                yield SourceChange(stable_id, deleted=True)

    def _refuses(self, stored: int, gone: int) -> bool:
        if self._allow_mass_delete or stored < self._guard_floor:
            return False
        return gone > self._max_delete_share * stored

    def download(self, stable_id: str) -> IncomingDocument:
        return self._pending.pop(stable_id)

    def _documents(self) -> Iterator[IncomingDocument]:
        for source, group in groupby(self._loader.lazy_load(), key=self._source_of):
            items = list(group)
            yield self._build(source, [item.page_content for item in items], items[0])

    def _source_of(self, item: LoaderDocument) -> str:
        value = item.metadata.get(self._id_key)
        if not value:
            raise MissingDocumentId(f"a loaded document has no '{self._id_key}' in its metadata")
        return _canonical(str(value))

    def _build(self, source: str, parts: list[str], head: LoaderDocument) -> IncomingDocument:
        path = f"{self._prefix[:-1]}/{source.split('://', 1)[-1].strip('/')}"
        return IncomingDocument(
            stable_id=f"{self._prefix}{source}",
            path=path,
            filename=self._title_of(head) or path.rsplit("/", 1)[-1],
            markdown="\n\n".join(parts),
            source_url=source if source.startswith(("http://", "https://")) else None,
            modified_at=self._modified_of(head),
        )

    def _title_of(self, item: LoaderDocument) -> str:
        title = _UNSAFE_FILENAME.sub(" ", str(item.metadata.get(self._title_key) or "")).strip()
        return title[:MAX_TITLE_CHARS].strip()

    def _modified_of(self, item: LoaderDocument) -> datetime | None:
        value = item.metadata.get(self._modified_key)
        if isinstance(value, str):
            try:
                value = datetime.fromisoformat(value.strip())
            except ValueError:
                return None
        if not isinstance(value, datetime):
            return None
        return value if value.tzinfo else value.replace(tzinfo=UTC)


def _canonical(source: str) -> str:
    parts = urlsplit(source)
    if not parts.scheme or "://" not in source:
        return source
    return f"{parts.scheme}://{parts.netloc.rsplit('@', 1)[-1]}{parts.path}"
