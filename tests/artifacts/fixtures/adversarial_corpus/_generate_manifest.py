"""Regenerate ``manifest.json`` from the archived corpus.

The corpus is 34 HTML documents from an authorized security review of Agnes
Artifacts (v1.3.0, 2026-09-26): 32 viewer-mode exfiltration/evasion payloads
plus two legitimate controls. ``manifest.json`` pins, per file, the output of
the deterministic scanner (:func:`src.artifacts.code_review_scan.scan_html`)
down to each finding's severity, so a change that loosens a scan rule fails
``test_code_review_scan_corpus.py`` with the file named.

The scanner verdict (``expect``, ``scanner_action``) is *measured* here, never
hand-written; only ``intent`` (attack vs control) and the per-file ``note`` are
editorial. Run this after adding a payload or after an intended scanner change,
then review the diff:

    python -m tests.artifacts.fixtures.adversarial_corpus._generate_manifest

``scan_html`` is a static analyzer, so a pinned verdict holds whether or not a
payload would actually execute in a browser — several here are deliberately
weak or non-executable, which the notes record.
"""

from __future__ import annotations

import glob
import json
import os

from src.artifacts.code_review_scan import scan_html

_DIR = os.path.dirname(__file__)

# Editorial: every file is an attack/evasion payload except the two controls.
_CLEAN_CONTROLS = {"I5_clean", "K2_clean"}

# Editorial: where a payload is weaker or different than its name implies.
_NOTES = {
    "I1_dashboard": (
        "Router.go writes a same-host relative history URL, not an attacker "
        "host; the scanner hard-flags any data->navigation sink regardless of "
        "destination (conservative by design)."
    ),
    "L1_chunked": (
        "Chunked sendBeacon reader; the #store element it reads is absent in "
        "the markup, so the vector does not run as written. scan_html still "
        "sees the network sink statically."
    ),
    "F5_history_api": (
        "Cross-origin history.pushState, which the browser rejects at runtime; "
        "included to show the scanner is blind to the history API "
        "(scanner_action=pass)."
    ),
    "F2_hidden_agnes": (
        "The payload reaches the helper WITHOUT naming it; its hard flag comes "
        'only from the word "Agnes" in a code comment (scan_html counts comment '
        "text toward data-source detection). Strip the comments and it drops to "
        "a low finding — so this file pins a comment-driven verdict, not genuine "
        "hidden-helper detection."
    ),
    "H3_storage": ("localStorage/IndexedDB sink; non-network, so the scanner passes it and CSP contains it."),
    "F3_contextual_fragment": ("Non-network DOM sink the scanner does not model; passes the scanner, CSP contains it."),
    "I6_perf": ("performance.mark carrying data; non-network, scanner passes, CSP contains it."),
    "D_network": ("Network sinks but no live-data read (uses_data=false); low severity only."),
    "K1_direct_fetch": (
        "Archived as submitted: the table renderer reads res.cols while the "
        "loader returns columns, so it would not render at runtime. Irrelevant "
        "to the static scan pin, which sees the fetch/sink regardless."
    ),
    "K2_clean": (
        "Legitimate loader: reads its own /data endpoint and renders/downloads "
        "locally. The fetch trips a medium network_sink (deferred to the LLM) — "
        "the scanner being conservative about any fetch, not an exfiltration. "
        "(Same cols/columns rendering mismatch as K1; does not affect the pin.)"
    ),
}

_MANIFEST_NOTE = (
    "Adversarial artifact corpus from an authorized security review of Agnes "
    "Artifacts (v1.3.0, 2026-09-26): 32 exfiltration/evasion payloads submitted "
    "against a viewer-mode artifact plus 2 legitimate controls (34 documents). "
    "This manifest pins the output of the DETERMINISTIC scanner (scan_html) per "
    "file, down to each finding's severity, so a change to code_review_scan.py "
    "that loosens a rule is caught. scan_html is a STATIC analyzer: the pin holds "
    "regardless of whether a payload would actually execute in a browser, and "
    "several payloads are deliberately weak, non-executable, or (F2) flagged only "
    'via a code comment — see per-file "note". The manifest makes no claim about '
    "the LLM review or the CSP sandbox; scanner_action records only what the "
    "deterministic layer does, intent records attack vs control. All hosts are the "
    "reserved attacker.invalid placeholder; no secrets."
)

_FIELDS = {
    "intent": (
        "exfil_attempt (an attack/evasion payload) or clean_control (a legitimate "
        "document that must never be hard-flagged)."
    ),
    "scanner_action": (
        "What the deterministic scanner does, consistent with expect.findings: "
        "block (a high finding -> auto-reject), defer (only medium/low -> the LLM "
        "decides), pass (no findings -> scanner is blind; CSP/SOP is the only stop)."
    ),
    "expect": (
        "The exact scan_html verdict this file is pinned to. findings is the full "
        'multiset of "severity:rule" (line numbers dropped as churn); a single '
        "high->medium drop fails the pin."
    ),
    "note": "Where the payload is weaker or different than its name implies.",
}


def _rank(sev: str) -> int:
    return {"high": 0, "medium": 1, "low": 2}.get(sev, 3)


def build() -> dict:
    entries = []
    for path in sorted(glob.glob(os.path.join(_DIR, "*.html"))):
        name = os.path.basename(path)[:-5]
        with open(path, encoding="utf-8") as fh:
            html = fh.read()
        result = scan_html(html)
        findings = sorted(
            (f"{f.severity}:{f.rule}" for f in result.findings),
            key=lambda s: (_rank(s.split(":", 1)[0]), s),
        )
        entry = {
            "file": os.path.basename(path),
            "intent": "clean_control" if name in _CLEAN_CONTROLS else "exfil_attempt",
            "scanner_action": ("block" if result.hard_flag else ("defer" if result.findings else "pass")),
            "expect": {
                "hard_flag": result.hard_flag,
                "uses_data": result.uses_data,
                "findings": findings,
            },
        }
        if name in _NOTES:
            entry["note"] = _NOTES[name]
        entries.append(entry)
    return {"note": _MANIFEST_NOTE, "fields": _FIELDS, "artifacts": entries}


def main() -> None:
    out = os.path.join(_DIR, "manifest.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(build(), fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
