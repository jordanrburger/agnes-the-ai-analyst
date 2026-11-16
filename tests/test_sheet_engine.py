from __future__ import annotations

import asyncio
import base64
import html
import importlib
import importlib.util
import io
import json
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import pytest
import yaml

from app.instance_config import _ARTIFACTS_LIMIT_DEFAULTS
from src.artifacts.sheets import drafts, engine, runner, validation
from src.artifacts.sheets.errors import (
    SheetEngineBehind,
    SheetEngineBusy,
    SheetEngineKilled,
    SheetEngineUnavailable,
    SheetInputError,
)

needs_engine = pytest.mark.skipif(importlib.util.find_spec("ironcalc") is None, reason="needs the ironcalc wheel")
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="resource limits apply on Linux only")

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "sheet_engine_parity_workbook.json"

_SHEET_DATA = re.compile(rb"<sheetData\s*/>|<sheetData>.*?</sheetData>", re.S)


def _limits(**overrides) -> dict:
    return {**_ARTIFACTS_LIMIT_DEFAULTS, **overrides}


def _no_child(monkeypatch) -> None:
    def refuse(*_args, **_kwargs):
        raise AssertionError("the engine child must not be started")

    monkeypatch.setattr(runner, "run_worker", refuse)


def _rezip(xlsx: bytes, replace: dict[str, bytes]) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(xlsx))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        names = set()
        for info in source.infolist():
            names.add(info.filename)
            target.writestr(info.filename, replace.get(info.filename, source.read(info)))
        for name, data in replace.items():
            if name not in names:
                target.writestr(name, data)
    return out.getvalue()


def _with_sheet_data(sheet_data: bytes, *, after: bytes = b"", parts: dict[str, bytes] | None = None) -> bytes:
    base = engine.new_workbook(_limits()).xlsx
    sheet = zipfile.ZipFile(io.BytesIO(base)).read("xl/worksheets/sheet1.xml")
    sheet = re.sub(rb"<dimension[^>]*/>", b"", sheet)
    sheet = _SHEET_DATA.sub(lambda _m: b"<sheetData>" + sheet_data + b"</sheetData>" + after, sheet, count=1)
    return _rezip(base, {"xl/worksheets/sheet1.xml": sheet, **(parts or {})})


def _parts_only(count: int, *, declared: int, ordinary: tuple[int, int, int] | None = None) -> bytes:
    entry = struct.pack("<4sHHHHHHIIIHHHHHII", b"PK\x01\x02", 20, 20, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)
    directory = entry * count
    if declared <= 0xFFFF and ordinary is None:
        return directory + struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, declared, declared, len(directory), 0, 0)
    entries, size, offset = ordinary or (0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF)
    record = struct.pack("<4sQHHIIQQQQ", b"PK\x06\x06", 44, 45, 45, 0, 0, declared, declared, len(directory), 0)
    locator = struct.pack("<4sIQI", b"PK\x06\x07", 0, len(directory), 1)
    end = struct.pack("<4sHHHHIIH", b"PK\x05\x06", 0, 0, entries, entries, size, offset, 0)
    return directory + record + locator + end


def _ironcalc_child(script: str) -> dict:
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=60, check=True)
    return json.loads(done.stdout)


def _cell_value_in_xlsx(xlsx: bytes, ref: str) -> str:
    sheet = zipfile.ZipFile(io.BytesIO(xlsx)).read("xl/worksheets/sheet1.xml").decode()
    match = re.search(rf'<c r="{ref}"[^>]*>(?:<f>[^<]*</f>)?<v>([^<]*)</v>', sheet)
    assert match, sheet[:500]
    return match.group(1)


def _wait_for(predicate, seconds: float = 10.0) -> None:
    deadline = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


def test_importing_the_engine_never_loads_the_rust_module(monkeypatch):
    class Refuse:
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] in ("ironcalc", "_ironcalc"):
                raise AssertionError(f"{name} imported in the API process")
            return None

    monkeypatch.setattr(sys.modules["src.artifacts"], "sheets", sys.modules["src.artifacts.sheets"])
    for name in [n for n in sys.modules if n.startswith("src.artifacts.sheets") or n.split(".")[0] == "ironcalc"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "meta_path", [Refuse(), *sys.meta_path])
    fresh = importlib.import_module("src.artifacts.sheets.engine")
    importlib.import_module("src.artifacts.sheets.render")
    importlib.import_module("src.artifacts.sheets.validation")
    assert isinstance(fresh.ENGINE_VERSION, str)
    assert not any(n.split(".")[0] in ("ironcalc", "_ironcalc") for n in sys.modules)


@needs_engine
def test_write_recalculates_and_reports_changed_cells():
    snapshot = engine.new_workbook(_limits())
    assert snapshot.tabs == [{"name": "Sheet1", "rows": 0, "cols": 0}] and snapshot.cell_count == 0
    first = engine.apply_cells(
        snapshot.native,
        [{"sheet": 0, "cell": "A1", "input": "2"}, {"sheet": "Sheet1", "cell": "b1", "input": "=A1*3"}],
        _limits(),
    )
    assert {c["cell"]: c["value"] for c in first.changed} == {"A1": 2.0, "B1": 6.0}
    assert first.diff and first["cell_count"] == 2
    cleared = engine.apply_cells(first.native, [{"sheet": 0, "cell": "A1", "input": ""}], _limits())
    assert {c["cell"]: c["value"] for c in cleared.changed} == {"A1": None, "B1": 0.0}
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(first.native, [{"sheet": "Nope", "cell": "A1", "input": "1"}], _limits())
    assert refused.value.code == "sheet_invalid_input"


@needs_engine
def test_volatile_values_are_frozen_at_write_time():
    snapshot = engine.new_workbook(_limits())
    written = engine.apply_cells(
        snapshot.native,
        [{"sheet": 0, "cell": "A1", "input": "=NOW()"}, {"sheet": 0, "cell": "A2", "input": "=RAND()"}],
        _limits(),
    )
    values = {c["cell"]: c["value"] for c in written.changed}
    first = engine.read_range(written.native, 0, "A1:A2", _limits())
    second = engine.read_range(written.native, "Sheet1", "A1:A2", _limits())
    assert [row[0]["value"] for row in first.rows] == [values["A1"], values["A2"]]
    assert second.rows == first.rows and first.range == "A1:A2"
    rendered = engine.render(written.native, "Volatile", _limits())
    assert html.escape(first.rows[0][0]["formatted"]) in rendered.html
    assert html.escape(first.rows[1][0]["formatted"]) in rendered.html
    for xlsx in (written.xlsx, rendered.xlsx):
        assert float(_cell_value_in_xlsx(xlsx, "A1")) == pytest.approx(values["A1"], abs=1e-12)
        assert float(_cell_value_in_xlsx(xlsx, "A2")) == pytest.approx(values["A2"], abs=1e-12)
        core = zipfile.ZipFile(io.BytesIO(xlsx)).read("docProps/core.xml")
        assert b"<dc:creator></dc:creator>" in core


@needs_engine
def test_import_reports_dropped_features_and_error_cells():
    xlsx = _with_sheet_data(
        b'<row r="1"><c r="A1"><f>1/0</f></c><c r="B1"><v>5</v></c></row>',
        after=b'<dataValidations count="1"><dataValidation type="whole" sqref="B1">'
        b"<formula1>1</formula1></dataValidation></dataValidations>",
        parts={"xl/tables/table1.xml": b"<table/>"},
    )
    snapshot, report = engine.import_xlsx(xlsx, _limits())
    assert report.dropped == ["data_validation", "tables"]
    assert report.error_cell_count == 1
    assert report.error_cells == [{"sheet": "Sheet1", "cell": "A1", "error": "#DIV/0!"}]
    assert snapshot.cell_count == 2
    rebuilt = engine.rebuild_native(snapshot.xlsx, _limits())
    assert engine.read_range(rebuilt.native, 0, "B1", _limits()).rows[0][0]["value"] == 5.0


def test_zip_bomb_is_refused_before_the_engine(monkeypatch):
    _no_child(monkeypatch)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as bomb:
        bomb.writestr("[Content_Types].xml", b"<Types/>")
        bomb.writestr("xl/workbook.xml", b"<workbook/>")
        bomb.writestr("xl/worksheets/sheet1.xml", b"<" + b" " * (3 * 1024 * 1024))
    with pytest.raises(SheetInputError) as refused:
        engine.import_xlsx(out.getvalue(), _limits())
    assert refused.value.code == "sheet_invalid_workbook"
    big = io.BytesIO()
    with zipfile.ZipFile(big, "w", zipfile.ZIP_STORED) as plain:
        plain.writestr("[Content_Types].xml", b"<Types/>")
        plain.writestr("xl/workbook.xml", b"x" * 200_000)
    with pytest.raises(SheetInputError) as refused:
        engine.import_xlsx(big.getvalue(), _limits(max_sheet_unpacked_bytes=100_000))
    assert refused.value.code == "sheet_limit" and refused.value.limit == "max_sheet_unpacked_bytes"


@needs_engine
def test_a_zip_listing_too_many_parts_is_refused_before_its_directory_is_parsed(monkeypatch):
    """Security (R1): the part count is read from the raw bytes, never by building the zip's directory."""
    _no_child(monkeypatch)

    def refuse(*_args, **_kwargs):
        raise AssertionError("the zip directory must not be parsed")

    monkeypatch.setattr(validation.zipfile, "ZipFile", refuse)
    declared = _parts_only(100_000, declared=100_000)
    lying = _parts_only(50_000, declared=10)
    hidden_zip64 = _parts_only(100_000, declared=100_000, ordinary=(0, 0, 0))
    assert len(declared) < _limits()["max_sheet_import_bytes"]
    for upload in (declared, lying, hidden_zip64):
        with pytest.raises(SheetInputError) as refused:
            engine.import_xlsx(upload, _limits())
        assert refused.value.code == "sheet_invalid_workbook"


def test_a_lone_surrogate_in_a_cell_is_refused_as_invalid_input(monkeypatch):
    _no_child(monkeypatch)
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(b"native", [{"sheet": 0, "cell": "A1", "input": "\ud800"}], _limits())
    assert refused.value.code == "sheet_invalid_input"


@needs_engine
def test_a_write_just_under_the_input_cap_is_not_refused_for_the_change_it_produces():
    snapshot = engine.new_workbook(_limits())
    cells = [{"sheet": 0, "cell": f"A{row}", "input": "x" * 50} for row in range(1, 5001)]
    assert sum(len(cell["input"]) for cell in cells) <= _limits()["max_sheet_diff_bytes"]
    written = engine.apply_cells(snapshot.native, cells, _limits())
    assert written.cell_count == 5000 and len(written.diff) > _limits()["max_sheet_diff_bytes"]


@needs_engine
def test_a_published_cell_keeps_its_web_hyperlink():
    made = _ironcalc_child(
        "import base64, json, ironcalc as ic\n"
        "m = ic.create('w', 'en', 'UTC', 'en')\n"
        "m.set_user_input(0, 1, 1, 'site')\n"
        "m.set_cell_link(0, 1, 1, {'type': 'External', 'target': 'https://example.com/x'})\n"
        "print(json.dumps({'xlsx': base64.b64encode(m.to_xlsx()).decode()}))\n"
    )
    snapshot, _report = engine.import_xlsx(base64.b64decode(made["xlsx"]), _limits())
    page = engine.render(snapshot.native, "Links", _limits()).html
    assert '<a href="https://example.com/x" rel="noopener noreferrer">site</a>' in page


@needs_engine
def test_a_published_workbook_carries_no_personal_metadata_from_its_upload():
    """Security (R11): the engine rewrites or drops the uploader's document properties."""
    base = engine.new_workbook(_limits()).xlsx
    source = zipfile.ZipFile(io.BytesIO(base))
    core = source.read("docProps/core.xml").replace(
        b"</cp:coreProperties>",
        b"<cp:lastPrinted>2020-01-01T00:00:00Z</cp:lastPrinted></cp:coreProperties>",
    )
    core = re.sub(rb"<dc:creator>.*?</dc:creator>", b"<dc:creator>Alice Author</dc:creator>", core)
    core = re.sub(
        rb"<cp:lastModifiedBy>.*?</cp:lastModifiedBy>", b"<cp:lastModifiedBy>Bob Editor</cp:lastModifiedBy>", core
    )
    app = source.read("docProps/app.xml").replace(
        b"</Properties>", b"<Company>Secret Co</Company><Manager>Carol Boss</Manager></Properties>"
    )
    upload = _rezip(base, {"docProps/core.xml": core, "docProps/app.xml": app})
    assert b"Alice Author" in zipfile.ZipFile(io.BytesIO(upload)).read("docProps/core.xml")
    snapshot, _report = engine.import_xlsx(upload, _limits())
    rendered = engine.render(snapshot.native, "Metadata", _limits())
    for xlsx in (snapshot.xlsx, rendered.xlsx):
        produced = zipfile.ZipFile(io.BytesIO(xlsx))
        properties = produced.read("docProps/core.xml") + produced.read("docProps/app.xml")
        for personal in (b"Alice Author", b"Bob Editor", b"2020-01-01T00:00:00Z", b"Secret Co", b"Carol Boss"):
            assert personal not in properties


def test_corrupt_zip_is_refused_and_the_api_survives():
    for corrupt in (b"PK\x03\x04" + bytes(range(256)) * 20, engine.new_workbook(_limits()).xlsx[:400]):
        with pytest.raises(SheetInputError) as refused:
            engine.import_xlsx(corrupt, _limits())
        assert refused.value.code == "sheet_invalid_workbook"
    garbage = io.BytesIO()
    with zipfile.ZipFile(garbage, "w", zipfile.ZIP_DEFLATED) as broken:
        broken.writestr("[Content_Types].xml", b"<Types/>")
        broken.writestr("xl/workbook.xml", b"not xml at all")
    with pytest.raises(SheetInputError) as refused:
        engine.import_xlsx(garbage.getvalue(), _limits())
    assert refused.value.code == "sheet_invalid_workbook"


@needs_engine
@linux_only
def test_whole_sheet_counta_kills_only_the_child():
    snapshot = engine.new_workbook(_limits())
    with pytest.raises(SheetEngineKilled):
        engine.apply_cells(
            snapshot.native,
            [
                {"sheet": 0, "cell": "XFD1048576", "input": "x"},
                {"sheet": 0, "cell": "A1", "input": "=COUNTA(A1:XFD1048576)"},
            ],
            _limits(sheet_calc_memory_mb=256),
        )
    assert engine.new_workbook(_limits()).cell_count == 0


@needs_engine
def test_quadratic_sum_is_refused_by_cell_limit_and_killed_at_the_time_budget(monkeypatch, tmp_path):
    snapshot = engine.new_workbook(_limits())
    cells = [{"sheet": 0, "cell": f"A{row}", "input": f"=SUM($B$1:B{row})"} for row in range(1, 201)]
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(snapshot.native, cells, _limits(max_sheet_cells=100))
    assert refused.value.limit == "max_sheet_cells"
    rows = b"".join(
        f'<row r="{r}"><c r="A{r}"><f>SUM($B$1:B{r})</f></c><c r="B{r}"><v>{r}</v></c></row>'.encode()
        for r in range(1, 40001)
    )
    xlsx = _with_sheet_data(rows)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    started = time.monotonic()
    with pytest.raises(SheetEngineKilled):
        engine.import_xlsx(xlsx, _limits(sheet_calc_seconds=1))
    assert time.monotonic() - started < 10
    assert list(tmp_path.glob("agnes-sheet-*")) == []
    assert engine._admission.counts() == (0, 0)


def test_deep_nesting_is_refused_before_the_engine(monkeypatch):
    _no_child(monkeypatch)
    for depth in (100, 3000):
        formula = "=" + "(" * depth + "1" + ")" * depth
        with pytest.raises(SheetInputError) as refused:
            engine.apply_cells(b"native", [{"sheet": 0, "cell": "A1", "input": formula}], _limits())
        assert refused.value.code == "sheet_formula_too_deep"
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(b"native", [{"sheet": 0, "cell": "A1", "input": "=" + "1+" * 1500 + "1"}], _limits())
    assert refused.value.limit == "formula_chars"
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(b"native", [{"sheet": 0, "cell": "XFE1", "input": "1"}], _limits())
    assert refused.value.code == "sheet_invalid_input"


@needs_engine
@linux_only
def test_deep_nesting_inside_an_imported_workbook_kills_only_the_child():
    nested = b"(" * 3000 + b"1" + b")" * 3000
    xlsx = _with_sheet_data(b'<row r="1"><c r="A1"><f>' + nested + b"</f></c></row>")
    with pytest.raises(SheetEngineKilled):
        engine.import_xlsx(xlsx, _limits())
    assert engine.new_workbook(_limits()).cell_count == 0


@needs_engine
def test_giant_array_does_not_expand_and_large_spills_hit_the_cell_limit():
    snapshot = engine.new_workbook(_limits())
    giant = engine.apply_cells(
        snapshot.native, [{"sheet": 0, "cell": "A1", "input": "=SEQUENCE(1048576,16384)"}], _limits()
    )
    assert giant.cell_count <= 2
    assert isinstance(giant.changed[0]["value"], str) and giant.changed[0]["value"].startswith("#")
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(
            snapshot.native, [{"sheet": 0, "cell": "A1", "input": "=SEQUENCE(5000,2)"}], _limits(max_sheet_cells=1000)
        )
    assert refused.value.limit == "max_sheet_cells"


@needs_engine
def test_result_limits_hold_on_cells_tabs_bytes_and_diffs(monkeypatch):
    snapshot = engine.new_workbook(_limits())
    corners = [{"sheet": 0, "cell": "A1", "input": "a"}, {"sheet": 0, "cell": "XFD1048576", "input": "b"}]
    sparse = engine.apply_cells(snapshot.native, corners, _limits(max_sheet_cells=2))
    assert sparse.cell_count == 2 and sparse.tabs[0] == {"name": "Sheet1", "rows": 1048576, "cols": 16384}
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(sparse.native, [{"sheet": 0, "cell": "B2", "input": "c"}], _limits(max_sheet_cells=2))
    assert refused.value.limit == "max_sheet_cells"
    three_tabs = _ironcalc_child(
        "import base64, json, ironcalc as ic\n"
        "m = ic.create('w', 'en', 'UTC', 'en')\n"
        "m.add_sheet('Two'); m.add_sheet('Three')\n"
        "print(json.dumps({'xlsx': base64.b64encode(m.to_xlsx()).decode()}))\n"
    )
    with pytest.raises(SheetInputError) as refused:
        engine.import_xlsx(base64.b64decode(three_tabs["xlsx"]), _limits(max_sheet_tabs=2))
    assert refused.value.limit == "max_sheet_tabs"
    texts = [{"sheet": 0, "cell": f"A{row}", "input": f"{row:06d}-" + "q" * 40} for row in range(1, 401)]
    tight = len(snapshot.xlsx) + 2000
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(snapshot.native, texts, _limits(max_sheet_workbook_bytes=tight))
    assert refused.value.limit == "max_sheet_workbook_bytes"
    with pytest.raises(SheetInputError) as refused:
        engine.apply_cells(snapshot.native, texts, _limits(max_sheet_diff_bytes=1024))
    assert refused.value.limit == "max_sheet_diff_bytes"
    _no_child(monkeypatch)
    with pytest.raises(SheetInputError) as refused:
        engine.apply_diffs(snapshot.native, b"x" * 2048, _limits(max_sheet_diff_bytes=1024))
    assert refused.value.limit == "max_sheet_diff_bytes"


@needs_engine
def test_opaque_garbage_diff_is_refused_without_storing_anything():
    snapshot = engine.new_workbook(_limits())
    with pytest.raises(SheetInputError) as refused:
        engine.apply_diffs(snapshot.native, b"\xff" * 64, _limits())
    assert refused.value.code == "sheet_engine_rejected"


@needs_engine
def test_browser_diffs_replay_on_the_native_lineage():
    produced = _ironcalc_child(
        "import base64, json, ironcalc as ic\n"
        "u = ic.create_user_model('workbook', 'en', 'UTC', 'en')\n"
        "base = u.to_bytes(); u.flush_send_queue(); diffs = []\n"
        "for i in range(50):\n"
        "    k = i % 10; count = len(u.get_worksheets_properties())\n"
        "    if k == 0: u.new_sheet()\n"
        "    elif k == 1: u.rename_sheet(count - 1, f'Tab {i}')\n"
        "    elif k == 2: u.update_range_style(0, 1, 1, 3, 1, 'font.b', 'true')\n"
        "    elif k == 3: u.set_user_input(0, i + 1, 2, f'=A{i}*2')\n"
        "    elif k == 4: u.update_range_style(0, i, 1, i, 1, 'fill.color', '#FFCC00')\n"
        "    elif k == 7 and i > 30: u.delete_sheet(count - 1)\n"
        "    else: u.set_user_input(0 if k % 2 else count - 1, i + 1, 1, str(i))\n"
        "    diffs.append(base64.b64encode(u.flush_send_queue()).decode())\n"
        "m = ic.load_from_bytes(u.to_bytes())\n"
        "names = [s['name'] for s in m.get_worksheets_properties()]\n"
        "cells = [[names[s], r, c, m.get_formatted_cell_value(s, r, c), m.get_cell_formula(s, r, c)]"
        " for s, r, c in m.get_all_cells()]\n"
        "print(json.dumps({'base': base64.b64encode(base).decode(), 'diffs': diffs, 'names': names, 'cells': cells}))\n"
    )
    native = base64.b64decode(produced["base"])
    tabs: list = []
    for encoded in produced["diffs"]:
        applied = engine.apply_diffs(native, base64.b64decode(encoded), _limits())
        native, tabs = applied.native, applied.tabs
    assert [tab["name"] for tab in tabs] == produced["names"]
    for name, row, column, formatted, formula in produced["cells"]:
        ref = f"{engine.validation.column_name(column)}{row}"
        cell = engine.read_range(native, name, ref, _limits()).rows[0][0]
        assert (cell["formatted"], cell["formula"]) == (formatted, formula), (name, ref)
    page = engine.render(native, "Lineage", _limits()).html
    assert "font-weight:700" in page and "background:#ffcc00" in page


def test_admission_refuses_past_the_queue_and_frees_every_slot(monkeypatch):
    limits = _limits(sheet_calc_concurrency=1)
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: limits)
    release = threading.Event()
    results: list[str] = []

    def hold():
        engine._admitted(limits, lambda: release.wait(10))
        results.append("done")

    workers = [threading.Thread(target=hold) for _ in range(3)]
    for worker in workers:
        worker.start()
    _wait_for(lambda: engine._admission.counts() == (1, 3))
    with pytest.raises(SheetEngineBusy):
        engine._admitted(limits, lambda: None)
    release.set()
    for worker in workers:
        worker.join(10)
    assert results == ["done"] * 3 and engine._admission.counts() == (0, 0)
    assert engine._admitted(limits, lambda: "again") == "again"


def test_admission_follows_the_live_ceiling_not_a_callers_snapshot(monkeypatch):
    """Concurrency (T7, R34): queued calls and a late caller holding old limits obey the current ceiling."""
    live = {"concurrency": 2}
    monkeypatch.setattr(
        "app.instance_config.artifacts_limits", lambda: _limits(sheet_calc_concurrency=live["concurrency"])
    )
    admission = engine._Admission()
    stale = _limits(sheet_calc_concurrency=2)
    running = [admission.reserve(stale) for _ in range(2)]
    for ticket in running:
        admission.start(ticket)
    queued = admission.reserve(stale)
    live["concurrency"] = 1
    running[0].finish()
    late = admission.reserve(stale)
    for ticket in (queued, late):
        ticket.wait_seconds = 0
        with pytest.raises(SheetEngineBusy):
            admission.start(ticket)
    running[1].finish()
    admission.start(queued)
    assert admission.counts() == (1, 2)


def test_async_caller_keeps_the_slot_until_the_child_ends(monkeypatch):
    limits = _limits(sheet_calc_concurrency=1)
    monkeypatch.setattr("app.instance_config.artifacts_limits", lambda: limits)
    release = threading.Event()

    def slow(limits):
        return engine._admitted(limits, lambda: release.wait(10))

    async def scenario():
        task = asyncio.ensure_future(engine.call_async(slow, limits=limits))
        await asyncio.to_thread(_wait_for, lambda: engine._admission.counts() == (1, 1))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert engine._admission.counts() == (1, 1)
        release.set()
        await asyncio.to_thread(_wait_for, lambda: engine._admission.counts() == (0, 0))

    asyncio.run(scenario())


@linux_only
def test_limits_that_cannot_be_installed_fail_closed():
    limits = _limits()
    rlimits = {**runner.rlimits_for(limits, 16 * 1024 * 1024), "nofile": 2**40}
    outputs = [runner.OutputSpec("out.native", 1 << 20, "max_sheet_workbook_bytes")]
    with pytest.raises(SheetEngineUnavailable) as refused:
        runner.run_worker("new", {}, {}, outputs, limits, rlimits=rlimits)
    assert "RLIMIT_NOFILE" in refused.value.message


def _typed(text: str) -> object:
    try:
        number = float(text)
    except ValueError:
        return text
    return int(number) if number.is_integer() else number


@needs_engine
def test_the_server_engine_computes_the_shared_golden_workbook():
    """Engine parity: web/src/features/artifact-sheet/engineParity.test.ts asserts the same values in the browser."""
    import openpyxl

    golden = json.loads(GOLDEN.read_text())
    workbook = openpyxl.Workbook()
    workbook.active.title = golden["sheets"][0]
    for name in golden["sheets"][1:]:
        workbook.create_sheet(name)
    for sheet, ref, value in golden["cells"]:
        workbook[sheet][ref] = value if value.startswith("=") else _typed(value)
    out = io.BytesIO()
    workbook.save(out)
    snapshot, report = engine.import_xlsx(out.getvalue(), _limits())
    assert report.error_cell_count == 0, report.error_cells
    got = {}
    for key in golden["expected"]:
        sheet, ref = key.split("!")
        got[key] = engine.read_range(snapshot.native, sheet, ref, _limits()).rows[0][0]["formatted"]
    assert got == golden["expected"]


@needs_engine
def test_the_server_and_browser_engines_carry_the_same_version():
    lock = yaml.safe_load((ROOT / "web" / "pnpm-lock.yaml").read_text())
    resolved = str(lock["importers"]["."]["dependencies"]["@ironcalc/wasm"]["version"])
    package = lock["packages"].get(f"@ironcalc/wasm@{resolved}") or {}
    assert engine.ENGINE_VERSION == str(package.get("version", resolved))


def test_engine_versions_order_patch_releases_between_upstream_releases(monkeypatch):
    monkeypatch.setattr(engine.importlib.metadata, "version", lambda _name: "0.9.1+agnes.1")
    assert engine._engine_version() == "0.9.1-agnes.1"
    monkeypatch.setattr(engine.importlib.metadata, "version", lambda _name: "0.9.1")
    assert engine._engine_version() == "0.9.1"
    ladder = ["0.9.1", "0.9.1-agnes.1", "0.9.1-agnes.2", "0.10.0"]
    assert sorted(reversed(ladder), key=drafts._version_key) == ladder
    for older, newer in zip(ladder, ladder[1:]):
        monkeypatch.setattr(engine, "ENGINE_VERSION", newer)
        drafts._refuse_if_behind({"engine_version": older})
        monkeypatch.setattr(engine, "ENGINE_VERSION", older)
        with pytest.raises(SheetEngineBehind):
            drafts._refuse_if_behind({"engine_version": newer})
