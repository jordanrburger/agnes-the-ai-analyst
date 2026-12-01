from dataclasses import replace
from pathlib import Path
from typing import Literal, Protocol

from src.ingest.convert import ConvertResult, PageOcr

DOCLING_RUNTIME = Path("/opt/agnes/docling")
OCRDevice = Literal["cpu", "cuda"]
PreparationProfile = Literal["default", "docling-cpu", "docling-cuda"]


def preparation_recipe(profile: str) -> Literal["default", "docling"]:
    if profile in ("docling-cpu", "docling-cuda"):
        return "docling"
    if profile == "default":
        return "default"
    raise ValueError("Unknown document preparation profile")


class DocumentPreparer(Protocol):
    def __call__(self, path: Path, mime: str, *, source_path: str | None = None) -> ConvertResult: ...


def prepare_document(
    path: Path,
    mime: str,
    *,
    source_path: str | None = None,
    page_ocr: PageOcr | None = None,
) -> ConvertResult:
    from src.ingest.convert import convert_to_markdown

    if page_ocr is None:
        return convert_to_markdown(path, mime, source_path=source_path)
    return convert_to_markdown(path, mime, source_path=source_path, page_ocr=page_ocr)


def preparation_with_docling() -> DocumentPreparer:
    def cpu_pages(path: Path, pages: tuple[int, ...], _source_path: str | None) -> dict[int, str]:
        from app.utils import get_data_dir
        from src.ingest.docling_batch import STAGED_RESULT_DIR, staged_batch_pages
        from src.ingest.docling_cpu_worker import request_cpu_ocr
        from src.ingest.scan_ocr import ScanOcrUnavailable

        recognized = staged_batch_pages(path, pages)
        if recognized is None:
            recognized = request_cpu_ocr(get_data_dir() / STAGED_RESULT_DIR, path, pages)
        if recognized is None:
            raise ScanOcrUnavailable("The isolated CPU OCR worker is unavailable")
        if set(recognized) != set(pages) or not all(text.strip() for text in recognized.values()):
            raise ScanOcrUnavailable("Docling OCR did not recognize every selected page")
        return recognized

    def prepare(path: Path, mime: str, *, source_path: str | None = None) -> ConvertResult:
        from src.ingest.convert import convert_to_markdown

        return convert_to_markdown(path, mime, source_path=source_path, page_ocr=cpu_pages, require_complete_ocr=True)

    return prepare


def preparation_with_table_evidence(preparer: DocumentPreparer) -> DocumentPreparer:
    def prepare(path: Path, mime: str, *, source_path: str | None = None) -> ConvertResult:
        from src.ingest.table_evidence import read_text_table_evidence
        from src.ingest.workbook_evidence import read_workbook_evidence

        converted = preparer(path, mime, source_path=source_path)
        evidence = (
            read_workbook_evidence(path)
            if path.suffix.lower() == ".xlsx"
            else read_text_table_evidence(path, converted.markdown, source_path=source_path)
        )
        return replace(converted, table_evidence=evidence)

    return prepare
