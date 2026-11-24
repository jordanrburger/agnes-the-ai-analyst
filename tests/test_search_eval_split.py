from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import search_eval_split as split_tool  # noqa: E402


def _questions(count: int = 40) -> list[dict]:
    return [{"doc": f"doc-{n % 20}", "q": f"question {n}"} for n in range(count)]


def test_a_document_stays_on_one_side_whatever_the_order_or_the_new_questions(tmp_path):
    path = tmp_path / "q.json"
    path.write_text(json.dumps(_questions()))
    assert split_tool.main(["split", str(path), "--out", str(tmp_path / "a")]) == 0
    tuned = json.loads((tmp_path / "a" / "tuned.json").read_text())
    kept = json.loads((tmp_path / "a" / "held-out.json").read_text())

    assert tuned and kept and len(tuned) + len(kept) == 40
    assert {q["doc"] for q in tuned}.isdisjoint({q["doc"] for q in kept})

    path.write_text(json.dumps(list(reversed(_questions())) + [{"doc": "doc-3", "q": "a later question"}]))
    split_tool.main(["split", str(path), "--out", str(tmp_path / "b")])
    again = json.loads((tmp_path / "b" / "held-out.json").read_text())
    assert {q["doc"] for q in again} == {q["doc"] for q in kept}


def test_verify_fails_when_the_held_out_file_is_touched_or_a_document_crosses_over(tmp_path):
    path = tmp_path / "q.json"
    path.write_text(json.dumps(_questions()))
    out = tmp_path / "out"
    split_tool.main(["split", str(path), "--out", str(out)])
    assert split_tool.main(["verify", "--out", str(out)]) == 0
    assert split_tool.main(["split", str(out / "tuned.json"), "--out", str(out)]) == 2
    assert split_tool.main(["verify", "--out", str(out)]) == 0

    held = out / "held-out.json"
    held.write_text(held.read_text().replace("question", "tuned question", 1))
    assert split_tool.main(["verify", "--out", str(out)]) == 1
