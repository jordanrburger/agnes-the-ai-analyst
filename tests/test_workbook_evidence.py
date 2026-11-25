from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path
from zipfile import ZipFile

import pytest

from src.ingest.workbook_evidence import WorkbookEvidence, read_workbook_evidence


def _worksheet_xml(path: Path, old: bytes, replacement: bytes) -> None:
    with ZipFile(path) as workbook:
        entries = {name: workbook.read(name) for name in workbook.namelist()}
    sheet = "xl/worksheets/sheet1.xml"
    assert entries[sheet].count(old) == 1
    entries[sheet] = entries[sheet].replace(old, replacement)
    with ZipFile(path, "w") as workbook:
        for name, content in entries.items():
            workbook.writestr(name, content)


@pytest.fixture(params=["inline_strings", "shared_strings"])
def ordinary_workbook(tmp_path, request):
    path = tmp_path / "evidence.xlsx"
    headers = ("Invoice ID", "Invoice Amount", "Currency", "Issued Date", "Approved")
    values = ("00047", 12345, None, date(2026, 1, 1), True)
    company_headers = ["Invoice ID", "Company Name"]
    company_values = [47, "Česká firma"]
    if request.param == "inline_strings":
        openpyxl = pytest.importorskip("openpyxl")
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "Faktúry 2026"
        for column, (name, value) in enumerate(zip(headers, values, strict=True), start=3):
            sheet.cell(4, column, name)
            sheet.cell(5, column, value)
        clients = workbook.create_sheet("Customers")
        clients.append(company_headers)
        clients.append(company_values)
        clients["A2"].number_format = "00000"
        clients.append(["46023", "Unrelated company"])
        workbook.save(path)
    else:
        xlsxwriter = pytest.importorskip("xlsxwriter")
        with xlsxwriter.Workbook(path) as workbook:
            sheet = workbook.add_worksheet("Faktúry 2026")
            sheet.write_row(3, 2, headers)
            sheet.write_row(4, 2, values)
            sheet.write_datetime(4, 5, values[3], workbook.add_format({"num_format": "yyyy-mm-dd"}))
            clients = workbook.add_worksheet("Customers")
            clients.write_row(0, 0, company_headers)
            clients.write_row(1, 0, company_values)
            clients.write_number(1, 0, company_values[0], workbook.add_format({"num_format": "00000"}))
            clients.write_row(2, 0, ["46023", "Unrelated company"])
    _worksheet_xml(path, b"<v>12345</v>", b"<v>1.234567890123456789012e4</v>")
    return path


def test_workbook_preserves_decimal_lexemes_text_ids_and_cell_locations(ordinary_workbook):
    evidence = read_workbook_evidence(ordinary_workbook)

    assert evidence.status == "ready"
    assert evidence.source_sha256 == hashlib.sha256(ordinary_workbook.read_bytes()).hexdigest()
    invoices, companies = evidence.sheets
    assert (invoices.name, invoices.title, invoices.headers) == (
        "faktury_2026",
        "Faktúry 2026",
        ("invoice_id", "invoice_amount", "currency", "issued_date", "approved"),
    )
    (row,) = invoices.rows
    assert row.number == 5
    assert [(cell.reference, cell.value, cell.kind) for cell in row.cells] == [
        ("C5", "00047", "text"),
        ("D5", "12345.67890123456789012", "number"),
        ("E5", "", "empty"),
        ("F5", "46023", "date"),
        ("G5", "true", "boolean"),
    ]
    assert (companies.name, companies.headers) == ("customers", ("invoice_id", "company_name"))
    assert [(cell.reference, cell.value) for cell in companies.rows[0].cells] == [
        ("A2", "00047"),
        ("B2", "Česká firma"),
    ]
    from src.ingest.exhaustive import EvidenceDocument, EvidenceSnapshot, ExhaustiveQuery, execute_exhaustive_query

    doc = EvidenceDocument("workbook", "rev", "", table_evidence=evidence)
    join = ExhaustiveQuery(
        "join",
        "faktury_2026",
        "invoice_id",
        "issued_date",
        join_table="customers",
        join_key="invoice_id",
        join_field="company_name",
    )
    result = execute_exhaustive_query(join, EvidenceSnapshot("token", (doc,), True), lambda _: True)
    assert result.status == "incomplete" and result.items == ()


@pytest.mark.parametrize("invalid", ["formula", "external", "gap", "duplicate_headers", "duplicate_sheets", "merged"])
def test_workbook_with_ambiguous_or_uncalculated_values_never_returns_a_partial_projection(tmp_path, invalid):
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Invoices"
    sheet.append(["Invoice ID", "Invoice Amount"])
    sheet.append(["00047", 9])
    unsupported = workbook.create_sheet("Faktúry")
    unsupported.append(["Invoice ID", "Invoice Amount"])
    unsupported.append(["00005", 17])
    if invalid == "formula":
        sheet["B2"] = "=4+5"
    elif invalid == "external":
        unsupported["A2"].hyperlink = "https://example.org/invoice"
    elif invalid == "gap":
        unsupported["A4"] = "00009"
    elif invalid == "duplicate_headers":
        unsupported["B1"] = "invoice_id"
    elif invalid == "duplicate_sheets":
        workbook.create_sheet("Faktury").append(["Country"])
    elif invalid == "merged":
        unsupported.merge_cells("A2:B2")
    path = tmp_path / "unsupported.xlsx"
    workbook.save(path)
    if invalid == "formula":
        _worksheet_xml(path, b"<f>4+5</f><v></v>", b"<f>4+5</f><v>9</v>")

    assert read_workbook_evidence(path) == WorkbookEvidence(
        source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), status="unsupported"
    )


def test_projection_that_exceeds_budget_withholds_the_whole_workbook(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["Invoice ID", "Description"])
    for index in range(800):
        sheet.append([str(index), "e" * 1_500])
    path = tmp_path / "large-output.xlsx"
    workbook.save(path)

    assert read_workbook_evidence(path) == WorkbookEvidence(
        source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), status="unsupported"
    )
