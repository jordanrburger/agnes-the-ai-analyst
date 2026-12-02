from __future__ import annotations

from typing import Any

import pytest

from connectors.sharepoint import facts_coverage as coverage
from connectors.sharepoint.facts_extraction import _DocResult, _Report
from tests.test_facts_extraction import _work

TEXT = "| Product | Material |\n| --- | --- |\n| Rain Shell | Nylon |\n"


def _result(work: Any) -> _DocResult:
    node = {"id": "product:rain-shell", "type": "product", "evidence": [{"quote": "| Rain Shell | Nylon |"}]}
    return _DocResult(
        work=work, nodes=[node], edges=[], dropped=0, retried=False, repaired=0, parse_errors=0, seconds=0.0
    )


def _broken(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError("broken")


@pytest.mark.parametrize("broken", ["coverage_manifest", "extraction_coverage_repo"])
def test_a_manifest_that_fails_to_compute_or_store_never_fails_the_document(monkeypatch, broken):
    import src.repositories as repositories

    monkeypatch.setattr(coverage, "manifest_enabled", lambda: True)
    monkeypatch.setattr(coverage if broken == "coverage_manifest" else repositories, broken, _broken)
    report = _Report(connection_id="conn1")
    work = _work(TEXT)
    entry: dict[str, Any] = {}

    coverage.note_done(report, work, _result(work), entry)

    rendered = coverage.render(report)
    assert rendered["coverage_failures"] == 1
    assert rendered["coverage_docs"] == (0 if broken == "coverage_manifest" else 1)
    assert rendered["coverage_rows_untied"] == (0 if broken == "coverage_manifest" else 1)


def test_with_the_switch_off_there_is_no_manifest_and_no_counter(monkeypatch):
    monkeypatch.setattr(coverage, "manifest_enabled", lambda: False)
    report = _Report(connection_id="conn1")
    work = _work(TEXT)
    entry: dict[str, Any] = {}

    coverage.note_done(report, work, _result(work), entry)

    assert "coverage" not in entry
    assert set(coverage.render(report).values()) == {None}


def test_a_document_ingest_refused_loses_its_manifest_and_its_counts(monkeypatch):
    import src.repositories as repositories
    from connectors.sharepoint.facts_extraction import _BatchShipper

    deleted: list[str] = []
    repo = type("Repo", (), {"record": lambda self, **_: "cov1", "delete": lambda self, cid: deleted.append(cid)})()
    monkeypatch.setattr(coverage, "manifest_enabled", lambda: True)
    monkeypatch.setattr(repositories, "extraction_coverage_repo", lambda: repo)
    report = _Report(connection_id="conn1")
    work = _work(TEXT)
    docs_state: dict[str, Any] = {work.file_id: {"status": "done"}}
    coverage.note_done(report, work, _result(work), docs_state[work.file_id])
    shipper = _BatchShipper(report=report, anonymize_marked=set(), user=None, docs_state=docs_state)

    shipper._mark_retry(work.file_id, docs_state[work.file_id], reason="ingest_refused")

    assert deleted == ["cov1"]
    rendered = coverage.render(report)
    assert (rendered["coverage_docs"], rendered["coverage_rows_untied"], rendered["coverage_docs_flagged"]) == (0, 0, 0)


def test_a_manifest_that_cannot_be_removed_stays_counted(monkeypatch):
    import src.repositories as repositories
    from connectors.sharepoint.facts_extraction import _BatchShipper

    repo = type("Repo", (), {"record": lambda self, **_: "cov1", "delete": _broken})()
    monkeypatch.setattr(coverage, "manifest_enabled", lambda: True)
    monkeypatch.setattr(repositories, "extraction_coverage_repo", lambda: repo)
    report = _Report(connection_id="conn1")
    work = _work(TEXT)
    docs_state: dict[str, Any] = {work.file_id: {"status": "done"}}
    coverage.note_done(report, work, _result(work), docs_state[work.file_id])

    _BatchShipper(report=report, anonymize_marked=set(), user=None, docs_state=docs_state)._mark_retry(
        work.file_id, docs_state[work.file_id], reason="ingest_refused"
    )

    rendered = coverage.render(report)
    assert (rendered["coverage_docs"], rendered["coverage_failures"]) == (1, 1)


def _kinds(text: str, nodes: list[dict[str, Any]], edges: list[dict[str, Any]] = ()) -> list[tuple[str, str]]:
    manifest = coverage.coverage_manifest(text, nodes, list(edges))
    return [(str(f["kind"]), text[f["start"] : f["end"]]) for f in manifest["flags"]]


def test_spreadsheet_references_and_comma_pairs_are_not_flagged() -> None:
    text = "Cost,='SHEET'!$AB$73,=T$39+1. Paid $450 in fees. Zebra, Honeywell and Apple. Rivera, Ana signed it."
    nodes = [{"id": "person:ana-rivera", "attrs": {"name": "Ana Rivera"}, "evidence": [{"quote": "signed it"}]}]
    assert _kinds(text, nodes) == [("amount", "$450"), ("person", "Rivera, Ana")]


def test_export_tables_empty_rows_and_named_mark_rows_are_not_flagged() -> None:
    export = "| Code | Qty | Cost |\n| --- | --- | --- |\n" + "".join(f"| C{i} | {i} | NaN |\n" for i in range(25))
    prose_table = "\n| Product | Material |\n| --- | --- |\n| Trail Pack | Waxed Canvas |\n"
    manifest = coverage.coverage_manifest(export + prose_table, [], [])
    assert manifest["export_tables"] == 1 and manifest["rows_skipped"] == 25
    assert [f["kind"] for f in manifest["flags"]] == ["table_row"]

    text = "Owners of the plan are listed below.\n\n| Name | Role | Note |\n| --- | --- | --- |\n"
    text += "| Ana Rivera | E | NaN |\n| NaN | NaN | NaN |\n| Ana Rivera | Bo Park | Lead |\n| Ana Rivera | x | 900 |\n"
    nodes = [
        {"id": "person:ana-rivera", "attrs": {"name": "Ana Rivera"}, "evidence": [{"quote": "Owners"}]},
        {"id": "team:plan", "attrs": {"name": "Plan", "budget": 900}, "evidence": [{"quote": "the plan"}]},
    ]
    manifest = coverage.coverage_manifest(text, nodes, [])
    rows = [text[f["start"] : f["end"]] for f in manifest["flags"] if f["kind"] == "table_row"]
    assert rows == ["| Ana Rivera | Bo Park | Lead |", "| Ana Rivera | x | 900 |"]
    assert not manifest["tabular_export"] and manifest["rows_skipped"] == 1


LOCALE_CASES = {
    "cs": (
        "Smlouva č. SM-2024-17 byla podepsána 5. března 2024. Cena činí 1 234 567,50 Kč, tj. cca 2,5 mil. Kč ročně. "
        "Novák J. potvrdil sazbu 12,5 %. Dne 12. 3. 2024 jsme platili 450 000 Kč.",
        ["SM-2024-17", "1 234 567,50 Kč", "2,5 mil. Kč", "Novák J.", "12,5 %", "450 000 Kč"],
    ),
    "de": (
        "Der Vertrag VT-2024-17 wurde am 5. März 2024 unterzeichnet. Der Preis beträgt 1.234.567,50 € bzw. "
        "2,5 Mio. € pro Jahr. Müller J. bestätigte 12,5 %. Er zahlte CHF 450'000.",
        ["VT-2024-17", "1.234.567,50 €", "2,5 Mio. €", "Müller J.", "12,5 %", "CHF 450'000"],
    ),
    "ru": (
        "Договор ДГ-2024-17 подписан 5 марта 2024. Цена составляет 1 234 567,50 руб., около 2,5 млн руб. в год. "
        "Петров И. подтвердил 12,5 %.",
        ["ДГ-2024-17", "1 234 567,50 руб", "2,5 млн руб", "Петров И.", "12,5 %"],
    ),
    "en": (
        "Contract AC-2024-17 was signed on March 5, 2024. The price is $1,234,567.50 or 2.5 million USD per year. "
        "Lee A. confirmed 12.5%. J. Novak paid EUR 450,000. Zebra, Honeywell and Apple. In 2024 50 EUR was paid.",
        ["AC-2024-17", "$1,234,567.50", "2.5 million USD", "Lee A.", "12.5%", "J. Novak", "EUR 450,000", "50 EUR"],
    ),
    "codes": (
        "Quarter Q1 100% complete, SKU RC100B ships. USD100 paid.",
        ["100%", "USD100"],
    ),
    "ja": ("売上が12.5%増加した。", ["12.5%"]),
    "jp-label": ("店舗1 500 USD 2×100€", ["500 USD", "100€"]),
    "ch": (
        "Er zahlte 1\u2019234 CHF und 1.234,50 % Zinsen.",
        ["1\u2019234 CHF", "1.234,50 %"],
    ),
}


def test_flags_and_numbers_do_not_depend_on_the_language_or_number_format() -> None:
    wrong = {
        language: sorted(t for _, t in _kinds(text, []))
        for language, (text, expected) in LOCALE_CASES.items()
        if sorted(t for _, t in _kinds(text, [])) != sorted(expected)
    }
    assert not wrong

    parsed = {
        text: coverage.numbers_in(coverage.normalise_text(text))
        for text in ["1 234 567,50 Kč", "1\u00a0234,5 Kč", "1.234.567,5", "1,234,567.5", "1,234", "0,500", "1.234"]
        + [
            "12,345",
            "1,2345",
            "1234,567",
            "2,5 mil. Kč",
            "450'000 CHF",
            "1,234 450",
            "12,50Kč",
            "1\u2019234 CHF",
            "SKU RC100B",
            "100EUR",
        ]
    }
    assert parsed == {
        "1 234 567,50 Kč": [1234567.5],
        "1\u00a0234,5 Kč": [1234.5],
        "1.234.567,5": [1234567.5],
        "1,234,567.5": [1234567.5],
        "1,234": [1234.0],
        "0,500": [0.5],
        "1.234": [1.234],
        "12,345": [12345.0],
        "1,2345": [1.2345],
        "1234,567": [1234.567],
        "2,5 mil. Kč": [2_500_000.0],
        "450'000 CHF": [450000.0],
        "1,234 450": [1234.0, 450.0],
        "12,50Kč": [12.5],
        "SKU RC100B": [],
        "100EUR": [100.0],
        "1\u2019234 CHF": [1234.0],
    }


def test_sentences_ids_and_initials_keep_their_english_behaviour_and_gain_other_scripts() -> None:
    def sentences(text: str) -> list[str]:
        return [text[u.start : u.end] for u in coverage.segment(text) if u.kind == "sentence"]

    assert sentences("It cost two million. The next year it fell. Ask Prof. Lee. Done.") == [
        "It cost two million.",
        "The next year it fell.",
        "Ask Prof. Lee.",
        "Done.",
    ]
    assert len(sentences("Take option a. Then go.")) == 2
    assert len(sentences("Take option A. Then go.")) == 1
    assert len(sentences("Cena je 2,5 mil. Kč ročně. Šimon souhlasí.")) == 2

    text = "Ab-12 and X-123abc and 中文-123 and AB-123 met J. K. Rowling and Smith J. today."
    assert sorted(t for _, t in _kinds(text, [])) == ["AB-123", "K. Rowling", "Smith J."]

    nodes = [
        {"id": "person:ivan-ivanov", "attrs": {"name": "Иван Иванов"}, "evidence": [{"quote": "подписал договор"}]}
    ]
    assert _kinds("Иванов, Иван подписал договор.", nodes) == [("person", "Иванов, Иван")]
    assert coverage.slugify("供应商 Supplier Name") == "supplier-name"
