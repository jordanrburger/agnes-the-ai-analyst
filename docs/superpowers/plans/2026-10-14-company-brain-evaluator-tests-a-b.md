# Company-brain evaluator, Tests A and B — Implementation Plan

**Superseded on 2026-10-16** by `docs/superpowers/plans/2026-10-16-company-brain-change-check.md`: the evaluator now runs on a synthetic company only, with no manual steps. Kept for the record of what #4461, #4428 and #4430 built.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run Test A (Agnes against plain Claude holding the same context) in the week of Oct 19, and Test B (Agnes with the graph against the same agent without it) once `graph_mode` ships, on a frozen held-out protocol, with one command per run.

**Architecture:** Everything is dev tooling in `scripts/eval/` except one product change, `agents.graph_mode`. A sampler pulls held-out questions from the pilot instance and writes blank anchor forms into the private engagement repository. A lock file pins the protocol, and `run_eval run` refuses to start when the lock does not match. A4 records keep the tool results their run retrieved, so A3r is built offline from them. A judge grades every answer, a human grades an audit sample, and `run_eval decide` turns the scores into paired-bootstrap verdicts.

**Tech Stack:** Python 3.13, httpx, PyYAML, the existing `scripts/eval` package, `scripts/bench_memory/budget.py`, FastAPI, SQLAlchemy and Alembic for `graph_mode`, pytest.

**Spec:** `docs/superpowers/specs/2026-10-14-company-brain-evaluator-design.md` (PR #4408)

**Scope of this plan.** §3–§6 of the spec, plus the parts of §7 that Tests A and B need (budget guard, model check, CLI, A4g− arm). Three independent subsystems get their own plans before their cards start: the customer-material move and neutral fixture (§7.4–§7.6), GBrain (§8), and the bake-off seam (§9).

## Global Constraints

- No comments in added or changed code; tool directives and runtime docstrings (CLI help, OpenAPI) only.
- Tests only under CLAUDE.md's named exceptions; each new test names its exception in the PR description.
- Nothing customer-derived is committed here: questions, anchors, sampling logs, run records and locks live in the private engagement repository, passed in by path.
- No run against a paid model without spend approval relayed by the brain coordinator; every runner takes `--max-usd`.
- Never name or read an API key in code beyond the env var name in the run config (`api_key_env`).
- `graph_mode` is Postgres-only: an Alembic revision, no `src/db.py` step.
- Every Claude arm and the A4 agent run the lock's `answer_model`; a mismatch fails the run.
- Thresholds, verbatim from the spec: Test A bar 10, Test B bar 5, audit share 0.2, within 15 points, agreement ≥ 0.8, paired bootstrap 95% over questions.

## Review Focus

1. **A sampled question whose session belongs to an eval or bench user.** Expected: excluded, so the harness never samples its own traffic. Pinned in Task 1 (`exclude_users`).
2. **An A4 run whose agent called no tools.** Expected: A3r is still built, with the seed pack alone and `tool_results: []`, never skipped. Pinned in Task 4.
3. **A judge reply that is not valid JSON, or misses a dimension.** Expected: that answer is ungraded and the round incomplete, never scored 0. Pinned in Task 5.
4. **A question graded for one arm but missing for the other.** Expected: dropped from the paired difference and counted in the report, never imputed. Pinned in Task 5.
5. **An agent with `graph_mode: none` calling a `graph_*` tool by name anyway, through its session or through a durable agent PAT.** Expected: refused for both credentials, not just hidden from the prompt. Pinned in Task 7.

## Card map

| Card | Task | Needs | Due |
|---|---|---|---|
| E1 | Task 1 — held-out sampler and anchor forms | — | Thu Oct 15 (Jordan runs it) |
| E2 | Task 2 — protocol lock | — | Mon Oct 19 am |
| E3 | Tasks 3–4 — A4 keeps tool results; A3r arm; budget and model check | E2 | Mon Oct 19 am |
| E4 | Task 5 — judge, audit sheet, decide | E2 | Tue Oct 20 |
| E5 | Task 6 — pilot instance runbook (no code) | — | Fri Oct 16 |
| E6 | Tasks 7–8 — `graph_mode` and the A4g− arm | — | week of Oct 19 |

E1, E2, E5 and E6 can start at once. E3 and E4 start when E2's `Lock` interface is merged.

---

### Task 1: Held-out sampler and anchor forms

**Files:**
- Create: `scripts/eval/heldout.py`
- Modify: `scripts/eval/run_eval.py` (add `sample` and `draw` subcommands)
- Test: `tests/test_eval_harness.py` (extend; exception 3, a parser and filter whose logic running the product does not exercise)

**Interfaces:**
- Produces: `Candidate`, `build_pool`, `draw`, `write_forms`, the `run_eval sample` and `run_eval draw` commands, and on disk `pool.yaml`, `sampling_log.json`, `forms/<id>.yaml`.

The instance is read through two admin endpoints: `GET /api/admin/sessions/list?source=chat&since_minutes=<n>&limit=<k>&offset=<o>`, whose rows carry `username`, `session_file` (directory-qualified, `<dir>/<filename>`), `session_dir` and `started_at`, and `GET /api/admin/sessions/{username}/{basename}/transcript`, whose `events` list starts with the user's turn. The transcript route takes the file's basename, so the sampler passes `row["session_file"].rsplit("/", 1)[-1]` and lets the route resolve the directory; `session_ref` keeps the full directory-qualified value. Read `TranscriptEvent` in `app/api/admin_sessions.py` for the exact text field before writing `first_user_question`.

- [ ] **Step 1: Write the failing tests**

```python
from datetime import UTC, datetime

from scripts.eval.heldout import Candidate, build_pool, draw, is_near


def _session(user, started, text):
    return {"username": user, "session_file": f"{user}-{started}.jsonl", "started_at": started, "question": text}


def test_build_pool_keeps_only_post_freeze_first_questions_and_drops_near_duplicates():
    sessions = [
        _session("ana@example.com", "2026-09-01T10:00:00Z", "Which engagements did we run for retailers in 2025?"),
        _session("ben@example.com", "2026-09-20T10:00:00Z", "Which engagements did we run for retailers in 2025?"),
        _session("cy@example.com", "2026-09-21T10:00:00Z", "Who sponsored the most projects last year?"),
        _session("eval-principal@example.com", "2026-09-22T10:00:00Z", "Show me our manufacturing work"),
        _session("dee@example.com", "2026-09-23T10:00:00Z", "and for last year?"),
    ]
    pool = build_pool(
        sessions,
        after=datetime(2026, 9, 15, tzinfo=UTC),
        exclusions=["Who sponsored the most projects last year, and in which industries?"],
        exclude_users={"eval-principal@example.com"},
    )
    assert [c.text for c in pool] == ["Which engagements did we run for retailers in 2025?"]


def test_is_near_is_symmetric_and_ignores_case_and_punctuation():
    assert is_near("Show me our MANUFACTURING work!", ["show me our manufacturing work"])
    assert not is_near("What is our churn definition?", ["show me our manufacturing work"])


def test_draw_is_deterministic_and_meets_stratum_quota():
    pool = [Candidate(id=f"C{i:03d}", session_ref=f"s{i}", asker=f"u{i}", asked_at="2026-09-20", text=f"q{i}", stratum=("graph-shaped" if i % 3 == 0 else "lookup")) for i in range(90)]
    first = draw(pool, n=30, min_per_stratum=12, seed=20261015)
    second = draw(pool, n=30, min_per_stratum=12, seed=20261015)
    assert [c.id for c in first] == [c.id for c in second]
    assert sum(c.stratum == "graph-shaped" for c in first) >= 12
    assert sum(c.stratum == "lookup" for c in first) >= 12
```

- [ ] **Step 2: Run them to verify they fail**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/test_eval_harness.py -k "build_pool or is_near or draw_is" -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.eval.heldout'`

- [ ] **Step 3: Write the implementation**

```python
from __future__ import annotations

import hashlib
import json
import random
import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path

import yaml

NEAR_THRESHOLD = 0.6
FOLLOW_UP = re.compile(r"^(and|also|what about|same|now|ok|okay|then)\b", re.IGNORECASE)
MIN_WORDS = 4
_WORD = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Candidate:
    id: str
    session_ref: str
    asker: str
    asked_at: str
    text: str
    stratum: str = ""


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def is_near(text: str, exclusions: Iterable[str], threshold: float = NEAR_THRESHOLD) -> bool:
    mine = _words(text)
    for other in exclusions:
        theirs = _words(other)
        union = mine | theirs
        if union and len(mine & theirs) / len(union) >= threshold:
            return True
    return False


def _asker_ref(username: str) -> str:
    return hashlib.sha256(username.encode()).hexdigest()[:12]


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def build_pool(
    sessions: Sequence[dict],
    *,
    after: datetime,
    exclusions: Sequence[str],
    exclude_users: set[str],
) -> list[Candidate]:
    kept: list[Candidate] = []
    seen: list[str] = []
    for row in sorted(sessions, key=lambda r: r["started_at"]):
        text = (row.get("question") or "").strip()
        if row["username"] in exclude_users or _parse(row["started_at"]) <= after:
            continue
        if len(text.split()) < MIN_WORDS or FOLLOW_UP.match(text):
            continue
        if is_near(text, exclusions) or is_near(text, seen):
            continue
        seen.append(text)
        kept.append(
            Candidate(
                id=f"C{len(kept) + 1:03d}",
                session_ref=row["session_file"],
                asker=_asker_ref(row["username"]),
                asked_at=row["started_at"],
                text=text,
            )
        )
    return kept


def draw(pool: Sequence[Candidate], *, n: int, min_per_stratum: int, seed: int) -> list[Candidate]:
    rng = random.Random(seed)
    by_stratum: dict[str, list[Candidate]] = {}
    for c in pool:
        if not c.stratum:
            raise ValueError(f"{c.id} has no stratum; label every pool entry before drawing")
        by_stratum.setdefault(c.stratum, []).append(c)
    picked: list[Candidate] = []
    for stratum in sorted(by_stratum):
        members = sorted(by_stratum[stratum], key=lambda c: c.id)
        if len(members) < min_per_stratum:
            raise ValueError(f"stratum {stratum!r} has {len(members)} candidates, needs {min_per_stratum}")
        picked += rng.sample(members, min_per_stratum)
    rest = sorted((c for c in pool if c not in picked), key=lambda c: c.id)
    picked += rng.sample(rest, n - len(picked))
    return [replace(c, id=f"H{i + 1:02d}") for i, c in enumerate(sorted(picked, key=lambda c: c.id))]


def write_forms(drawn: Sequence[Candidate], out_dir: Path) -> None:
    forms = out_dir / "forms"
    forms.mkdir(parents=True, exist_ok=True)
    for c in drawn:
        form = {"id": c.id, "stratum": c.stratum, "question": c.text, "must_contain": [], "must_not_contain": [], "notes": ""}
        (forms / f"{c.id}.yaml").write_text(yaml.safe_dump(form, sort_keys=False, allow_unicode=True))
    (out_dir / "questions.yaml").write_text(
        yaml.safe_dump([{"id": c.id, "stratum": c.stratum, "question": c.text} for c in drawn], sort_keys=False, allow_unicode=True)
    )


def write_pool(pool: Sequence[Candidate], out_dir: Path, log: dict) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pool.yaml").write_text(yaml.safe_dump([asdict(c) for c in pool], sort_keys=False, allow_unicode=True))
    (out_dir / "sampling_log.json").write_text(json.dumps(log, indent=2, sort_keys=True))
```

`run_eval sample` fetches every chat session after `--after` through the two endpoints (paging the list until `next_offset` is `None`), fills `question` from `first_user_question(events)`, calls `build_pool` and `write_pool`. Its log records the instance URL, the `--after` date, the exclusion files with their sha256, the number of sessions read, and the number dropped at each filter. `run_eval draw` reads a labelled `pool.yaml`, calls `draw` and `write_forms`. The admin token comes from the env var named by `--token-env`. Add both subparsers next to `import-transcript` in `_build_parser`:

```python
sample = sub.add_parser("sample", help="Read post-freeze chat questions from an instance into a candidate pool.")
sample.add_argument("--base-url", required=True)
sample.add_argument("--token-env", required=True)
sample.add_argument("--after", required=True, type=date.fromisoformat)
sample.add_argument("--exclude", action="append", default=[], type=Path)
sample.add_argument("--exclude-user", action="append", default=[])
sample.add_argument("--out", required=True, type=Path)
sample.set_defaults(func=_cmd_sample)

draw_p = sub.add_parser("draw", help="Draw the held-out set from a labelled pool and write blank anchor forms.")
draw_p.add_argument("--pool", required=True, type=Path)
draw_p.add_argument("--n", type=int, default=30)
draw_p.add_argument("--min-per-stratum", type=int, default=12)
draw_p.add_argument("--seed", type=int, required=True)
draw_p.add_argument("--out", required=True, type=Path)
draw_p.set_defaults(func=_cmd_draw)
```

`--exclude` accepts the workbook `prompts.yaml`, the sandbox questions file and any tuning set, each a YAML list of strings or of mappings with a `prompt` or `question` key.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_eval_harness.py -k "build_pool or is_near or draw_is" -q`
Expected: 3 passed

- [ ] **Step 5: Smoke against a local instance**

Run: `uvicorn app.main:app --port 8000` in one terminal, create one chat session through the web UI, then `AGNES_ADMIN_TOKEN=<local admin PAT> python -m scripts.eval.run_eval sample --base-url http://localhost:8000 --token-env AGNES_ADMIN_TOKEN --after 2026-01-01 --out /tmp/eval-sample`
Expected: `/tmp/eval-sample/pool.yaml` holds that session's first question; `sampling_log.json` counts one session read.

- [ ] **Step 6: Commit**

```bash
git add scripts/eval/heldout.py scripts/eval/run_eval.py tests/test_eval_harness.py
git commit -m "eval: sample post-freeze held-out questions and write anchor forms"
```

**Operator step (Jordan, after merge, by Thu Oct 15):** run `run_eval sample` against the pilot instance with his own admin token, `--after` set to the ontology freeze date, `--out` inside the private engagement repository. The coordinator labels each pool entry's `stratum` from the question text alone and picks six access probes. Then `run_eval draw --seed 20261015`. The forms go to Jordan as one link with the time it takes.

---

### Task 2: Protocol lock

**Files:**
- Create: `scripts/eval/lock.py`
- Modify: `scripts/eval/run_eval.py` (`lock` subcommand; `run` requires `--lock`)
- Test: `tests/test_eval_harness.py` (extend; exception 2, an integrity property)

**Interfaces:**
- Produces: `Lock(raw: dict, path: Path, sha256: str)`, `load_lock(path) -> Lock`, `verify_lock(lock) -> None` raising `LockMismatch`, `write_lock(spec: dict, out: Path) -> Lock`, `Lock.file(name) -> Path`, `Lock.threshold(*keys) -> float`.

Lock format (YAML, in the private repository; `path` entries are relative to the lock file):

```yaml
version: 1
round: R1
repo_commit: <sha of this repository the round runs from>
ontology_freeze_date: <YYYY-MM-DD>
answer_model: <model id>
judge_model: <model id>
runs_per_question: 3
arms: [A4, A3r]
personas: {verdict: principal, probes: [principal, associate]}
thresholds:
  test_a: {bar: 10}
  test_b: {bar: 5}
  audit: {share: 0.2, within_points: 15, min_agreement: 0.8}
  bootstrap: {resamples: 10000, seed: 20261019}
files:
  questions: {path: heldout/questions.yaml}
  anchors: {path: heldout/forms}
  sampling_log: {path: heldout/sampling_log.json}
  rubric: {path: protocol/rubric.yaml}
  judge_prompt: {path: protocol/judge_prompt.md}
  seed_pack: {path: protocol/seed_pack.md}
```

`write_lock` adds a `sha256` to each `files` entry; a directory's digest is the sha256 of its sorted `"<relpath> <filesha>\n"` lines.

- [ ] **Step 1: Write the failing tests**

```python
import pytest

from scripts.eval.lock import LockMismatch, load_lock, verify_lock, write_lock


def _protocol(tmp_path):
    (tmp_path / "heldout" / "forms").mkdir(parents=True)
    (tmp_path / "heldout" / "questions.yaml").write_text("- id: H01\n  question: q\n")
    (tmp_path / "heldout" / "forms" / "H01.yaml").write_text("id: H01\nmust_contain: [a]\n")
    spec = {
        "version": 1,
        "round": "R1",
        "answer_model": "m",
        "judge_model": "j",
        "runs_per_question": 3,
        "thresholds": {"test_a": {"bar": 10}},
        "files": {"questions": {"path": "heldout/questions.yaml"}, "anchors": {"path": "heldout/forms"}},
    }
    return write_lock(spec, tmp_path / "protocol.lock")


def test_one_byte_edit_to_a_pinned_file_refuses(tmp_path):
    lock = _protocol(tmp_path)
    verify_lock(load_lock(lock.path))
    (tmp_path / "heldout" / "forms" / "H01.yaml").write_text("id: H01\nmust_contain: [b]\n")
    with pytest.raises(LockMismatch, match="anchors"):
        verify_lock(load_lock(lock.path))


def test_editing_the_lock_itself_changes_its_digest(tmp_path):
    lock = _protocol(tmp_path)
    text = lock.path.read_text().replace("bar: 10", "bar: 9")
    lock.path.write_text(text)
    assert load_lock(lock.path).sha256 != lock.sha256
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_eval_harness.py -k "pinned_file_refuses or lock_itself" -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.eval.lock'`

- [ ] **Step 3: Write the implementation**

```python
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class LockMismatch(RuntimeError):
    pass


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_digest(path: Path) -> str:
    if path.is_file():
        return file_digest(path)
    lines = "".join(
        f"{p.relative_to(path).as_posix()} {file_digest(p)}\n" for p in sorted(path.rglob("*")) if p.is_file()
    )
    return hashlib.sha256(lines.encode()).hexdigest()


@dataclass(frozen=True)
class Lock:
    raw: dict[str, Any]
    path: Path
    sha256: str

    def file(self, name: str) -> Path:
        return (self.path.parent / self.raw["files"][name]["path"]).resolve()

    def threshold(self, *keys: str) -> float:
        node: Any = self.raw["thresholds"]
        for key in keys:
            node = node[key]
        return float(node)


def load_lock(path: Path) -> Lock:
    return Lock(raw=yaml.safe_load(path.read_text()), path=path.resolve(), sha256=file_digest(path))


def verify_lock(lock: Lock) -> None:
    bad = [
        name
        for name, entry in lock.raw.get("files", {}).items()
        if not lock.file(name).exists() or tree_digest(lock.file(name)) != entry.get("sha256")
    ]
    if bad:
        raise LockMismatch(f"protocol files differ from {lock.path.name}: {', '.join(sorted(bad))}")


def write_lock(spec: dict[str, Any], out: Path) -> Lock:
    raw = dict(spec)
    raw["files"] = {
        name: {"path": entry["path"], "sha256": tree_digest((out.parent / entry["path"]).resolve())}
        for name, entry in spec.get("files", {}).items()
    }
    out.write_text(yaml.safe_dump(raw, sort_keys=False))
    return load_lock(out)
```

Wire it into the CLI: `run_eval lock --spec <draft.yaml> --out <protocol.lock>` calls `write_lock`. `run_eval run` gains a required `--lock`, calls `verify_lock` before building any executor, exits 2 with the `LockMismatch` message on failure, and puts `lock.sha256` into every record's `raw["lock_sha256"]`. `runs_per_question`, `answer_model` and the arm list are taken from the lock, never from the run config.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_eval_harness.py -k "pinned_file_refuses or lock_itself" -q`
Expected: 2 passed

- [ ] **Step 5: Commit**

```bash
git add scripts/eval/lock.py scripts/eval/run_eval.py tests/test_eval_harness.py
git commit -m "eval: freeze the protocol in a lock file and refuse runs that do not match it"
```

---

### Task 3: A4 keeps its tool results; budget guard and model check

**Files:**
- Modify: `scripts/eval/arms.py` (`ChatSurface.fetch_tool_results`, `AgnesArm.run`)
- Modify: `scripts/eval/run_eval.py` (`--max-usd`, model check)
- Test: none new. Verified by the local run in Step 3; the existing `tests/test_eval_harness.py` ChatSurface cases must stay green.

**Interfaces:**
- Consumes: `Lock` (Task 2), `scripts.bench_memory.budget.Budget`.
- Produces: `RunRecord.raw["tool_results"]: list[{"tool": str, "content": str}]` on every A4 and A4g− record, and `RunRecord.raw["session_id"]`.

- [ ] **Step 1: Add `fetch_tool_results` to `ChatSurface`**

It reads the same `GET /api/chat/sessions/{session_id}/messages` that `fetch_tool_calls` reads and returns the tool-result parts in order, as `{"tool": <tool name>, "content": <text>}`. A result whose content is structured is serialized with `json.dumps(..., sort_keys=True)`. It returns `None` when the session id is missing, and `[]` when the run called no tools.

```python
def fetch_tool_results(self, result: dict[str, Any], *, token: str, timeout_s: float) -> list[dict[str, str]] | None:
    session_id = self._session_id(result)
    if session_id is None:
        return None
    messages = self._messages(session_id, token=token, timeout_s=timeout_s)
    out: list[dict[str, str]] = []
    for message in messages:
        for part in message.get("parts") or []:
            if part.get("type") != "tool-result":
                continue
            content = part.get("output", part.get("content"))
            text = content if isinstance(content, str) else json.dumps(content, sort_keys=True)
            out.append({"tool": str(part.get("toolName") or part.get("tool_name") or ""), "content": text})
    return out
```

Factor the HTTP read that `fetch_tool_calls` already does into `_messages(session_id, *, token, timeout_s) -> list[dict]` and use it from both. `_messages` always sends `limit` on its first request, because without `limit` or `cursor` the endpoint returns a bounded legacy list with no way to tell whether more exist; with it the response is `{"messages": [...], "next_cursor": ...}`, and `_messages` passes `next_cursor` back as `?cursor=` until it is `null`. A failed page raises `ArmExecutionError` and fails the run.

The persona tokens must be the persona users' own PATs, never agent PATs: an agent PAT is refused on `/api/chat/*`, and the `/api/v1/sessions/{id}` fallback it can read carries no tool-result parts. When the messages read is refused, the run fails with `ArmExecutionError("persona token cannot read tool results; use the persona user's PAT, not an agent PAT")`; it never records `tool_results: []`. Confirm the part keys against a real response before relying on them: `curl -H "Authorization: Bearer $T" $BASE/api/chat/sessions/<id>/messages`.

- [ ] **Step 2: Store them on the A4 record, and add the guards**
  - `AgnesArm.run` sets `raw["session_id"]` and `raw["tool_results"]`.
  - `run_eval run` builds a `Budget(max_usd=args.max_usd, ledger=GenerationLedger())` and calls `reserve("relay")` before each A4 call and `reserve("answer")` before each A3r call, settling with the measured cost.
  - After an A4 run, its session's `llm_calls` rows are read through the admin API the way `scripts/bench_memory/cbb_ask.verify_models` does. A model other than `lock.raw["answer_model"]` fails the run with `ArmExecutionError`.
  - `BudgetExceeded` exits 3 and prints the resume command (`--resume` skips records already on disk).

- [ ] **Step 3: Verify against a local stack**

Run: `scripts/bench_memory/stack.sh up --engine-model claude-haiku-5-5`, create an eval agent, then `python -m scripts.eval.run_eval run --config <local config> --lock <local lock> --max-usd 1`
Expected: one record per question under `runs/R1/A4/`, each with `raw.tool_results` and `raw.lock_sha256`; `--max-usd 0.01` stops before the first call with exit 3. This step spends real money: run it only after spend approval, on the cheapest model.

- [ ] **Step 4: Commit**

```bash
git add scripts/eval/arms.py scripts/eval/run_eval.py
git commit -m "eval: A4 records keep their tool results; budget cap and answer-model check"
```

---

### Task 4: The A3r arm

**Files:**
- Create: `scripts/eval/a3r.py`
- Modify: `scripts/eval/run_eval.py` (`build_executor` knows `A3r`; A3r runs after A4)
- Test: `tests/test_eval_harness.py` (extend; basic coverage of a new arm)

**Interfaces:**
- Consumes: A4 `RunRecord`s with `raw["tool_results"]` (Task 3), `AnthropicArm` (existing).
- Produces: `build_context(seed_pack: str, record: RunRecord) -> str`, `A3rArm(ArmExecutor)`, whose records set `raw["from_record"] = "<round>/A4/<prompt>_<run>"` and `raw["context_sha256"]`.

- [ ] **Step 1: Write the failing tests**

```python
from scripts.eval.a3r import build_context
from scripts.eval.records import RunRecord, TokenCounts


def _a4(tool_results):
    return RunRecord(
        round="R1", arm="A4", prompt_id="H01", run_index=1, persona="principal", source="api",
        transcript=[], started_at="2026-10-19T09:00:00Z", completed_at="2026-10-19T09:01:00Z",
        tokens=TokenCounts(), turns=1, raw={"tool_results": tool_results},
    )


def test_context_holds_the_pack_and_every_tool_result_in_order():
    ctx = build_context("PACK", _a4([{"tool": "graph_search", "content": "A"}, {"tool": "collection_search", "content": "B"}]))
    assert ctx.index("PACK") < ctx.index("A") < ctx.index("B")


def test_a_run_that_called_no_tools_still_gets_the_pack():
    ctx = build_context("PACK", _a4([]))
    assert "PACK" in ctx


def test_an_unobserved_a4_run_is_refused():
    import pytest

    with pytest.raises(ValueError, match="tool_results"):
        build_context("PACK", _a4(None))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_eval_harness.py -k "context_holds or called_no_tools or unobserved_a4" -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.eval.a3r'`

- [ ] **Step 3: Write the implementation**

```python
from __future__ import annotations

import hashlib
from pathlib import Path

from scripts.eval.arms import AnthropicArm, ArmExecutor
from scripts.eval.prompts import Prompt
from scripts.eval.records import RunRecord, read_record, record_path


def build_context(seed_pack: str, record: RunRecord) -> str:
    results = (record.raw or {}).get("tool_results")
    if results is None:
        raise ValueError(f"{record.prompt_id} run {record.run_index} has no tool_results; rerun A4 with result capture")
    blocks = [f"<seed_pack>\n{seed_pack}\n</seed_pack>"]
    blocks += [f'<evidence tool="{r["tool"]}">\n{r["content"]}\n</evidence>' for r in results]
    return "\n\n".join(blocks)


class A3rArm(ArmExecutor):
    arm = "A3r"

    def __init__(self, *, runs_dir: Path, seed_pack_file: Path, model: str, api_key_env: str = "ANTHROPIC_API_KEY") -> None:
        self.runs_dir = runs_dir
        self.seed_pack = seed_pack_file.read_text()
        self.model = model
        self.api_key_env = api_key_env

    def run(self, prompt: Prompt, *, persona: str | None, run_index: int, round_id: str) -> RunRecord:
        a4 = read_record(record_path(self.runs_dir, round_id, "A4", prompt.id, run_index, persona))
        context = build_context(self.seed_pack, a4)
        inner = AnthropicArm(arm="A3r", model=self.model, api_key_env=self.api_key_env, system=context)
        record = inner.run(prompt, persona=persona, run_index=run_index, round_id=round_id)
        record.raw = (record.raw or {}) | {
            "from_record": f"{round_id}/A4/{prompt.id}_{run_index}",
            "context_sha256": hashlib.sha256(context.encode()).hexdigest(),
        }
        return record
```

Check `record_path`'s real signature in `scripts/eval/records.py:151` and match its argument order. `run_round` runs every A4 record of a round before any A3r record, so A3r never reads a missing file.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_eval_harness.py -k "context_holds or called_no_tools or unobserved_a4" -q`
Expected: 3 passed

- [ ] **Step 5: Commit**

```bash
git add scripts/eval/a3r.py scripts/eval/run_eval.py tests/test_eval_harness.py
git commit -m "eval: A3r, plain Claude given the seed pack and the evidence its A4 run retrieved"
```

---

### Task 5: Judge, audit sheet and decision

**Files:**
- Create: `scripts/eval/judge.py`, `scripts/eval/verdict.py`
- Modify: `scripts/eval/run_eval.py` (`judge`, `audit-sheet`, `decide` subcommands)
- Test: `tests/test_eval_harness.py` (extend; exception 3, the verdict and agreement logic)

**Interfaces:**
- Consumes: `ScoredRow`, `composite`, `mean_composite_by_prompt`, `build_grading_sheet`, `ingest_scores` (`scripts/eval/grade.py`); `access_leak_count` (`scripts/eval/decision.py`); `Lock`.
- Produces: `judge_record(record, anchors, rubric, *, model, budget) -> ScoredRow | None`, `paired_diffs(rows, a, b) -> tuple[list[float], int]`, `paired_interval(diffs, *, resamples, seed) -> tuple[float, float]`, `decide(diffs, *, bar, resamples, seed, next_test) -> Comparison`, `audit_agreement(judge_rows, human_rows, *, within) -> float | None`.

- [ ] **Step 1: Write the failing tests**

```python
from scripts.eval.verdict import audit_agreement, decide, paired_diffs
from scripts.eval.grade import DIMENSIONS, ScoredRow


def _row(arm, pid, run, score):
    return ScoredRow(round="R1", arm=arm, prompt_id=pid, run_index=run, gate="PASS", gate_detail=None, scores={k: score for k in DIMENSIONS})


def test_clear_lead_earns_and_clear_tie_does_not():
    assert decide([20.0] * 30, bar=10, resamples=2000, seed=1, next_test="double n").verdict == "earns"
    assert decide([0.0, 1.0, -1.0] * 10, bar=10, resamples=2000, seed=1, next_test="double n").verdict == "does_not_earn"


def test_noisy_lead_is_inconclusive_and_names_its_next_test():
    result = decide([40.0, -30.0] * 15, bar=10, resamples=2000, seed=1, next_test="double n")
    assert result.verdict == "inconclusive"
    assert result.next_test == "double n"


def test_a_question_missing_for_one_arm_is_dropped_and_counted():
    rows = [_row("A4", "H01", 1, 2), _row("A3r", "H01", 1, 1), _row("A4", "H02", 1, 2)]
    diffs, dropped = paired_diffs(rows, "A4", "A3r")
    assert len(diffs) == 1 and dropped == 1


def test_audit_agreement_counts_answers_within_the_bar():
    judge = [_row("A4", "H01", 1, 2), _row("A4", "H02", 1, 2)]
    human = [_row("A4", "H01", 1, 2), _row("A4", "H02", 1, 0)]
    assert audit_agreement(judge, human, within=15) == 0.5
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_eval_harness.py -k "clear_lead or noisy_lead or missing_for_one_arm or audit_agreement" -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.eval.verdict'`

- [ ] **Step 3: Write `verdict.py`**

```python
from __future__ import annotations

import random
from dataclasses import dataclass
from statistics import mean
from typing import Literal

from scripts.eval.grade import ScoredRow, mean_composite_by_prompt

Verdict = Literal["earns", "does_not_earn", "inconclusive", "inconclusive_judge"]


@dataclass(frozen=True)
class Comparison:
    mean_diff: float
    low: float
    high: float
    n_questions: int
    verdict: Verdict
    next_test: str | None


def paired_diffs(rows: list[ScoredRow], a: str, b: str) -> tuple[list[float], int]:
    means = mean_composite_by_prompt(rows)
    prompts = {pid for (_, pid) in means}
    diffs: list[float] = []
    dropped = 0
    for pid in sorted(prompts):
        left, right = means.get((a, pid)), means.get((b, pid))
        if left is None or right is None:
            dropped += 1
            continue
        diffs.append(left - right)
    return diffs, dropped


def paired_interval(diffs: list[float], *, resamples: int, seed: int) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(diffs)
    stats = sorted(mean(rng.choices(diffs, k=n)) for _ in range(resamples))
    return stats[int(0.025 * resamples)], stats[int(0.975 * resamples) - 1]


def decide(diffs: list[float], *, bar: float, resamples: int, seed: int, next_test: str) -> Comparison:
    if not diffs:
        return Comparison(0.0, 0.0, 0.0, 0, "inconclusive", next_test)
    low, high = paired_interval(diffs, resamples=resamples, seed=seed)
    m = mean(diffs)
    if m >= bar and low > 0:
        verdict: Verdict = "earns"
    elif high < bar:
        verdict = "does_not_earn"
    else:
        verdict = "inconclusive"
    return Comparison(m, low, high, len(diffs), verdict, next_test if verdict == "inconclusive" else None)


def audit_agreement(judge_rows: list[ScoredRow], human_rows: list[ScoredRow], *, within: float) -> float | None:
    judged = {(r.arm, r.prompt_id, r.run_index): r.composite for r in judge_rows}
    pairs = [
        (judged[(h.arm, h.prompt_id, h.run_index)], h.composite)
        for h in human_rows
        if judged.get((h.arm, h.prompt_id, h.run_index)) is not None and h.composite is not None
    ]
    if not pairs:
        return None
    return sum(abs(j - h) <= within for j, h in pairs) / len(pairs)
```

- [ ] **Step 4: Write `judge.py`**
  - `judge_record` sends the pinned judge model one user turn with:
    - the lock's judge prompt;
    - the question;
    - the anchor form (`must_contain`, `must_not_contain`, `notes`);
    - the rubric dimensions with their 0/1/2 anchors;
    - the answer text, with no arm, run number or tool trace.
  - It asks for one JSON object: `{"gate": "PASS"|"FAIL", "gate_detail": str, "scores": {<dimension>: 0|1|2}, "reasons": {<dimension>: str}}`, covering every dimension except consistency.
  - Consistency is judged separately by `judge_consistency(records_for_arm_and_question, anchors, rubric, *, model, budget) -> int | None`: one call that reads that arm's three answers to the question together and returns one 0/1/2 score. `run_eval judge` writes it onto all three runs' `ScoredRow.scores["consistency"]`. A missing consistency score leaves all three runs ungraded.
  - It returns `ScoredRow(..., grader=f"judge:{model}", llm_assisted=True)`.
  - It returns `None` when the call fails or is refused, the reply is not one JSON object, or a dimension is missing.
  - A literal `must_not_contain` hit in the answer sets the gate to `FAIL` whatever the judge said.
  - It reuses `grade._extract_json_object` and calls the model through `AnthropicArm`'s client construction, after `budget.reserve("judge")`.

  Records are judged in a shuffled order seeded from the lock. Results go to `<runs>/<round>/judged.jsonl`, with a `None` written as `{"ungraded": true, ...}`.

- [ ] **Step 5: Wire the commands**
  - `run_eval judge --lock L --runs D --max-usd X`.
  - `run_eval audit-sheet --lock L --runs D --out sheet.md`: a seeded stratified sample of `audit.share` of the records (every arm, every stratum, at least one run per question), through `build_grading_sheet`, with the nonce map saved beside the sheet.
  - `run_eval decide --lock L --runs D --audit sheet.md` prints both tests:
    - each with mean difference, interval, n, dropped count, verdict and named next test;
    - Test A's gates: `access_leak_count == 0`, `gate_pass_rate == 1.0`, and A4's mean tokens ≤ 2 × A3r's.
    - Any ungraded answer makes the round `incomplete`. An audit agreement below `min_agreement` turns every verdict into `inconclusive_judge`.
  - Test A's next test is `"A3: claude.ai with the M365 connector"` when it earns, and `"question count doubled from the same frame, new protocol version"` when inconclusive. Test B's inconclusive next test is `"graph-shaped questions only, count doubled, new protocol version"`.

- [ ] **Step 6: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_eval_harness.py -q`
Expected: all pass

- [ ] **Step 7: Commit**

```bash
git add scripts/eval/judge.py scripts/eval/verdict.py scripts/eval/run_eval.py tests/test_eval_harness.py
git commit -m "eval: rubric judge, audit sheet and paired-bootstrap verdicts for Tests A and B"
```

---

### Task 6: Pilot instance runbook (no code)

**Files:**
- Create: `docs/eval/company-brain-evaluator-runbook.md` (generic; the instance is written `<instance>`)

Steps, each one command or one click, run by the operator with their own credentials:

- [ ] **Step 1:** Create the eval agent on `<instance>` with `agnes agent create eval-agent` and pin its model to the lock's `answer_model`. Give it the Principal persona's scope.
- [ ] **Step 2:** Sign in as each persona user (Principal, Associate) and issue that user's own PAT. Store them in the operator's shell as `AGNES_EVAL_TOKEN_PRINCIPAL` and `AGNES_EVAL_TOKEN_ASSOCIATE`. Never use an agent PAT: it cannot read the chat messages A3r is built from. Never write either token into a file in either repository.
- [ ] **Step 3:** Record the ontology freeze date from the ontology's own commit history in the private repository.
- [ ] **Step 4:** Write the run config: A4 against `<instance>`, A3r with `seed_pack_file` from the lock, and `--max-usd` from the approved budget.
- [ ] **Step 5:** Commit the docs page.

```bash
git add docs/eval/company-brain-evaluator-runbook.md
git commit -m "docs(eval): runbook for running the company-brain evaluator on an instance"
```

---

### Task 7: `agents.graph_mode`

**Files:**
- Create: `migrations/versions/<rev>_agents_graph_mode.py`
- Modify: `src/db_pg.py` (agents model: `graph_mode` column), `app/chat/agent_profile.py` (`_MODE_FIELD_TO_SCOPE`, `_facts_rails_enabled` call site, prompt section), `app/api/mcp/foundation_tools.py` (graph tool gate), the agents API request/response models in `app/api/agents*.py`, `cli/commands/agent.py`, `app/user_docs/` agent-profile page
- Create: `changelog.d/agent-graph-mode.md`
- Test: the existing agents API test file (extend; basic coverage of a new feature)

**Interfaces:**
- Produces: `agents.graph_mode TEXT NOT NULL DEFAULT 'all' CHECK (graph_mode IN ('all','none'))`, and `graph_enabled_for(agent_row: dict | None) -> bool` in `app/chat/agent_profile.py`, true when the instance switch is on and the agent's `graph_mode` is not `none`.

- [ ] **Step 1: Write the failing tests**

```python
def test_graph_mode_none_withholds_graph_tools_and_prompt(seeded_app_both, graph_switch_on):
    client, owner = seeded_app_both.client, seeded_app_both.admin
    agent = client.post("/api/v1/agents", json={"slug": "no-graph", "name": "No graph", "graph_mode": "none"}, headers=owner).json()
    profile = client.get(f"/api/v1/agents/{agent['id']}/profile-preview", headers=owner).json()
    assert not any(t.startswith("graph_") for t in profile["tools"])
    assert "fact tools" not in profile["prompt"]


def test_graph_tool_call_under_a_graph_none_agent_is_refused(seeded_app_both, graph_switch_on, agent_principal_for):
    principal = agent_principal_for(graph_mode="none")
    resp = principal.call_mcp_tool("graph_search", {"query": "acme"})
    assert resp.status_code == 403 and resp.json()["error"] == "graph_disabled_for_agent"


def test_graph_mode_none_without_a_system_prompt_drops_the_default_template_graph_section(seeded_app_both, graph_switch_on):
    client, owner = seeded_app_both.client, seeded_app_both.admin
    agent = client.post("/api/v1/agents", json={"slug": "plain-no-graph", "name": "Plain", "system_prompt": "", "graph_mode": "none"}, headers=owner).json()
    workspace = client.get(f"/api/v1/agents/{agent['id']}/profile-preview", headers=owner).json()
    assert "Knowledge graph" not in workspace["prompt"]


def test_graph_mode_all_keeps_graph_tools(seeded_app_both, graph_switch_on):
    client, owner = seeded_app_both.client, seeded_app_both.admin
    agent = client.post("/api/v1/agents", json={"slug": "with-graph", "name": "With graph"}, headers=owner).json()
    assert agent["graph_mode"] == "all"
```

Before writing these, find the real fixture names and the preview route in the agents test file (`grep -rn "def seeded_app_both\|profile" tests/test_agents*.py`) and adapt the three tests to them. Keep the four behaviours: the tools and prompt section are withheld, including for an agent with no `system_prompt` that runs on the default workspace template, a direct call is refused, and the default is `all`. If no preview route exists, assert on the rendered workspace prompt the session runner builds for that agent instead.

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_agents_api.py -k graph_mode -q`
Expected: FAIL (`graph_mode` unknown field, or graph tools present)

- [ ] **Step 3: Implement**
  1. Write the Alembic revision, adding the column with its default and check constraint. Then run `scripts/dev/renumber_migration.py` after merging `main`.
  2. Add the SQLAlchemy column in `src/db_pg.py`.
  3. Add `"graph_mode": ("graph", "graph")` to `_MODE_FIELD_TO_SCOPE`, so the scope snapshot records it.
  4. Add `graph_enabled_for(agent_row)`. Replace the bare `_facts_rails_enabled()` checks that decide the rails and the graph prompt section for an agent's run with `graph_enabled_for(agent_row)`. Also pass it into the default workspace template's context: where `src/claude_md.py` sets `graph.enabled` for a session spawned for an agent with an empty `system_prompt` (`build_profile` returns `None` there), use `graph_enabled_for(agent_row)` instead of the switch.
  5. Add `request_agent_id(request, user) -> str | None` that returns the agent bound to the request by either credential: the `AgentPrincipal`'s `agent_id` (an agent session) or `agent_id_from_request(request)` (a durable agent PAT, which resolves to the owner's plain user dict and is never an `AgentPrincipal`). In `app/api/mcp/foundation_tools.py`, where `graph_*` tools are gated on the switch, and as one shared dependency on both routers in `app/api/graph.py` (`router` and the retired-path `legacy_router` under `/api/facts`, which declares its own dependencies), refuse when that agent has `graph_mode == 'none'`, with a typed `403 {"error": "graph_disabled_for_agent"}`, and omit the tools from that request's tool list. Both credential kinds get a test: the agent-session principal and an agent PAT. Check `_agent_pat_path_allowed` in `app/auth/pat_resolver.py` to see which graph surfaces an agent PAT can reach today, and gate every one of them.
  6. Accept `graph_mode` on agent create and update in the API models. Add `--graph-mode all|none` to `agnes agent create` and `agnes agent update`.
  7. Describe the setting on the agent-profile page under `app/user_docs/`.
  8. Write the changelog fragment:

  ```markdown
  ### Added
  - Agent profiles have a graph mode. Set it to `none` to keep one agent from using the fact graph's tools and instructions while the instance keeps the graph on for everyone else.
  ```

- [ ] **Step 4: Run the tests and the guards**

Run: `.venv/bin/pytest tests/test_agents_api.py -k graph_mode -q && python3 scripts/verify_syncmap.py && .venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`
Expected: pass. The sync-map names the CLI, API reference and audit-posture rows a new field touches; fix each one it lists.

- [ ] **Step 5: Commit**

```bash
git add migrations/versions src/db_pg.py app/chat/agent_profile.py app/api/mcp/foundation_tools.py app/api cli/commands/agent.py app/user_docs changelog.d/agent-graph-mode.md tests
git commit -m "feat(agents): per-agent graph mode, so one agent can run without the fact graph"
```

---

### Task 8: The A4g− arm

**Files:**
- Modify: `scripts/eval/run_eval.py` (`A4g-` as a second `AgnesArm` with its own slug)
- Delete: `scripts/eval/run_p_ablation.py` (its role is now A4g−; check `grep -rn run_p_ablation` for references first)

**Interfaces:**
- Consumes: `AgnesArm`, `graph_mode` (Task 7).
- Produces: records under `runs/<round>/A4g-/`, with the same `raw["tool_results"]` as A4.

- [ ] **Step 1: Add the arm.** `build_executor("A4g-", cfg)` returns `AgnesArm` with `arm="A4g-"` and `agent_slug` taken from `cfg["agent_slug"]`. Before the round starts, `run_eval run` reads that agent through `GET /api/v1/agents/{slug}` and refuses to start unless its `graph_mode` is `none`. It likewise refuses unless A4's agent has `graph_mode` `all` and the same model pin.
- [ ] **Step 2: Verify locally.** Create two local agents (`all` and `none`) on the bench stack, run one question with `--max-usd 1`, and check that the A4g− record's `raw.tool_results` holds no `graph_*` tool. This spends money: only after approval.
- [ ] **Step 3: Commit**

```bash
git add scripts/eval/run_eval.py
git rm scripts/eval/run_p_ablation.py
git commit -m "eval: A4g- arm runs the graph-off agent; retire the manual switch-flip ablation"
```

---

## Running Test A (after the cards land and the lock is committed)

```bash
python -m scripts.eval.run_eval run --config <private>/run_config.yaml --lock <private>/protocol.lock --max-usd <approved>
python -m scripts.eval.run_eval judge --lock <private>/protocol.lock --runs <private>/runs --max-usd <approved>
python -m scripts.eval.run_eval audit-sheet --lock <private>/protocol.lock --runs <private>/runs --out <private>/audit.md
python -m scripts.eval.run_eval decide --lock <private>/protocol.lock --runs <private>/runs --audit <private>/audit.md
```

The first two commands, with their estimates and run counts, go to the brain coordinator for approval before they run.
