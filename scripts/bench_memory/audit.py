from __future__ import annotations

import argparse
import csv
import json
import random
from collections import Counter
from pathlib import Path
from typing import Any

from scripts.bench_memory.run import ALL_ARMS, E2E_ARMS, NOTEBOOK_ARMS, _segment, latest, read_jsonl

SHEET = "sheet.csv"
KEY = "key.jsonl"
SHEET_FIELDS = ("audit_id", "category", "question", "gold", "response", "human", "note")
HUMAN_LABELS = {"c": True, "correct": True, "y": True, "yes": True, "w": False, "wrong": False, "n": False, "no": False}


def _current_notebook(run_dir: Path, arm: str, row: dict[str, Any]) -> str | None:
    meta = run_dir / arm / "items" / _segment(row["dataset"]) / _segment(row["item_id"]) / "notebook.json"
    return json.loads(meta.read_text()).get("notebook_id") if meta.exists() else None


def _current(run_dir: Path, arm: str, row: dict[str, Any]) -> bool:
    if arm in NOTEBOOK_ARMS:
        return row.get("notebook_id") == _current_notebook(run_dir, arm, row)
    if arm in E2E_ARMS:
        return row.get("notebook_id") == _current_notebook(run_dir, E2E_ARMS[arm], row)
    return True


def _candidates(run_dir: Path) -> list[dict[str, Any]]:
    rows = []
    for arm in ALL_ARMS:
        judged = [r for r in read_jsonl(run_dir / arm / "judged.jsonl") if _current(run_dir, arm, r)]
        for row in latest(judged):
            strict = row.get("strict") or {}
            if row.get("dataset") != "locomo" or row.get("abstention") or row.get("error"):
                continue
            if "ERROR" in (row["j"]["label"], strict.get("label", "ERROR")):
                continue
            rows.append(row | {"arm": arm})
    return rows


def pick(rows: list[dict[str, Any]], n: int, seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    disagree = [r for r in rows if r["j"]["correct"] != r["strict"]["correct"]]
    agree = [r for r in rows if r["j"]["correct"] == r["strict"]["correct"]]
    rng.shuffle(disagree)
    rng.shuffle(agree)
    chosen = disagree[: n // 2]
    chosen += (agree + disagree[n // 2 :])[: n - len(chosen)]
    rng.shuffle(chosen)
    return chosen


def sample(run_dir: Path, out_dir: Path, n: int, seed: int) -> Path:
    chosen = pick(_candidates(run_dir), n, seed)
    if not chosen:
        raise SystemExit(f"no LoCoMo verdicts with both a J and a strict label under {run_dir}; run the judge phase")
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / SHEET).open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SHEET_FIELDS)
        writer.writeheader()
        for index, row in enumerate(chosen, 1):
            writer.writerow(
                {
                    "audit_id": index,
                    "category": row["kind"],
                    "question": row["question"],
                    "gold": row["gold"],
                    "response": row["response"],
                    "human": "",
                    "note": "",
                }
            )
    with (out_dir / KEY).open("w") as handle:
        for index, row in enumerate(chosen, 1):
            key = {
                "audit_id": index,
                "arm": row["arm"],
                "item_id": row["item_id"],
                "question_id": row["question_id"],
                "j": row["j"]["correct"],
                "strict": row["strict"]["correct"],
            }
            handle.write(json.dumps(key) + "\n")
    return out_dir / SHEET


def _agreement(pairs: list[tuple[bool, bool]]) -> dict[str, Any]:
    counts = Counter(pairs)
    return {
        "agree": round(100 * (counts[(True, True)] + counts[(False, False)]) / len(pairs), 1),
        "accepted_wrong": counts[(True, False)],
        "rejected_right": counts[(False, True)],
    }


def score(out_dir: Path) -> dict[str, Any]:
    with (out_dir / SHEET).open(newline="") as handle:
        human = {
            int(row["audit_id"]): HUMAN_LABELS[row["human"].strip().lower()]
            for row in csv.DictReader(handle)
            if row["human"].strip()
        }
    audited = [r for r in read_jsonl(out_dir / KEY) if r["audit_id"] in human]
    if not audited:
        raise SystemExit(f"no verdicts filled in the `human` column of {out_dir / SHEET}")
    return {
        "audited": len(audited),
        "j": _agreement([(r["j"], human[r["audit_id"]]) for r in audited]),
        "strict": _agreement([(r["strict"], human[r["audit_id"]]) for r in audited]),
        "human_correct": sum(human[r["audit_id"]] for r in audited),
    }


def markdown(result: dict[str, Any]) -> str:
    lines = [
        f"# Judge audit: {result['audited']} LoCoMo verdicts, {result['human_correct']} correct by hand",
        "",
        "| Judge | Agrees with the auditor | Accepted a wrong answer | Rejected a right answer |",
        "|---|---|---|---|",
    ]
    for name, label in (("j", "J (Mem0-paper prompt)"), ("strict", "Strict (LongMemEval prompt)")):
        row = result[name]
        lines.append(f"| {label} | {row['agree']}% | {row['accepted_wrong']} | {row['rejected_right']} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m scripts.bench_memory.audit")
    parser.add_argument("action", choices=("sample", "score"))
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--n", type=int, default=50)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    out_dir = args.run_dir / "audit"
    if args.action == "sample":
        print(f"blind sheet: {sample(args.run_dir, out_dir, args.n, args.seed)}")
        return
    result = score(out_dir)
    (out_dir / "audit.json").write_text(json.dumps(result, indent=2))
    (out_dir / "audit.md").write_text(markdown(result))
    print(markdown(result), end="")


if __name__ == "__main__":
    main()
