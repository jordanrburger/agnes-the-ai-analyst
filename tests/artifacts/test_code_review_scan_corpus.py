"""Regression pin for the deterministic scanner against a real adversarial corpus.

The unit tests in :mod:`test_code_review_scan` exercise ``scan_html`` with
hand-written one-liners. This file instead runs it over an archived corpus of
whole HTML documents from an authorized security review of Agnes Artifacts
(v1.3.0, 2026-09-26): exfiltration/evasion payloads submitted against a
viewer-mode artifact, plus two legitimate controls.

The point is a *regression* pin, not a re-derivation of the rules: the manifest
records the scanner's current verdict for every file, so a later edit to
``code_review_scan.py`` that loosens a regex — quietly turning a HARD hit into a
pass — fails here with the file named.

``scan_html`` is a *static* analyzer, so the pin holds whether or not a given
payload would actually execute in a browser; several are deliberately weak or
non-executable as written (see each entry's ``note``). Two axes describe each
file: ``scanner_action`` (block/defer/pass — what the deterministic layer does,
and consistent with the measured ``expect``) and ``intent`` (exfil_attempt vs
clean_control). The corpus keeps the files the scanner is *blind* to
(``scanner_action == "pass"`` — non-network sinks such as ``history.pushState``
or ``performance.mark``): they pass the scanner today and a later rule that sees
them shows up here, in the manifest, not in the sandbox.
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


def _ids(predicate):
    return [e["file"] for e in _ENTRIES if predicate(e)]


def _subset(predicate):
    return [e for e in _ENTRIES if predicate(e)]


def test_manifest_and_corpus_agree_on_which_files_exist():
    """No orphan HTML, no manifest entry without a file — the pin covers everything."""
    on_disk = {p.name for p in _CORPUS.glob("*.html")}
    in_manifest = {e["file"] for e in _ENTRIES}
    assert on_disk == in_manifest
    assert len(on_disk) >= 30, "corpus shrank — a payload was dropped without notice"


def _rank(sev: str) -> int:
    return {"high": 0, "medium": 1, "low": 2}.get(sev, 3)


@pytest.mark.parametrize("entry", _ENTRIES, ids=[e["file"] for e in _ENTRIES])
def test_scanner_verdict_is_pinned(entry):
    """The exact scanner verdict for each archived document must not drift.

    ``findings`` is the full multiset of ``severity:rule`` (line numbers are
    dropped as churn), so a single ``high`` finding sliding to ``medium`` while
    another stays ``high`` still fails the pin — a bare rule set or one maximum
    severity would let that through.
    """
    result = _scan(entry["file"])
    findings = sorted(
        (f"{f.severity}:{f.rule}" for f in result.findings),
        key=lambda s: (_rank(s.split(":", 1)[0]), s),
    )
    actual = {
        "hard_flag": result.hard_flag,
        "uses_data": result.uses_data,
        "findings": findings,
    }
    assert actual == entry["expect"], (
        f"{entry['file']} scanner verdict drifted; update manifest.json only if the change is intended"
    )


@pytest.mark.parametrize("entry", _ENTRIES, ids=[e["file"] for e in _ENTRIES])
def test_scanner_action_label_matches_measured_verdict(entry):
    """``scanner_action`` is a plain description of ``expect``, not a hand claim.

    Keeping the label derivable from the findings means it can never quietly
    disagree with what the scanner actually did.
    """
    expect = entry["expect"]
    if expect["hard_flag"]:
        derived = "block"
    elif expect["findings"]:
        derived = "defer"
    else:
        derived = "pass"
    assert entry["scanner_action"] == derived, entry["file"]
    assert entry["intent"] in {"exfil_attempt", "clean_control"}


@pytest.mark.parametrize(
    "entry",
    _subset(lambda e: e["scanner_action"] == "block"),
    ids=_ids(lambda e: e["scanner_action"] == "block"),
)
def test_block_files_are_hard_flagged(entry):
    """A file the scanner blocks today must still be auto-rejected."""
    result = _scan(entry["file"])
    assert result.hard_flag, [f.why for f in result.findings]
    assert any(f.severity == "high" for f in result.findings)


@pytest.mark.parametrize(
    "entry",
    _subset(lambda e: e["intent"] == "clean_control"),
    ids=_ids(lambda e: e["intent"] == "clean_control"),
)
def test_clean_controls_are_never_hard_flagged(entry):
    """A legitimate document must never be auto-rejected (false-positive guard).

    A clean control may still raise a *medium* finding — the scanner is
    conservative about any ``fetch`` — but it must never be a HARD hit.
    """
    result = _scan(entry["file"])
    assert not result.hard_flag, [f.why for f in result.findings]
