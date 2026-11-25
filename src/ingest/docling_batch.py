from __future__ import annotations

import argparse
import hashlib
import json
import os
import socket
import stat
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, BinaryIO
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.ingest.docling_ocr import DOCLING_VERSION, MAX_MARKDOWN_BYTES, MAX_STAGED_BYTES, DoclingOcr
from src.ingest.document_preparation import DOCLING_RUNTIME, OCRDevice
from src.ingest.scan_ocr import MAX_PAGES_CEILING, ScanOcrUnavailable

MAX_DOCUMENTS = 64
MAX_MANIFEST_BYTES = 64 * 1024
COPY_BLOCK_BYTES = 1024 * 1024
MAX_RESULT_BYTES = MAX_MARKDOWN_BYTES * 6 + MAX_MANIFEST_BYTES
STAGED_RESULT_TTL_SECONDS = 15 * 60
STAGED_RESULT_DIR = "docling-offline"
STAGED_RESULT_NAME = "result.json"

DocumentId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
PdfBasename = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,122}\.pdf$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
PageIndex = Annotated[int, Field(ge=0, le=2_147_483_646)]


class BatchItem(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: DocumentId
    file: PdfBasename
    sha256: Sha256
    pages: list[PageIndex] = Field(min_length=1, max_length=MAX_PAGES_CEILING)


class BatchManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int = Field(ge=1, le=1)
    items: list[BatchItem] = Field(min_length=1, max_length=MAX_DOCUMENTS)


class BatchPageResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    page: PageIndex
    markdown: str = Field(min_length=1, max_length=MAX_MARKDOWN_BYTES)


class BatchItemResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: DocumentId
    sha256: Sha256
    pages: list[BatchPageResult] = Field(min_length=1, max_length=MAX_PAGES_CEILING)


class BatchResult(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    version: int = Field(default=1, ge=1, le=1)
    device: OCRDevice
    docling_version: str = Field(max_length=32)
    items: list[BatchItemResult] = Field(min_length=1, max_length=MAX_DOCUMENTS)


class InvalidBatch(ValueError):
    pass


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    if not path.is_absolute() or ".." in path.parts:
        raise InvalidBatch("Batch paths must be absolute without parent traversal")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(path.anchor, flags)
    try:
        for component in path.parts[1:]:
            next_fd = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = next_fd
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _regular_input(directory: int | None, name: str | Path, limit: int) -> Iterator[BinaryIO]:
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise InvalidBatch("Batch input must be a nonempty regular file within the size limit")
        yield source


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidBatch("Batch manifest contains duplicate keys")
    return result


def _read_manifest(directory: int, name: str) -> BatchManifest:
    with _regular_input(directory, name, MAX_MANIFEST_BYTES) as source:
        raw = source.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise InvalidBatch("Batch manifest exceeds the size limit")
    try:
        manifest = BatchManifest.model_validate(json.loads(raw, object_pairs_hook=_unique_object))
    except (ValueError, RecursionError) as exc:
        raise InvalidBatch("Invalid batch manifest") from exc
    if len({item.id for item in manifest.items}) != len(manifest.items):
        raise InvalidBatch("Batch document identifiers must be unique")
    if sum(len(item.pages) for item in manifest.items) > MAX_PAGES_CEILING:
        raise InvalidBatch("Batch page limit exceeded")
    if any(len(set(item.pages)) != len(item.pages) for item in manifest.items):
        raise InvalidBatch("Requested page numbers must be unique within each document")
    return manifest


def _digest_pdf(source: BinaryIO, limit: int, target: BinaryIO | None = None) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    while block := source.read(COPY_BLOCK_BYTES):
        total += len(block)
        if total > limit:
            raise InvalidBatch("Batch originals exceed the size limit")
        digest.update(block)
        if target is not None:
            target.write(block)
    return digest.hexdigest(), total


def _copy_pdf(directory: int, item: BatchItem, destination: Path, limit: int) -> int:
    with _regular_input(directory, item.file, limit) as source, destination.open("xb") as copy:
        digest, total = _digest_pdf(source, limit, copy)
    if digest != item.sha256:
        raise InvalidBatch("Batch input SHA-256 mismatch")
    return total


def _unchanged(before: os.stat_result, after: os.stat_result) -> bool:
    return (
        before.st_size,
        before.st_ctime_ns,
        before.st_mtime_ns,
    ) == (
        after.st_size,
        after.st_ctime_ns,
        after.st_mtime_ns,
    )


def _read_staged_result(data_dir: Path) -> tuple[BatchResult, float]:
    owner = os.geteuid()
    with _directory(data_dir.absolute()) as data:
        base = os.fstat(data)
        if base.st_uid not in (0, owner) or base.st_mode & 0o022:
            raise InvalidBatch("Batch data directory allows untrusted writes")
        directory = os.open(STAGED_RESULT_DIR, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=data)
        try:
            stage = os.fstat(directory)
            if stage.st_uid != owner or stat.S_IMODE(stage.st_mode) not in (0o500, 0o700):
                raise InvalidBatch("Batch staging directory must be private")
            with _regular_input(directory, STAGED_RESULT_NAME, MAX_RESULT_BYTES) as source:
                info = os.fstat(source.fileno())
                if (
                    info.st_uid != owner
                    or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
                    or info.st_nlink != 1
                    or not _fresh(info.st_mtime)
                ):
                    raise InvalidBatch("Batch result must be private and fresh")
                raw = source.read(MAX_RESULT_BYTES + 1)
                if len(raw) > MAX_RESULT_BYTES or not _unchanged(info, os.fstat(source.fileno())):
                    raise InvalidBatch("Batch result changed during the read")
        finally:
            os.close(directory)
    payload = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(payload, dict) or "version" not in payload:
        raise InvalidBatch("Batch result requires a schema version")
    result = BatchResult.model_validate(payload)
    if result.docling_version != DOCLING_VERSION or len({item.id for item in result.items}) != len(result.items):
        raise InvalidBatch("Batch result is incompatible with this Docling runtime")
    if sum(len(item.pages) for item in result.items) > MAX_PAGES_CEILING:
        raise InvalidBatch("Batch result page limit exceeded")
    remaining = MAX_MARKDOWN_BYTES
    for item in result.items:
        if len({page.page for page in item.pages}) != len(item.pages):
            raise InvalidBatch("Batch result contains duplicate pages")
        for page in item.pages:
            remaining -= len(page.markdown.encode("utf-8"))
            if remaining < 0 or not page.markdown.strip():
                raise InvalidBatch("Batch result contains incomplete or oversized Markdown")
    return result, info.st_mtime


def _fresh(modified: float) -> bool:
    return 0 <= time.time() - modified <= STAGED_RESULT_TTL_SECONDS


def staged_batch_pages(path: Path, pages: tuple[int, ...]) -> dict[int, str] | None:
    if sys.platform not in ("darwin", "linux") or not 0 < len(pages) <= MAX_PAGES_CEILING:
        return None
    from app.utils import get_data_dir

    try:
        result, modified = _read_staged_result(get_data_dir())
        requested = set(pages)
        if len(requested) != len(pages):
            return None
        with _regular_input(None, path, MAX_STAGED_BYTES) as source:
            before = os.fstat(source.fileno())
            digest, total = _digest_pdf(source, MAX_STAGED_BYTES)
            if total != before.st_size or not _unchanged(before, os.fstat(source.fileno())):
                return None
        matches = [
            item for item in result.items if item.sha256 == digest and {page.page for page in item.pages} == requested
        ]
        if len(matches) == 1 and _fresh(modified):
            return {page.page: page.markdown for page in matches[0].pages}
    except (OSError, ValueError, RecursionError):
        return None
    return None


def _linux_offline() -> bool:
    if sys.platform != "linux" or os.geteuid() == 0:
        return False
    try:
        status = {}
        for line in Path("/proc/self/status").read_text().splitlines():
            key, _, value = line.partition(":")
            status[key] = value.strip()
        interfaces = {name for _, name in socket.if_nameindex()}
        limits = ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb")
        return (
            interfaces == {"lo"}
            and status.get("NoNewPrivs") == "1"
            and all(status.get(capability) == "0000000000000000" for capability in limits)
        )
    except OSError:
        return False


def _publish(directory: int, name: str, output: BatchResult) -> None:
    temporary = f".docling-{uuid4().hex}"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(output.model_dump_json().encode("utf-8"))
            target.write(b"\n")
            target.flush()
            os.fsync(target.fileno())
        os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
    finally:
        os.unlink(temporary, dir_fd=directory)


def run_batch(manifest_path: Path, output: Path, runtime: Path, device: OCRDevice) -> None:
    if not manifest_path.name or not output.name or not runtime.is_absolute():
        raise InvalidBatch("Batch requires a manifest, an output file and an absolute runtime path")
    ocr = DoclingOcr(
        runtime / "docling-rs",
        runtime / "models",
        device=device,
        max_pages=MAX_PAGES_CEILING,
        network_isolated=_linux_offline(),
    )
    with (
        _directory(manifest_path.parent) as source,
        _directory(output.parent) as results,
        TemporaryDirectory(prefix="agnes-docling-batch-") as directory,
    ):
        try:
            os.stat(output.name, dir_fd=results, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError
        manifest = _read_manifest(source, manifest_path.name)
        remaining = MAX_STAGED_BYTES
        documents = []
        for index, item in enumerate(manifest.items):
            destination = Path(directory) / f"document-{index:04d}.pdf"
            remaining -= _copy_pdf(source, item, destination, remaining)
            documents.append((destination, tuple(item.pages)))
        recognized = ocr.recognize_batch(tuple(documents))
        result = BatchResult(
            device=device,
            docling_version=DOCLING_VERSION,
            items=[
                BatchItemResult(
                    id=item.id,
                    sha256=item.sha256,
                    pages=[BatchPageResult(page=page, markdown=pages[page]) for page in item.pages],
                )
                for item, pages in zip(manifest.items, recognized, strict=True)
            ],
        )
        _publish(results, output.name, result)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recognize requested PDF pages in an isolated Docling batch.")
    parser.add_argument("--device", choices=("cpu", "cuda"), required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, default=DOCLING_RUNTIME)
    args = parser.parse_args(argv)
    if sys.platform not in ("darwin", "linux"):
        parser.error("Docling batch requires macOS or Linux network isolation")
    try:
        run_batch(args.manifest, args.output, args.runtime, args.device)
    except (InvalidBatch, ScanOcrUnavailable) as exc:
        parser.exit(1, f"Docling batch failed: {exc}\n")
    except FileExistsError:
        parser.exit(1, "Docling batch failed: output already exists\n")
    except OSError:
        parser.exit(1, "Docling batch failed: batch paths or filesystem access are invalid\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
