import io
import shutil as _shutil
from pathlib import Path

import pytest

from src import deck_preview
from src.ingest.convert import ConversionError, MissingConversionDependency


def _pdf_bytes(pages: int, size=(960, 540)) -> bytes:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument.new()
    for _ in range(pages):
        pdf.new_page(*size)
    buf = io.BytesIO()
    pdf.save(buf)
    return buf.getvalue()


def _fake_to_pdf(pages: int, calls: list | None = None):
    def to_pdf(src: Path, filename: str) -> Path:
        if calls is not None:
            calls.append(filename)
        out = src.parent / "converted" / "deck.pdf"
        out.parent.mkdir()
        out.write_bytes(_pdf_bytes(pages))
        return out

    return to_pdf


@pytest.fixture(autouse=True)
def _data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))


def test_renders_every_page_to_a_png_and_caches_it() -> None:
    calls: list = []
    result = deck_preview.render_deck(b"deck-v1", "q3.pptx", to_pdf=_fake_to_pdf(3, calls))

    assert result.status == "ready"
    assert [s.index for s in result.slides] == [1, 2, 3]
    assert result.slide_total == 3 and result.truncated is False
    assert max(result.slides[0].width, result.slides[0].height) <= 1600
    png = deck_preview.slide_path(result.key, 1)
    assert png is not None and png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    again = deck_preview.render_deck(b"deck-v1", "q3.pptx", to_pdf=_fake_to_pdf(3, calls))
    assert again == result
    assert calls == ["q3.pptx"]  # second call served from the cache


def test_caps_the_slide_count_and_says_so() -> None:
    result = deck_preview.render_deck(b"long", "long.pptx", to_pdf=_fake_to_pdf(deck_preview.MAX_SLIDES + 5))
    assert len(result.slides) == deck_preview.MAX_SLIDES
    assert result.slide_total == deck_preview.MAX_SLIDES + 5
    assert result.truncated is True
    assert deck_preview.slide_path(result.key, deck_preview.MAX_SLIDES + 1) is None


def test_a_conversion_failure_is_cached_as_failed() -> None:
    def broken(src: Path, filename: str) -> Path:
        raise ConversionError(filename, "libreoffice exited with status 1", error_class="libreoffice_no_output")

    result = deck_preview.render_deck(b"bad", "bad.pptx", to_pdf=broken)
    assert result.status == "failed" and result.error_class == "libreoffice_no_output"
    assert deck_preview.load_render(result.key) == result


def test_missing_libreoffice_is_not_cached() -> None:
    def missing(src: Path, filename: str) -> Path:
        raise MissingConversionDependency(filename, "libreoffice")

    result = deck_preview.render_deck(b"x", "x.pptx", to_pdf=missing)
    assert result.status == "failed" and result.error_class == "missing_dependency"
    assert deck_preview.load_render(result.key) is None


def test_a_missing_rasteriser_is_not_cached(monkeypatch) -> None:
    def no_pdfium(pdf_path: Path, out_dir: Path):
        raise ImportError("No module named 'pypdfium2'")

    monkeypatch.setattr(deck_preview, "_pdf_to_pngs", no_pdfium)
    result = deck_preview.render_deck(b"y", "y.pptx", to_pdf=_fake_to_pdf(1))
    assert result.status == "failed" and result.error_class == "missing_dependency"
    assert deck_preview.load_render(result.key) is None


def test_a_deck_with_no_pages_is_failed_not_ready(monkeypatch) -> None:
    monkeypatch.setattr(deck_preview, "_rasterise", lambda pdfium, pdf_path, out_dir: ([], 0))
    result = deck_preview.render_deck(b"empty", "empty.pptx", to_pdf=_fake_to_pdf(1))
    assert result.status == "failed" and result.error_class == "empty_deck"
    assert deck_preview.load_render(result.key) == result


@pytest.mark.parametrize("error_class", ["timeout", "memory_kill", "worker_crash"])
def test_a_host_failure_is_not_cached(error_class: str) -> None:
    def overloaded(src: Path, filename: str) -> Path:
        raise ConversionError(filename, "libreoffice gave up", error_class=error_class)

    result = deck_preview.render_deck(b"fine", "fine.pptx", to_pdf=overloaded)
    assert result.status == "failed" and result.error_class == error_class
    assert deck_preview.load_render(result.key) is None


def test_rasterising_is_serialised_across_threads(monkeypatch) -> None:
    import threading
    import time as _time

    real = deck_preview._rasterise
    active = 0
    peak = 0
    guard = threading.Lock()

    def slow(*args):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        _time.sleep(0.05)
        try:
            return real(*args)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(deck_preview, "_rasterise", slow)
    threads = [
        threading.Thread(
            target=deck_preview.render_deck, args=(bytes([i]) * 8, "d.pptx"), kwargs={"to_pdf": _fake_to_pdf(1)}
        )
        for i in range(3)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak == 1


def test_an_idle_ref_expires(monkeypatch) -> None:
    deck_preview.write_ref("a@example.com", "chat_1", "d.pptx", "a" * 64)
    monkeypatch.setattr(deck_preview, "REF_TTL_SECONDS", -1)
    assert deck_preview.read_ref("a@example.com", "chat_1", "d.pptx") is None


def test_drop_ref_unbinds_the_path() -> None:
    deck_preview.write_ref("a@example.com", "chat_1", "d.pptx", "a" * 64)
    deck_preview.drop_ref("a@example.com", "chat_1", "d.pptx")
    deck_preview.drop_ref("a@example.com", "chat_1", "d.pptx")  # idempotent
    assert deck_preview.read_ref("a@example.com", "chat_1", "d.pptx") is None


def test_slide_path_rejects_a_key_that_is_not_a_hash() -> None:
    assert deck_preview.slide_path("../../etc", 1) is None
    assert deck_preview.load_render("../../etc") is None


def test_refs_bind_a_key_to_one_user_chat_and_path() -> None:
    deck_preview.write_ref("a@example.com", "chat_1", "outputs/q3.pptx", "a" * 64)
    assert deck_preview.read_ref("a@example.com", "chat_1", "outputs/q3.pptx") == "a" * 64
    assert deck_preview.read_ref("b@example.com", "chat_1", "outputs/q3.pptx") is None
    assert deck_preview.read_ref("a@example.com", "chat_2", "outputs/q3.pptx") is None


def test_prune_keeps_the_newest_decks(monkeypatch) -> None:
    monkeypatch.setattr(deck_preview, "MAX_CACHED_DECKS", 2)
    keys = [deck_preview.render_deck(bytes([i]), "d.pptx", to_pdf=_fake_to_pdf(1)).key for i in range(3)]
    assert deck_preview.load_render(keys[0]) is None
    assert deck_preview.load_render(keys[2]) is not None


@pytest.mark.skipif(_shutil.which("soffice") is None, reason="LibreOffice not installed")
def test_a_real_pptx_renders_with_libreoffice() -> None:
    from tests.test_chat_session_files import _pptx_bytes

    result = deck_preview.render_deck(_pptx_bytes(("Hello", ["world"]), ("Second", [])), "real.pptx")
    assert result.status == "ready"
    assert result.slide_total == 2
