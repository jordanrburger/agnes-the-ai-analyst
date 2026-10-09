from pathlib import Path

import pytest

from src.ingest import convert


def test_convert_office_to_pdf_delegates_with_its_own_engine(monkeypatch, tmp_path: Path) -> None:
    seen = {}

    def fake(path, filename, target_format, *, engine, timeout=None, isolate_network=False, wait_for_lock=True):
        seen.update(path=path, filename=filename, target=target_format, engine=engine)
        out = tmp_path / "out" / "deck.pdf"
        out.parent.mkdir()
        out.write_bytes(b"%PDF-1.7")
        return out

    monkeypatch.setattr(convert, "_run_libreoffice_convert", fake)
    src = tmp_path / "deck.pptx"
    src.write_bytes(b"PK")

    result = convert.convert_office_to_pdf(src, "deck.pptx")

    assert result.read_bytes() == b"%PDF-1.7"
    assert seen == {
        "path": src,
        "filename": "deck.pptx",
        "target": "pdf",
        "engine": convert.ENGINE_DECK_PREVIEW,
    }


def test_convert_office_to_pdf_propagates_missing_libreoffice(monkeypatch, tmp_path: Path) -> None:
    def missing(path, filename, target_format, *, engine, timeout=None, isolate_network=False, wait_for_lock=True):
        raise convert.MissingConversionDependency(filename, "libreoffice", engine=engine)

    monkeypatch.setattr(convert, "_run_libreoffice_convert", missing)
    with pytest.raises(convert.MissingConversionDependency):
        convert.convert_office_to_pdf(tmp_path / "deck.pptx", "deck.pptx")
