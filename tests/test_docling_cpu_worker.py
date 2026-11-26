import hashlib
import io
import json
import os
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pypdfium2
import pytest

from src.ingest.docling_batch import STAGED_RESULT_DIR, STAGED_RESULT_NAME, STAGED_RESULT_TTL_SECONDS, _directory
from src.ingest.docling_cpu_worker import SOCKET_NAME, _handle, _socket_path, request_cpu_ocr
from src.ingest.docling_ocr import DOCLING_VERSION, DoclingOcr
from src.ingest.document_preparation import preparation_with_docling
from src.ingest.scan_ocr import DEFAULT_MAX_PAGES, ScanOcrUnavailable


@pytest.mark.skipif(sys.platform != "linux", reason="Linux Unix socket peer credentials required")
def test_private_cpu_ocr_worker_transfers_only_selected_pages(tmp_path: Path) -> None:
    share = tmp_path / "share"
    share.mkdir(mode=0o700)
    source = tmp_path / "fixture.pdf"
    with pypdfium2.PdfDocument.new() as pdf:
        for _ in range(3):
            pdf.new_page(612, 792).close()
        pdf.save(source)
    source_bytes = source.read_bytes()
    assert request_cpu_ocr(share, source, (2,)) is None

    def recognize(path: Path, pages: tuple[int, ...]) -> dict[int, str]:
        assert path.name == "document.pdf"
        assert path.read_bytes() == source_bytes
        assert pages == (0, 2)
        return {0: "first page", 2: "third page"}

    worker = Mock(spec=DoclingOcr, side_effect=recognize)
    with _directory(share) as shared, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        endpoint = share / SOCKET_NAME
        listener.bind(_socket_path(shared))
        endpoint.chmod(0o600)
        listener.listen(1)
        listener.settimeout(5)

        def serve_one() -> None:
            connection, _ = listener.accept()
            with connection:
                _handle(connection, worker)

        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(serve_one)
            assert request_cpu_ocr(share, source, (2, 0, 2)) == {0: "first page", 2: "third page"}
            result.result(timeout=5)
        link = tmp_path / "link.pdf"
        link.symlink_to(source)
        with pytest.raises(ScanOcrUnavailable, match="could not complete"):
            request_cpu_ocr(share, link, (0,))
        endpoint.unlink()

    worker.assert_called_once()
    assert request_cpu_ocr(share, source, (2,)) is None


@pytest.mark.skipif(sys.platform != "linux", reason="Linux Unix socket peer credentials required")
def test_expired_staged_scan_falls_back_to_cpu_for_every_page(tmp_path: Path, monkeypatch) -> None:
    image_module = pytest.importorskip("PIL.Image")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    share = tmp_path / STAGED_RESULT_DIR
    share.mkdir(mode=0o700)
    source = tmp_path / "scanned.pdf"
    raster = io.BytesIO()
    with image_module.new("RGB", (100, 100), "blue") as image:
        image.save(raster, format="PDF")
    pages = range(DEFAULT_MAX_PAGES + 1)
    with pypdfium2.PdfDocument.new() as pdf, pypdfium2.PdfDocument(raster.getvalue()) as image_pdf:
        for _ in pages:
            pdf.import_pages(image_pdf)
        pdf.save(source)
    source_bytes = source.read_bytes()
    cache = share / STAGED_RESULT_NAME
    cache.write_text(
        json.dumps(
            {
                "version": 1,
                "device": "cuda",
                "docling_version": DOCLING_VERSION,
                "items": [
                    {
                        "id": "scanned",
                        "sha256": hashlib.sha256(source_bytes).hexdigest(),
                        "pages": [{"page": index, "markdown": f"Staged page {index + 1}."} for index in pages],
                    }
                ],
            }
        )
    )
    cache.chmod(0o600)
    prepare = preparation_with_docling()
    assert prepare(source, "application/pdf").markdown.count("Staged page ") == len(pages)
    expired = time.time() - STAGED_RESULT_TTL_SECONDS - 1
    os.utime(cache, (expired, expired))

    requests = []

    def recognize(path: Path, selected: tuple[int, ...]) -> dict[int, str]:
        assert path.read_bytes() == source_bytes
        requests.append(selected)
        return {index: f"CPU recognized page {index + 1}." for index in selected}

    worker = Mock(spec=DoclingOcr, side_effect=recognize)
    with _directory(share) as shared, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(_socket_path(shared))
        (share / SOCKET_NAME).chmod(0o600)
        listener.listen(1)
        listener.settimeout(5)

        def serve() -> None:
            for _ in range(2):
                connection, _ = listener.accept()
                with connection:
                    _handle(connection, worker)

        with ThreadPoolExecutor(max_workers=1) as executor:
            service = executor.submit(serve)
            prepared = prepare(source, "application/pdf")
            assert prepared.markdown.rstrip().endswith(f"CPU recognized page {len(pages)}.")
            assert prepared.markdown.count("CPU recognized page ") == len(pages)
            service.result(timeout=5)
    assert requests == [tuple(range(DEFAULT_MAX_PAGES)), (DEFAULT_MAX_PAGES,)]
