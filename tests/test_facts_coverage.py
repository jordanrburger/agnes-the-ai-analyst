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
