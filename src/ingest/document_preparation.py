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


def preparation_with_docling(device: OCRDevice) -> DocumentPreparer:
    from src.ingest.docling_ocr import DoclingOcr

    ocr = DoclingOcr(
        binary=DOCLING_RUNTIME / "docling-rs",
        models=DOCLING_RUNTIME / "models",
        device=device,
    )

    def prepare(path: Path, mime: str, *, source_path: str | None = None) -> ConvertResult:
        return prepare_document(path, mime, source_path=source_path, page_ocr=ocr)

    return prepare
