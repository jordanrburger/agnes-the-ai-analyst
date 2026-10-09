#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import queue
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

try:
    from scripts.dev import impacted_tests
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from scripts.dev import impacted_tests

DESCRIPTION = """\
Measure whether the tests would catch a bug: inject small bugs (mutants) into
product code, run only the tests that execute the mutated line, and report the
mutants no test catches. Score = killed / (killed + survived). Advisory.

Modes:
  diff (default)  every product line changed between `git merge-base --base HEAD`
                  and the working tree (committed, uncommitted and untracked).
  area            --paths FILE_OR_DIR ...: every line of those product files.

Product files are *.py under app/ src/ cli/ connectors/ services/, minus any
tests/ directory, test_*.py and conftest.py.

How it works: one pytest run over the candidate tests records, per test, the
target lines it executed (sys.monitoring). Each covered target line gets at most
one mutant (compare_flip, boolop_swap, bool_flip, not_removed, return_none,
arith_swap). Each mutant runs its covering tests in a disposable git worktree
(never the caller's tree). pytest exit 0 = survived, 1 or timeout = killed,
anything else = excluded with the reason. Target lines no candidate test runs
are listed as uncovered and do not count in the score.

Acting on the report: kill each survivor with an assertion that fails on the
mutated line, or argue in the PR that it is equivalent (no input tells the two
lines apart).

Examples:
  python3 scripts/dev/mutation_probe.py
  python3 scripts/dev/mutation_probe.py --base HEAD --json /tmp/mutants.json
  python3 scripts/dev/mutation_probe.py --paths src/foo.py --tests tests/test_foo.py
"""

PRODUCT_ROOTS = ("app", "src", "cli", "connectors", "services")
TARGETS_ENV = "MUTATION_PROBE_TARGETS"
MAP_ENV = "MUTATION_PROBE_MAP"
TRACE_PLUGIN = Path(__file__).resolve().with_name("_mutation_trace.py")
DEFAULT_SEED = 20261009
DEFAULT_MAX_MUTANTS = 60
DEFAULT_TIMEOUT = 300
DEFAULT_MAP_TIMEOUT = 1800
OUTPUT_TAIL_LINES = 15
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
COMPARE_FLIPS: dict[type, tuple[str, str]] = {
    ast.Eq: ("==", "!="),
    ast.NotEq: ("!=", "=="),
    ast.Lt: ("<", ">="),
    ast.GtE: (">=", "<"),
    ast.LtE: ("<=", ">"),
    ast.Gt: (">", "<="),
    ast.In: ("in", "not in"),
    ast.NotIn: ("not in", "in"),
    ast.Is: ("is", "is not"),
    ast.IsNot: ("is not", "is"),
}
BOOLOP_SWAPS: dict[type, tuple[str, str]] = {ast.And: ("and", "or"), ast.Or: ("or", "and")}
ARITH_SWAPS: dict[type, tuple[str, str]] = {ast.Add: ("+", "-"), ast.Sub: ("-", "+")}
EXIT_REASONS = {
    2: "pytest was interrupted or hit a collection error",
    3: "pytest internal error",
    4: "pytest usage error",
    5: "pytest collected no tests",
}


@dataclass
class Mutant:
    file: str
    line: int
    operator: str
    col: int
    original: str
    mutated: str
    covering: list[str] = field(default_factory=list)
    status: str = "pending"
    reason: str = ""
    output_tail: str = ""


def is_product_path(path: str) -> bool:
    parts = Path(path).parts
    return (
        path.endswith(".py")
        and len(parts) > 1
        and parts[0] in PRODUCT_ROOTS
        and "tests" not in parts[:-1]
        and not parts[-1].startswith("test_")
        and parts[-1] != "conftest.py"
    )


def git(repo: Path, *args: str, input_bytes: bytes | None = None) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, input=input_bytes, check=False)
    if result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout.decode(errors="replace")


def merge_base(repo: Path, base: str) -> str:
    if base == "HEAD":
        return "HEAD"
    return git(repo, "merge-base", base, "HEAD").strip()


def untracked_files(repo: Path) -> list[str]:
    return [line for line in git(repo, "ls-files", "--others", "--exclude-standard").splitlines() if line.strip()]


def diff_targets(repo: Path, base: str) -> dict[str, set[int]]:
    targets: dict[str, set[int]] = {}
    current: str | None = None
    for line in git(repo, "diff", "--no-renames", "-U0", merge_base(repo, base)).splitlines():
        if line.startswith("+++ "):
            name = line[4:].strip()
            current = name[2:] if name.startswith("b/") else None
            if current is not None and not is_product_path(current):
                current = None
            continue
        match = HUNK.match(line)
        if match and current is not None:
            start = int(match.group(1))
            count = int(match.group(2)) if match.group(2) is not None else 1
            if count:
                targets.setdefault(current, set()).update(range(start, start + count))
    for path in untracked_files(repo):
        if is_product_path(path) and (repo / path).is_file():
            targets[path] = all_lines(repo / path)
    return {path: lines for path, lines in targets.items() if lines and (repo / path).is_file()}


def all_lines(path: Path) -> set[int]:
    return set(range(1, len(path.read_bytes().splitlines()) + 1))


def area_targets(repo: Path, paths: list[str]) -> tuple[dict[str, set[int]], list[str]]:
    targets: dict[str, set[int]] = {}
    skipped: list[str] = []
    for raw in paths:
        resolved = Path(raw).resolve()
        files = sorted(resolved.rglob("*.py")) if resolved.is_dir() else [resolved]
        for file in files:
            try:
                rel = file.relative_to(repo).as_posix()
            except ValueError:
                skipped.append(str(file))
                continue
            if file.is_file() and is_product_path(rel):
                targets[rel] = all_lines(file)
            elif not resolved.is_dir():
                skipped.append(rel)
    return targets, skipped


def grep_naming_tests(repo: Path, rel: str) -> set[str]:
    tokens = [rel, rel[: -len(".py")].replace("/", ".")]
    found: set[str] = set()
    for token in tokens:
        args = ["grep", "--files-with-matches", "--untracked", "--fixed-strings", "-e", token, "--", "tests/"]
        args.extend(str(p.relative_to(repo)) + "/" for p in sorted(repo.glob("connectors/*/tests")) if p.is_dir())
        result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
        if result.returncode not in (0, 1):
            raise RuntimeError(f"git grep failed: {result.stderr.strip()}")
        found.update(line for line in result.stdout.splitlines() if impacted_tests.is_test_path(line))
    return found


def candidate_tests(
    repo: Path, targets: list[str], changed_tests: list[str], area: bool
) -> tuple[list[str], str, bool]:
    selected, reason = impacted_tests.select_for_paths(repo, sorted(set(targets) | set(changed_tests)))
    refused = selected is impacted_tests.TOO_BROAD
    found = set(selected) | set(changed_tests)
    if area:
        for rel in targets:
            found |= grep_naming_tests(repo, rel)
    if found:
        return sorted(found), f"{len(found)} candidate test files", refused
    return [], reason, refused


def executable_lines(source: str) -> set[int]:
    lines: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for stmt in ast.walk(node):
            if (
                isinstance(stmt, ast.stmt)
                and stmt is not node
                and not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                and not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant))
            ):
                lines.add(stmt.lineno)
    return lines


def _single_line(node: ast.AST, lineno: int) -> bool:
    return getattr(node, "lineno", None) == lineno and getattr(node, "end_lineno", None) == lineno


def _replace_between(raw: bytes, start: int | None, end: int | None, old: str, new: str) -> bytes | None:
    if start is None or end is None:
        return None
    segment = raw[start:end].decode(errors="replace")
    pattern = re.compile(r"^([\s()]*)" + r"\s+".join(map(re.escape, old.split())) + r"([\s()]*)$")
    match = pattern.match(segment)
    if match is None:
        return None
    return raw[:start] + (match.group(1) + new + match.group(2)).encode() + raw[end:]


def _mutations(node: ast.AST, raw: bytes) -> list[tuple[str, int, bytes]]:
    found: list[tuple[str, int, bytes]] = []
    if isinstance(node, ast.Compare) and type(node.ops[0]) in COMPARE_FLIPS:
        old, new = COMPARE_FLIPS[type(node.ops[0])]
        mutated = _replace_between(raw, node.left.end_col_offset, node.comparators[0].col_offset, old, new)
        if mutated is not None:
            found.append(("compare_flip", node.col_offset, mutated))
    elif isinstance(node, ast.BoolOp) and type(node.op) in BOOLOP_SWAPS:
        old, new = BOOLOP_SWAPS[type(node.op)]
        mutated = _replace_between(raw, node.values[0].end_col_offset, node.values[1].col_offset, old, new)
        if mutated is not None:
            found.append(("boolop_swap", node.col_offset, mutated))
    elif isinstance(node, ast.BinOp) and type(node.op) in ARITH_SWAPS:
        old, new = ARITH_SWAPS[type(node.op)]
        mutated = _replace_between(raw, node.left.end_col_offset, node.right.col_offset, old, new)
        if mutated is not None:
            found.append(("arith_swap", node.col_offset, mutated))
    elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
        replacement = str(not node.value).encode()
        found.append(("bool_flip", node.col_offset, raw[: node.col_offset] + replacement + raw[node.end_col_offset :]))
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        found.append(("not_removed", node.col_offset, raw[: node.col_offset] + raw[node.operand.col_offset :]))
    elif (
        isinstance(node, ast.Return)
        and node.value is not None
        and not (isinstance(node.value, ast.Constant) and node.value.value is None)
    ):
        found.append(
            ("return_none", node.col_offset, raw[: node.value.col_offset] + b"None" + raw[node.value.end_col_offset :])
        )
    return found


def mutants_for_line(source: str, lineno: int, tree: ast.AST | None = None) -> list[tuple[str, int, str, str]]:
    raw_lines = source.encode().splitlines()
    if not 1 <= lineno <= len(raw_lines):
        return []
    raw = raw_lines[lineno - 1]
    tree = tree if tree is not None else ast.parse(source)
    found: list[tuple[str, int, str, str]] = []
    for node in ast.walk(tree):
        if not _single_line(node, lineno):
            continue
        for operator, col, mutated in _mutations(node, raw):
            if mutated != raw:
                found.append((operator, col, raw.decode(), mutated.decode()))
    return sorted(found, key=lambda item: (item[1], item[0]))


def generate_mutants(
    repo: Path,
    covered: dict[str, dict[int, list[str]]],
    targets: dict[str, set[int]],
    seed: int,
    max_mutants: int,
) -> tuple[list[Mutant], int]:
    pool: list[Mutant] = []
    for rel in sorted(covered):
        source = (repo / rel).read_text(encoding="utf-8")
        tree = ast.parse(source)
        for line in sorted(set(covered[rel]) & targets[rel]):
            options = mutants_for_line(source, line, tree)
            if not options:
                continue
            operator, col, original, mutated = random.Random(f"{seed}:{rel}:{line}").choice(options)
            pool.append(Mutant(rel, line, operator, col, original, mutated, covered[rel][line]))
    if len(pool) <= max_mutants:
        return pool, len(pool)
    sampled = random.Random(seed).sample(range(len(pool)), max_mutants)
    return [pool[index] for index in sorted(sampled)], len(pool)


def python_for(repo: Path) -> str:
    venv_python = repo / ".venv" / "bin" / "python"
    return str(venv_python) if venv_python.exists() else sys.executable


def create_worktree(repo: Path, parent: Path, index: int, patch: bytes, untracked: list[str]) -> Path:
    tree = parent / f"worker-{index}"
    git(repo, "worktree", "add", "--detach", "--quiet", str(tree), "HEAD")
    try:
        populate_worktree(repo, tree, patch, untracked)
    except (RuntimeError, OSError):
        remove_worktree(repo, tree)
        subprocess.run(["git", "-C", str(repo), "worktree", "prune"], capture_output=True, check=False)
        raise
    return tree


def populate_worktree(repo: Path, tree: Path, patch: bytes, untracked: list[str]) -> None:
    if patch.strip():
        git(tree, "apply", "--binary", "--whitespace=nowarn", input_bytes=patch)
    for rel in untracked:
        source = repo / rel
        if not source.exists() and not source.is_symlink():
            continue
        destination = tree / rel
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination, follow_symlinks=False)
    venv = repo / ".venv"
    if venv.exists() and not (tree / ".venv").exists():
        (tree / ".venv").symlink_to(venv.resolve(), target_is_directory=True)


def remove_worktree(repo: Path, tree: Path) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "worktree", "remove", "--force", str(tree)], capture_output=True, check=False
    )
    shutil.rmtree(tree, ignore_errors=True)


def run_pytest(python: str, cwd: Path, args: list[str], timeout: float, env: dict[str, str]) -> tuple[int | None, str]:
    process = subprocess.Popen(
        [python, "-m", "pytest", *args],
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        output, _ = process.communicate()
        return None, output.decode(errors="replace")
    return process.returncode, output.decode(errors="replace")


def tail(text: str) -> str:
    return "\n".join(text.strip().splitlines()[-OUTPUT_TAIL_LINES:])


def base_env(plugin_dir: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key not in (TARGETS_ENV, MAP_ENV)}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(plugin_dir), env.get("PYTHONPATH", "")]))
    return env


@dataclass
class LineMap:
    tests: dict[str, dict[str, list[int]]] = field(default_factory=dict)
    failed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


@dataclass
class Totals:
    mutants: int
    mutable_lines: int
    killed: int
    survived: int
    excluded: int
    timeouts: int


@dataclass
class FileScore:
    killed: int
    survived: int
    score: float | None


@dataclass
class Report:
    mode: str
    base: str | None
    targets: dict[str, int]
    candidate_tests: list[str]
    candidate_reason: str
    totals: Totals
    score: float | None
    per_file: dict[str, FileScore]
    survivors: list[Mutant]
    excluded: list[Mutant]
    mutants: list[Mutant]
    uncovered_lines: dict[str, list[int]]
    failing_baseline_tests: list[str]
    skipped_baseline_tests: list[str]


def build_line_map(
    python: str,
    tree: Path,
    tests: list[str],
    targets: list[str],
    work: Path,
    timeout: float,
) -> LineMap:
    map_path = work / "line_map.json"
    env = base_env(work / "plugin")
    env[TARGETS_ENV] = json.dumps({str(tree / rel): rel for rel in targets})
    env[MAP_ENV] = str(map_path)
    args = [
        *tests,
        "-q",
        "-p",
        "no:cacheprovider",
        "-p",
        "_mutation_trace",
        "-n",
        "0",
        "--basetemp",
        str(work / "basetemp-map"),
    ]
    code, output = run_pytest(python, tree, args, timeout, env)
    if code is None:
        raise RuntimeError(f"the line-map pytest run exceeded {timeout:g}s")
    if code not in (0, 1) or not map_path.exists():
        raise RuntimeError(f"the line-map pytest run exited {code}:\n{tail(output)}")
    data = json.loads(map_path.read_text(encoding="utf-8"))
    return LineMap(tests=data["tests"], failed=data["failed"], skipped=data["skipped"])


def invert_line_map(line_map: LineMap) -> dict[str, dict[int, list[str]]]:
    covered: dict[str, dict[int, list[str]]] = {}
    for nodeid, files in line_map.tests.items():
        for rel, lines in files.items():
            for line in lines:
                covered.setdefault(rel, {}).setdefault(line, []).append(nodeid)
    return {rel: {line: sorted(ids) for line, ids in lines.items()} for rel, lines in covered.items()}


def write_line(path: Path, line: int, text: str) -> bytes:
    original = path.read_bytes()
    lines = original.splitlines(keepends=True)
    current = lines[line - 1]
    ending = current[len(current.rstrip(b"\r\n")) :]
    lines[line - 1] = text.encode() + ending
    path.write_bytes(b"".join(lines))
    drop_bytecode(path)
    return original


def drop_bytecode(path: Path) -> None:
    Path(importlib.util.cache_from_source(str(path))).unlink(missing_ok=True)


def run_mutant(mutant: Mutant, python: str, tree: Path, basetemp: Path, timeout: float, env: dict[str, str]) -> None:
    target = tree / mutant.file
    original = write_line(target, mutant.line, mutant.mutated)
    try:
        args = [*mutant.covering, "-x", "-q", "-p", "no:cacheprovider", "-n", "0", "--basetemp", str(basetemp)]
        code, output = run_pytest(python, tree, args, timeout, env)
    finally:
        target.write_bytes(original)
        drop_bytecode(target)
    if code is None:
        mutant.status, mutant.reason = "killed", "timeout"
    elif code == 0:
        mutant.status = "survived"
    elif code == 1:
        mutant.status = "killed"
    else:
        mutant.status = "excluded"
        mutant.reason = f"exit {code}: {EXIT_REASONS.get(code, 'unexpected pytest exit status')}"
        mutant.output_tail = tail(output)


def run_mutants(mutants: list[Mutant], python: str, trees: list[Path], work: Path, timeout: float) -> None:
    pending: queue.Queue[Mutant] = queue.Queue()
    for mutant in mutants:
        pending.put(mutant)
    env = base_env(work / "plugin")
    lock = threading.Lock()
    done = [0]

    def worker(index: int, tree: Path) -> None:
        while True:
            try:
                mutant = pending.get_nowait()
            except queue.Empty:
                return
            run_mutant(mutant, python, tree, work / f"basetemp-{index}", timeout, env)
            with lock:
                done[0] += 1
                label = f"{mutant.status} ({mutant.reason})" if mutant.reason else mutant.status
                print(
                    f"mutation_probe: [{done[0]}/{len(mutants)}] {label} {mutant.file}:{mutant.line} {mutant.operator}",
                    file=sys.stderr,
                    flush=True,
                )

    threads = [threading.Thread(target=worker, args=(index, tree)) for index, tree in enumerate(trees)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def score(killed: int, survived: int) -> float | None:
    return killed / (killed + survived) if killed + survived else None


def build_report(
    mode: str,
    base: str | None,
    targets: dict[str, set[int]],
    tests: list[str],
    reason: str,
    mutants: list[Mutant],
    pool_size: int,
    uncovered: dict[str, list[int]],
    line_map: LineMap,
) -> Report:
    counts = {status: sum(1 for m in mutants if m.status == status) for status in ("killed", "survived", "excluded")}
    per_file: dict[str, FileScore] = {}
    for rel in sorted({m.file for m in mutants}):
        killed = sum(1 for m in mutants if m.file == rel and m.status == "killed")
        survived = sum(1 for m in mutants if m.file == rel and m.status == "survived")
        per_file[rel] = FileScore(killed, survived, score(killed, survived))
    return Report(
        mode=mode,
        base=base,
        targets={rel: len(lines) for rel, lines in sorted(targets.items())},
        candidate_tests=tests,
        candidate_reason=reason,
        totals=Totals(
            mutants=len(mutants),
            mutable_lines=pool_size,
            killed=counts["killed"],
            survived=counts["survived"],
            excluded=counts["excluded"],
            timeouts=sum(1 for m in mutants if m.reason == "timeout"),
        ),
        score=score(counts["killed"], counts["survived"]),
        per_file=per_file,
        survivors=[m for m in mutants if m.status == "survived"],
        excluded=[m for m in mutants if m.status == "excluded"],
        mutants=list(mutants),
        uncovered_lines=uncovered,
        failing_baseline_tests=line_map.failed,
        skipped_baseline_tests=line_map.skipped,
    )


def compress(lines: list[int]) -> str:
    spans: list[str] = []
    start = previous = None
    for line in lines:
        if previous is not None and line == previous + 1:
            previous = line
            continue
        if start is not None:
            spans.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = line
    if start is not None:
        spans.append(str(start) if start == previous else f"{start}-{previous}")
    return ", ".join(spans)


def render_summary(report: Report) -> str:
    totals = report.totals
    value = report.score
    shown = "n/a" if value is None else f"{value:.0%} ({totals.killed}/{totals.killed + totals.survived})"
    lines = [
        (
            f"mutation_probe: {totals.mutants} mutants on {totals.mutable_lines} mutable covered lines — "
            f"{totals.killed} killed, {totals.survived} survived, {totals.excluded} excluded — score {shown}"
        )
    ]
    if report.survivors:
        lines.append("Survivors (kill each with an assertion, or argue it is equivalent):")
        for mutant in report.survivors:
            lines.append(f"  {mutant.file}:{mutant.line} {mutant.operator} ({len(mutant.covering)} covering tests)")
            lines.append(f"    - {mutant.original.strip()}")
            lines.append(f"    + {mutant.mutated.strip()}")
    if report.per_file:
        lines.append("Per file:")
        for rel, stats in report.per_file.items():
            file_score = "n/a" if stats.score is None else f"{stats.score:.0%}"
            lines.append(f"  {rel}: {file_score} ({stats.killed} killed, {stats.survived} survived)")
    if report.excluded:
        lines.append("Excluded:")
        for mutant in report.excluded:
            lines.append(f"  {mutant.file}:{mutant.line} {mutant.operator}: {mutant.reason}")
    if report.uncovered_lines:
        lines.append("Uncovered target lines (no candidate test runs them; not scored):")
        for rel, uncovered in report.uncovered_lines.items():
            lines.append(f"  {rel}: {compress(uncovered)}")
    if report.failing_baseline_tests:
        lines.append(f"Failing before mutation, left out of the map: {len(report.failing_baseline_tests)} tests")
    return "\n".join(lines)


def escape_data(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def escape_property(value: str) -> str:
    return escape_data(value).replace(":", "%3A").replace(",", "%2C")


def annotation(mutant: Mutant) -> str:
    message = (
        f"{mutant.operator}: {mutant.original.strip()} -> {mutant.mutated.strip()} "
        f"({len(mutant.covering)} covering tests). "
        "Kill it with an assertion or argue it is equivalent in the PR description."
    )
    return (
        f"::warning file={escape_property(mutant.file)},line={mutant.line},"
        f"title={escape_property('Surviving mutant')}::{escape_data(message)}"
    )


def markdown_code(text: str) -> str:
    return "`" + text.strip().replace("`", "'").replace("|", "\\|") + "`"


def render_markdown(report: Report) -> str:
    totals = report.totals
    shown = "n/a" if report.score is None else f"{report.score:.0%}"
    uncovered = sum(len(lines) for lines in report.uncovered_lines.values())
    lines = [
        "## Mutation probe",
        "",
        (
            f"Score **{shown}**: {totals.killed} killed, {totals.survived} survived, {totals.excluded} excluded "
            f"({totals.mutants} mutants on {totals.mutable_lines} mutable covered lines)."
        ),
        "",
        f"Uncovered changed lines: {uncovered}.",
    ]
    if report.survivors:
        lines += [
            "",
            "| File | Line | Operator | Original | Mutated | Covering tests |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
        lines += [
            f"| {markdown_code(m.file)} | {m.line} | {m.operator} | {markdown_code(m.original)} "
            f"| {markdown_code(m.mutated)} | {len(m.covering)} |"
            for m in report.survivors
        ]
    return "\n".join(lines) + "\n"


def write_outputs(report: Report, json_path: str | None, github: bool) -> None:
    if json_path:
        Path(json_path).write_text(json.dumps(asdict(report), indent=2) + "\n", encoding="utf-8")
    print(render_summary(report))
    if not github:
        return
    for mutant in report.survivors:
        print(annotation(mutant))
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(render_markdown(report))


def normalize_test_arg(repo: Path, raw: str) -> str:
    path, sep, node = raw.partition("::")
    return Path(path).resolve().relative_to(repo).as_posix() + sep + node


def default_workers() -> int:
    return min(4, max(1, (os.cpu_count() or 1) // 2))


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="mutation_probe.py", description=DESCRIPTION, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--base", default="origin/main", help="Diff mode base ref (default: origin/main).")
    parser.add_argument("--paths", nargs="+", metavar="PATH", help="Area mode: product files or directories to mutate.")
    parser.add_argument(
        "--tests",
        nargs="+",
        metavar="PATH",
        help="Candidate test files or directories (default: scripts/dev/impacted_tests.py's selection "
        "for the targets, plus in area mode every test file naming a target module).",
    )
    parser.add_argument("--max-mutants", type=int, default=DEFAULT_MAX_MUTANTS, help="Sample at most N mutants.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Seed for mutant choice and sampling.")
    parser.add_argument("--workers", type=int, default=default_workers(), help="Parallel worktrees.")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="Seconds per mutant run.")
    parser.add_argument(
        "--map-timeout", type=float, default=DEFAULT_MAP_TIMEOUT, help="Seconds for the one line-map pytest run."
    )
    parser.add_argument("--json", metavar="PATH", help="Write the full report as JSON to PATH.")
    parser.add_argument("--repo", default=".", help="Any directory inside the repository (default: current).")
    parser.add_argument(
        "--github",
        action="store_true",
        help="Also print a GitHub warning annotation per survivor and append a report to $GITHUB_STEP_SUMMARY.",
    )
    args = parser.parse_args(argv)
    if args.max_mutants < 1 or args.workers < 1:
        parser.error("--max-mutants and --workers must be at least 1")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        repo = Path(git(Path(args.repo).resolve(), "rev-parse", "--show-toplevel").strip()).resolve()
        return probe(repo, args)
    except RuntimeError as exc:
        print(f"mutation_probe: {exc}", file=sys.stderr)
        return 2


def probe(repo: Path, args: argparse.Namespace) -> int:
    mode = "area" if args.paths else "diff"
    changed_tests: list[str] = []
    if args.paths:
        targets, skipped = area_targets(repo, args.paths)
        for path in skipped:
            print(f"mutation_probe: skipping {path}: not a product Python file", file=sys.stderr)
    else:
        targets = diff_targets(repo, args.base)
        changed_tests = [
            path
            for path in impacted_tests.changed_paths(repo, args.base)
            if impacted_tests.is_test_path(path) and (repo / path).is_file()
        ]
    empty_map = LineMap()
    if not targets:
        print("mutation_probe: no product Python lines to target", file=sys.stderr)
        write_outputs(build_report(mode, args.base, {}, [], "no targets", [], 0, {}, empty_map), args.json, args.github)
        return 0

    refused = False
    if args.tests:
        tests = [normalize_test_arg(repo, path) for path in args.tests]
        reason = "given with --tests"
    else:
        tests, reason, refused = candidate_tests(repo, sorted(targets), changed_tests, mode == "area")
    if refused:
        print(
            f"mutation_probe: the impacted selector refused: {reason}; pass --tests <files> to measure this diff",
            file=sys.stderr,
        )
    if not tests and refused:
        write_outputs(build_report(mode, args.base, targets, [], reason, [], 0, {}, empty_map), args.json, args.github)
        return 2
    if not tests:
        print(f"mutation_probe: no candidate tests found ({reason})", file=sys.stderr)
        write_outputs(build_report(mode, args.base, targets, [], reason, [], 0, {}, empty_map), args.json, args.github)
        return 0

    python = python_for(repo)
    patch = git(repo, "diff", "HEAD", "--binary").encode()
    untracked = untracked_files(repo)
    work = Path(tempfile.mkdtemp(prefix="mutation-probe-")).resolve()
    (work / "plugin").mkdir()
    shutil.copy2(TRACE_PLUGIN, work / "plugin" / TRACE_PLUGIN.name)
    trees: list[Path] = []
    try:
        print(f"mutation_probe: mapping lines to tests over {len(tests)} test paths", file=sys.stderr, flush=True)
        trees.append(create_worktree(repo, work, 0, patch, untracked))
        line_map = build_line_map(python, trees[0], tests, sorted(targets), work, args.map_timeout)
        covered = invert_line_map(line_map)
        uncovered: dict[str, list[int]] = {}
        for rel, lines in sorted(targets.items()):
            missing = sorted(
                (executable_lines((repo / rel).read_text(encoding="utf-8")) & lines) - set(covered.get(rel, {}))
            )
            if missing:
                uncovered[rel] = missing
        mutants, pool_size = generate_mutants(repo, covered, targets, args.seed, args.max_mutants)
        for index in range(1, min(args.workers, len(mutants))):
            trees.append(create_worktree(repo, work, index, patch, untracked))
        run_mutants(mutants, python, trees, work, args.timeout)
    finally:
        for tree in trees:
            remove_worktree(repo, tree)
        subprocess.run(["git", "-C", str(repo), "worktree", "prune"], capture_output=True, check=False)
        shutil.rmtree(work, ignore_errors=True)
    write_outputs(
        build_report(mode, args.base, targets, tests, reason, mutants, pool_size, uncovered, line_map),
        args.json,
        args.github,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
