from __future__ import annotations

import json
import random
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import yaml

from scripts.eval.lock import Lock, load_lock, verify_lock, write_lock
from scripts.eval.wide_company.check import WideCompanyProblem, check_lock
from scripts.eval.wide_company.generate import LOCK_FILES, LOCK_NAME, write_fixture
from scripts.eval.wide_company.layer import (
    LAYER_FILES,
    build_layer,
    has_layer,
    layer_cases,
    lock_cases,
    statements_from_files,
    write_layer,
)
from scripts.eval.wide_company.world import load_truth

TEST_A_ROOT = Path("tests/fixtures/eval/test_a")
TEST_A_LOCK = "test_a.lock"
WORLDS_DIR = "worlds"
WORLD_VERSION = "test-a-world-1"
TEST_A_VERSION = "test-a-lock-1"
SEED_LIMIT = 200
GUARD_PER_WORLD = 5


class SeedsExhausted(RuntimeError):
    pass


def try_seed(seed: int, out: Path) -> str | None:
    try:
        lock = write_fixture(out, seed)
        check_lock(lock.path)
    except (ValueError, WideCompanyProblem) as exc:
        return str(exc).splitlines()[0]
    return None


def pick_seeds(
    start: int, count: int, *, limit: int = SEED_LIMIT, log: Callable[[str], None] = lambda _: None
) -> tuple[list[int], dict[int, str]]:
    passed: list[int] = []
    failed: dict[int, str] = {}
    with tempfile.TemporaryDirectory(prefix="test-a-seeds-") as scratch:
        for seed in range(start, start + limit):
            reason = try_seed(seed, Path(scratch) / str(seed))
            log(f"seed {seed}: {reason or 'passes'}")
            if reason is None:
                passed.append(seed)
                if len(passed) == count:
                    return passed, failed
            else:
                failed[seed] = reason
    raise SeedsExhausted(f"only {len(passed)} of {count} seeds passed between {start} and {start + limit - 1}")


def _prefix_cases(out: Path, seed: int) -> None:
    cases_path = out / LOCK_FILES["cases"]
    cases = yaml.safe_load(cases_path.read_text(encoding="utf-8"))
    for case in cases:
        case["id"] = f"{seed}/{case['id']}"
    cases_path.write_text(yaml.safe_dump(cases, sort_keys=False, allow_unicode=True, width=120), encoding="utf-8")
    evidence_path = out / LOCK_FILES["evidence"]
    rows = [json.loads(line) for line in evidence_path.read_text(encoding="utf-8").splitlines() if line]
    for row in rows:
        row["case_id"] = f"{seed}/{row['case_id']}"
    evidence_path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")


def _layer_for(lock: Lock) -> Any:
    world = load_truth(lock.file("truth"), int(lock.raw["seed"]))
    layer = build_layer(world)
    statements = statements_from_files(lock.file("document_index"), lock.file("facts"))
    return layer_cases(world, layer, statements)


def build_world(out: Path, seed: int) -> Lock:
    base = write_fixture(out, seed)
    _prefix_cases(out, seed)
    write_layer(out, _layer_for(base))
    spec = {k: v for k, v in base.raw.items() if k != "files"} | {"version": WORLD_VERSION}
    files = {name: {"path": entry["path"]} for name, entry in base.raw["files"].items()}
    spec["files"] = files | {name: {"path": path} for name, path in LAYER_FILES.items()}
    lock = write_lock(spec, out / LOCK_NAME)
    check_world(lock)
    return lock


def check_layer(lock: Lock) -> dict[str, Any]:
    if not has_layer(lock):
        raise WideCompanyProblem(f"{lock.path} pins no data layer")
    with tempfile.TemporaryDirectory(prefix="test-a-layer-") as scratch:
        write_layer(Path(scratch), _layer_for(lock))
        differ = [
            name
            for name, path in LAYER_FILES.items()
            if _tree_text(Path(scratch) / path) != _tree_text(lock.file(name))
        ]
    if differ:
        raise WideCompanyProblem(f"the data layer differs from what the truth tables give: {', '.join(differ)}")
    cases = lock_cases(lock)
    return {
        "layer_cases": sum(c["tier"] == "layer" for c in cases),
        "asker_sees_less": sum("company_answer" in c for c in cases if c["tier"] == "layer"),
    }


def _tree_text(path: Path) -> dict[str, str]:
    if path.is_file():
        return {"": path.read_text(encoding="utf-8")}
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(path.iterdir())}


def check_world(lock: Lock) -> dict[str, Any]:
    world = check_lock(lock.path)
    layer = check_layer(lock)
    seed = int(lock.raw["seed"])
    foreign = [str(c["id"]) for c in lock_cases(lock) if not str(c["id"]).startswith(f"{seed}/")]
    if foreign:
        raise WideCompanyProblem(f"case ids without the world's seed: {', '.join(foreign[:3])}")
    return {"seed": seed, **world, **layer}


def select_cases(
    worlds: Sequence[Lock], headline_tiers: Sequence[str], guard_tiers: Sequence[str], sample_seed: int
) -> dict[str, list[str]]:
    headline: list[str] = []
    guard: list[str] = []
    for lock in worlds:
        cases = sorted(lock_cases(lock), key=lambda c: str(c["id"]))
        headline += [str(c["id"]) for c in cases if c["tier"] in headline_tiers]
        pool = [str(c["id"]) for c in cases if c["tier"] in guard_tiers]
        rng = random.Random(f"test-a-guard:{sample_seed}:{lock.raw['seed']}")
        guard += sorted(rng.sample(pool, min(GUARD_PER_WORLD, len(pool))))
    return {"headline": headline, "guard": guard}


def write_test_a_lock(
    root: Path,
    worlds: Sequence[Lock],
    tried: Mapping[int, str],
    seed_from: int,
    protocol_file: str = "protocol.yaml",
    settings_file: str = "plain_arm.yaml",
) -> Lock:
    protocol = yaml.safe_load((root / protocol_file).read_text(encoding="utf-8"))
    selected = select_cases(worlds, protocol["headline_tiers"], protocol["guard_tiers"], int(protocol["seed"]))
    spec: dict[str, Any] = {
        "protocol": "test-a",
        "version": TEST_A_VERSION,
        "seed_rule": {
            "from": seed_from,
            "takes": "the first seeds whose company generates and passes `wide_company check`",
            "failed": {int(k): v for k, v in sorted(tried.items())},
        },
        "worlds": [
            {"seed": int(w.raw["seed"]), "lock": w.path.relative_to(root.resolve()).as_posix(), "lock_sha256": w.sha256}
            for w in worlds
        ],
        "cases": selected,
    }
    files = {"protocol": {"path": protocol_file}, "plain_arm": {"path": settings_file}}
    for world in worlds:
        files[f"world_{world.raw['seed']}"] = {"path": world.path.relative_to(root.resolve()).as_posix()}
    spec["files"] = files
    return write_lock(spec, root / TEST_A_LOCK)


def build_test_a(
    root: Path, seed_from: int, count: int, *, log: Callable[[str], None] = lambda _: None
) -> dict[str, Any]:
    seeds, tried = pick_seeds(seed_from, count, log=log)
    worlds = []
    for seed in seeds:
        log(f"building world {seed} with its data layer")
        worlds.append(build_world(root / WORLDS_DIR / str(seed), seed))
    lock = write_test_a_lock(root, worlds, tried, seed_from)
    return {"lock": str(lock.path), "seeds": seeds, "failed_seeds": len(tried), **lock.raw["cases"]}


def load_test_a(path: Path) -> tuple[Lock, list[Lock]]:
    lock = load_lock(path)
    verify_lock(lock)
    worlds = []
    for entry in lock.raw["worlds"]:
        world = load_lock(lock.path.parent / entry["lock"])
        if world.sha256 != entry["lock_sha256"]:
            raise WideCompanyProblem(f"{entry['lock']} differs from the one {path.name} pins")
        worlds.append(world)
    return lock, worlds


def check_test_a(path: Path) -> dict[str, Any]:
    lock, worlds = load_test_a(path)
    reports = [check_world(world) for world in worlds]
    ids = {str(c["id"]) for w in worlds for c in lock_cases(w)}
    chosen = lock.raw["cases"]["headline"] + lock.raw["cases"]["guard"]
    missing = [c for c in chosen if c not in ids]
    if missing:
        raise WideCompanyProblem(f"{path.name} names cases no world holds: {', '.join(missing[:3])}")
    return {
        "worlds": [r["seed"] for r in reports],
        "headline_cases": len(lock.raw["cases"]["headline"]),
        "guard_cases": len(lock.raw["cases"]["guard"]),
        "per_world": reports,
    }
