from __future__ import annotations

from datetime import UTC, datetime


class NotFound(Exception):
    code = 404


class RangeNotSatisfiable(Exception):
    code = 416


class FakeReader:
    def __init__(self, objects: dict, name: str):
        self._objects = objects
        self._name = name
        self._pos = 0
        self.closed = False
        self.reads = 0

    def read(self, n: int) -> bytes:
        self.reads += 1
        if self._name not in self._objects:
            raise NotFound(self._name)
        chunk = self._objects[self._name][0][self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk

    def close(self) -> None:
        self.closed = True


class FakeBlob:
    def __init__(self, store: dict, name: str):
        self._store = store
        self.name = name
        self.metadata = None
        self.updated = None

    def upload_from_string(self, data, **kwargs):
        self._put(bytes(data))

    def upload_from_filename(self, path, **kwargs):
        with open(path, "rb") as fh:
            self._put(fh.read())

    def _put(self, data: bytes):
        self._store[self.name] = (data, dict(self.metadata or {}), datetime.now(UTC).replace(tzinfo=None))

    def download_as_bytes(self, start=None, end=None, **kwargs):
        if self.name not in self._store:
            raise NotFound(self.name)
        data = self._store[self.name][0]
        if start is None and end is None:
            return data
        first = start or 0
        if first >= len(data) and data:
            raise RangeNotSatisfiable(self.name)
        return data[first : (end + 1) if end is not None else None]

    def delete(self, **kwargs):
        if self.name not in self._store:
            raise NotFound(self.name)
        del self._store[self.name]

    def open(self, mode, chunk_size=None, **kwargs):
        self._open_kwargs.append(kwargs)
        reader = FakeReader(self._store, self.name)
        self._readers.append(reader)
        return reader


class FakeBucket:
    def __init__(self, client, name):
        self._client = client
        self.name = name

    def blob(self, name):
        blob = FakeBlob(self._client.objects, name)
        blob._readers = self._client.readers
        blob._open_kwargs = self._client.open_kwargs
        return blob

    def get_blob(self, name, **kwargs):
        if name not in self._client.objects:
            return None
        data, metadata, updated = self._client.objects[name]
        blob = self.blob(name)
        blob.metadata = metadata or None
        blob.updated = updated
        return blob


class FakeCredentials:
    service_account_email = "agnes-vm@proj.iam.gserviceaccount.com"


class FakeClient:
    def __init__(self):
        self.objects: dict = {}
        self.readers: list[FakeReader] = []
        self.open_kwargs: list[dict] = []
        self._credentials = FakeCredentials()

    def bucket(self, name):
        return FakeBucket(self, name)

    def list_blobs(self, bucket, prefix="", **kwargs):
        return iter([FakeBlob(self.objects, n) for n in sorted(self.objects) if n.startswith(prefix)])
