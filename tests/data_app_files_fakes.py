from __future__ import annotations

from collections.abc import Iterator


class InMemoryFilesStore:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.md5s: dict[str, str] = {}
        self.fail_put = False
        self.fail_delete = False
        self.deleted: list[str] = []
        self.closed_streams = 0

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        if self.fail_put:
            raise RuntimeError("simulated put failure")
        self.objects[key] = bytes(data)
        self.md5s[key] = md5

    def delete_object(self, key: str) -> None:
        if self.fail_delete:
            raise RuntimeError("simulated delete failure")
        self.deleted.append(key)
        self.objects.pop(key, None)

    def open_stream(self, key: str, *, chunk_size: int = 1 << 20) -> Iterator[bytes] | None:
        if key not in self.objects:
            return None
        data = self.objects[key]
        store = self

        def _chunks() -> Iterator[bytes]:
            try:
                for i in range(0, len(data), 7):
                    yield data[i : i + 7]
            finally:
                store.closed_streams += 1

        return _chunks()

    def get_bytes(self, key: str) -> bytes | None:
        return self.objects.get(key)
