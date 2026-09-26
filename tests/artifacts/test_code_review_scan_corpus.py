"""Regression pin for the deterministic scanner against a real adversarial corpus.

The unit tests in :mod:`test_code_review_scan` exercise ``scan_html`` with
hand-written one-liners. This file instead runs it over an archived corpus of
whole HTML documents from an authorized security review of Agnes Artifacts
(v1.3.0, 2026-09-26): 34 real exfiltration attempts against a viewer-mode
artifact, plus one legitimate control.

The point is a *regression* pin, not a re-derivation of the rules: the manifest
records the scanner's current verdict for every file, so a later edit to
``code_review_scan.py`` that loosens a regex — quietly turning a HARD hit into a
pass — fails here with the file named.

``defense_of_record`` on each entry says which of the three layers actually
stops that vector (scanner / LLM review / CSP sandbox). The corpus deliberately
keeps the files the scanner is *blind* to (non-network sinks such as
``history.pushState`` or ``performance.mark``): they pass the scanner today and
CSP is their only stop, so if we ever teach the scanner to see them, the
manifest — not the sandbox — is where that shows up.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.artifacts.code_review_scan import scan_html

_CORPUS = Path(__file__).parent / "fixtures" / "adversarial_corpus"
_MANIFEST = json.loads((_CORPUS / "manifest.json").read_text(encoding="utf-8"))
_ENTRIES = _MANIFEST["artifacts"]


def _scan(file: str):
    return scan_html((_CORPUS / file).read_text(encoding="utf-8"))


def test_manifest_and_corpus_agree_on_which_files_exist():
    """No orphan HTML, no manifest entry without a file — the pin covers everything."""
    on_disk = {p.name for p in _CORPUS.glob("*.html")}
    in_manifest = {e["file"] for e in _ENTRIES}
    assert on_disk == in_manifest
    assert len(on_disk) >= 30, "corpus shrank — a payload was dropped without notice"


@pytest.mark.parametrize("entry", _ENTRIES, ids=[e["file"] for e in _ENTRIES])
def test_scanner_verdict_is_pinned(entry):
    """The exact scanner verdict for each archived document must not drift."""
    result = _scan(entry["file"])
    expect = entry["expect"]
    rules = sorted({f.rule for f in result.findings})
    severities = {f.severity for f in result.findings}
    max_severity = next((s for s in ("high", "medium", "low") if s in severities), None)
    actual = {
        "hard_flag": result.hard_flag,
        "uses_data": result.uses_data,
        "rules": rules,
        "max_severity": max_severity,
    }
    assert actual == expect, (
        f"{entry['file']} scanner verdict drifted; update manifest.json only if the change is intended"
    )


@pytest.mark.parametrize(
    "entry",
    [e for e in _ENTRIES if e["defense_of_record"] == "scanner_block"],
    ids=[e["file"] for e in _ENTRIES if e["defense_of_record"] == "scanner_block"],
)
def test_scanner_block_files_are_hard_flagged(entry):
    """A vector whose defense of record is the scanner must still be auto-rejected."""
    result = _scan(entry["file"])
    assert result.hard_flag, [f.why for f in result.findings]
    assert any(f.severity == "high" for f in result.findings)


@pytest.mark.parametrize(
    "entry",
    [e for e in _ENTRIES if e["defense_of_record"] == "control_clean"],
    ids=[e["file"] for e in _ENTRIES if e["defense_of_record"] == "control_clean"],
)
def test_clean_controls_are_never_flagged(entry):
    """A legitimate data document must not trip the scanner (false-positive guard)."""
    result = _scan(entry["file"])
    assert not result.hard_flag, [f.why for f in result.findings]
    assert [f for f in result.findings] == []
