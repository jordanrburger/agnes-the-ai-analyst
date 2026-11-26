from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import socket
import stat
import struct
import sys
from collections.abc import Callable, Sequence
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO

from pydantic import BaseModel, ConfigDict, Field

from src.ingest.docling_batch import (
    COPY_BLOCK_BYTES,
    MAX_MANIFEST_BYTES,
    MAX_RESULT_BYTES,
    InvalidBatch,
    PageIndex,
    Sha256,
    _directory,
    _linux_offline,
    _regular_input,
    _unchanged,
    _unique_object,
)
from src.ingest.docling_ocr import DOCLING_VERSION, MAX_MARKDOWN_BYTES, MAX_STAGED_BYTES, DoclingOcr
from src.ingest.document_preparation import DOCLING_RUNTIME
from src.ingest.scan_ocr import DEFAULT_MAX_PAGES, MAX_PAGES_CEILING, ScanOcrUnavailable

SOCKET_NAME = "cpu-ocr.sock"
_LOCK_NAME = "cpu-ocr.lock"
_IO_SECONDS = 30
_OCR_SECONDS = 300


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int = Field(default=1, ge=1, le=1)
    length: int = Field(ge=1, le=MAX_STAGED_BYTES)
    pages: list[PageIndex] = Field(min_length=1, max_length=DEFAULT_MAX_PAGES)


class _Page(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    page: PageIndex
    markdown: str = Field(max_length=MAX_MARKDOWN_BYTES)


class _Result(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int = Field(default=1, ge=1, le=1)
    docling_version: str = Field(max_length=32)
    sha256: Sha256
    pages: list[_Page] = Field(min_length=1, max_length=DEFAULT_MAX_PAGES)


def _require_private(directory: int) -> None:
    info = os.fstat(directory)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
        raise InvalidBatch("CPU OCR share must be a private directory owned by the worker UID")


def _socket_entry(directory: int) -> os.stat_result:
    info = os.stat(SOCKET_NAME, dir_fd=directory, follow_symlinks=False)
    if (
        not stat.S_ISSOCK(info.st_mode)
        or stat.S_IMODE(info.st_mode) != 0o600
        or info.st_uid != os.geteuid()
        or info.st_nlink != 1
    ):
        raise InvalidBatch("CPU OCR socket must be private and owned by the worker UID")
    return info


def _socket_path(directory: int) -> str:
    return f"/proc/self/fd/{directory}/{SOCKET_NAME}"


def _require_peer(sock: socket.socket) -> None:
    credentials = sock.getsockopt(socket.SOL_SOCKET, getattr(socket, "SO_PEERCRED", 17), struct.calcsize("iII"))
    if struct.unpack("iII", credentials)[1] != os.geteuid():
        raise InvalidBatch("CPU OCR peer does not match the worker UID")


def _timeout(sock: socket.socket, deadline: float) -> None:
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("CPU OCR request deadline elapsed")
    sock.settimeout(remaining)


def _receive(sock: socket.socket, length: int, deadline: float) -> bytes:
    _timeout(sock, deadline)
    return sock.recv(length)


def _send(sock: socket.socket, block: bytes, deadline: float) -> None:
    _timeout(sock, deadline)
    sock.sendall(block)


def _read_exact(sock: socket.socket, length: int, deadline: float) -> bytes:
    buffer = bytearray()
    while len(buffer) < length:
        block = _receive(sock, min(length - len(buffer), COPY_BLOCK_BYTES), deadline)
        if not block:
            raise InvalidBatch("CPU OCR frame ended prematurely")
        buffer.extend(block)
    return bytes(buffer)


def _read_json(sock: socket.socket, limit: int, deadline: float) -> object:
    size = struct.unpack("!I", _read_exact(sock, 4, deadline))[0]
    if not 0 < size <= limit:
        raise InvalidBatch("CPU OCR frame exceeds its size limit")
    return json.loads(_read_exact(sock, size, deadline), object_pairs_hook=_unique_object)


def _send_json(sock: socket.socket, value: BaseModel, limit: int, deadline: float) -> None:
    encoded = value.model_dump_json().encode("utf-8")
    if not 0 < len(encoded) <= limit:
        raise InvalidBatch("CPU OCR frame exceeds its size limit")
    _send(sock, struct.pack("!I", len(encoded)), deadline)
    _send(sock, encoded, deadline)


def _transfer_pdf(read: Callable[[int], bytes], write: Callable[[bytes], object], length: int) -> str:
    digest = hashlib.sha256()
    remaining = length
    while remaining:
        block = read(min(remaining, COPY_BLOCK_BYTES))
        if not block:
            raise InvalidBatch("CPU OCR PDF stream ended prematurely")
        digest.update(block)
        write(block)
        remaining -= len(block)
    return digest.hexdigest()


def _decode_result(result: _Result, requested: list[int], sha256: str) -> dict[int, str]:
    pages = {page.page: page.markdown for page in result.pages}
    if (
        result.docling_version != DOCLING_VERSION
        or result.sha256 != sha256
        or set(pages) != set(requested)
        or len(pages) != len(result.pages)
        or not all(text.strip() for text in pages.values())
        or sum(len(text.encode("utf-8")) for text in pages.values()) > MAX_MARKDOWN_BYTES
    ):
        raise InvalidBatch("CPU OCR result does not match the verified request")
    return pages


def _exchange(
    sock: socket.socket,
    source: BinaryIO,
    info: os.stat_result,
    pages: list[int],
    deadline: float,
    expected_digest: str | None,
) -> tuple[dict[int, str], str]:
    request = _Request(length=info.st_size, pages=pages)
    upload_deadline = min(deadline, monotonic() + _IO_SECONDS)
    source.seek(0)
    _send_json(sock, request, MAX_MANIFEST_BYTES, upload_deadline)
    digest = _transfer_pdf(source.read, lambda block: _send(sock, block, upload_deadline), request.length)
    if not _unchanged(info, os.fstat(source.fileno())) or (expected_digest is not None and expected_digest != digest):
        raise InvalidBatch("CPU OCR PDF changed during upload")
    _send(sock, bytes.fromhex(digest), upload_deadline)
    sock.shutdown(socket.SHUT_WR)
    result = _Result.model_validate(_read_json(sock, MAX_RESULT_BYTES, deadline))
    if not _unchanged(info, os.fstat(source.fileno())):
        raise InvalidBatch("CPU OCR PDF changed during recognition")
    return _decode_result(result, pages, digest), digest


def request_cpu_ocr(directory: Path, path: Path, pages: tuple[int, ...]) -> dict[int, str] | None:
    if sys.platform != "linux":
        return None
    requested = sorted(set(pages))
    if len(requested) > MAX_PAGES_CEILING:
        raise ScanOcrUnavailable(f"CPU OCR supports at most {MAX_PAGES_CEILING} selected pages per document")
    try:
        with ExitStack() as stack:
            try:
                shared = stack.enter_context(_directory(directory.absolute()))
                _socket_entry(shared)
            except FileNotFoundError:
                return None
            _require_private(shared)
            if not requested:
                return {}
            source = stack.enter_context(_regular_input(None, path, MAX_STAGED_BYTES))
            info = os.fstat(source.fileno())
            deadline = monotonic() + _OCR_SECONDS + 2 * _IO_SECONDS
            recognized: dict[int, str] = {}
            remaining = MAX_MARKDOWN_BYTES
            digest = None
            for start in range(0, len(requested), DEFAULT_MAX_PAGES):
                chunk = requested[start : start + DEFAULT_MAX_PAGES]
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    _timeout(sock, min(deadline, monotonic() + 3))
                    sock.connect(_socket_path(shared))
                    _require_peer(sock)
                    response, digest = _exchange(sock, source, info, chunk, deadline, digest)
                remaining -= sum(len(text.encode("utf-8")) for text in response.values())
                if remaining < 0:
                    raise InvalidBatch("CPU OCR Markdown exceeds the document output limit")
                recognized.update(response)
            return recognized
    except (OSError, ValueError, RecursionError):
        raise ScanOcrUnavailable("The isolated CPU OCR worker could not complete the request") from None


def _handle(sock: socket.socket, ocr: DoclingOcr) -> None:
    _require_peer(sock)
    deadline = monotonic() + _IO_SECONDS
    request = _Request.model_validate(_read_json(sock, MAX_MANIFEST_BYTES, deadline))
    if request.pages != sorted(set(request.pages)):
        raise InvalidBatch("CPU OCR page indices must be unique and ordered")
    with TemporaryDirectory(prefix="agnes-cpu-ocr-") as directory:
        path = Path(directory) / "document.pdf"
        with path.open("xb") as target:
            sha256 = _transfer_pdf(lambda size: _receive(sock, size, deadline), target.write, request.length)
        if sha256 != _read_exact(sock, 32, deadline).hex() or _receive(sock, 1, deadline):
            raise InvalidBatch("CPU OCR PDF stream does not match its SHA-256 and length")
        recognized = ocr(path, tuple(request.pages))
    result = _Result(
        docling_version=DOCLING_VERSION,
        sha256=sha256,
        pages=[_Page(page=number, markdown=recognized.get(number, "")) for number in request.pages],
    )
    _decode_result(result, request.pages, sha256)
    _send_json(sock, result, MAX_RESULT_BYTES, monotonic() + _IO_SECONDS)


def _serve(shared: int, ocr: DoclingOcr) -> None:
    lock_fd = os.open(_LOCK_NAME, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=shared)
    try:
        info = os.fstat(lock_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise InvalidBatch("CPU OCR worker lock must be private")
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            _socket_entry(shared)
        except FileNotFoundError:
            pass
        else:
            os.unlink(SOCKET_NAME, dir_fd=shared)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            mask = os.umask(0o177)
            try:
                listener.bind(_socket_path(shared))
            finally:
                os.umask(mask)
            try:
                os.chmod(SOCKET_NAME, 0o600, dir_fd=shared)
                listener.listen(4)
                while True:
                    connected, _ = listener.accept()
                    with connected:
                        try:
                            _handle(connected, ocr)
                        except (OSError, ValueError, RecursionError, ScanOcrUnavailable):
                            pass
            finally:
                os.unlink(SOCKET_NAME, dir_fd=shared)
    finally:
        os.close(lock_fd)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Serve Docling CPU OCR over a private Unix socket.")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, default=DOCLING_RUNTIME)
    args = parser.parse_args(argv)
    if not _linux_offline():
        parser.exit(1, "CPU OCR worker requires a nonroot, network-isolated Linux container without capabilities\n")
    try:
        with _directory(args.directory) as shared:
            _require_private(shared)
            runtime = args.runtime
            ocr = DoclingOcr(runtime / "docling-rs", runtime / "models", network_isolated=True)
            _serve(shared, ocr)
    except (OSError, ValueError, ScanOcrUnavailable):
        parser.exit(1, "CPU OCR worker could not start in its private share\n")
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
