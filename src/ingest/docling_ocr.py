from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

from src.ingest.scan_ocr import DEFAULT_MAX_PAGES, MAX_PAGES_CEILING, ScanOcrUnavailable
from src.process_group import kill_group, popen_group_kwargs

DOCLING_VERSION = "2.86.14"
MAX_STAGED_BYTES = 200 * 1024 * 1024
MAX_MARKDOWN_BYTES = 8 * 1024 * 1024
VERSION_PATTERN = re.compile(r"docling-rs ([\d.]+)(?: \(([^\n()]*)\))?(?:; ONNX Runtime [\d.]+)?")
RUNTIME_ENV = ("PATH", "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES", "NVIDIA_VISIBLE_DEVICES")
MODEL_FILES = {
    "DOCLING_LAYOUT_ONNX": "layout_heron.onnx",
    "DOCLING_OCR_DET_ONNX": "ocr_det.onnx",
    "DOCLING_OCR_REC_ONNX": "ocr_rec_v6.onnx",
    "DOCLING_OCR_DICT": "ocr_rec_v6_dict.txt",
    "DOCLING_TABLEFORMER_ENCODER": "tableformer/encoder.onnx",
    "DOCLING_TABLEFORMER_DECODER": "tableformer/decoder.onnx",
    "DOCLING_TABLEFORMER_BBOX": "tableformer/bbox.onnx",
}


def _network_sandbox() -> tuple[str, ...]:
    if sys.platform == "darwin":
        return ("/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)(deny network*)")
    if sys.platform == "linux":
        return ("unshare", "-rn", "--")
    raise ScanOcrUnavailable("Docling requires a network-isolated execution environment on this platform")


@dataclass(frozen=True)
class DoclingOcr:
    binary: Path
    models: Path
    device: Literal["cpu", "cuda"] = "cpu"
    timeout_seconds: int = 300
    max_pages: int = DEFAULT_MAX_PAGES
    network_isolated: bool = False

    def __post_init__(self) -> None:
        if not self.binary.is_absolute() or not self.models.is_absolute():
            raise ValueError("Docling binary and model paths must be absolute")
        if self.device not in ("cpu", "cuda"):
            raise ValueError("Docling device must be cpu or cuda")
        if not 0 < self.timeout_seconds <= 1800 or not 0 < self.max_pages <= MAX_PAGES_CEILING:
            raise ValueError("Docling timeout or page limit is out of range")

    @cached_property
    def _command(self) -> tuple[str, ...]:
        prefix = () if self.network_isolated else _network_sandbox()
        command = (*prefix, str(self.binary))
        try:
            completed = subprocess.run(
                [*command, "--version"],
                env={name: value for name, value in os.environ.items() if name in RUNTIME_ENV},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=True,
                text=True,
            )
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            raise ScanOcrUnavailable("Docling could not start in the network-isolated runtime") from exc
        match = VERSION_PATTERN.fullmatch(completed.stdout.strip())
        if match is None or match[1] != DOCLING_VERSION:
            raise ScanOcrUnavailable(f"Docling OCR requires Docling.rs {DOCLING_VERSION}")
        features = set((match[2] or "").split(", "))
        if self.device == "cuda" and "cuda" not in features:
            raise ScanOcrUnavailable("Docling binary has no CUDA execution provider")
        return command

    def _environment(self) -> dict[str, str]:
        files = {name: self.models / leaf for name, leaf in MODEL_FILES.items()}
        for path in files.values():
            if not path.is_file() or path.stat().st_size == 0:
                raise ScanOcrUnavailable(f"Docling model is missing or empty: {path.relative_to(self.models)}")
        return {
            **{name: value for name, value in os.environ.items() if name in RUNTIME_ENV},
            **{name: str(path) for name, path in files.items()},
            "DOCLING_RS_MODELS_DIR": str(self.models),
            "DOCLING_RS_EP": self.device,
            "DOCLING_RS_FP32": "1",
            "DOCLING_RS_PDF_WORKERS": "1",
            "DOCLING_RS_OCR_SESSIONS": "1",
        }

    def __call__(self, path: Path, pages: tuple[int, ...], source_path: str | None = None) -> dict[int, str]:
        requested = sorted(set(pages))[: self.max_pages]
        if not requested:
            return {}
        if requested[0] < 0:
            raise ValueError("Docling page indices must be nonnegative")
        command = self._command
        try:
            env = self._environment()
            with TemporaryDirectory(prefix="agnes-docling-") as directory:
                root = Path(directory)
                inputs = _stage_pages(path, requested, root)
                markdown = self._recognize(root, inputs, command, env)
                return {page: markdown[file] for page, file in zip(requested, inputs, strict=True) if markdown[file]}
        except (OSError, UnicodeError) as exc:
            raise ScanOcrUnavailable("Docling could not read or write its offline conversion files") from exc

    def recognize_batch(self, documents: tuple[tuple[Path, tuple[int, ...]], ...]) -> tuple[dict[int, str], ...]:
        total_pages = sum(len(pages) for _, pages in documents)
        if not 0 < total_pages <= self.max_pages:
            raise ValueError("Docling batch page limit exceeded")
        if any(not pages or min(pages) < 0 or len(set(pages)) != len(pages) for _, pages in documents):
            raise ValueError("Docling batch requires distinct nonnegative page indices")
        command = self._command
        try:
            env = self._environment()
            with TemporaryDirectory(prefix="agnes-docling-") as directory:
                root = Path(directory)
                prepared = []
                remaining = MAX_STAGED_BYTES
                for index, (path, pages) in enumerate(documents):
                    ordered = sorted(pages)
                    files = _stage_pages(path, ordered, root, stem=f"document-{index:04d}-page", max_bytes=remaining)
                    remaining -= sum(file.stat().st_size for file in files)
                    prepared.append(dict(zip(ordered, files, strict=True)))
                inputs = [file for item in prepared for file in item.values()]
                markdown = self._recognize(root, inputs, command, env)
                if not all(markdown.values()):
                    raise ScanOcrUnavailable("Docling batch did not recognize every requested page")
                return tuple({page: markdown[file] for page, file in item.items()} for item in prepared)
        except (OSError, UnicodeError) as exc:
            raise ScanOcrUnavailable("Docling could not read or write its offline conversion files") from exc

    def _recognize(
        self, root: Path, inputs: list[Path], command: tuple[str, ...], env: dict[str, str]
    ) -> dict[Path, str]:
        output = root / "output"
        output.mkdir()
        _run(
            (
                *command,
                "--force-full-page-ocr",
                "--ocr-engine",
                "ppocr",
                "--to",
                "md",
                "--output",
                str(output),
                "--abort-on-error",
                *(str(file) for file in inputs),
            ),
            cwd=root,
            env=env,
            timeout=self.timeout_seconds,
        )
        result: dict[Path, str] = {}
        budget = MAX_MARKDOWN_BYTES
        for path in inputs:
            with (output / f"{path.stem}.md").open("rb") as file:
                text = file.read(budget + 1)
            if len(text) > budget:
                raise ScanOcrUnavailable("Docling Markdown exceeds the document output limit")
            budget -= len(text)
            result[path] = text.decode("utf-8").strip()
        return result


def _stage_pages(
    path: Path, pages: list[int], root: Path, *, stem: str = "page", max_bytes: int = MAX_STAGED_BYTES
) -> list[Path]:
    import pypdfium2 as pdfium

    try:
        with pdfium.PdfDocument(str(path)) as source:
            if pages[-1] >= len(source):
                raise ScanOcrUnavailable("Docling OCR page selection exceeds the PDF page count")
            inputs: list[Path] = []
            remaining = max_bytes
            for page in pages:
                dest = root / f"{stem}-{page}.pdf"
                with pdfium.PdfDocument.new() as isolated:
                    isolated.import_pages(source, [page])
                    isolated.save(dest)
                remaining -= dest.stat().st_size
                if remaining < 0:
                    raise ScanOcrUnavailable("Docling OCR page selection exceeds the staged PDF size limit")
                inputs.append(dest)
            return inputs
    except pdfium.PdfiumError as exc:
        raise ScanOcrUnavailable("Docling could not stage the selected PDF pages") from exc


def _run(command: tuple[str, ...], *, cwd: Path, env: dict[str, str], timeout: int) -> None:
    with subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **popen_group_kwargs(),
    ) as process:
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            kill_group(process)
            process.wait()
            raise ScanOcrUnavailable("Docling exceeded the document conversion time limit") from exc
        if code:
            raise ScanOcrUnavailable(f"Docling {env['DOCLING_RS_EP']} conversion failed (exit {code})")
