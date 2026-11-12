"""In-memory doubles for the Artifacts service tests.

The service's whole storage discipline is "database row first, blob second,
and never a live row pointing at a blob that is not there" (spec §6), so the
interesting tests are the ones where the upload FAILS. A real bucket cannot
be made to fail on demand; this fake can (``fail_put``), which is why the
object store is injected into :class:`src.artifacts.service.ArtifactsService`
rather than reached through its module factory.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path


class FakeObjectStore:
    """A dict with the :class:`src.object_store.ObjectStore` protocol on it."""

    can_presign = True

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.modified: dict[str, datetime] = {}
        #: Flip to make every subsequent ``put_bytes``/``put_file`` raise.
        self.fail_put = False
        #: Keys this store was asked to delete, in order — the two-phase
        #: cleanup path is only observable as a delete attempt.
        self.deleted: list[str] = []

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        if self.fail_put:
            raise RuntimeError("boom")
        self.objects[key] = bytes(data)
        self.modified[key] = datetime.now(UTC)

    def put_file(self, local_path: str | Path, key: str, md5: str) -> None:
        if self.fail_put:
            raise RuntimeError("boom")
        self.objects[key] = Path(local_path).read_bytes()
        self.modified[key] = datetime.now(UTC)

    def get_bytes(self, key: str) -> bytes | None:
        return self.objects.get(key)

    def iter_bytes(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        if key not in self.objects:
            raise KeyError(key)
        data = self.objects[key]
        return iter(data[i : i + chunk_size] for i in range(0, max(len(data), 1), chunk_size))

    def iter_range(self, key: str, start: int, end_inclusive: int, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        if key not in self.objects:
            raise KeyError(key)
        data = self.objects[key][start : end_inclusive + 1]
        return iter(data[i : i + chunk_size] for i in range(0, len(data), chunk_size))

    def open_stream(self, key: str, *, chunk_size: int = 1 << 20) -> Iterator[bytes] | None:
        if key not in self.objects:
            return None
        return self.iter_bytes(key, chunk_size)

    def delete_object(self, key: str) -> None:
        self.deleted.append(key)
        self.objects.pop(key, None)

    def list_keys(self, prefix: str) -> Iterator[str]:
        return iter([k for k in sorted(self.objects) if k.startswith(prefix)])

    def presign_get(self, key: str, ttl_s: int = 900) -> str:
        return f"https://signed.example/{key}?ttl={ttl_s}"

    def head_md5(self, key: str) -> str | None:
        return None

    def last_modified(self, key: str) -> datetime | None:
        return self.modified.get(key) if key in self.objects else None
