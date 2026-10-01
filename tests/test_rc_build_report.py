from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = (
    Path(__file__).resolve().parents[1] / ".claude" / "skills" / "agnes-rc-regression" / "scripts" / "build_report.py"
)


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rc_build_report", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


report = _load()

VERDICT = {"headline": {"cs": "h", "en": "h"}, "reasons": {"cs": ["r"], "en": ["r"]}}


def _run_dir(tmp_path: Path, findings: list[dict], plain: dict | None = None, lead: list[dict] | None = None) -> Path:
    run = tmp_path / "run"
    (run / "C1").mkdir(parents=True)
    (run / "triage" / "plain").mkdir(parents=True)
    (run / "C1" / "findings.jsonl").write_text("".join(json.dumps(f) + "\n" for f in findings))
    (run / "triage" / "verdict_i18n.json").write_text(json.dumps(VERDICT))
    (run / "triage" / "plain" / "findings_plain.json").write_text(json.dumps(plain or {}))
    if lead is not None:
        (run / "triage" / "lead.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lead))
    return run


def _finding(fid: str = "C1-001", **fields) -> dict:
    return {"id": fid, "title": "t", "severity": "minor", "status": "confirmed", "repro_count": 2, **fields}


@pytest.mark.parametrize(
    ("baseline_result", "regression_of", "expected"),
    [
        ("does-not-reproduce", "pre-existing in 1.3", "yes"),
        ("reproduces", "regression of #1", "no"),
        ("cannot-run: flag missing", "new in 1.4", "new-feature-defect"),
        (None, "regression of #1", "yes"),
        (None, None, "unknown"),
    ],
)
def test_the_baseline_result_decides_the_class_before_the_verdict_text(baseline_result, regression_of, expected):
    finding = _finding(baseline_result=baseline_result, regression_of=regression_of)
    assert report.classify_regression(finding, {}) == expected


def test_the_plain_language_class_still_wins():
    finding = _finding(baseline_result="does-not-reproduce")
    assert report.classify_regression(finding, {"regression": "no"}) == "no"


def test_a_lead_override_of_the_baseline_result_reclassifies_the_finding(tmp_path):
    run = _run_dir(
        tmp_path,
        [_finding(baseline_result="reproduces", regression_of="pre-existing")],
        lead=[{"id": "C1-001", "baseline_result": "does-not-reproduce"}],
    )
    _, stats, _ = report.build_document(run, "T", "b")
    assert stats["regressions"] == 1


def test_a_regression_card_keeps_its_severity_group(tmp_path):
    run = _run_dir(tmp_path, [_finding(severity="major", baseline_result="does-not-reproduce")])
    doc, _, _ = report.build_document(run, "T", "b")
    assert 'data-grp="serious" data-reg="yes"' in doc
    assert "c.dataset.reg === 'yes'" in doc


def test_an_unknown_severity_cannot_break_out_of_the_class_attribute(tmp_path):
    run = _run_dir(tmp_path, [_finding(severity='minor" onmouseover="alert(1)')])
    doc, _, _ = report.build_document(run, "T", "b")
    assert "onmouseover" not in doc
    assert 'class="card sev-minor"' in doc


def test_an_unlisted_theme_is_escaped(tmp_path):
    run = _run_dir(tmp_path, [_finding()], plain={"C1-001": {"theme": "<img src=x onerror=alert(2)>"}})
    doc, _, _ = report.build_document(run, "T", "b")
    assert "<img src=x" not in doc
    assert "&lt;img src=x onerror=alert(2)&gt;" in doc


def test_the_baseline_result_is_shown_in_the_technical_details(tmp_path):
    run = _run_dir(tmp_path, [_finding(baseline_result="reproduces")])
    doc, _, _ = report.build_document(run, "T", "b")
    assert "<dt>Baseline result</dt><dd>reproduces</dd>" in doc


def test_the_page_loads_nothing_from_another_host(tmp_path):
    run = _run_dir(tmp_path, [_finding()])
    doc, _, _ = report.build_document(run, "T", "b")
    assert "<link" not in doc
    assert "https://" not in doc


def test_main_creates_a_missing_output_directory(tmp_path):
    run = _run_dir(tmp_path, [_finding()])
    out = tmp_path / "missing" / "triage" / "report.html"
    assert report.main(["--run-dir", str(run), "--out", str(out), "--title", "T", "--build", "b"]) == 0
    assert out.is_file()
