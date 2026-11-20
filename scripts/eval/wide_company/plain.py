from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from scripts.eval.checks import (
    CHECKPOINT_FILE,
    ERROR_ASK_FAILED,
    ERROR_SPEND_LIMIT,
    ERROR_TIME_LIMIT,
    Answer,
    Checkpoint,
    CheckRefused,
    _canonical,
    _now,
)
from scripts.eval.corpus_gen import load_company
from scripts.eval.lock import Lock, load_lock, verify_lock
from scripts.eval.spend import round_lock
from scripts.eval.wide_company.cases import readable_by
from scripts.eval.wide_company.layer import (
    has_layer,
    layer_tables,
    lock_cases,
    memory_markdown,
    table_csv,
    visible_rows,
)
from scripts.eval.wide_company.sql_tool import SERVER_NAME
from src.tool_call_capture import ToolCall

PLAIN_ARM = "plain"
DEFAULT_SETTINGS = Path("tests/fixtures/eval/test_a/plain_arm.yaml")
PREPARED_SETTINGS = Path("tests/fixtures/eval/test_a/plain_arm_prepared.yaml")
DEFAULT_ESTIMATE_USD = 3.12
TIERS = ("narrow", "medium", "wide", "layer")
WORKSPACE_MANIFEST = ".workspace.json"
SPEND_LIMIT_SUBTYPES = ("error_max_budget_usd",)
DEFAULT_WORKSPACE_ROOT = Path(tempfile.gettempdir()) / "agnes-test-a-workspaces"
PREFLIGHT_KEY = "sk-ant-preflight-not-a-key"
SQL_TOOL_SCRIPT = Path(__file__).with_name("sql_tool.py")
DATABASE_FILE = "data/data.duckdb"
READ_GUARD = json.dumps({"permissions": {"blockReadsOutsideWorkingDirectories": True}})
SPEND_MARGIN = 1.25


@dataclass(frozen=True)
class PlainSettings:
    version: str
    model: str
    permission_mode: str
    tools: tuple[str, ...]
    system_note: str
    sha256: str
    sql_tool: str | None = None

    @classmethod
    def load(cls, path: Path) -> PlainSettings:
        raw_text = path.read_bytes()
        raw = yaml.safe_load(raw_text.decode("utf-8"))
        return cls(
            version=str(raw["version"]),
            model=str(raw["model"]),
            permission_mode=str(raw["permission_mode"]),
            tools=tuple(str(t) for t in raw["tools"]),
            system_note=str(raw["system_note"]).strip(),
            sha256=hashlib.sha256(raw_text).hexdigest(),
            sql_tool=str(raw["sql_tool"]) if raw.get("sql_tool") else None,
        )

    def offered(self, workspace: Path) -> tuple[str, ...]:
        if self.sql_tool and (workspace / DATABASE_FILE).exists():
            return (*self.tools, self.sql_tool)
        return self.tools


@dataclass(frozen=True)
class PlainCall:
    question: str
    workspace: Path
    settings: PlainSettings
    budget_usd: float
    time_limit_s: float
    config_dir: Path | None = None


def asker_config(config_dir: Path, workspace: Path) -> Path:
    return config_dir / workspace.name


@dataclass(frozen=True)
class PlainResult:
    answer: str
    cost_usd: float | None
    tool_calls: tuple[ToolCall, ...] = ()
    session_id: str | None = None
    error: str | None = None
    error_kind: str | None = None
    turns: int | None = None


Runner = Callable[[PlainCall], PlainResult]


@dataclass(frozen=True)
class PlainRequest:
    lock: Path
    tiers: tuple[str, ...]
    max_usd: float
    answer_budget_usd: float
    out: Path
    settings_file: Path = DEFAULT_SETTINGS
    runs: int = 1
    per_tier: int | None = None
    sample_seed: int = 0
    case_ids: tuple[str, ...] = ()
    api_key_env: str = "ANTHROPIC_API_KEY"
    claude_bin: str = "claude"
    workspace_root: Path = DEFAULT_WORKSPACE_ROOT
    estimate_per_answer_usd: float = DEFAULT_ESTIMATE_USD
    plan_only: bool = False
    command: str = ""
    facts: Path | None = None


class PlainStopped(RuntimeError):
    pass


@dataclass
class _Spend:
    max_usd: float
    spent: float = 0.0
    charged: list[float] = field(default_factory=list)

    def room_for(self, reserve: float) -> bool:
        return self.spent + reserve <= self.max_usd + 1e-9

    def add(self, usd: float) -> None:
        self.spent += usd
        self.charged.append(usd)


def choose_cases(
    rows: Sequence[Mapping[str, Any]],
    tiers: Sequence[str],
    *,
    per_tier: int | None = None,
    seed: int = 0,
    case_ids: Sequence[str] = (),
) -> list[Mapping[str, Any]]:
    unknown = sorted(set(tiers) - set(TIERS))
    if unknown or not tiers:
        raise CheckRefused(f"tiers must be some of {', '.join(TIERS)}, got {', '.join(tiers) or 'none'}")
    if case_ids:
        by_id = {str(r["id"]): r for r in rows}
        missing = [c for c in case_ids if c not in by_id]
        if missing:
            raise CheckRefused(f"these cases aren't in the lock: {', '.join(missing)}")
        return [by_id[c] for c in case_ids]
    chosen: list[Mapping[str, Any]] = []
    for tier in TIERS:
        if tier not in tiers:
            continue
        pool = sorted((r for r in rows if r["tier"] == tier), key=lambda r: str(r["id"]))
        if per_tier is not None:
            pool = sorted(
                random.Random(f"{seed}:{tier}").sample(pool, min(per_tier, len(pool))), key=lambda r: str(r["id"])
            )
        chosen += pool
    return chosen


def visible_documents(lock: Lock, asker: str) -> list[Path]:
    users = {u["email"]: u for u in load_company()["users"]}
    if asker not in users:
        raise CheckRefused(f"{asker} isn't a user of the company")
    readable = readable_by(users[asker])
    root = lock.path.parent
    rows = [json.loads(line) for line in lock.file("document_index").read_text(encoding="utf-8").splitlines() if line]
    return sorted(root / str(r["path"]) for r in rows if str(r["audience"]) in readable)


def workspace_key(asker: str) -> str:
    users = {u["email"]: u for u in load_company()["users"]}
    groups = sorted(readable_by(users[asker]))
    return "-".join(g.lower() for g in groups)


def _layer_digest(lock: Lock) -> str:
    if not has_layer(lock):
        return ""
    return _canonical([lock.raw["files"][name]["sha256"] for name in ("layer_tables", "metrics", "memory")])


def _write_layer(lock: Lock, readable: frozenset[str], workspace: Path) -> int:
    from src.duckdb_conn import _open_duckdb

    data = workspace / "data"
    data.mkdir()
    rows = 0
    for name, table in layer_tables(lock).items():
        columns = list(table[0]) if table else []
        visible = visible_rows(table, readable)
        rows += len(visible)
        (data / f"{name}.csv").write_text(table_csv(visible, columns), encoding="utf-8")
    conn = _open_duckdb(str(workspace / DATABASE_FILE))
    try:
        for path in sorted(data.glob("*.csv")):
            conn.execute(f"CREATE TABLE {path.stem} AS SELECT * FROM read_csv_auto(?, header = true)", [str(path)])
    finally:
        conn.close()
    shutil.copyfile(lock.file("metrics"), workspace / "metrics.yaml")
    items = yaml.safe_load(lock.file("memory").read_text(encoding="utf-8"))
    (workspace / "memory.md").write_text(memory_markdown(items), encoding="utf-8")
    return rows


def _write_facts(facts: Path, readable: frozenset[str], workspace: Path) -> int:
    from scripts.eval.wide_company.facts_export import EXPORT_FILE, visible_facts
    from src.duckdb_conn import _open_duckdb

    tables = visible_facts(facts / EXPORT_FILE, readable)
    conn = _open_duckdb(str(workspace / DATABASE_FILE))
    try:
        for name, (columns, rows) in tables.items():
            conn.execute(f"CREATE TABLE {name} ({', '.join(f'{c} VARCHAR' for c in columns)})")
            if rows:
                marks = ", ".join("?" for _ in columns)
                conn.executemany(
                    f"INSERT INTO {name} VALUES ({marks})", [[None if v is None else str(v) for v in r] for r in rows]
                )
    finally:
        conn.close()
    return sum(len(rows) for _, rows in tables.values())


def _facts_sha(facts: Path | None, lock: Lock) -> str | None:
    if facts is None:
        return None
    from scripts.eval.wide_company.facts_export import load_manifest

    return str(load_manifest(facts, lock)["content_sha256"])


def build_workspace(lock: Lock, asker: str, root: Path, facts: Path | None = None) -> Path:
    documents = visible_documents(lock, asker)
    facts_sha = _facts_sha(facts, lock)
    digest = hashlib.sha256(
        _canonical(
            [
                [[p.name, hashlib.sha256(p.read_bytes()).hexdigest()] for p in documents],
                _layer_digest(lock),
                *([facts_sha] if facts_sha else []),
            ]
        ).encode()
    ).hexdigest()
    workspace = root / workspace_key(asker)
    manifest = workspace / WORKSPACE_MANIFEST
    if manifest.exists() and json.loads(manifest.read_text(encoding="utf-8")).get("sha256") == digest:
        return workspace
    if workspace.exists():
        shutil.rmtree(workspace)
    target = workspace / "documents"
    target.mkdir(parents=True)
    for path in documents:
        shutil.copyfile(path, target / path.name)
    rows = None
    users = {u["email"]: u for u in load_company()["users"]}
    if has_layer(lock):
        rows = _write_layer(lock, readable_by(users[asker]), workspace)
    if facts is not None:
        if not has_layer(lock):
            raise CheckRefused("--facts needs a lock with a data layer, whose database the facts tables join")
        rows = (rows or 0) + _write_facts(facts, readable_by(users[asker]), workspace)
    manifest.write_text(
        json.dumps({"sha256": digest, "documents": len(documents), "rows": rows}) + "\n", encoding="utf-8"
    )
    return workspace


def parse_stream(lines: Iterable[str]) -> PlainResult:
    calls: list[ToolCall] = []
    session_id: str | None = None
    final: Mapping[str, Any] | None = None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        session_id = event.get("session_id") or session_id
        if event.get("type") == "assistant":
            for block in (event.get("message") or {}).get("content") or ():
                if isinstance(block, Mapping) and block.get("type") == "tool_use":
                    arguments = block.get("input")
                    calls.append(
                        ToolCall(
                            name=str(block.get("name") or ""),
                            ordinal=len(calls),
                            arguments=dict(arguments) if isinstance(arguments, Mapping) else None,
                        )
                    )
        elif event.get("type") == "result":
            final = event
    if final is None:
        return PlainResult(
            answer="",
            cost_usd=None,
            tool_calls=tuple(calls),
            session_id=session_id,
            error="the run ended without a result",
            error_kind=ERROR_ASK_FAILED,
        )
    cost = final.get("total_cost_usd")
    subtype = str(final.get("subtype") or "")
    text = str(final.get("result") or "")
    error = error_kind = None
    if subtype in SPEND_LIMIT_SUBTYPES:
        error, error_kind = "stopped by its spend limit", ERROR_SPEND_LIMIT
    elif final.get("is_error") or subtype != "success":
        error, error_kind = f"the run failed ({subtype or 'error'}): {text[:200]}", ERROR_ASK_FAILED
    return PlainResult(
        answer=text if error is None else "",
        cost_usd=float(cost) if cost is not None else None,
        tool_calls=tuple(calls),
        session_id=session_id,
        error=error,
        error_kind=error_kind,
        turns=int(final["num_turns"]) if final.get("num_turns") is not None else None,
    )


def mcp_config(workspace: Path) -> str | None:
    database = workspace / DATABASE_FILE
    if not database.exists():
        return None
    server = {"command": sys.executable, "args": ["-I", str(SQL_TOOL_SCRIPT), str(database.resolve())]}
    return json.dumps({"mcpServers": {SERVER_NAME: server}})


def claude_command(call: PlainCall, claude_bin: str) -> list[str]:
    settings = call.settings
    offered = ",".join(settings.offered(call.workspace))
    servers = mcp_config(call.workspace)
    return [
        claude_bin,
        "-p",
        call.question,
        "--model",
        settings.model,
        "--max-budget-usd",
        f"{call.budget_usd:g}",
        "--output-format",
        "stream-json",
        "--verbose",
        "--permission-mode",
        settings.permission_mode,
        "--tools",
        ",".join(settings.tools),
        "--allowedTools",
        offered,
        "--setting-sources",
        "",
        "--append-system-prompt",
        settings.system_note,
        "--strict-mcp-config",
        *(["--mcp-config", servers] if servers else []),
        "--no-session-persistence",
        "--settings",
        READ_GUARD,
        *(["--add-dir", str(call.config_dir / "projects")] if call.config_dir is not None else []),
    ]


def _claude_env(config_dir: Path, key: str) -> dict[str, str]:
    (config_dir / "projects").mkdir(parents=True, exist_ok=True)
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(config_dir),
        "CLAUDE_CONFIG_DIR": str(config_dir),
        "ANTHROPIC_API_KEY": key,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }


def offered_tools(lines: Iterable[str]) -> list[str] | None:
    for line in lines:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "system" and event.get("subtype") == "init":
            return sorted(str(t) for t in event.get("tools") or ())
    return None


def preflight(claude_bin: str, settings: PlainSettings, workspace: Path, config_dir: Path) -> list[str]:
    own = asker_config(config_dir, workspace)
    call = PlainCall(
        question="ok", workspace=workspace, settings=settings, budget_usd=0.01, time_limit_s=60, config_dir=own
    )
    try:
        done = subprocess.run(
            claude_command(call, claude_bin),
            cwd=workspace,
            env=_claude_env(own, PREFLIGHT_KEY),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckRefused(f"claude didn't start for the tool check: {exc}") from exc
    tools = offered_tools(done.stdout.splitlines())
    if tools is None:
        raise CheckRefused(f"claude printed no session start for the tool check: {done.stderr[-300:]}")
    wanted = sorted(settings.offered(workspace))
    if tools != wanted:
        raise CheckRefused(f"claude offers the tools {tools}, not {wanted}; fix the settings first")
    return tools


def claude_runner(claude_bin: str, api_key_env: str, config_dir: Path) -> Runner:
    key = os.environ.get(api_key_env)
    if not key:
        raise CheckRefused(f"${api_key_env} isn't set")

    def run(call: PlainCall) -> PlainResult:
        own = asker_config(config_dir, call.workspace)
        call = PlainCall(**{**call.__dict__, "config_dir": own})
        try:
            done = subprocess.run(
                claude_command(call, claude_bin),
                cwd=call.workspace,
                env=_claude_env(own, key),
                capture_output=True,
                text=True,
                timeout=call.time_limit_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            partial = exc.stdout.decode() if isinstance(exc.stdout, bytes) else exc.stdout or ""
            seen = parse_stream(partial.splitlines())
            return PlainResult(
                answer="",
                cost_usd=None,
                tool_calls=seen.tool_calls,
                session_id=seen.session_id,
                error=f"stopped by the {call.time_limit_s:g} s time limit",
                error_kind=ERROR_TIME_LIMIT,
            )
        result = parse_stream(done.stdout.splitlines())
        if result.error and done.returncode and not done.stdout.strip():
            return PlainResult(
                answer="",
                cost_usd=None,
                error=f"claude exited {done.returncode}: {done.stderr[-300:]}",
                error_kind=ERROR_ASK_FAILED,
            )
        return result

    return run


def _cli_version(claude_bin: str) -> str:
    try:
        done = subprocess.run([claude_bin, "--version"], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return "unknown"
    return done.stdout.strip() or "unknown"


def run_plain(
    request: PlainRequest,
    *,
    runner: Runner | None = None,
    log: Callable[[str], None] = lambda line: print(line, file=sys.stderr),
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if request.runs < 1:
        raise CheckRefused("runs must be at least 1")
    if request.answer_budget_usd <= 0:
        raise CheckRefused("--answer-budget-usd must be above zero")
    if request.workspace_root.resolve().is_relative_to(Path.home().resolve()):
        raise CheckRefused(
            f"the workspace root {request.workspace_root} is inside the home folder, where Claude Code finds the "
            "user's own skills; use a folder outside it"
        )
    lock = load_lock(request.lock)
    verify_lock(lock)
    settings = PlainSettings.load(request.settings_file)
    rows = lock_cases(lock)
    cases = choose_cases(
        rows, request.tiers, per_tier=request.per_tier, seed=request.sample_seed, case_ids=request.case_ids
    )
    if not cases:
        raise CheckRefused(f"{lock.path.name} has no case in the tiers {', '.join(request.tiers)}")
    slots = [(case, run) for case in cases for run in range(1, request.runs + 1)]
    time_limit = float(lock.raw.get("answer_time_limit_s") or 900)
    estimate = round(request.estimate_per_answer_usd * len(slots), 2)
    worst = round(request.answer_budget_usd * len(slots), 2)
    log(
        f"plain: command=`{request.command}` arm={PLAIN_ARM} cases={len(cases)} runs={request.runs} answers={len(slots)} "
        f"model={settings.model} settings={settings.version} est=${estimate:.2f} "
        f"per_answer_limit=${request.answer_budget_usd:.2f} all_at_limit=${worst:.2f} cap=${request.max_usd:.2f} "
        f"time_limit={time_limit:g}s"
    )
    log("plain: cases " + ", ".join(str(c["id"]) for c in cases))
    if request.plan_only:
        return {
            "plan_only": True,
            "answers": len(slots),
            "cases": [str(c["id"]) for c in cases],
            "estimate_usd": estimate,
            "all_answers_at_limit_usd": worst,
            "cap_usd": request.max_usd,
        }
    with round_lock(request.out.parent, request.out.name):
        return _run(request, lock, settings, slots, time_limit, runner, log, clock)


def _run(
    request: PlainRequest,
    lock: Lock,
    settings: PlainSettings,
    slots: Sequence[tuple[Mapping[str, Any], int]],
    time_limit: float,
    runner: Runner | None,
    log: Callable[[str], None],
    clock: Callable[[], float],
) -> dict[str, Any]:
    planned = [[str(case["id"]), str(case["question"]), str(case["asker"]), run] for case, run in slots]
    identity = {
        "kind": "plain_answers",
        "arm": PLAIN_ARM,
        "lock": lock.sha256,
        "settings": settings.sha256,
        "slots": hashlib.sha256(_canonical(planned).encode()).hexdigest(),
        "answer_budget_usd": request.answer_budget_usd,
        "time_limit_s": time_limit,
    }
    facts_sha = _facts_sha(request.facts, lock)
    if facts_sha:
        identity["facts"] = facts_sha
    checkpoint = Checkpoint.open(request.out / CHECKPOINT_FILE, identity, (0.0, 0), None)
    spend = _Spend(max_usd=request.max_usd)
    for _, usd in checkpoint.spend:
        spend.add(usd)
    if checkpoint.answers:
        log(
            f"plain: resuming from {checkpoint.path} with {len(checkpoint.answers)} answers kept, ${spend.spent:.2f} spent"
        )
    workspaces = request.workspace_root / (lock.sha256[:16] + (f"-facts-{facts_sha[:12]}" if facts_sha else ""))
    if runner is None:
        log(f"plain: claude {_cli_version(request.claude_bin)}")
        first = build_workspace(lock, str(slots[0][0]["asker"]), workspaces, request.facts)
        tools = preflight(request.claude_bin, settings, first, request.out / "claude-preflight")
        log(f"plain: the tool check, with no key, saw exactly {', '.join(tools)}")
        runner = claude_runner(request.claude_bin, request.api_key_env, request.out / "claude-config")
    stopped = None
    asked = 0
    for case, run in slots:
        key = (PLAIN_ARM, str(case["id"]), run)
        if key in checkpoint.answers:
            continue
        if not spend.room_for(request.answer_budget_usd * SPEND_MARGIN):
            stopped = (
                f"stopped before {case['id']} run {run}: ${spend.spent:.2f} spent, and one more answer may cost "
                f"${request.answer_budget_usd:.2f}, which could pass the ${request.max_usd:.2f} cap"
            )
            break
        workspace = build_workspace(lock, str(case["asker"]), workspaces, request.facts)
        started = clock()
        result = runner(
            PlainCall(
                question=str(case["question"]),
                workspace=workspace,
                settings=settings,
                budget_usd=request.answer_budget_usd,
                time_limit_s=time_limit,
            )
        )
        elapsed = round(clock() - started, 3)
        charged = request.answer_budget_usd if result.cost_usd is None else result.cost_usd
        checkpoint.charge("answer", charged)
        answer = Answer(
            case_id=str(case["id"]),
            arm=PLAIN_ARM,
            run_index=run,
            answer=result.answer,
            tool_calls=result.tool_calls,
            session_id=result.session_id,
            model=settings.model,
            cost_usd=round(charged, 6),
            created_at=_now(),
            error=result.error,
            error_kind=result.error_kind,
            elapsed_s=elapsed,
        )
        checkpoint.record(answer)
        spend.add(charged)
        if spend.spent > request.max_usd:
            stopped = (
                f"stopped after {case['id']} run {run}: ${spend.spent:.2f} spent passed the ${request.max_usd:.2f} cap"
            )
        asked += 1
        log(
            f"plain: {case['id']} run {run}: ${charged:.2f}{' (unknown, charged at the limit)' if result.cost_usd is None else ''} "
            f"{elapsed:.0f}s {len(result.tool_calls)} tool calls {result.error_kind or 'answered'}; total ${spend.spent:.2f}"
        )
        if stopped:
            break
    kept = [a for a in checkpoint.answers.values() if a.arm == PLAIN_ARM]
    report = {
        "checkpoint": str(checkpoint.path),
        "answers": len(kept),
        "asked_now": asked,
        "errors": sum(1 for a in kept if a.error),
        "cost_usd": round(spend.spent, 4),
    }
    if stopped:
        raise PlainStopped(
            f"{stopped}. {len(kept)} answers are kept; rerun the same command with a higher --max-usd to resume."
        )
    return report
