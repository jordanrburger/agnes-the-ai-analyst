from __future__ import annotations

import contextlib
import threading
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from src.object_store import PresignNotSupported, _MD5_METADATA_KEY, _READ_CHUNK_BYTES, _normalize_key

GCS_MISSING_MSG = (
    "google-cloud-storage is required for artifacts.object_store.backend 'gcs'; pip install 'agnes[server]'"
)


def gcs_library_available() -> bool:
    try:
        from google.cloud import storage  # noqa: F401
    except ImportError:
        return False
    return True


def _is_not_found(exc: Exception) -> bool:
    return getattr(exc, "code", None) == 404


def _is_unsatisfiable_range(exc: Exception) -> bool:
    return getattr(exc, "code", None) == 416


class GcsObjectStore:
    can_presign = False

    def __init__(self, *, bucket: str, prefix: str = "", timeout_s: float | None = None, client: Any = None) -> None:
        self.bucket = bucket
        self.prefix = _normalize_key(prefix, "")
        self._timeout_s = timeout_s
        self._client = client
        self._lock = threading.Lock()

    def _storage_client(self) -> Any:
        if self._client is None:
            with self._lock:
                if self._client is None:
                    try:
                        from google.cloud import storage
                    except ImportError as exc:
                        raise RuntimeError(GCS_MISSING_MSG) from exc
                    self._client = storage.Client()
        return self._client

    def _bucket(self) -> Any:
        return self._storage_client().bucket(self.bucket)

    def _key(self, key: str) -> str:
        return _normalize_key(self.prefix, key)

    def _call_kwargs(self) -> dict:
        return {"timeout": self._timeout_s} if self._timeout_s is not None else {}

    @property
    def identity(self) -> str | None:
        credentials = getattr(self._client, "_credentials", None)
        email = getattr(credentials, "service_account_email", None)
        if isinstance(email, str) and email and email != "default":
            return email
        return None

    def presign_get(self, key: str, ttl_s: int = 900) -> str:
        raise PresignNotSupported("the gcs backend cannot presign; downloads stream through Agnes")

    def put_file(self, local_path: str | Path, key: str, md5: str) -> None:
        blob = self._bucket().blob(self._key(key))
        blob.metadata = {_MD5_METADATA_KEY: md5}
        blob.upload_from_filename(str(local_path), **self._call_kwargs())

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        blob = self._bucket().blob(self._key(key))
        blob.metadata = {_MD5_METADATA_KEY: md5}
        blob.upload_from_string(data, **self._call_kwargs())

    def _get_blob(self, key: str) -> Any:
        return self._bucket().get_blob(self._key(key), **self._call_kwargs())

    def head_md5(self, key: str) -> str | None:
        blob = self._get_blob(key)
        if blob is None:
            return None
        value = (blob.metadata or {}).get(_MD5_METADATA_KEY)
        return str(value) if value is not None else None

    def last_modified(self, key: str) -> datetime | None:
        blob = self._get_blob(key)
        if blob is None or blob.updated is None:
            return None
        updated = blob.updated
        return updated.replace(tzinfo=UTC) if updated.tzinfo is None else updated.astimezone(UTC)

    def get_bytes(self, key: str) -> bytes | None:
        try:
            return bytes(self._bucket().blob(self._key(key)).download_as_bytes(**self._call_kwargs()))
        except Exception as exc:
            if _is_not_found(exc):
                return None
            raise

    def _reader_chunks(self, blob: Any, key: str, chunk_size: int) -> Iterator[bytes]:
        reader = None
        try:
            reader = blob.open("rb", chunk_size=max(chunk_size, 256 * 1024), **self._call_kwargs())
            while True:
                chunk = reader.read(chunk_size)
                if not chunk:
                    return
                yield bytes(chunk)
        except Exception as exc:
            if _is_not_found(exc):
                raise KeyError(key) from exc
            raise
        finally:
            if reader is not None:
                with contextlib.suppress(Exception):
                    reader.close()

    def open_stream(self, key: str, *, chunk_size: int = _READ_CHUNK_BYTES) -> Iterator[bytes] | None:
        blob = self._get_blob(key)
        if blob is None:
            return None
        return self._reader_chunks(blob, key, chunk_size)

    def iter_bytes(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        blob = self._get_blob(key)
        if blob is None:
            raise KeyError(key)
        yield from self._reader_chunks(blob, key, chunk_size)

    def iter_range(
        self, key: str, start: int, end_inclusive: int, chunk_size: int = _READ_CHUNK_BYTES
    ) -> Iterator[bytes]:
        if start < 0 or end_inclusive < start:
            raise ValueError("invalid byte range")
        blob = self._get_blob(key)
        if blob is None:
            raise KeyError(key)
        remaining = end_inclusive - start + 1
        offset = start
        try:
            while remaining > 0:
                size = min(chunk_size, remaining)
                chunk = bytes(
                    blob.download_as_bytes(start=offset, end=offset + size - 1, **self._call_kwargs())
                )
                if not chunk:
                    return
                offset += len(chunk)
                remaining -= len(chunk)
                yield chunk
        except KeyError:
            raise
        except Exception as exc:
            if _is_not_found(exc):
                raise KeyError(key) from exc
            if _is_unsatisfiable_range(exc):
                return
            raise

    def delete_object(self, key: str) -> None:
        try:
            self._bucket().blob(self._key(key)).delete(**self._call_kwargs())
        except Exception as exc:
            if not _is_not_found(exc):
                raise

    def list_keys(self, prefix: str) -> Iterator[str]:
        full = self._key(prefix)
        if (prefix.endswith("/") or not prefix.strip("/")) and full and not full.endswith("/"):
            full += "/"
        for blob in self._storage_client().list_blobs(self.bucket, prefix=full, **self._call_kwargs()):
            name = blob.name
            yield name[len(self.prefix) + 1 :] if self.prefix and name.startswith(self.prefix + "/") else name
