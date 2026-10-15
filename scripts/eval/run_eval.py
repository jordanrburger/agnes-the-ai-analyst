#!/usr/bin/env python3
"""Drive one eval round from a YAML run-config, or ingest an operator-pasted
manual transcript (A1/A2, or A3 as a fallback). Node-graph build-order step
5 -- design spec Sec 16, EQ0 (Sec 15.3).

API-driven arms: A0 (bare Anthropic), A3 (Anthropic + the context pack as a
prompt-cached system turn -- `system_file` / `system` in the run-config is
REQUIRED, A3 without a pack is just A0) and A4 (Agnes). A1/A2 are manual
transcript import only.

Usage:
    .venv/bin/python -m scripts.eval.run_eval sample --base-url https://<instance> \\
        --token-env AGNES_ADMIN_TOKEN --after <freeze date> --exclude prompts.yaml --out <private>/heldout
    .venv/bin/python -m scripts.eval.run_eval draw --pool <private>/heldout/pool.yaml --seed 20261015 \\
        --out <private>/heldout
    .venv/bin/python -m scripts.eval.run_eval lock --spec <private>/lock_draft.yaml --out <private>/protocol.lock
    .venv/bin/python -m scripts.eval.run_eval run --config round.yaml --lock <private>/protocol.lock
    .venv/bin/python -m scripts.eval.run_eval run --config round.yaml --lock protocol.lock --arm A4 --prompt H01
    .venv/bin/python -m scripts.eval.run_eval import-transcript \\
        --round R0 --arm A1 --prompt X1 --run 1 --persona principal \\
        --transcript-file transcript.txt --input-tokens 1200 --output-tokens 340

Every (arm, prompt, run#) triple runs SEQUENTIALLY and exactly
`runs_per_prompt` times (default 3) -- variance is a result, never
deduped/cached (Framework!B30). Every run writes its own record before the
next one starts, so a crash mid-round loses at most the in-flight run.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time
from pathlib import Path

import httpx
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from scripts.eval.arms import (  # noqa: E402
    AgentSurface,
    AgnesArm,
    AnthropicArm,
    ArmExecutor,
    ChatSurface,
    SlackSurface,
    manual_transcript_record,
)
from scripts.eval.config import RunConfig, load_run_config  # noqa: E402
from scripts.eval.heldout import (
    build_pool,
    draw,
    fetch_sessions,
    file_sha256,
    load_exclusions,
    load_heldout_prompts,
    probes,
    read_pool,
    write_forms,
    write_pool,
)
from scripts.eval.lock import Lock, LockMismatch, load_lock, verify_lock, write_lock
from scripts.eval.prompts import API_DRIVEN_ARMS, MANUAL_ARMS, TRANSCRIPT_IMPORT_ARMS, Prompt, load_prompts  # noqa: E402
from scripts.eval.records import RunRecord, TokenCounts, Turn, write_record  # noqa: E402
from scripts.eval.tool_chain import FACT_CHAIN, ChainSpec, chain_completion_rate, grade_chain  # noqa: E402

_SURFACES: dict[str, type[AgentSurface]] = {"chat": ChatSurface, "slack": SlackSurface}
_LOCK_KEYS = ("round", "repo_commit", "arms", "runs_per_question", "answer_model")
_PROBE_STRATUM = "access-probe"
_MODEL_ARMS = ("A0", "A3")


def build_executor(arm: str, arm_config: dict) -> ArmExecutor:
    has_pack = bool(arm_config.get("system") or arm_config.get("system_file"))
    if arm == "A0":
        if has_pack:
            raise ValueError(
                "arm 'A0' is the no-context hallucination floor -- move `system`/`system_file` "
                "to the A3 stanza (A0 with a pack is just A3 mislabeled)"
            )
        return AnthropicArm(**arm_config)
    if arm == "A3":
        if not has_pack:
            raise ValueError(
                "arm 'A3' needs a context pack: set `system_file` (a path, resolved against the "
                "current working directory) or `system` (inline text) under arm_config.A3 -- "
                "A3 without a pack is just A0"
            )
        return AnthropicArm(arm="A3", **arm_config)
    if arm == "A4":
        cfg = dict(arm_config)
        surface_name = cfg.pop("surface", "chat")
        surface_cls = _SURFACES.get(surface_name)
        if surface_cls is None:
            raise ValueError(f"unknown A4 surface {surface_name!r} -- choose one of {sorted(_SURFACES)}")
        base_url = cfg.pop("base_url")
        agent_slug = cfg.pop("agent_slug")
        persona_tokens = cfg.pop("persona_tokens", {})
        cfg.pop("personas", None)  # consumed by run_round, not the executor
        timeout_s = cfg.pop("timeout_s", 120.0)
        surface = surface_cls(base_url, agent_slug)
        return AgnesArm(surface, persona_tokens=persona_tokens, timeout_s=timeout_s)
    raise ValueError(
        f"arm {arm!r} has no API executor -- A1/A2 are manual-transcript "
        f"import only, see `import-transcript` (arms.py module docstring)"
    )


def chain_summary(records: Sequence[RunRecord], spec: ChainSpec = FACT_CHAIN) -> str:
    """One line reporting how often the prescribed tool chain completed.

    Capture without a verdict is a metric nobody reads. The records carried
    `tool_calls` and every eval command still printed a file count and nothing
    else, so `grade_chain` had no caller outside its own tests (#2531 review)
    — the round could not tell an operator that the graph was entered and
    abandoned, which is the entire reason the chain grader exists.

    Runs whose transcript could not be read (`tool_calls is None`) are reported
    as unobserved, never folded in as zero calls: `fetch_tool_calls` is careful
    to distinguish those, and collapsing them here would re-introduce exactly
    the fabricated regression it avoids.
    """
    observed = [r for r in records if r.tool_calls is not None]
    unobserved = len(records) - len(observed)
    rate = chain_completion_rate(grade_chain(r.tool_calls or [], spec) for r in observed)
    if rate.entered == 0:
        return f"[run_eval] {spec.name}: no run entered the chain ({len(observed)} observed, {unobserved} unobserved)"
    return (
        f"[run_eval] {spec.name}: {rate.completed}/{rate.entered} entered run(s) completed "
        f"({rate.rate:.0%}), {unobserved} unobserved"
    )


def _repo_head() -> str | None:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=_REPO_ROOT, capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):
        return None
    return out.stdout.strip() or None


def check_lock(lock: Lock) -> None:
    verify_lock(lock)
    missing = [key for key in _LOCK_KEYS if lock.raw.get(key) in (None, "", [])]
    if "questions" not in (lock.raw.get("files") or {}):
        missing.append("files.questions")
    if missing:
        raise LockMismatch(f"{lock.path.name} is missing {', '.join(missing)}")
    pinned = lock.raw["repo_commit"]
    head = _repo_head()
    if head is None:
        raise LockMismatch(f"{lock.path.name} pins repo_commit {pinned}, and this checkout's commit cannot be read")
    if head != pinned:
        raise LockMismatch(f"{lock.path.name} pins repo_commit {pinned}, this checkout is at {head}")


def personas_for(prompt: Prompt, lock: Lock | None, configured: list[str | None]) -> list[str | None]:
    personas = (lock.raw.get("personas") or {}) if lock else {}
    if prompt.category == _PROBE_STRATUM and personas.get("probes"):
        return list(personas["probes"])
    if prompt.category != _PROBE_STRATUM and personas.get("verdict"):
        return [personas["verdict"]]
    return configured


def apply_lock(config: RunConfig, lock: Lock) -> RunConfig:
    model = str(lock.raw["answer_model"])
    arm_config = {arm: dict(cfg) for arm, cfg in config.arm_config.items()}
    for arm in _MODEL_ARMS:
        if arm not in arm_config:
            continue
        configured = arm_config[arm].get("model")
        if configured and configured != model:
            raise LockMismatch(f"run config sets {arm} model {configured!r}, the lock's answer_model is {model!r}")
        arm_config[arm]["model"] = model
    return replace(
        config,
        round=str(lock.raw["round"]),
        arms=[str(a) for a in lock.raw["arms"]],
        runs_per_prompt=int(lock.raw["runs_per_question"]),
        arm_config=arm_config,
    )


def run_round(
    config: RunConfig,
    *,
    only_arm: str | None = None,
    only_prompt: str | None = None,
    lock: Lock | None = None,
) -> list[Path]:
    prompts = load_heldout_prompts(lock.file("questions")) if lock else load_prompts()
    if config.prompt_ids:
        prompts = [p for p in prompts if p.id in config.prompt_ids]
    if only_prompt:
        prompts = [p for p in prompts if p.id == only_prompt]

    written: list[Path] = []
    records: list[RunRecord] = []
    for arm in config.arms:
        if only_arm and arm != only_arm:
            continue
        if arm in MANUAL_ARMS:
            print(
                f"[run_eval] skipping {arm}: manual-transcript import only -- use `import-transcript` for this arm",
                file=sys.stderr,
            )
            continue
        if arm not in API_DRIVEN_ARMS:
            print(f"[run_eval] skipping unknown arm {arm!r}", file=sys.stderr)
            continue
        executor = build_executor(arm, config.arm_config.get(arm, {}))
        configured = config.arm_config.get(arm, {}).get("personas") or [None]
        for prompt in prompts:
            for persona in personas_for(prompt, lock, configured):
                for run_index in range(1, config.runs_per_prompt + 1):
                    print(f"[run_eval] {config.round} {arm} {prompt.id} persona={persona} run#{run_index}")
                    record = executor.run(prompt, persona=persona, run_index=run_index, round_id=config.round)
                    if lock:
                        record.raw = (record.raw or {}) | {"lock_sha256": lock.sha256}
                    path = write_record(config.output_dir, record)
                    written.append(path)
                    records.append(record)
                    if record.errors:
                        print(f"[run_eval]   errors: {record.errors}", file=sys.stderr)
    if records:
        print(chain_summary(records))
    return written


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        lock = load_lock(Path(args.lock))
        check_lock(lock)
        config = apply_lock(load_run_config(Path(args.config)), lock)
    except (LockMismatch, OSError, KeyError, TypeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"[run_eval] protocol lock {lock.path.name} sha256={lock.sha256}")
    written = run_round(config, only_arm=args.arm, only_prompt=args.prompt, lock=lock)
    print(f"[run_eval] wrote {len(written)} record(s) under {config.output_dir}")
    return 0


def _cmd_import_transcript(args: argparse.Namespace) -> int:
    prompts = {p.id: p for p in load_prompts()}
    prompt = prompts.get(args.prompt)
    if prompt is None:
        print(f"error: unknown prompt id {args.prompt!r}, expected one of {sorted(prompts)}", file=sys.stderr)
        return 2
    if args.arm not in TRANSCRIPT_IMPORT_ARMS:
        print(
            f"error: import-transcript is for manual arms A1/A2 (or A3 as a fallback), got {args.arm!r}",
            file=sys.stderr,
        )
        return 2

    transcript_text = Path(args.transcript_file).read_text(encoding="utf-8")
    transcript = [Turn(role="user", content=prompt.text), Turn(role="assistant", content=transcript_text)]
    tokens = TokenCounts(
        input_tokens=args.input_tokens,
        output_tokens=args.output_tokens,
        cache_read_tokens=args.cache_read_tokens,
        cache_creation_tokens=args.cache_creation_tokens,
    )
    record = manual_transcript_record(
        round_id=args.round,
        arm=args.arm,
        prompt=prompt,
        run_index=args.run,
        persona=args.persona,
        transcript=transcript,
        tokens=tokens,
        started_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        notes=args.notes,
    )
    path = write_record(Path(args.output_dir), record)
    print(f"[run_eval] wrote {path}")
    return 0


def _cmd_lock(args: argparse.Namespace) -> int:
    spec = yaml.safe_load(args.spec.read_text()) or {}
    if not spec.get("repo_commit"):
        spec["repo_commit"] = _repo_head()
    if args.out.exists() and not args.force:
        print(
            f"error: {args.out} exists; a changed protocol is a new version, pass --force to overwrite", file=sys.stderr
        )
        return 2
    try:
        lock = write_lock(spec, args.out)
    except (LockMismatch, KeyError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"[run_eval] wrote {lock.path} sha256={lock.sha256} pinning {', '.join(sorted(lock.raw['files']))}")
    return 0


def _refuse_overwrite(path: Path, force: bool) -> bool:
    if path.exists() and not force:
        print(f"error: {path} exists; pass --force to overwrite it", file=sys.stderr)
        return True
    return False


def _cmd_sample(args: argparse.Namespace) -> int:
    token = os.environ.get(args.token_env)
    if not token:
        print(f"error: ${args.token_env} is not set", file=sys.stderr)
        return 2
    if _refuse_overwrite(args.out / "pool.yaml", args.force):
        return 2
    after = datetime.combine(args.after, time.max, tzinfo=UTC)
    now = datetime.now(UTC)
    exclusions: list[str] = []
    exclusion_log = []
    for path in args.exclude:
        texts = load_exclusions(path)
        exclusions += texts
        exclusion_log.append({"path": str(path), "sha256": file_sha256(path), "questions": len(texts)})
    stats: dict = {}
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=args.base_url.rstrip("/"), headers=headers, timeout=args.timeout_s) as client:
        try:
            sessions = fetch_sessions(client, after=after, now=now, stats=stats)
        except (httpx.HTTPError, ValueError) as exc:
            print(f"error: reading sessions from {args.base_url} failed: {exc}", file=sys.stderr)
            return 1
    pool = build_pool(sessions, after=after, exclusions=exclusions, exclude_users=set(args.exclude_user), stats=stats)
    log = {
        "instance": args.base_url,
        "after": args.after.isoformat(),
        "after_cutoff": after.isoformat(),
        "sampled_at": now.isoformat(),
        "harness_commit": _repo_head(),
        "exclusions": exclusion_log,
        "exclude_users": sorted(args.exclude_user),
        "near_threshold": 0.6,
        **stats,
    }
    write_pool(pool, args.out, log)
    if "list_truncated_at" in stats:
        print(
            f"[run_eval] warning: the sessions list stops at offset 50000; read the first "
            f"{stats['list_truncated_at']} session(s) after {args.after}, use a later --after to cover the rest",
            file=sys.stderr,
        )
    print(
        f"[run_eval] read {stats['sessions_read']} of {stats['sessions_listed']} session(s), "
        f"kept {len(pool)} candidate(s), {len(stats['near_misses'])} near miss(es) to check by hand; "
        f"wrote {args.out / 'pool.yaml'} and {args.out / 'sampling_log.json'}"
    )
    return 0


def _cmd_draw(args: argparse.Namespace) -> int:
    if _refuse_overwrite(args.out / "forms", args.force) or _refuse_overwrite(args.out / "questions.yaml", args.force):
        return 2
    pool = read_pool(args.pool)
    try:
        drawn = draw(pool, n=args.n, min_per_stratum=args.min_per_stratum, seed=args.seed)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    access = probes(pool)
    write_forms(drawn + access, args.out)
    strata: dict[str, int] = {}
    for c in drawn:
        strata[c.stratum] = strata.get(c.stratum, 0) + 1
    log = {
        "pool": str(args.pool),
        "pool_sha256": file_sha256(args.pool),
        "seed": args.seed,
        "n": args.n,
        "min_per_stratum": args.min_per_stratum,
        "strata": strata,
        "drawn": {c.id: c.session_ref for c in drawn + access},
    }
    (args.out / "draw_log.json").write_text(json.dumps(log, indent=2, sort_keys=True))
    print(
        f"[run_eval] drew {len(drawn)} question(s) {strata} and {len(access)} access probe(s); "
        f"wrote {args.out / 'forms'}/, {args.out / 'questions.yaml'} and {args.out / 'draw_log.json'}"
    )
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Execute an eval round from a YAML run-config")
    run_p.add_argument("--config", required=True, help="Path to the run-config YAML")
    run_p.add_argument(
        "--lock",
        required=True,
        help="Path to protocol.lock; the run refuses to start when a pinned file differs, and takes "
        "round, arms, runs_per_question, answer_model and the questions from it",
    )
    run_p.add_argument("--arm", default=None, help="Restrict to one arm (default: all arms in the config)")
    run_p.add_argument("--prompt", default=None, help="Restrict to one prompt id (default: all)")
    run_p.set_defaults(func=_cmd_run)

    lock_p = sub.add_parser("lock", help="Freeze a protocol: pin every file the spec names by sha256.")
    lock_p.add_argument("--spec", required=True, type=Path, help="Draft lock YAML; file paths relative to --out")
    lock_p.add_argument("--out", required=True, type=Path, help="Where to write protocol.lock")
    lock_p.add_argument("--force", action="store_true", help="Overwrite an existing lock")
    lock_p.set_defaults(func=_cmd_lock)

    sample = sub.add_parser("sample", help="Read post-freeze chat questions from an instance into a candidate pool.")
    sample.add_argument("--base-url", required=True, help="Instance URL, e.g. https://agnes.example.com")
    sample.add_argument("--token-env", required=True, help="Name of the env var holding an admin PAT")
    sample.add_argument(
        "--after", required=True, type=date.fromisoformat, help="Ontology freeze date; only later sessions count"
    )
    sample.add_argument(
        "--exclude", action="append", default=[], type=Path, help="YAML list of questions to stay clear of (repeat)"
    )
    sample.add_argument("--exclude-user", action="append", default=[], help="Username whose sessions to skip (repeat)")
    sample.add_argument("--out", required=True, type=Path, help="Directory in the private repository")
    sample.add_argument("--timeout-s", type=float, default=60.0)
    sample.add_argument("--force", action="store_true", help="Overwrite an existing pool.yaml")
    sample.set_defaults(func=_cmd_sample)

    draw_p = sub.add_parser("draw", help="Draw the held-out set from a labelled pool and write blank anchor forms.")
    draw_p.add_argument("--pool", required=True, type=Path, help="pool.yaml with every stratum labelled")
    draw_p.add_argument("--n", type=int, default=30)
    draw_p.add_argument("--min-per-stratum", type=int, default=12)
    draw_p.add_argument("--seed", type=int, required=True)
    draw_p.add_argument("--out", required=True, type=Path, help="Directory in the private repository")
    draw_p.add_argument("--force", action="store_true", help="Overwrite existing forms and questions.yaml")
    draw_p.set_defaults(func=_cmd_draw)

    imp_p = sub.add_parser(
        "import-transcript",
        help="Ingest an operator-pasted manual transcript for A1/A2 (A3 too, as the fallback to `run --arm A3`)",
    )
    imp_p.add_argument("--round", required=True)
    imp_p.add_argument("--arm", required=True, choices=TRANSCRIPT_IMPORT_ARMS)
    imp_p.add_argument("--prompt", required=True, help="Prompt id, e.g. X1")
    imp_p.add_argument("--run", required=True, type=int, help="Run index (1..N)")
    imp_p.add_argument("--persona", default=None)
    imp_p.add_argument("--transcript-file", required=True, help="Path to the pasted transcript text")
    imp_p.add_argument("--input-tokens", type=int, default=None)
    imp_p.add_argument("--output-tokens", type=int, default=None)
    imp_p.add_argument("--cache-read-tokens", type=int, default=None)
    imp_p.add_argument("--cache-creation-tokens", type=int, default=None)
    imp_p.add_argument("--output-dir", default="runs")
    imp_p.add_argument("--notes", default=None)
    imp_p.set_defaults(func=_cmd_import_transcript)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
