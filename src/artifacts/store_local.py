from __future__ import annotations

import contextlib
import json
import os
import secrets
import shutil
import stat
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import IO

from src.object_store import PresignNotSupported, hash_file_md5

_READ_CHUNK_BYTES = 1024 * 1024
_PART_SUFFIX = ".part"
_MD5_SUFFIX = ".md5"


class InvalidObjectKey(ValueError):
    pass


def key_segments(value: str, *, what: str = "object key") -> list[str]:
    if "\x00" in value or "\\" in value:
        raise InvalidObjectKey(f"{what} contains a forbidden character")
    if value.startswith("/"):
        raise InvalidObjectKey(f"{what} must be relative")
    parts = [part for part in value.split("/") if part]
    if any(part.startswith(".") for part in parts):
        raise InvalidObjectKey(f"{what} has a segment starting with '.'")
    return parts


def _fsync_directory(directory: Path) -> None:
    with contextlib.suppress(OSError):
        fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _fingerprint(st: os.stat_result) -> dict[str, int]:
    return {"ino": st.st_ino, "size": st.st_size, "mtime_ns": st.st_mtime_ns}


class _FileChunks:
    def __init__(self, handle: IO[bytes], chunk_size: int) -> None:
        self._handle: IO[bytes] | None = handle
        self._chunk_size = chunk_size

    def __iter__(self) -> _FileChunks:
        return self

    def __next__(self) -> bytes:
        if self._handle is None:
            raise StopIteration
        chunk = self._handle.read(self._chunk_size)
        if not chunk:
            self.close()
            raise StopIteration
        return chunk

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle is not None:
            handle.close()

    def __del__(self) -> None:
        self.close()


class LocalDiskObjectStore:
    can_presign = False

    def __init__(self, root: str | Path, *, prefix: str = "") -> None:
        self.root = Path(os.path.realpath(root))
        self.prefix = "/".join(key_segments(prefix, what="prefix"))
        self._base = self.root.joinpath(*self.prefix.split("/")) if self.prefix else self.root

    def _contain(self, path: Path) -> None:
        resolved = Path(os.path.realpath(path))
        if resolved != self.root and not resolved.is_relative_to(self.root):
            raise InvalidObjectKey("object key resolves outside the store root")

    def _path(self, key: str) -> Path:
        parts = key_segments(key)
        if not parts:
            raise InvalidObjectKey("object key is empty")
        path = self._base.joinpath(*parts)
        self._contain(path)
        return path

    @staticmethod
    def _sidecar(path: Path) -> Path:
        return path.with_name(f".{path.name}{_MD5_SUFFIX}")

    @staticmethod
    def _temp_for(path: Path) -> Path:
        return path.with_name(f".{path.name}.{secrets.token_hex(8)}{_PART_SUFFIX}")

    def _replace_atomically(self, path: Path, fill: Callable[[IO[bytes]], object]) -> os.stat_result:
        temp = self._temp_for(path)
        try:
            with open(temp, "xb") as handle:
                fill(handle)
                handle.flush()
                os.fsync(handle.fileno())
                written = os.fstat(handle.fileno())
            os.replace(temp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                temp.unlink()
            raise
        return written

    def _write(self, path: Path, md5: str, fill: Callable[[IO[bytes]], object]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._contain(path)
        written = self._replace_atomically(path, fill)
        record = json.dumps({"md5": md5, **_fingerprint(written)}).encode()
        self._replace_atomically(self._sidecar(path), lambda handle: handle.write(record))
        _fsync_directory(path.parent)

    def _regular_stat(self, path: Path) -> os.stat_result | None:
        try:
            st = path.stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        return st if stat.S_ISREG(st.st_mode) else None

    def _open(self, path: Path) -> IO[bytes] | None:
        if self._regular_stat(path) is None:
            return None
        try:
            return open(path, "rb")
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            return None

    def presign_get(self, key: str, ttl_s: int = 900) -> str:
        raise PresignNotSupported("the local-disk object store cannot presign; downloads stream through Agnes")

    def put_file(self, local_path: str | Path, key: str, md5: str) -> None:
        path = self._path(key)
        with open(local_path, "rb") as source:
            self._write(path, md5, lambda handle: shutil.copyfileobj(source, handle, _READ_CHUNK_BYTES))

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        path = self._path(key)
        self._write(path, md5, lambda handle: handle.write(data))

    def head_md5(self, key: str) -> str | None:
        path = self._path(key)
        st = self._regular_stat(path)
        if st is None:
            return None
        try:
            record = json.loads(self._sidecar(path).read_bytes())
        except (OSError, ValueError):
            record = None
        if isinstance(record, dict) and {k: record.get(k) for k in ("ino", "size", "mtime_ns")} == _fingerprint(st):
            return str(record.get("md5"))
        try:
            return hash_file_md5(path)
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
            return None

    def get_bytes(self, key: str) -> bytes | None:
        handle = self._open(self._path(key))
        if handle is None:
            return None
        with handle:
            return handle.read()

    def open_stream(self, key: str, *, chunk_size: int = _READ_CHUNK_BYTES) -> Iterator[bytes] | None:
        handle = self._open(self._path(key))
        if handle is None:
            return None
        return _FileChunks(handle, chunk_size)

    def iter_bytes(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        handle = self._open(self._path(key))
        if handle is None:
            raise KeyError(key)
        with handle:
            while chunk := handle.read(chunk_size):
                yield chunk

    def last_modified(self, key: str) -> datetime | None:
        st = self._regular_stat(self._path(key))
        if st is None:
            return None
        return datetime.fromtimestamp(st.st_mtime, UTC)

    def delete_object(self, key: str) -> None:
        path = self._path(key)
        if self._regular_stat(path) is not None:
            with contextlib.suppress(FileNotFoundError):
                path.unlink()
        with contextlib.suppress(FileNotFoundError, NotADirectoryError):
            self._sidecar(path).unlink()

    def list_keys(self, prefix: str) -> Iterator[str]:
        parts = key_segments(prefix.rsplit("/", 1)[0] if "/" in prefix else "", what="prefix")
        wanted = "/".join([part for part in prefix.split("/") if part])
        if prefix.endswith("/") and wanted:
            wanted += "/"
        start = self._base.joinpath(*parts)
        self._contain(start)
        yield from self._walk(start, "/".join(parts), wanted)

    def _walk(self, directory: Path, relative: str, wanted: str) -> Iterator[str]:
        try:
            with os.scandir(directory) as entries:
                listed = [
                    (entry.name + "/" if entry.is_dir(follow_symlinks=False) else entry.name, entry)
                    for entry in entries
                    if not entry.name.startswith(".")
                ]
        except (FileNotFoundError, NotADirectoryError):
            return
        for _, entry in sorted(listed, key=lambda item: item[0]):
            key = f"{relative}/{entry.name}" if relative else entry.name
            if entry.is_dir(follow_symlinks=False):
                if (key + "/").startswith(wanted) or wanted.startswith(key + "/"):
                    yield from self._walk(Path(entry.path), key, wanted)
            elif entry.is_file(follow_symlinks=False) and key.startswith(wanted):
                yield key

    def sweep_stale_parts(self, older_than_seconds: float) -> int:
        cutoff = time.time() - older_than_seconds
        swept = 0
        for directory, _dirs, files in os.walk(self._base, followlinks=False):
            for name in files:
                if not (name.startswith(".") and name.endswith(_PART_SUFFIX)):
                    continue
                path = Path(directory) / name
                try:
                    if path.lstat().st_mtime < cutoff:
                        path.unlink()
                        swept += 1
                except OSError:
                    continue
        return swept
