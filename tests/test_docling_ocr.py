import hashlib
import io
import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest

from src.ingest.docling_batch import (
    STAGED_RESULT_DIR,
    STAGED_RESULT_NAME,
    STAGED_RESULT_TTL_SECONDS,
    STAGED_RESULTS_INDEX,
    main,
)
from src.ingest.docling_ocr import MODEL_FILES, DoclingOcr, _stage_pages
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
assert all(source.read_bytes().startswith(b'%PDF') for source in sources)
if [source.name for source in sources] == ['page-1.pdf', 'page-3.pdf']:
    (output / 'page-1.md').write_text('Recognized second PDF page')
    (output / 'page-3.md').write_text('Recognized fourth PDF page')
else:
    names = [source.name for source in sources]
    assert names in [
        ['document-0000-page-3.pdf', 'document-0001-page-0.pdf'],
        ['document-0000-page-0.pdf'],
    ]
    with Path(sys.argv[0]).with_name('batch-runs').open('a') as log:
        print(','.join(names), file=log)
    for source in sources:
        (output / (source.stem + '.md')).write_text(source.stem)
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
    assert not preparation_with_docling()(path, "application/pdf").markdown.strip()


def _manifest(tmp_path, *, documents: tuple[tuple[str, int], ...]):
    pdfium = pytest.importorskip("pypdfium2")
    entries = []
    for name, page in documents:
        path = tmp_path / f"{name}.pdf"
        with pdfium.PdfDocument.new() as pdf:
            for _ in range(page + 1):
                pdf.new_page(612, 792).close()
            pdf.save(path)
        entries.append(
            {"id": name, "file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "pages": [page]}
        )
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({"version": 1, "items": entries}))
    return manifest, entries


def test_offline_batch_publishes_two_verified_pdf_results_with_one_ocr_call(tmp_path, runtime, monkeypatch):
    monkeypatch.setattr("src.ingest.docling_ocr._network_sandbox", lambda: ())
    tmp_path = tmp_path.resolve()
    manifest, entries = _manifest(tmp_path, documents=(("first", 3), ("second", 0)))
    output = tmp_path / "result.json"
    assert (
        main(
            [
                "--device",
                "cpu",
                "--manifest",
                str(manifest),
                "--output",
                str(output),
                "--runtime",
                str(runtime[0].parent),
            ]
        )
        == 0
    )
    assert (runtime[0].parent / "batch-runs").read_text().splitlines() == [
        "document-0000-page-3.pdf,document-0001-page-0.pdf"
    ]
    assert json.loads(output.read_text()) == {
        "version": 1,
        "device": "cpu",
        "docling_version": "2.86.14",
        "items": [
            {
                "id": entry["id"],
                "sha256": entry["sha256"],
                "pages": [{"page": page, "markdown": f"document-{index:04d}-page-{page}"} for page in entry["pages"]],
            }
            for index, entry in enumerate(entries)
        ],
    }


@pytest.mark.parametrize("invalid", ["different_bytes", "symlink", "duplicate_pages", "output_exists"])
def test_offline_batch_preserves_the_destination_on_rejected_input(tmp_path, runtime, invalid):
    tmp_path = tmp_path.resolve()
    manifest, entries = _manifest(tmp_path, documents=(("first", 3),))
    output = tmp_path / "result.json"
    path = tmp_path / "first.pdf"
    if invalid == "different_bytes":
        path.write_bytes(b"%PDF-different")
    elif invalid == "symlink":
        moved = path.rename(tmp_path / "other.pdf")
        path.symlink_to(moved)
    elif invalid == "duplicate_pages":
        entries[0]["pages"] = [3, 3]
        manifest.write_text(json.dumps({"version": 1, "items": entries}))
    else:
        output.write_text("existing verified result")
    with pytest.raises(SystemExit) as error:
        main(
            [
                "--device",
                "cpu",
                "--manifest",
                str(manifest),
                "--output",
                str(output),
                "--runtime",
                str(runtime[0].parent),
            ]
        )
    assert error.value.code == 1
    if invalid == "output_exists":
        assert output.read_text() == "existing verified result"
    else:
        assert not output.exists()


@pytest.fixture
def planning_pdfs(tmp_path, monkeypatch):
    pdfium = pytest.importorskip("pypdfium2")
    image_module = pytest.importorskip("PIL.Image")
    from tests.test_ingest_pdf_structure import build_pdf

    monkeypatch.setattr("src.ingest.docling_batch._linux_offline", lambda: True)
    stage = tmp_path.resolve() / "input"
    stage.mkdir(mode=0o700)
    text = stage / "text.pdf"
    text.write_bytes(build_pdf([[("Synthetic document text", 72, 700, 12)]]))
    scan = stage / "a-scan.pdf"
    with image_module.new("RGB", (100, 100), "blue") as image:
        image.save(scan)
    raster = io.BytesIO()
    with image_module.new("RGB", (100, 100), "green") as image:
        image.save(raster, format="PDF")
    mixed = stage / "b-mixed.pdf"
    with (
        pdfium.PdfDocument.new() as document,
        pdfium.PdfDocument(text) as native,
        pdfium.PdfDocument(raster.getvalue()) as image_only,
    ):
        for original in (native, image_only, native, image_only):
            document.import_pages(original)
        document.save(mixed)
    (stage / "z-duplicate.pdf").write_bytes(mixed.read_bytes())
    return stage, scan, mixed


@pytest.mark.parametrize("limit", [None, "documents", "pages", "bytes"])
def test_docling_plan_preserves_exact_page_sets_in_bounded_manifests(planning_pdfs, monkeypatch, capsys, limit):
    stage, scan, mixed = planning_pdfs
    if limit == "documents":
        monkeypatch.setattr("src.ingest.docling_batch.MAX_DOCUMENTS", 1)
    elif limit == "pages":
        monkeypatch.setattr("src.ingest.docling_batch.MAX_PAGES_CEILING", 2)
    elif limit == "bytes":
        largest = max(path.stat().st_size for path in stage.glob("*.pdf"))
        assert scan.stat().st_size + mixed.stat().st_size > largest
        monkeypatch.setattr("src.ingest.docling_batch.MAX_STAGED_BYTES", largest)

    assert main(["plan", "--input-directory", str(stage)]) == 0
    outputs = sorted(stage.glob("manifest-*.json"))
    assert [path.name for path in outputs] == ["manifest-0001.json", "manifest-0002.json"][: 2 if limit else 1]
    assert json.loads(capsys.readouterr().out) == {
        "manifests": 2 if limit else 1,
        "input_pdfs": 4,
        "planned_pdfs": 2,
        "planned_pages": 3,
        "skipped_no_ocr_pages": 1,
        "skipped_duplicates": 1,
    }
    payloads = [json.loads(path.read_text()) for path in outputs]
    assert all(item["version"] == 1 for item in payloads)
    assert all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in outputs)
    entries = [entry for item in payloads for entry in item["items"]]
    assert [(entry["file"], entry["sha256"], entry["pages"]) for entry in entries] == [
        (source.name, hashlib.sha256(source.read_bytes()).hexdigest(), pages)
        for source, pages in ((scan, [0]), (mixed, [1, 3]))
    ]
    assert len({entry["id"] for entry in entries}) == 2


@pytest.mark.parametrize("fits_individually", [True, False], ids=["split-batch", "reject-pdf"])
def test_docling_plan_budgets_repeated_rasters_after_page_isolation(tmp_path, monkeypatch, capsys, fits_individually):
    pytest.importorskip("pypdfium2")
    image_module = pytest.importorskip("PIL.Image")
    pypdf = pytest.importorskip("pypdf")
    stage = tmp_path.resolve() / "input"
    stage.mkdir(mode=0o700)
    documents = [(stage / "a-scan.pdf", [0, 1]), (stage / "b-scan.pdf", [0, 1, 2, 3])]
    staged_sizes = []
    for (source, pages), color in zip(documents, ("blue", "green"), strict=True):
        raster = io.BytesIO()
        with image_module.new("RGB", (100, 100), color) as image:
            image.save(raster, format="PDF")
        original = pypdf.PdfReader(raster)
        repeated = pypdf.PdfWriter()
        for _ in pages:
            repeated.add_page(original.pages[0])
        repeated.write(source)
        staged_sizes.append(sum(path.stat().st_size for path in _stage_pages(source, pages, tmp_path)))

    original_bytes = sum(source.stat().st_size for source, _ in documents)
    limit = max(original_bytes, *staged_sizes) if fits_individually else max(original_bytes, staged_sizes[0])
    assert original_bytes <= limit < sum(staged_sizes)
    monkeypatch.setattr("src.ingest.docling_batch.MAX_STAGED_BYTES", limit)
    monkeypatch.setattr("src.ingest.docling_batch._linux_offline", lambda: True)
    args = ["plan", "--input-directory", str(stage)]

    if not fits_individually:
        assert staged_sizes[0] <= limit < staged_sizes[1]
        with pytest.raises(SystemExit) as error:
            main(args)
        assert error.value.code == 1
        assert "exceeds the staged PDF size limit: b-scan.pdf" in capsys.readouterr().err
        assert not list(stage.glob("manifest-*.json"))
        return

    assert main(args) == 0
    manifests = [json.loads(path.read_text()) for path in sorted(stage.glob("manifest-*.json"))]
    selections = [[(item["file"], item["pages"]) for item in manifest["items"]] for manifest in manifests]
    assert selections == [[(source.name, pages)] for source, pages in documents]


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("invalid_pdf", "not a readable PDF"),
        ("oversize_pdf", "cannot be read safely within the size limit"),
        ("oversize_selection", "exceeds the selected page limit"),
        ("symlink", "cannot be read safely within the size limit"),
        ("invalid_basename", "'zz-name with spaces.pdf'"),
        ("collision", "manifests already exist. Use a fresh staging directory"),
        ("not_isolated", "requires an isolated non-root Linux runner"),
        ("public_staging", "Batch staging directory must be private"),
    ],
)
def test_docling_plan_refuses_to_publish_any_manifest_for_invalid_input(
    planning_pdfs, monkeypatch, capsys, problem, message
):
    stage, _, mixed = planning_pdfs
    monkeypatch.setattr("src.ingest.docling_batch.MAX_DOCUMENTS", 1)
    bad = stage / "zz-invalid.pdf"
    if problem == "invalid_pdf":
        bad.write_bytes(b"Not a PDF")
    elif problem == "oversize_pdf":
        largest = max(path.stat().st_size for path in stage.glob("*.pdf"))
        monkeypatch.setattr("src.ingest.docling_batch.MAX_STAGED_BYTES", largest)
        bad.write_bytes(b"x" * (largest + 1))
    elif problem == "oversize_selection":
        monkeypatch.setattr("src.ingest.docling_batch.MAX_PAGES_CEILING", 1)
    elif problem == "symlink":
        bad.symlink_to(mixed)
    elif problem == "invalid_basename":
        (stage / "zz-name with spaces.pdf").write_bytes(mixed.read_bytes())
    elif problem == "collision":
        (stage / "manifest-0002.json").write_text("existing plan")
    elif problem == "not_isolated":
        monkeypatch.setattr("src.ingest.docling_batch._linux_offline", lambda: False)
    else:
        stage.chmod(0o755)
    before = {path.name: path.read_bytes() for path in stage.glob("manifest-*.json")}
    with pytest.raises(SystemExit) as error:
        main(["plan", "--input-directory", str(stage)])
    assert error.value.code == 1 and message in capsys.readouterr().err
    assert {path.name: path.read_bytes() for path in stage.glob("manifest-*.json")} == before


@pytest.fixture
def staged_pdfs(tmp_path, monkeypatch):
    image_module = pytest.importorskip("PIL.Image")
    pytest.importorskip("pypdfium2")
    data_dir = tmp_path.resolve()
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    stage = data_dir / STAGED_RESULT_DIR
    stage.mkdir(mode=0o700)
    payload = {"version": 1, "device": "cuda", "docling_version": "2.86.14", "items": []}
    documents = []
    for name, color in (("blue", "blue"), ("green", "green")):
        path = data_dir / f"{name}.pdf"
        with image_module.new("RGB", (300, 300), color) as image:
            image.save(path)
        documents.append(path)
        payload["items"].append(
            {
                "id": name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "pages": [{"page": 0, "markdown": f"Prepared {name} page"}],
            }
        )
    filename = stage / STAGED_RESULT_NAME
    filename.write_text(json.dumps(payload))
    filename.chmod(0o600)
    return documents, filename, payload


def test_cpu_preparation_reuses_batch_pages_for_both_originals(staged_pdfs, monkeypatch):
    from src.ingest.document_preparation import preparation_with_docling

    def unexpected_cpu_call(*args):
        pytest.fail("A valid staged result triggered CPU OCR")

    monkeypatch.setattr("src.ingest.docling_cpu_worker.request_cpu_ocr", unexpected_cpu_call)
    documents, _, _ = staged_pdfs
    converter = preparation_with_docling()
    assert [converter(path, "application/pdf").markdown for path in documents] == [
        "Prepared blue page",
        "Prepared green page",
    ]


def test_docling_preparation_rejects_text_that_would_be_truncated(staged_pdfs):
    from src.ingest.convert import DEFAULT_MAX_CHARS, ENGINE_OCR, ConversionError, convert_to_markdown
    from src.ingest.docling_batch import staged_batch_pages
    from src.ingest.docling_ocr import MAX_MARKDOWN_BYTES
    from src.ingest.document_preparation import preparation_with_docling

    documents, staged, payload = staged_pdfs
    path = documents[0]
    markdown = "a" * (DEFAULT_MAX_CHARS + 1)
    assert len(markdown.encode()) < MAX_MARKDOWN_BYTES
    payload["items"][0]["pages"][0]["markdown"] = markdown
    staged.write_text(json.dumps(payload))
    assert staged_batch_pages(path, (0,)) == {0: markdown}

    with pytest.raises(ConversionError, match=f"OCR output exceeds {DEFAULT_MAX_CHARS} characters") as error:
        preparation_with_docling()(path, "application/pdf")
    assert error.value.engine == ENGINE_OCR

    legacy = convert_to_markdown(path, "application/pdf", page_ocr=lambda *_: {0: markdown})
    assert legacy.engine == ENGINE_OCR
    assert legacy.markdown.endswith(f"[truncated: output exceeded {DEFAULT_MAX_CHARS} characters]")


def test_cpu_preparation_reuses_independent_batches_by_revision_and_pages(staged_pdfs, runtime, monkeypatch):
    from src.ingest.document_preparation import preparation_with_docling

    documents, legacy, payload = staged_pdfs
    root = legacy.parent.parent
    index = legacy.parent / STAGED_RESULTS_INDEX
    index.mkdir(mode=0o700)
    monkeypatch.setattr("src.ingest.docling_ocr._network_sandbox", lambda: ())
    base_args = ["--device", "cpu", "--output-directory", str(index), "--runtime", str(runtime[0].parent)]

    def publish(name, entries):
        manifest = root / f"{name}.json"
        manifest.write_text(json.dumps({"version": 1, "items": entries}))
        return main([*base_args, "--manifest", str(manifest)])

    extra = documents[0].with_name("unrelated.pdf")
    extra.write_bytes(documents[0].read_bytes())
    entries = [
        {"id": doc.stem, "file": doc.name, "sha256": item["sha256"], "pages": [0]}
        for doc, item in zip(documents, payload["items"], strict=True)
    ]
    assert publish("first-batch", entries[:1]) == 0
    converter = preparation_with_docling()
    assert converter(documents[0], "application/pdf").markdown == "document-0000-page-0"
    assert converter(documents[1], "application/pdf").markdown == "Prepared green page"
    legacy.unlink()
    assert publish("second-batch", entries[1:]) == 0
    assert len(list(index.iterdir())) == 2

    files = {json.loads(path.read_text())["items"][0]["sha256"]: path for path in index.iterdir()}
    blue_result = files[entries[0]["sha256"]]
    green_result = files[entries[1]["sha256"]]
    assert blue_result != green_result
    with pytest.raises(SystemExit):
        publish("duplicate-batch", [{**entries[0], "id": extra.stem, "file": extra.name}])
    assert len(list(index.iterdir())) == 2
    assert (runtime[0].parent / "batch-runs").read_text().splitlines() == ["document-0000-page-0.pdf"] * 2

    cpu_calls = []

    def cpu_pages(directory, path, pages):
        assert directory == legacy.parent
        cpu_calls.append((path, pages))
        return {0: "Fresh CPU page"}

    monkeypatch.setattr("src.ingest.docling_cpu_worker.request_cpu_ocr", cpu_pages)
    assert [converter(path, "application/pdf").markdown for path in documents] == [
        "document-0000-page-0",
        "document-0000-page-0",
    ]
    assert cpu_calls == []
    expired = time.time() - STAGED_RESULT_TTL_SECONDS - 5
    os.utime(blue_result, (expired, expired))
    legacy.write_text(json.dumps(payload))
    legacy.chmod(0o600)
    assert converter(documents[0], "application/pdf").markdown == "Prepared blue page"
    assert converter(documents[1], "application/pdf").markdown == "document-0000-page-0"
    assert cpu_calls == []
    legacy.unlink()
    assert converter(documents[0], "application/pdf").markdown == "Fresh CPU page"
    assert converter(documents[1], "application/pdf").markdown == "document-0000-page-0"
    assert cpu_calls == [(documents[0], (0,))]


@pytest.mark.parametrize(
    "problem", ["missing", "different_sha", "different_pages", "different_version", "expired", "link", "public"]
)
@pytest.mark.parametrize("profile", ["docling-cpu", "docling-cuda"])
def test_cpu_preparation_falls_back_if_the_batch_result_cannot_be_reused(staged_pdfs, monkeypatch, problem, profile):
    from connectors.sharepoint.crawler import _convert_with_profile

    documents, staged, payload = staged_pdfs
    if problem == "missing":
        staged.unlink()
    elif problem == "different_sha":
        payload["items"][0]["sha256"] = "0" * 64
        staged.write_text(json.dumps(payload))
    elif problem == "different_pages":
        payload["items"][0]["pages"][0]["page"] = 1
        staged.write_text(json.dumps(payload))
    elif problem == "different_version":
        payload["docling_version"] = "2.86.13"
        staged.write_text(json.dumps(payload))
    elif problem == "expired":
        expired = time.time() - STAGED_RESULT_TTL_SECONDS - 1
        os.utime(staged, (expired, expired))
    elif problem == "link":
        other = staged.rename(staged.with_name("other.json"))
        staged.symlink_to(other)
    else:
        staged.chmod(0o644)

    def cpu_ocr(directory, path, pages):
        assert directory == staged.parent and path == documents[0] and pages == (0,)
        return {0: "Recognized by CPU"}

    monkeypatch.setattr("src.ingest.docling_cpu_worker.request_cpu_ocr", cpu_ocr)
    assert _convert_with_profile(documents[0], "application/pdf", None, profile).markdown == "Recognized by CPU"
