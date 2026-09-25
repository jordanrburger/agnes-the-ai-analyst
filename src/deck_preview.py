"""Render an Office deck into per-slide PNGs, cached on local disk.

pptx → PDF with the process's LibreOffice (``convert_office_to_pdf``), then
each PDF page → PNG with pypdfium2. The cache is content-addressed — the key
is the SHA-256 of the deck's bytes — so a re-written deck is a new key and a
stale render can never be served for it.

Why local disk, not the object store: ``object_store()`` is ``None`` on any
instance without S3 configured, and a preview must work there too. The
layout mirrors ``src/images/variants.py``: atomic publish via a ``.part``
directory renamed into place, and count-bounded eviction.

A render is published whole or not at all; a reader never sees half a deck.
The ``refs/`` files bind a key to one (user, chat, path) so the slide route
can refuse a key that the caller never resolved through a file they own.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from src.db import _get_data_dir
from src.ingest.convert import ConversionError, MissingConversionDependency, convert_office_to_pdf

log = logging.getLogger(__name__)

CACHE_SUBDIR = "cache/deck-preview"
MANIFEST = "manifest.json"
MAX_SLIDES = 60
MAX_EDGE_PX = 1600
MAX_RENDER_SCALE = 2.0
MAX_CACHED_DECKS = 200
# Every fresh open rewrites the ref, so only an idle binding ages out.
REF_TTL_SECONDS = 24 * 3600
KEY_RE = re.compile(r"^[0-9a-f]{64}$")
# Failures of the host, not of the deck: published nowhere, so the next
# request after the host recovers renders the deck again.
TRANSIENT_ERROR_CLASSES = frozenset({"missing_dependency", "timeout", "memory_kill", "worker_crash"})
# PDFium is not thread-safe (see ``src/ingest/scan_ocr.py``): one rasteriser
# per process at a time, whichever render thread holds it.
_PDFIUM_LOCK = threading.Lock()

RenderStatus = Literal["ready", "failed"]


@dataclass(frozen=True)
class RenderedSlide:
    index: int
    width: int
    height: int


@dataclass(frozen=True)
class DeckRender:
    key: str
    status: RenderStatus
    slides: tuple[RenderedSlide, ...] = ()
    slide_total: int = 0
    truncated: bool = False
    error_class: str | None = None


def deck_key(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def cache_root() -> Path:
    return Path(_get_data_dir()) / CACHE_SUBDIR


def _slide_name(n: int) -> str:
    return f"slide-{n:03d}.png"


def load_render(key: str) -> DeckRender | None:
    if not KEY_RE.fullmatch(key):
        return None
    folder = cache_root() / key
    try:
        raw = json.loads((folder / MANIFEST).read_text())
        os.utime(folder)  # LRU touch: eviction keeps what is being read
    except (OSError, ValueError):
        return None
    return DeckRender(
        key=key,
        status=raw["status"],
        slides=tuple(RenderedSlide(**s) for s in raw.get("slides", [])),
        slide_total=int(raw.get("slide_total", 0)),
        truncated=bool(raw.get("truncated", False)),
        error_class=raw.get("error_class"),
    )


def slide_path(key: str, n: int) -> Path | None:
    if not KEY_RE.fullmatch(key) or not 1 <= n <= MAX_SLIDES:
        return None
    path = cache_root() / key / _slide_name(n)
    return path if path.is_file() else None


def _pdf_to_pngs(pdf_path: Path, out_dir: Path) -> tuple[list[RenderedSlide], int]:
    import pypdfium2 as pdfium  # the `extraction` extra

    with _PDFIUM_LOCK:
        return _rasterise(pdfium, pdf_path, out_dir)


def _rasterise(pdfium, pdf_path: Path, out_dir: Path) -> tuple[list[RenderedSlide], int]:
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        total = len(pdf)
        slides: list[RenderedSlide] = []
        for i in range(min(total, MAX_SLIDES)):
            page = pdf[i]
            try:
                w_pt, h_pt = page.get_size()
                scale = min(MAX_RENDER_SCALE, MAX_EDGE_PX / max(w_pt, h_pt, 1.0))
                image = page.render(scale=scale).to_pil()
                image.save(out_dir / _slide_name(i + 1), format="PNG", optimize=True)
                slides.append(RenderedSlide(index=i + 1, width=image.width, height=image.height))
            finally:
                page.close()
        return slides, total
    finally:
        pdf.close()


def _publish(root: Path, staging: Path, result: DeckRender) -> None:
    (staging / MANIFEST).write_text(json.dumps(asdict(result)))
    try:
        os.replace(staging, root / result.key)
    except OSError:
        # Another process published the same key first; theirs is identical.
        shutil.rmtree(staging, ignore_errors=True)
    _prune(root)


def _prune(root: Path) -> None:
    decks = [p for p in root.iterdir() if p.is_dir() and KEY_RE.fullmatch(p.name)]
    if len(decks) > MAX_CACHED_DECKS:
        decks.sort(key=lambda p: p.stat().st_mtime)
        for stale in decks[: len(decks) - MAX_CACHED_DECKS]:
            shutil.rmtree(stale, ignore_errors=True)
    refs = root / "refs"
    if refs.is_dir():
        cutoff = time.time() - REF_TTL_SECONDS
        for ref in refs.iterdir():
            try:
                if ref.stat().st_mtime < cutoff:
                    ref.unlink()
            except OSError:
                pass


def render_deck(data: bytes, filename: str, *, to_pdf: Callable[[Path, str], Path] | None = None) -> DeckRender:
    """Render ``data`` (a .pptx) or return the cached render. Blocking — call it off the event loop."""
    key = deck_key(data)
    cached = load_render(key)
    if cached is not None:
        return cached
    convert = to_pdf or convert_office_to_pdf
    root = cache_root()
    root.mkdir(parents=True, exist_ok=True)
    staging = root / f"{key}.{os.getpid()}-{threading.get_ident()}.part"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    work = Path(tempfile.mkdtemp(prefix="agnes-deck-"))
    pdf_path: Path | None = None
    try:
        src = work / "input.pptx"
        src.write_bytes(data)
        try:
            pdf_path = convert(src, filename)
            slides, total = _pdf_to_pngs(pdf_path, staging)
            if slides:
                result = DeckRender(
                    key=key,
                    status="ready",
                    slides=tuple(slides),
                    slide_total=total,
                    truncated=total > len(slides),
                )
            else:
                # A zero-page PDF: say so, so the pane can offer the text preview.
                result = DeckRender(key=key, status="failed", error_class="empty_deck")
        except (MissingConversionDependency, ImportError):
            # An environment problem (no LibreOffice, or no pypdfium2 from the
            # `extraction` extra), not a property of the deck: never cache it.
            return DeckRender(key=key, status="failed", error_class="missing_dependency")
        except ConversionError as exc:
            result = DeckRender(key=key, status="failed", error_class=exc.error_class or "conversion_failed")
            if result.error_class in TRANSIENT_ERROR_CLASSES:
                return result
        except Exception:  # pypdfium2 raises its own PdfiumError; a bad PDF is a property of the deck
            log.warning("deck preview: rasterising %s failed", filename, exc_info=True)
            result = DeckRender(key=key, status="failed", error_class="render_failed")
        _publish(root, staging, result)
        return load_render(key) or result
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if pdf_path is not None:
            shutil.rmtree(pdf_path.parent, ignore_errors=True)
        shutil.rmtree(staging, ignore_errors=True)


def _ref_path(email: str, chat_id: str, path: str) -> Path:
    name = hashlib.sha256(f"{email}\0{chat_id}\0{path}".encode()).hexdigest()
    return cache_root() / "refs" / name


def write_ref(email: str, chat_id: str, path: str, key: str) -> None:
    target = _ref_path(email, chat_id, path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}-{threading.get_ident()}.part")
    tmp.write_text(key)
    os.replace(tmp, target)


def read_ref(email: str, chat_id: str, path: str) -> str | None:
    ref = _ref_path(email, chat_id, path)
    try:
        if ref.stat().st_mtime < time.time() - REF_TTL_SECONDS:
            return None
        key = ref.read_text().strip()
    except OSError:
        return None
    return key if KEY_RE.fullmatch(key) else None


def drop_ref(email: str, chat_id: str, path: str) -> None:
    """Unbind a path whose file is gone, so its old slides stop resolving."""
    _ref_path(email, chat_id, path).unlink(missing_ok=True)
