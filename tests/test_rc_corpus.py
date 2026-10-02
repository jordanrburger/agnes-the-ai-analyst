from __future__ import annotations

import hashlib
import io
import json
import subprocess
import zipfile
from datetime import date, datetime, time
from pathlib import Path

import duckdb
import pyarrow as pa
import pytest
import yaml
from PIL import Image

from tests.remote import _corpus

MANIFEST = _corpus.load_manifest()
DOCUMENTS = MANIFEST.get("documents") or []
TABULAR = MANIFEST.get("tabular") or []
OWN = DOCUMENTS + TABULAR
OWN_DIRS = ("documents", "tabular")
MAX_FILE_BYTES = 1024 * 1024
MAX_CORPUS_BYTES = 15 * 1024 * 1024
COLLECTION_FORMATS = {
    "txt",
    "md",
    "html",
    "rtf",
    "csv",
    "tsv",
    "json",
    "jsonl",
    "xlsx",
    "parquet",
    "docx",
    "pptx",
    "epub",
    "eml",
    "pdf",
    "png",
    "jpg",
    "jpeg",
    "gif",
    "webp",
    "zip",
}
CHAT_ONLY_FORMATS = {"svg", "xls"}
DUCKDB_READERS = {
    "csv": "read_csv_auto('{path}')",
    "tsv": "read_csv_auto('{path}', delim='\\t')",
    "parquet": "read_parquet('{path}')",
    "json": "read_json_auto('{path}')",
    "jsonl": "read_json_auto('{path}')",
}
CHECKED = [entry for entry in OWN if entry.get("checks")]
SIZED_BYTES = 300_000


def _id(entry: dict) -> str:
    return entry["path"]


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_manifest_has_documents_and_tabular_sections() -> None:
    assert DOCUMENTS, "manifest has no documents section"
    assert TABULAR, "manifest has no tabular section"


def test_every_committed_file_has_exactly_one_entry() -> None:
    committed = sorted(
        path.relative_to(_corpus.CORPUS_DIR).as_posix()
        for folder in OWN_DIRS
        for path in (_corpus.CORPUS_DIR / folder).rglob("*")
        if path.is_file()
    )
    listed = sorted(entry["path"] for entry in OWN)
    assert committed == listed


@pytest.mark.parametrize("entry", OWN, ids=_id)
def test_entry_matches_committed_bytes(entry: dict) -> None:
    data = _corpus.corpus_path(entry["path"]).read_bytes()
    assert len(data) == entry["bytes"], f"{entry['path']}: byte count differs from the manifest"
    assert hashlib.sha256(data).hexdigest() == entry["sha256"], f"{entry['path']}: sha256 differs from the manifest"
    assert len(data) <= MAX_FILE_BYTES, f"{entry['path']}: over {MAX_FILE_BYTES} bytes"


def test_whole_corpus_stays_small() -> None:
    total = sum(path.stat().st_size for path in _corpus.CORPUS_DIR.rglob("*") if path.is_file())
    assert total <= MAX_CORPUS_BYTES, f"corpus is {total} bytes"


def test_corpus_covers_every_collection_and_chat_format() -> None:
    formats = {entry["format"] for entry in OWN}
    assert COLLECTION_FORMATS - formats == set()
    assert CHAT_ONLY_FORMATS - formats == set()
    assert {entry["lang"] for entry in DOCUMENTS} == {"en", "cs"}


def test_planted_tokens_are_unique_across_the_corpus() -> None:
    tokens = [fact["token"] for entry in DOCUMENTS for fact in entry["planted"]]
    assert len(tokens) == len(set(tokens))


@pytest.mark.parametrize("entry", DOCUMENTS, ids=_id)
def test_document_carries_planted_facts_and_questions(entry: dict) -> None:
    questions = entry["questions"]
    assert 1 <= len(questions) <= 3, f"{entry['path']}: {len(questions)} questions"
    assert all(q["q"] and q["expect"] for q in questions), f"{entry['path']}: empty question or answer"
    if entry.get("visual_only"):
        assert entry["planted"] == [], f"{entry['path']}: a visual-only document plants no text"
        return
    assert 2 <= len(entry["planted"]) <= 5, f"{entry['path']}: {len(entry['planted'])} planted facts"
    for fact in entry["planted"]:
        assert fact["token"] in fact["text"], f"{entry['path']}: token missing from its own sentence"
    for question in questions:
        fact = next(f for f in entry["planted"] if f["token"] == question["token"])
        assert question["expect"] in fact["text"], f"{entry['path']}: answer not in the planted sentence"


@pytest.mark.parametrize("entry", [e for e in DOCUMENTS if e["format"] not in _corpus.IMAGE_FORMATS], ids=_id)
def test_planted_text_survives_extraction(entry: dict) -> None:
    text = _flat(_corpus.extract_text(_corpus.corpus_path(entry["path"])))
    for fact in entry["planted"]:
        assert fact["token"] in text, f"{entry['path']}: {fact['token']} not in extracted text"
        assert _flat(fact["text"]) in text, f"{entry['path']}: sentence for {fact['token']} not in extracted text"


@pytest.mark.parametrize("entry", [e for e in DOCUMENTS if e["format"] in _corpus.IMAGE_FORMATS], ids=_id)
def test_image_documents_decode_and_are_marked_visual(entry: dict) -> None:
    with Image.open(_corpus.corpus_path(entry["path"])) as image:
        image.load()
        assert image.width >= 1000, f"{entry['path']}: too small for legible text"
        assert image.format.lower() in {entry["format"], "jpeg"}
    assert entry.get("visual") is True
    assert all(fact["where"] == "image" for fact in entry["planted"])


def _relation(con: duckdb.DuckDBPyConnection, entry: dict) -> str:
    path = _corpus.corpus_path(entry["path"])
    if entry["format"] in DUCKDB_READERS:
        return DUCKDB_READERS[entry["format"]].format(path=path.as_posix())
    data = path.read_bytes()
    if entry["format"] == "xlsx":
        rows = next(iter(_corpus.xlsx_rows(data).values()))
    elif entry["format"] == "xls":
        rows = _corpus.xls_rows(data)
    else:
        raise AssertionError(f"no reader for {entry['format']}")
    header, body = rows[0], rows[1:]
    width = len(header)
    columns = {name: [(row + [None] * width)[i] for row in body] for i, name in enumerate(header)}
    con.register("sheet_rows", pa.table(columns))
    return "sheet_rows"


@pytest.mark.parametrize("entry", CHECKED, ids=_id)
def test_table_shape_and_checks_hold(entry: dict) -> None:
    con = duckdb.connect()
    relation = _relation(con, entry)
    described = [row[0] for row in con.execute(f"DESCRIBE SELECT * FROM {relation}").fetchall()]
    assert described == entry["columns"], f"{entry['path']}: columns differ from the manifest"
    assert con.execute(f"SELECT COUNT(*) FROM {relation}").fetchone()[0] == entry["rows"]
    for check in entry["checks"]:
        value = con.execute(check["sql"].format(table=relation)).fetchone()[0]
        assert str(value) == check["expect"], f"{entry['path']}: {check['sql']} gave {value}"


@pytest.mark.parametrize("entry", [e for e in OWN if e["format"] == "xlsx"], ids=_id)
def test_xlsx_date_columns_read_as_dates(entry: dict) -> None:
    sheets = _corpus.xlsx_rows(_corpus.corpus_path(entry["path"]).read_bytes())
    date_columns = 0
    for name, rows in sheets.items():
        header, body = rows[0], rows[1:]
        for index, column in enumerate(header):
            values = [row[index] for row in body if index < len(row) and row[index] is not None]
            named_as_date = str(column).endswith("_date") or column == "month"
            if not named_as_date and not any(isinstance(v, date) for v in values):
                continue
            date_columns += 1
            assert values, f"{entry['path']}: {name}.{column} is empty"
            assert all(isinstance(v, date) for v in values), f"{entry['path']}: {name}.{column} holds non-date cells"
            assert all(date(2000, 1, 1) <= v <= date(2100, 1, 1) for v in values), f"{entry['path']}: {name}.{column}"
    assert date_columns, f"{entry['path']}: no date column to check"


def test_xlsx_rows_reads_a_date_styled_cell_as_a_date() -> None:
    data = _corpus.corpus_path("documents/en/kestrel-operations-workbook.xlsx").read_bytes()
    orders = _corpus.xlsx_rows(data)["Orders"]
    assert orders[0][1] == "order_date"
    assert isinstance(orders[1][1], date)
    assert isinstance(orders[1][4], int)
    assert isinstance(orders[1][6], float)


def _workbook(cells: list[tuple[int, str]], *, date1904: bool = False) -> bytes:
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    props = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
    row = "".join(f'<c r="{chr(65 + i)}1" s="{style}"><v>{value}</v></c>' for i, (style, value) in enumerate(cells))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{ns}" xmlns:r="{rel}">{props}<sheets>'
            '<sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/styles.xml",
            f'<styleSheet xmlns="{ns}"><numFmts><numFmt numFmtId="164" formatCode="yyyy-mm-dd hh:mm"/>'
            '<numFmt numFmtId="165" formatCode="0.00"/></numFmts><cellXfs><xf numFmtId="0"/>'
            '<xf numFmtId="14"/><xf numFmtId="22"/><xf numFmtId="164"/><xf numFmtId="165"/></cellXfs></styleSheet>',
        )
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            f'<worksheet xmlns="{ns}"><sheetData><row r="1">{row}</row></sheetData></worksheet>',
        )
    return buffer.getvalue()


def test_xlsx_rows_keeps_the_time_of_a_date_time_cell() -> None:
    rows = _corpus.xlsx_rows(_workbook([(1, "46023.5"), (2, "46023.5"), (3, "46023.25"), (4, "46023.5"), (0, "7")]))
    assert rows["S"] == [
        [
            date(2026, 1, 1),
            datetime.combine(date(2026, 1, 1), time(12)),
            datetime.combine(date(2026, 1, 1), time(6)),
            46023.5,
            7,
        ]
    ]
    assert type(rows["S"][0][0]) is date


def test_xlsx_rows_honours_the_1904_date_system() -> None:
    rows = _corpus.xlsx_rows(_workbook([(1, "44561"), (2, "44561.75")], date1904=True))
    assert rows["S"] == [[date(2026, 1, 1), datetime.combine(date(2026, 1, 1), time(18))]]
    assert _corpus.xlsx_rows(_workbook([(1, "46023")]))["S"] == [[date(2026, 1, 1)]]


def test_entries_filters_by_format_and_language() -> None:
    czech = _corpus.entries("documents", lang="cs")
    assert czech and all(entry["lang"] == "cs" for entry in czech)
    pdfs = _corpus.entries("documents", fmt="pdf")
    assert {entry["lang"] for entry in pdfs} == {"en", "cs"}
    assert _corpus.entries("no-such-section") == []


def test_corpus_path_stays_inside_the_corpus() -> None:
    with pytest.raises(ValueError):
        _corpus.corpus_path("../_corpus.py")


def test_bulk_documents_are_distinct_deterministic_and_indexed(tmp_path: Path) -> None:
    first = _corpus.bulk_documents(tmp_path / "a", 12, seed=7)
    second = _corpus.bulk_documents(tmp_path / "b", 12, seed=7)
    assert len(first) == 12
    assert len({p.read_bytes() for p in first}) == 12
    assert [p.read_bytes() for p in first] == [p.read_bytes() for p in second]
    tokens = _corpus.bulk_tokens(first[0].parent)
    assert len(tokens) == 12
    for token, info in tokens.items():
        text = (first[0].parent / info["file"]).read_text(encoding="utf-8")
        assert info["text"] in text and token in info["text"]
        assert info["expect"] in info["text"]
    other = _corpus.bulk_tokens(_corpus.bulk_documents(tmp_path / "c", 12, seed=8)[0].parent)
    assert set(tokens).isdisjoint(other)


def test_bulk_zip_holds_mixed_members_with_tokens(tmp_path: Path) -> None:
    count = len(_corpus.BUNDLE_FORMATS) + 3
    path = _corpus.bulk_zip(tmp_path, count, seed=9)
    assert path.read_bytes() == _corpus.bulk_zip(tmp_path / "again", count, seed=9).read_bytes()
    tokens = _corpus.bulk_tokens(path)
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        assert len(names) == count
        assert {name.rsplit(".", 1)[-1] for name in names} == set(_corpus.BUNDLE_FORMATS)
        for token, info in tokens.items():
            data = archive.read(info["file"])
            if info["visual"]:
                with Image.open(io.BytesIO(data)) as image:
                    image.load()
                continue
            assert token in _flat(_corpus.extract_bytes(info["file"], data)), f"{info['file']}: token missing"


@pytest.mark.parametrize("ext", _corpus.SIZED_FORMATS)
def test_sized_file_is_valid_near_the_size_and_deterministic(tmp_path: Path, ext: str) -> None:
    path = _corpus.sized_file(tmp_path / "a", ext, SIZED_BYTES, seed=3)
    again = _corpus.sized_file(tmp_path / "b", ext, SIZED_BYTES, seed=3)
    assert path.suffix == f".{ext}"
    assert path.read_bytes() == again.read_bytes()
    assert abs(path.stat().st_size - SIZED_BYTES) <= _corpus.sized_tolerance(SIZED_BYTES)
    if ext in _corpus.IMAGE_FORMATS:
        with Image.open(path) as image:
            image.load()
    else:
        assert _corpus.extract_text(path).strip()


def test_sized_file_rejects_unknown_formats(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        _corpus.sized_file(tmp_path, "exe", SIZED_BYTES, seed=1)


def test_sized_file_rejects_a_size_the_format_cannot_reach(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cannot be made 4096 bytes"):
        _corpus.sized_file(tmp_path, "pptx", 4096, seed=3)
    assert not list(tmp_path.glob("*.pptx"))


@pytest.mark.parametrize("ext", _corpus.SIZED_FORMATS)
def test_sized_file_at_the_minimum_is_near_the_size_or_refused(tmp_path: Path, ext: str) -> None:
    try:
        path = _corpus.sized_file(tmp_path, ext, 4096, seed=3)
    except ValueError as exc:
        assert "cannot be made 4096 bytes" in str(exc)
        return
    assert abs(path.stat().st_size - 4096) <= _corpus.sized_tolerance(4096)


def test_expected_rows_reads_the_generator_configuration() -> None:
    assert _corpus.expected_rows("s", "orders") == 2000
    assert _corpus.expected_rows("m", "web_sessions") == 100_000
    with pytest.raises(KeyError):
        _corpus.expected_rows("l", "order_items")
    with pytest.raises(KeyError):
        _corpus.expected_rows("xxl", "orders")


def test_sample_tables_match_expected_rows(tmp_path: Path) -> None:
    tables = _corpus.sample_tables(tmp_path, "xs", fmt="csv")
    manifest = json.loads((tmp_path / "sample-xs-csv" / "_manifest.json").read_text(encoding="utf-8"))
    assert set(tables) == set(manifest["tables"])
    con = duckdb.connect()
    for name, path in tables.items():
        rows = con.execute(f"SELECT COUNT(*) FROM read_csv_auto('{path.as_posix()}')").fetchone()[0]
        assert rows == _corpus.expected_rows("xs", name), f"{name}: row count differs"


def test_sample_generator_failure_carries_its_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    failed = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="Traceback\nModuleNotFoundError: x")
    monkeypatch.setattr(_corpus.subprocess, "run", lambda *args, **kwargs: failed)
    with pytest.raises(RuntimeError, match="exit code 1: Traceback\nModuleNotFoundError: x"):
        _corpus.sample_tables(tmp_path, "xs", fmt="csv")


def test_sample_generator_failure_keeps_only_the_stderr_tail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    noise = "x" * (_corpus.SAMPLE_ERROR_TAIL * 2) + "LAST-LINE"
    failed = subprocess.CompletedProcess(args=[], returncode=2, stdout="", stderr=noise)
    monkeypatch.setattr(_corpus.subprocess, "run", lambda *args, **kwargs: failed)
    with pytest.raises(RuntimeError) as raised:
        _corpus.sample_tables(tmp_path, "xs", fmt="csv")
    assert str(raised.value).endswith("LAST-LINE")
    assert len(str(raised.value)) < _corpus.SAMPLE_ERROR_TAIL + 100


def test_agnes_entries_come_from_agnes_manifest_only() -> None:
    agnes = yaml.safe_load(_corpus.AGNES_MANIFEST_PATH.read_text(encoding="utf-8"))["agnes"]
    merged = yaml.safe_load(_corpus.MANIFEST_PATH.read_text(encoding="utf-8")) or {}
    assert "agnes" not in merged, "the agnes section lives in agnes_manifest.yaml, not manifest.yaml"
    assert _corpus.entries("agnes") == agnes


def _planted_records(kind: str) -> list[tuple[dict, str]]:
    found = []
    for entry in DOCUMENTS:
        if entry.get("kind") != kind:
            continue
        lines = _corpus.corpus_path(entry["path"]).read_text(encoding="utf-8").splitlines()
        for fact in entry["planted"]:
            found.extend((fact, line) for line in lines if fact["token"] in line)
    return found


def test_planted_audit_events_name_an_actor_that_fits_the_action() -> None:
    records = [(fact, json.loads(line)) for fact, line in _planted_records("records") if line.startswith("{")]
    assert records
    for fact, record in records:
        if record["action"] == "retention.purge":
            assert record["actor"] == "retention-job", fact["token"]
        if record["action"].startswith("role."):
            assert "@" in record["actor"], f"{fact['token']}: a role change needs a person, not {record['actor']}"


def test_planted_log_notes_state_no_clock_time_other_than_their_own() -> None:
    notes = _planted_records("log")
    assert notes
    for fact, line in notes:
        stamp = line.split(" ", 1)[0]
        clock = stamp[11:16]
        times = [
            w
            for w in fact["text"].replace(",", " ").split()
            if len(w) == 5 and w[2] == ":" and w.replace(":", "").isdigit()
        ]
        assert all(t == clock for t in times), f"{fact['token']}: note says {times}, line is stamped {stamp}"
