from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

FOLDERS = ("A", "B", "C")

TEXTS = {
    "A/a-notes.docx": (
        "Orvantis Holdings is a fictional holding company based in Lisbon. "
        "Its board meets quarterly. General notes for the team."
    ),
    "A/move-me.docx": "Meeting notes about the Lisbon office move. Facilities will publish a new floor plan.",
    "A/people-link.docx": "Draft travel policy for the operations team. Expenses above 500 need approval.",
    "B/b-deal.docx": (
        "Orvantis Holdings acquired Brenmoor Ltd for 41 million on 3 March. "
        "The deal closed after a short due diligence."
    ),
    "B/linked.docx": "Integration plan for Brenmoor Ltd after the acquisition. Phase one covers finance systems.",
    "B/only-kelvenna.docx": (
        "Kelvenna Ltd supplies packaging to Brenmoor Ltd under a three year contract signed in 2025."
    ),
    "C/c-notes.docx": "Quarterly newsletter for all staff. The canteen will close for renovation in May.",
}

SHEET_KEY = "A/unique.xlsx"

_CONTENT_TYPES_DOCX = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/word/document.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    "</Types>"
)

_ROOT_RELS_DOCX = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="word/document.xml"/>'
    "</Relationships>"
)

_CONTENT_TYPES_XLSX = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    "</Types>"
)

_ROOT_RELS_XLSX = _ROOT_RELS_DOCX.replace("word/document.xml", "xl/workbook.xml")

_WORKBOOK = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
    '<sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
)

_WORKBOOK_RELS = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
    'Target="worksheets/sheet1.xml"/>'
    "</Relationships>"
)


def canary(run_id: str, key: str) -> str:
    return f"cnry-{run_id}-{Path(key).stem}"


def _paragraph(text: str) -> str:
    return f"<w:p><w:r><w:t>{escape(text)}</w:t></w:r></w:p>"


def _write_docx(path: Path, paragraphs: list[str]) -> None:
    body = "".join(_paragraph(t) for t in paragraphs)
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES_DOCX)
        z.writestr("_rels/.rels", _ROOT_RELS_DOCX)
        z.writestr("word/document.xml", document)


def _write_xlsx(path: Path, cells: list[str]) -> None:
    rows = "".join(
        f'<row r="{i}"><c r="A{i}" t="inlineStr"><is><t>{escape(t)}</t></is></c></row>'
        for i, t in enumerate(cells, start=1)
    )
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{rows}</sheetData></worksheet>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES_XLSX)
        z.writestr("_rels/.rels", _ROOT_RELS_XLSX)
        z.writestr("xl/workbook.xml", _WORKBOOK)
        z.writestr("xl/_rels/workbook.xml.rels", _WORKBOOK_RELS)
        z.writestr("xl/worksheets/sheet1.xml", sheet)


def write_fixture(out_dir: Path, run_id: str) -> list[str]:
    keys = []
    for key, text in TEXTS.items():
        path = out_dir / key
        path.parent.mkdir(parents=True, exist_ok=True)
        _write_docx(path, [text, f"Reference code {canary(run_id, key)}."])
        keys.append(key)
    sheet = out_dir / SHEET_KEY
    sheet.parent.mkdir(parents=True, exist_ok=True)
    _write_xlsx(
        sheet,
        [
            "Salary review 2026 (confidential)",
            canary(run_id, SHEET_KEY),
            "Orvantis Holdings bonus pool 2.3 million",
        ],
    )
    keys.append(SHEET_KEY)
    return sorted(keys)
