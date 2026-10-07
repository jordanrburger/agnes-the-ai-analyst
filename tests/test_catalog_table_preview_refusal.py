from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "app/web/templates/catalog_table_detail.html"


def _preview_source() -> str:
    text = TEMPLATE.read_text()
    start = text.index("window.openTablePreviewModal")
    return text[start : text.index("window.closeTablePreviewModal")]


def test_preview_renders_structured_refusal_hint_not_object():
    src = _preview_source()
    assert "d.hint" in src
    assert "d.connect_url" in src
    assert "err.detail.message || err.detail" not in src


def test_preview_refusal_text_is_never_raw_html():
    src = _preview_source()
    assert "box.textContent = String(msg)" in src
    assert "a.textContent" in src
    assert "https?" in src
    assert "innerHTML = '<div class=\"td-preview-error\">' + escapeHtml(String(msg))" not in src


def test_preview_shows_protected_columns_via_text_content():
    src = _preview_source()
    assert "d.columns" in src
    assert "Protected columns: " in src
    assert "cols.textContent = 'Protected columns: ' + protectedCols.join(', ')" in src
    assert "innerHTML" not in src.split("if (protectedCols.length)")[1].split("return;")[0]


def test_preview_links_a_root_relative_connect_url():
    src = _preview_source()
    assert "/^(https?:\\/\\/|\\/(?!\\/))/i.test(d.connect_url)" in src
