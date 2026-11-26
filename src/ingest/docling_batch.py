from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import stat
import sys
import time
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, BinaryIO
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from src.ingest.docling_ocr import DOCLING_VERSION, MAX_MARKDOWN_BYTES, MAX_STAGED_BYTES, DoclingOcr, _stage_pages
from src.ingest.document_preparation import DOCLING_RUNTIME, OCRDevice
from src.ingest.scan_ocr import MAX_PAGES_CEILING, ScanOcrUnavailable

MAX_DOCUMENTS = 64
MAX_MANIFEST_BYTES = 64 * 1024
COPY_BLOCK_BYTES = 1024 * 1024
MAX_RESULT_BYTES = MAX_MARKDOWN_BYTES * 6 + MAX_MANIFEST_BYTES
STAGED_RESULT_TTL_SECONDS = 15 * 60
STAGED_RESULT_DIR = "docling-offline"
STAGED_RESULT_NAME = "result.json"
STAGED_RESULTS_INDEX = "results"
PDF_BASENAME_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,122}\.pdf$"

DocumentId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
PdfBasename = Annotated[str, StringConstraints(pattern=PDF_BASENAME_PATTERN)]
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


def _require_private_directory(directory: int, modes: tuple[int, ...]) -> None:
    info = os.fstat(directory)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) not in modes:
        raise InvalidBatch("Batch staging directory must be private and owned by the runtime user")


@contextmanager
def _private_directory(parent: int, name: str) -> Iterator[int]:
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        _require_private_directory(fd, (0o500, 0o700))
        yield fd
    finally:
        os.close(fd)


def _indexed_result_name(digest: str, pages: Sequence[int]) -> str:
    selection = ",".join(str(number) for number in sorted(pages))
    key = hashlib.sha256(f"{digest}:{selection}".encode("ascii")).hexdigest()
    return f"{key}.json"


def _read_staged_result(directory: int, name: str) -> tuple[BatchResult, float]:
    with _regular_input(directory, name, MAX_RESULT_BYTES) as source:
        info = os.fstat(source.fileno())
        if (
            info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) not in (0o400, 0o600)
            or info.st_nlink != 1
            or not _fresh(info.st_mtime)
        ):
            raise InvalidBatch("Batch result must be private and fresh")
        raw = source.read(MAX_RESULT_BYTES + 1)
        if len(raw) > MAX_RESULT_BYTES or not _unchanged(info, os.fstat(source.fileno())):
            raise InvalidBatch("Batch result changed during the read")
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


def _matching_pages(result: BatchResult, modified: float, digest: str, requested: set[int]) -> dict[int, str] | None:
    matches = [
        item for item in result.items if item.sha256 == digest and {page.page for page in item.pages} == requested
    ]
    if len(matches) == 1 and _fresh(modified):
        return {page.page: page.markdown for page in matches[0].pages}
    return None


def staged_batch_pages(path: Path, pages: tuple[int, ...]) -> dict[int, str] | None:
    if sys.platform not in ("darwin", "linux") or not 0 < len(pages) <= MAX_PAGES_CEILING:
        return None
    requested = set(pages)
    if len(requested) != len(pages):
        return None
    from app.utils import get_data_dir

    try:
        with _directory(get_data_dir().absolute()) as data, ExitStack() as stack:
            base = os.fstat(data)
            if base.st_uid not in (0, os.geteuid()) or base.st_mode & 0o022:
                raise InvalidBatch("Batch data directory allows untrusted writes")
            stage = stack.enter_context(_private_directory(data, STAGED_RESULT_DIR))
            try:
                index = stack.enter_context(_private_directory(stage, STAGED_RESULTS_INDEX))
            except FileNotFoundError:
                index = None
            legacy = _read_staged_result(stage, STAGED_RESULT_NAME) if index is None else None
            with _regular_input(None, path, MAX_STAGED_BYTES) as source:
                before = os.fstat(source.fileno())
                digest, total = _digest_pdf(source, MAX_STAGED_BYTES)
                if total != before.st_size or not _unchanged(before, os.fstat(source.fileno())):
                    return None
            if index is not None:
                try:
                    result, modified = _read_staged_result(index, _indexed_result_name(digest, pages))
                    if len(result.items) == 1:
                        matched = _matching_pages(result, modified, digest, requested)
                        if matched is not None:
                            return matched
                except (OSError, ValueError, RecursionError):
                    pass
            if legacy is None:
                legacy = _read_staged_result(stage, STAGED_RESULT_NAME)
            return _matching_pages(*legacy, digest, requested)
    except (OSError, ValueError, RecursionError):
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


def _publish(directory: int, name: str, output: BatchManifest | BatchResult) -> None:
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


def _planned_pdf(directory: int, name: str, copy: Path) -> tuple[BatchItem | None, int, int]:
    from pypdfium2 import PdfiumError  # type: ignore[import-untyped]

    from src.ingest.pdf_structure import reconstruct_pdf
    from src.pdfium_lock import PDFIUM_LOCK

    if re.fullmatch(PDF_BASENAME_PATTERN, name) is None:
        raise InvalidBatch(f"Staged PDF {name!a} needs a safe local basename ending in lowercase .pdf")
    try:
        with _regular_input(directory, name, MAX_STAGED_BYTES) as source, copy.open("wb") as target:
            before = os.fstat(source.fileno())
            digest, total = _digest_pdf(source, MAX_STAGED_BYTES, target)
            if total != before.st_size or not _unchanged(before, os.fstat(source.fileno())):
                raise InvalidBatch("Staged PDF changed during planning")
    except (InvalidBatch, OSError) as exc:
        raise InvalidBatch(f"Staged PDF cannot be read safely within the size limit: {name}") from exc
    try:
        with PDFIUM_LOCK:
            document = reconstruct_pdf(copy)
    except PdfiumError as exc:
        raise InvalidBatch(f"Staged file is not a readable PDF: {name}") from exc
    if not document.stats["pages"]:
        raise InvalidBatch(f"Staged PDF has no pages: {name}")
    pages = sorted(document.image_pages)
    if len(pages) > MAX_PAGES_CEILING:
        raise InvalidBatch(f"Staged PDF exceeds the selected page limit: {name}")
    if not pages:
        return None, total, 0
    try:
        with TemporaryDirectory(dir=copy.parent) as staging, PDFIUM_LOCK:
            selected = _stage_pages(copy, pages, Path(staging), max_bytes=MAX_STAGED_BYTES)
            selected_bytes = sum(path.stat().st_size for path in selected)
    except ScanOcrUnavailable as exc:
        raise InvalidBatch(f"{exc}: {name}") from exc
    except OSError as exc:
        raise InvalidBatch(f"Staged PDF could not be prepared in temporary storage: {name}") from exc
    identifier = _indexed_result_name(digest, pages).removesuffix(".json")
    return BatchItem(id=identifier, file=name, sha256=digest, pages=pages), total, selected_bytes


def _planning_inputs(directory: int) -> list[str]:
    names = os.listdir(directory)
    if any(name.startswith("manifest-") and name.endswith(".json") for name in names):
        raise FileExistsError
    return sorted(name for name in names if name.casefold().endswith(".pdf"))


def plan_batches(input_path: Path) -> dict[str, int]:
    if not _linux_offline():
        raise InvalidBatch("Planning requires an isolated non-root Linux runner without capabilities or network")
    with _directory(input_path) as source, TemporaryDirectory(prefix="agnes-docling-plan-") as directory:
        _require_private_directory(source, (0o700,))
        files = _planning_inputs(source)
        copy = Path(directory) / "document.pdf"
        manifests: list[BatchManifest] = []
        batch: list[BatchItem] = []
        seen: set[tuple[str, tuple[int, ...]]] = set()
        batch_pages = batch_original_bytes = batch_selected_bytes = 0
        skipped_no_ocr_pages = skipped_duplicates = 0
        for name in files:
            item, original_bytes, selected_bytes = _planned_pdf(source, name, copy)
            if item is None:
                skipped_no_ocr_pages += 1
                continue
            key = (item.sha256, tuple(item.pages))
            if key in seen:
                skipped_duplicates += 1
                continue
            seen.add(key)
            if (
                len(batch) >= MAX_DOCUMENTS
                or batch_pages + len(item.pages) > MAX_PAGES_CEILING
                or batch_original_bytes + original_bytes > MAX_STAGED_BYTES
                or batch_selected_bytes + selected_bytes > MAX_STAGED_BYTES
            ):
                manifests.append(BatchManifest(version=1, items=batch))
                batch = []
                batch_pages = batch_original_bytes = batch_selected_bytes = 0
            batch.append(item)
            batch_pages += len(item.pages)
            batch_original_bytes += original_bytes
            batch_selected_bytes += selected_bytes
        if batch:
            manifests.append(BatchManifest(version=1, items=batch))
        if _planning_inputs(source) != files:
            raise InvalidBatch("Staged PDF names changed during planning")
        for index, manifest in enumerate(manifests, start=1):
            _publish(source, f"manifest-{index:04d}.json", manifest)
        return {
            "manifests": len(manifests),
            "input_pdfs": len(files),
            "planned_pdfs": len(seen),
            "planned_pages": sum(len(pages) for _, pages in seen),
            "skipped_no_ocr_pages": skipped_no_ocr_pages,
            "skipped_duplicates": skipped_duplicates,
        }


def run_batch(
    manifest_path: Path, output: Path, runtime: Path, device: OCRDevice, *, separate_results: bool = False
) -> None:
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
        _directory(output if separate_results else output.parent) as results,
        TemporaryDirectory(prefix="agnes-docling-batch-") as directory,
    ):
        manifest = _read_manifest(source, manifest_path.name)
        names = (
            tuple(_indexed_result_name(item.sha256, item.pages) for item in manifest.items)
            if separate_results
            else (output.name,)
        )
        if len(set(names)) != len(names):
            raise InvalidBatch("Batch originals and selected page sets must be distinct")
        for name in names:
            try:
                os.stat(name, dir_fd=results, follow_symlinks=False)
            except FileNotFoundError:
                continue
            raise FileExistsError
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
        if separate_results:
            for name, recognized_item in zip(names, result.items, strict=True):
                _publish(results, name, result.model_copy(update={"items": [recognized_item]}))
        else:
            _publish(results, output.name, result)


def main(argv: Sequence[str] | None = None) -> int:
    arguments = tuple(sys.argv[1:] if argv is None else argv)
    planning = arguments[:1] == ("plan",)
    if planning:
        parser = argparse.ArgumentParser(description="Write numbered OCR manifests for staged PDFs in isolated Linux.")
        parser.prog += " plan"
        parser.add_argument(
            "--input-directory",
            type=Path,
            required=True,
            help="Existing directory owned by the runner with mode 0700. Stage PDFs here before planning.",
        )
        args = parser.parse_args(arguments[1:])
    else:
        parser = argparse.ArgumentParser(
            description="Recognize requested PDF pages in an isolated Docling batch.",
            epilog="Use plan --input-directory to prepare manifests from staged PDFs.",
        )
        parser.add_argument("--device", choices=("cpu", "cuda"), required=True)
        parser.add_argument("--manifest", type=Path, required=True)
        destination = parser.add_mutually_exclusive_group(required=True)
        destination.add_argument("--output", type=Path)
        destination.add_argument("--output-directory", type=Path)
        parser.add_argument("--runtime", type=Path, default=DOCLING_RUNTIME)
        args = parser.parse_args(arguments)
        if sys.platform not in ("darwin", "linux"):
            parser.error("Docling batch requires macOS or Linux network isolation")
    try:
        if planning:
            print(json.dumps(plan_batches(args.input_directory)))
        else:
            run_batch(
                args.manifest,
                args.output_directory or args.output,
                args.runtime,
                args.device,
                separate_results=args.output_directory is not None,
            )
    except (InvalidBatch, ScanOcrUnavailable) as exc:
        parser.exit(1, f"Docling batch failed: {exc}\n")
    except FileExistsError:
        message = "manifests already exist. Use a fresh staging directory" if planning else "output already exists"
        parser.exit(1, f"Docling batch failed: {message}\n")
    except OSError:
        parser.exit(1, "Docling batch failed: batch paths or filesystem access are invalid\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
