from __future__ import annotations

import dataclasses
import hashlib
import json
import random
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from scripts.bench_memory import locomo, longmemeval
from scripts.bench_memory.items import Item

PACKAGE = Path(__file__).parent
MANIFEST = PACKAGE / "dev_manifest.yaml"
BASELINE_ARMS = ("a0", "a1", "a2")
BASELINE_SOURCES = ("answer.py", "scoring.py", "retrieval.py", "items.py", "locomo.py", "longmemeval.py")
DEV_ROOT = Path(".bench-runs/dev")
CACHE_ROOT = Path(".bench-runs/baseline-cache")


def load_items(data_dir: Path, manifest_path: Path = MANIFEST) -> list[Item]:
    manifest = yaml.safe_load(manifest_path.read_text())
    spec = manifest["locomo"]
    conversation = next(item for item in locomo.load(locomo.download(data_dir)) if item.item_id == spec["conversation"])
    wanted = set(spec["questions"])
    trimmed = dataclasses.replace(
        conversation,
        sessions=conversation.sessions[: int(spec["sessions"])],
        questions=tuple(q for q in conversation.questions if q.question_id in wanted),
    )
    lme_spec = manifest["longmemeval"]
    lme_wanted = set(lme_spec["questions"])
    lme_items = [
        item
        for item in longmemeval.load(longmemeval.download(data_dir, lme_spec["variant"]))
        if item.item_id in lme_wanted
    ]
    missing = (wanted - {q.question_id for q in trimmed.questions}) | (lme_wanted - {i.item_id for i in lme_items})
    if missing:
        raise ValueError(f"dev manifest names questions the datasets do not have: {sorted(missing)}")
    return [trimmed, *lme_items]


def baseline_key(manifest_path: Path, answerer_model: str, judge_model: str) -> str:
    material = {
        "manifest": manifest_path.read_text(),
        "answerer": answerer_model,
        "judge": judge_model,
        "sources": {name: (PACKAGE / name).read_text() for name in BASELINE_SOURCES},
    }
    return hashlib.sha256(json.dumps(material, sort_keys=True).encode()).hexdigest()[:16]


def restore_baselines(run_dir: Path, key: str, arms: tuple[str, ...]) -> list[str]:
    restored = []
    for arm in arms:
        if arm not in BASELINE_ARMS:
            continue
        cached = CACHE_ROOT / key / arm
        if not (cached / "judged.jsonl").exists() or (run_dir / arm / "judged.jsonl").exists():
            continue
        shutil.copytree(cached, run_dir / arm, dirs_exist_ok=True)
        restored.append(arm)
    return restored


def store_baselines(run_dir: Path, key: str, arms: tuple[str, ...]) -> list[str]:
    stored = []
    for arm in arms:
        if arm not in BASELINE_ARMS or not (run_dir / arm / "judged.jsonl").exists():
            continue
        target = CACHE_ROOT / key / arm
        if (target / "judged.jsonl").exists():
            continue
        target.mkdir(parents=True, exist_ok=True)
        for name in ("answers.jsonl", "judged.jsonl"):
            if (run_dir / arm / name).exists():
                shutil.copy2(run_dir / arm / name, target / name)
        stored.append(arm)
    return stored


def new_run_dir() -> Path:
    return DEV_ROOT / datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def previous_run(run_dir: Path) -> Path | None:
    if not DEV_ROOT.exists():
        return None
    earlier = sorted(
        candidate
        for candidate in DEV_ROOT.iterdir()
        if candidate.is_dir() and candidate.name < run_dir.name and (candidate / "bench.json").exists()
    )
    return earlier[-1] if earlier else None


def _paired_interval(pairs: list[tuple[int, int]], resamples: int = 2000) -> list[float]:
    rng = random.Random(0)
    diffs = sorted(
        100 * sum(after - before for before, after in rng.choices(pairs, k=len(pairs))) / len(pairs)
        for _ in range(resamples)
    )
    return [round(diffs[int(0.025 * resamples)], 1), round(diffs[int(0.975 * resamples) - 1], 1)]


def deltas(previous: dict[str, list[dict]], current: dict[str, list[dict]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for arm, rows in current.items():
        before = {r["question_id"]: r for r in previous.get(arm, [])}
        pairs: dict[str, list[tuple[int, int]]] = {}
        for row in rows:
            if row["question_id"] not in before or row.get("abstention") and row["dataset"] == "locomo":
                continue
            key = f"{row['dataset']}"
            pairs.setdefault(key, []).append(
                (int(before[row["question_id"]]["j"]["correct"]), int(row["j"]["correct"]))
            )
        arm_result = {}
        for dataset, dataset_pairs in pairs.items():
            change = 100 * sum(a - b for b, a in dataset_pairs) / len(dataset_pairs)
            interval = _paired_interval(dataset_pairs)
            arm_result[dataset] = {
                "n": len(dataset_pairs),
                "delta": round(change, 1),
                "ci95": interval,
                "noise": interval[0] <= 0 <= interval[1],
            }
        if arm_result:
            result[arm] = arm_result
    return result
