from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
FIX = (
    "Use a @keboola/design or pattern prop, or a tw: class on the design scale; keep inline only a value "
    "computed at runtime"
)


def _ratchet():
    spec = importlib.util.spec_from_file_location("inline_style_ratchet", REPO / "scripts" / "inline_style_ratchet.py")
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_inline_styles_only_go_down() -> None:
    ratchet = _ratchet()
    baseline = json.loads(ratchet.BASELINE.read_text())
    current = ratchet.counts()
    grew = {path: (baseline[path], n) for path, n in current.items() if path in baseline and n > baseline[path]}
    assert not grew, f"inline style={{{{…}}}} added (baseline, now): {grew}. {FIX}."
    added = {path: n for path, n in current.items() if path not in baseline}
    vanished = sum(n for path, n in baseline.items() if path not in current)
    assert sum(added.values()) <= vanished, (
        f"inline style={{{{…}}}} in files the baseline doesn't know: {added}. {FIX} "
        "(a renamed file keeps its count from the file it replaced)."
    )
    total, ceiling = sum(current.values()), sum(baseline.values())
    assert total <= ceiling, (
        f"{total} inline styles, above the baseline of {ceiling}. {FIX}; after removing some, lock the gain in "
        "with: python scripts/inline_style_ratchet.py --write"
    )
