from __future__ import annotations

import contextlib
import errno
import hashlib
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

from src.object_store import PresignNotSupported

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


_CLOEXEC = getattr(os, "O_CLOEXEC", 0)
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | _CLOEXEC
_READ_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | _CLOEXEC
_CREATE_FLAGS = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | _CLOEXEC


def _is_symlink_at(parent: int, name: str) -> bool:
    try:
        return stat.S_ISLNK(os.stat(name, dir_fd=parent, follow_symlinks=False).st_mode)
    except OSError:
        return False


def _open_subdirectory(parent: int, name: str) -> int | None:
    try:
        return os.open(name, _DIRECTORY_FLAGS, dir_fd=parent)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno not in (errno.ELOOP, errno.ENOTDIR):
            raise
        if _is_symlink_at(parent, name):
            raise InvalidObjectKey("object key passes through a symbolic link") from exc
        return None


def _regular_stat_at(parent: int, name: str) -> os.stat_result | None:
    try:
        st = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except (FileNotFoundError, NotADirectoryError):
        return None
    return st if stat.S_ISREG(st.st_mode) else None


def _open_regular_at(parent: int, name: str) -> IO[bytes] | None:
    try:
        fd = os.open(name, _READ_FLAGS, dir_fd=parent)
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            return None
        raise
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    os.set_blocking(fd, True)
    return os.fdopen(fd, "rb")


def _sidecar_name(name: str) -> str:
    return f".{name}{_MD5_SUFFIX}"


def _read_sidecar_at(parent: int, name: str) -> object:
    try:
        handle = _open_regular_at(parent, _sidecar_name(name))
        if handle is None:
            return None
        with handle:
            return json.loads(handle.read())
    except (OSError, ValueError):
        return None


def _md5_of(handle: IO[bytes]) -> str:
    digest = hashlib.md5(usedforsecurity=False)
    while chunk := handle.read(_READ_CHUNK_BYTES):
        digest.update(chunk)
    return digest.hexdigest()


def _replace_atomically_at(parent: int, name: str, fill: Callable[[IO[bytes]], object]) -> os.stat_result:
    temp = f".{name}.{secrets.token_hex(8)}{_PART_SUFFIX}"
    fd = os.open(temp, _CREATE_FLAGS, 0o666, dir_fd=parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            fill(handle)
            handle.flush()
            os.fsync(handle.fileno())
            written = os.fstat(handle.fileno())
        os.replace(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temp, dir_fd=parent)
        raise
    return written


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


def _sweep_stale_parts_under(base: int, cutoff: float) -> int:
    swept = 0
    for _directory, _dirs, files, dir_fd in os.fwalk(".", dir_fd=base, follow_symlinks=False):
        for name in files:
            if not (name.startswith(".") and name.endswith(_PART_SUFFIX)):
                continue
            try:
                if os.stat(name, dir_fd=dir_fd, follow_symlinks=False).st_mtime < cutoff:
                    os.unlink(name, dir_fd=dir_fd)
                    swept += 1
            except OSError:
                continue
    return swept


class LocalDiskObjectStore:
    can_presign = False

    def __init__(self, root: str | Path, *, prefix: str = "") -> None:
        self.root = Path(os.path.realpath(root))
        self.prefix = "/".join(key_segments(prefix, what="prefix"))
        self._prefix_parts = self.prefix.split("/") if self.prefix else []

    def _locate(self, key: str) -> tuple[list[str], str]:
        parts = key_segments(key)
        if not parts:
            raise InvalidObjectKey("object key is empty")
        return [*self._prefix_parts, *parts[:-1]], parts[-1]

    def _open_root(self, *, create: bool) -> int | None:
        if create:
            self.root.mkdir(parents=True, exist_ok=True)
        try:
            return os.open(self.root, _DIRECTORY_FLAGS)
        except FileNotFoundError:
            if create:
                raise
            return None
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR) and os.path.islink(self.root):
                raise InvalidObjectKey("the store root was replaced by a symbolic link") from exc
            if exc.errno == errno.ENOTDIR and not create:
                return None
            raise

    @contextlib.contextmanager
    def _directory(self, segments: list[str], *, create: bool = False) -> Iterator[int | None]:
        fd = self._open_root(create=create)
        try:
            for name in segments:
                if fd is None:
                    break
                if create:
                    with contextlib.suppress(FileExistsError):
                        os.mkdir(name, dir_fd=fd)
                child = _open_subdirectory(fd, name)
                os.close(fd)
                fd = child
            yield fd
        finally:
            if fd is not None:
                os.close(fd)

    def _write(self, key: str, md5: str, fill: Callable[[IO[bytes]], object]) -> None:
        segments, name = self._locate(key)
        with self._directory(segments, create=True) as parent:
            if parent is None:
                raise FileNotFoundError(f"the directory for {key!r} vanished while it was being created")
            written = _replace_atomically_at(parent, name, fill)
            record = json.dumps({"md5": md5, **_fingerprint(written)}).encode()
            _replace_atomically_at(parent, _sidecar_name(name), lambda handle: handle.write(record))
            with contextlib.suppress(OSError):
                os.fsync(parent)

    def _open(self, key: str) -> IO[bytes] | None:
        segments, name = self._locate(key)
        with self._directory(segments) as parent:
            return None if parent is None else _open_regular_at(parent, name)

    def presign_get(self, key: str, ttl_s: int = 900) -> str:
        raise PresignNotSupported("the local-disk object store cannot presign; downloads stream through Agnes")

    def put_file(self, local_path: str | Path, key: str, md5: str) -> None:
        with open(local_path, "rb") as source:
            self._write(key, md5, lambda handle: shutil.copyfileobj(source, handle, _READ_CHUNK_BYTES))

    def put_bytes(self, key: str, data: bytes, md5: str) -> None:
        self._write(key, md5, lambda handle: handle.write(data))

    def head_md5(self, key: str) -> str | None:
        segments, name = self._locate(key)
        with self._directory(segments) as parent:
            if parent is None:
                return None
            handle = _open_regular_at(parent, name)
            if handle is None:
                return None
            with handle:
                record = _read_sidecar_at(parent, name)
                current = _fingerprint(os.fstat(handle.fileno()))
                if isinstance(record, dict) and {k: record.get(k) for k in ("ino", "size", "mtime_ns")} == current:
                    return str(record.get("md5"))
                return _md5_of(handle)

    def get_bytes(self, key: str) -> bytes | None:
        handle = self._open(key)
        if handle is None:
            return None
        with handle:
            return handle.read()

    def open_stream(self, key: str, *, chunk_size: int = _READ_CHUNK_BYTES) -> Iterator[bytes] | None:
        handle = self._open(key)
        if handle is None:
            return None
        return _FileChunks(handle, chunk_size)

    def iter_bytes(self, key: str, chunk_size: int = 1 << 20) -> Iterator[bytes]:
        handle = self._open(key)
        if handle is None:
            raise KeyError(key)
        with handle:
            while chunk := handle.read(chunk_size):
                yield chunk

    def iter_range(
        self, key: str, start: int, end_inclusive: int, chunk_size: int = _READ_CHUNK_BYTES
    ) -> Iterator[bytes]:
        if start < 0 or end_inclusive < start:
            raise ValueError("invalid byte range")
        handle = self._open(key)
        if handle is None:
            raise KeyError(key)
        with handle:
            handle.seek(start)
            remaining = end_inclusive - start + 1
            while remaining > 0:
                chunk = handle.read(min(chunk_size, remaining))
                if not chunk:
                    return
                remaining -= len(chunk)
                yield chunk

    def last_modified(self, key: str) -> datetime | None:
        segments, name = self._locate(key)
        with self._directory(segments) as parent:
            st = None if parent is None else _regular_stat_at(parent, name)
        if st is None:
            return None
        return datetime.fromtimestamp(st.st_mtime, UTC)

    def delete_object(self, key: str) -> None:
        segments, name = self._locate(key)
        with self._directory(segments) as parent:
            if parent is None:
                return
            if _regular_stat_at(parent, name) is not None:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(name, dir_fd=parent)
            with contextlib.suppress(FileNotFoundError, NotADirectoryError):
                os.unlink(_sidecar_name(name), dir_fd=parent)

    def list_keys(self, prefix: str) -> Iterator[str]:
        parts = key_segments(prefix.rsplit("/", 1)[0] if "/" in prefix else "", what="prefix")
        wanted = "/".join([part for part in prefix.split("/") if part])
        if prefix.endswith("/") and wanted:
            wanted += "/"
        with self._directory([*self._prefix_parts, *parts]) as start:
            if start is not None:
                yield from self._walk(start, "/".join(parts), wanted)

    def _walk(self, directory: int, relative: str, wanted: str) -> Iterator[str]:
        with os.scandir(directory) as entries:
            listed = sorted(
                (
                    (entry.name, entry.is_dir(follow_symlinks=False), entry.is_file(follow_symlinks=False))
                    for entry in entries
                    if not entry.name.startswith(".")
                ),
                key=lambda item: item[0] + "/" if item[1] else item[0],
            )
        for name, is_dir, is_file in listed:
            key = f"{relative}/{name}" if relative else name
            if is_dir:
                if (key + "/").startswith(wanted) or wanted.startswith(key + "/"):
                    yield from self._walk_into(directory, name, key, wanted)
            elif is_file and key.startswith(wanted):
                yield key

    def _walk_into(self, parent: int, name: str, relative: str, wanted: str) -> Iterator[str]:
        try:
            child = _open_subdirectory(parent, name)
        except InvalidObjectKey:
            return
        if child is None:
            return
        try:
            yield from self._walk(child, relative, wanted)
        finally:
            os.close(child)

    def sweep_stale_parts(self, older_than_seconds: float) -> int:
        try:
            with self._directory(self._prefix_parts) as base:
                return 0 if base is None else _sweep_stale_parts_under(base, time.time() - older_than_seconds)
        except InvalidObjectKey:
            return 0
