import sys
from pathlib import Path

import pytest

from src.ingest.docling_ocr import MODEL_FILES, DoclingOcr
from src.ingest.scan_ocr import ScanOcrUnavailable


@pytest.fixture
def runtime(tmp_path):
    binary = tmp_path / "docling-rs"
    binary.write_text(
        f"#!{sys.executable}\n"
        """import os
import sys
from pathlib import Path

if '--version' in sys.argv:
    print('docling-rs 2.86.14 (chunking, mcp); ONNX Runtime 1.31')
    sys.exit()
assert os.environ['DOCLING_RS_EP'] == 'cpu'
assert all(Path(os.environ[key]).is_file() for key in ['DOCLING_OCR_REC_ONNX', 'DOCLING_OCR_DET_ONNX'])
assert '--force-full-page-ocr' in sys.argv
assert os.environ.get('AGNES_TEST_UNRELATED_ENV') is None
output_offset = sys.argv.index('--output')
output = Path(sys.argv[output_offset+1])
sources = [Path(arg) for arg in sys.argv[output_offset+2:] if not arg.startswith('--')]
assert [source.name for source in sources] == ['page-1.pdf', 'page-3.pdf']
assert all(source.read_bytes().startswith(b'%PDF') for source in sources)
(output / 'page-1.md').write_text('Recognized second PDF page')
(output / 'page-3.md').write_text('Recognized fourth PDF page')
""",
        encoding="utf-8",
    )
    binary.chmod(0o700)
    models = tmp_path / "models"
    for leaf in MODEL_FILES.values():
        path = models / leaf
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    return binary, models


def test_docling_ocr_sends_only_requested_pages_in_one_batch(tmp_path, runtime, monkeypatch):
    pdfium = pytest.importorskip("pypdfium2")
    path = tmp_path / "mixed.pdf"
    with pdfium.PdfDocument.new() as pdf:
        for _ in range(4):
            pdf.new_page(612, 792).close()
        pdf.save(path)
    monkeypatch.setenv("AGNES_TEST_UNRELATED_ENV", "not for OCR")
    binary, models = runtime
    read = DoclingOcr(binary, models, network_isolated=True, max_pages=2)
    assert read(path, (3, 1, 1, 99)) == {1: "Recognized second PDF page", 3: "Recognized fourth PDF page"}


def test_docling_rejects_a_cpu_only_binary_in_cuda_mode(runtime):
    binary, models = runtime
    read = DoclingOcr(binary, models, device="cuda", network_isolated=True)
    with pytest.raises(ScanOcrUnavailable, match="no CUDA execution provider"):
        read(Path("/does/not/need/to/exist.pdf"), (0,))


def test_offline_preparation_keeps_a_blank_pdf_off_the_vision_provider(tmp_path, monkeypatch):
    from src.ingest import scan_ocr
    from src.ingest.document_preparation import preparation_with_docling

    pdfium = pytest.importorskip("pypdfium2")
    path = tmp_path / "blank.pdf"
    with pdfium.PdfDocument.new() as pdf:
        pdf.new_page(612, 792).close()
        pdf.save(path)

    def unexpected_provider_call():
        pytest.fail("Offline preparation fell through to the vision provider")

    monkeypatch.setattr(scan_ocr, "scan_ocr_enabled", unexpected_provider_call)
    assert not preparation_with_docling("cpu")(path, "application/pdf").markdown.strip()
