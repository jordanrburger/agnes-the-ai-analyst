import socket
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pypdfium2
import pytest

from src.ingest.docling_batch import _directory
from src.ingest.docling_cpu_worker import SOCKET_NAME, _handle, _socket_path, request_cpu_ocr
from src.ingest.docling_ocr import DoclingOcr
from src.ingest.scan_ocr import ScanOcrUnavailable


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
