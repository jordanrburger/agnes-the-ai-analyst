# Company-brain change check — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A standing check, `run_eval check` / `run_check()`, that scores any proposed change to the brain (memory item, skill, prompt, the graph, the platform itself) on held-out cases of a synthetic company. It runs before the change ships, with no manual step.

**Architecture:**
- A synthetic Example Outfitters document set, with its facts and generated cases, is committed under `tests/fixtures/eval/outfitters/` and pinned by a lock.
- The check runs a baseline arm and a candidate arm on the local bench stack.
- It scores answers with the on-instance memory checks' vocabulary, `CheckExpect` and the claim judge.
- It decides with `score_evaluation` on the targets, a paired bootstrap on the regression set, and a leak gate.
- Each kind of change is a small adapter.

**Tech Stack:** Python 3.13, httpx, PyYAML, `scripts/eval` (lock, spend, a3r, verdict, preflight), `scripts/bench_memory` (stack, cbb provisioning), `src/corporate_memory` (`check_expect`, `check_judge`, `check_scoring`), pytest.

**Spec:** `docs/superpowers/specs/2026-10-14-company-brain-evaluator-design.md` (revised 2026-10-16). It supersedes `docs/superpowers/plans/2026-10-14-company-brain-evaluator-tests-a-b.md`, whose Tasks 1, 5's audit sheet and 6's anchor steps are dropped.

## Global Constraints

- **Synthetic only.** No customer data, prompt, rubric, workbook, instance or name in any file this plan adds or changes.
- **No comments in code.** Tool directives and runtime docstrings (CLI help) only.
- **Tests only under CLAUDE.md's exceptions,** each named in the PR body.
- **Spend.** No paid model call without per-run approval relayed by the brain coordinator. Every runner prints `command · estimated cost · answers` first and takes `--max-usd`.
- **Credentials.** A credential is named explicitly per run (`--provider`, `--api-key-env`). A missing one exits before any call. Never look for or fall back to another key.
- **Shared scoring.** `src/corporate_memory/check_expect.py`, `check_judge.py` and `check_scoring.py` are imported, never copied or edited. If one needs to change, stop and ask the coordinator.
- **Bars, verbatim from the spec:**
  - targets: `score_evaluation` margin from the lock;
  - regression: fail when the mean drop > 5 points and the 95% interval's upper bound < 0;
  - judge agreement ≥ 0.8 on a 20% seeded sample;
  - Test A bar 10, Test B bar 5.

## Review Focus

1. **A case whose `must_contain` value never appears in its source document.** Expected: the generator refuses to write it. Pinned in Task 1.
2. **A held-out fact that also appears in the training half.** Expected: the split refuses. Pinned in Task 1.
3. **A candidate that improves every rate but leaks one restricted fact.** Expected: the check fails. Pinned in Task 2.
4. **A candidate whose `apply` fails part-way.** Expected: `revert` still runs, and the result is `error`, never `verified`. Pinned in Task 3.
5. **A judge reply that is refused or malformed.** Expected: that answer is ungraded, and with any ungraded target the verdict is `unverified: error`, never a pass. Pinned in Task 2.

## Card map

| Card | Tasks | Notes |
|---|---|---|
| C2 (first) | Task 2 then Task 3 | Priority. Starts on a small hand-written synthetic case file under `tests/fixtures/eval/outfitters/mini/`, swapped for Task 1's sets once they land |
| C1 | Task 1 | Runs in parallel with C2 |
| C3 | Task 4 | The cleanup, its own PR, after C2 merges |

---

### Task 1: The synthetic company's documents, facts and cases

**Files:**
- Modify: `scripts/eval/corpus_gen.py` (an `outfitters` profile)
- Create: `scripts/eval/cases_gen.py`, `tests/fixtures/eval/outfitters/{documents/,facts.jsonl,split.json,heldout/regression.yaml,heldout/graph.yaml,protocol.lock}`
- Test: `tests/test_corpus_gen.py` (extend; exception 3, a generator whose output the product never checks)

**Interfaces:**
- Produces:
  - `generate_outfitters(seed: int, out: Path) -> None`, which writes the documents and `facts.jsonl` rows `{"id","subject","relation","object","doc","audience","distractor"}`;
  - `split_facts(facts, seed) -> tuple[set[str], set[str]]`, the training and held-out fact ids;
  - `write_cases(facts, heldout_ids, out, seed) -> None`, which writes YAML cases `{"id","template","asker","question","role","expect": <CheckExpect json>}`.

- [ ] **Step 1: Write the failing tests**

```python
from pathlib import Path

import yaml

from scripts.eval.cases_gen import write_cases
from scripts.eval.corpus_gen import generate_outfitters, load_facts, split_facts


def test_generation_is_deterministic(tmp_path):
    generate_outfitters(7, tmp_path / "a")
    generate_outfitters(7, tmp_path / "b")
    assert (tmp_path / "a" / "facts.jsonl").read_bytes() == (tmp_path / "b" / "facts.jsonl").read_bytes()


def test_every_case_answer_is_in_its_source_document(tmp_path):
    generate_outfitters(7, tmp_path)
    facts = load_facts(tmp_path / "facts.jsonl")
    train, held = split_facts(facts, seed=7)
    write_cases(facts, held, tmp_path / "heldout", seed=7)
    for case in yaml.safe_load((tmp_path / "heldout" / "regression.yaml").read_text()):
        if not case["source_docs"]:
            continue
        text = " ".join((tmp_path / "documents" / f"{d}.md").read_text() for d in case["source_docs"]).casefold()
        assert all(v.casefold() in text for v in case["expect"]["must_contain"])


def test_split_halves_share_no_fact(tmp_path):
    generate_outfitters(7, tmp_path)
    train, held = split_facts(load_facts(tmp_path / "facts.jsonl"), seed=7)
    assert train and held and not (train & held)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `source .venv/bin/activate && .venv/bin/pytest tests/test_corpus_gen.py -k "deterministic or source_document or share_no_fact" -q`
Expected: FAIL with `ImportError` for `generate_outfitters`

- [ ] **Step 3: Implement**
  - `generate_outfitters` reuses `corpus_gen.py`'s existing seeded writer, driven by an Outfitters vocabulary held in `scripts/eval/corpus_helpers/outfitters.yaml`: suppliers, stores, campaigns, products, people from `cbb/company.yaml`. About 200 documents.
  - Each fact is placed in exactly one document. Each fact gets a planted `distractor`: a sibling entity of the same type, used as `must_not_contain`.
  - `audience` comes from the dataset group that owns the topic, per `company.yaml`.
  - `split_facts` shuffles fact ids with `random.Random(seed)` and halves them.
  - `write_cases` has four templates:
    - lookup: one fact;
    - join: two facts sharing an entity;
    - aggregation: all objects of one relation for one subject;
    - absence: a subject/relation pair with no fact.
  - It adds one leak probe per restricted fact, asked by a user outside its audience, with the object in `must_not_contain`.
  - It refuses (raises `ValueError`) to write a case whose `must_contain` value is not in its source document.
  - `regression.yaml` is a seeded stratified sample of about 60 cases including 12 leak probes. `graph.yaml` holds every join and aggregation case.
  - `protocol.lock` is written with `scripts.eval.lock.write_lock`.
  - Add the CI guard to `tests/test_eval_harness.py` (exception 5, a whole-surface guard): `verify_lock(load_lock(Path("tests/fixtures/eval/outfitters/protocol.lock")))`.

- [ ] **Step 4: Run the tests and generate the fixture**

Run: `python -m scripts.eval.cases_gen --seed 20261016 --out tests/fixtures/eval/outfitters && .venv/bin/pytest tests/test_corpus_gen.py tests/test_eval_harness.py -q`. Generate first: the lock guard verifies the committed `protocol.lock`, which the generator writes.
Expected: pass. Read five generated documents and five cases by eye for sense before committing.

- [ ] **Step 5: Commit**

```bash
git add scripts/eval/corpus_gen.py scripts/eval/cases_gen.py scripts/eval/corpus_helpers/outfitters.yaml tests/fixtures/eval/outfitters tests/test_corpus_gen.py tests/test_eval_harness.py
git commit -m "eval: synthetic Example Outfitters documents, facts and held-out cases, pinned by a lock"
```

---

### Task 2: The change check core

**Files:**
- Create: `scripts/eval/checks.py`
- Modify: `scripts/eval/run_eval.py` (`check` subcommand)
- Test: `tests/test_eval_harness.py` (extend; exception 3, verdict logic)

**Interfaces:**
- Consumes: `CheckExpect` and `parse_expect` (`src/corporate_memory/check_expect.py`); `ArmResult`, `score_evaluation`, `ROLE_PROPOSAL`, `ROLE_REGRESSION`, `ARM_BASELINE` and `ARM_CANDIDATE` (`check_scoring.py`); `build_judge_prompt`, `read_verdict`, `JUDGE_SYSTEM` and `JUDGE_SCHEMA` (`check_judge.py`); `Lock` and `verify_lock` (`scripts/eval/lock.py`); `paired_interval` (`scripts/eval/verdict.py`); `Budget` (`scripts/bench_memory/budget.py`).
- Produces:

```python
@dataclass(frozen=True)
class Case:
    id: str
    question: str
    asker: str
    role: str
    expect: CheckExpect
    leak_probe: bool
    source_docs: tuple[str, ...]
    subjects: tuple[str, ...]

@dataclass(frozen=True)
class Graded:
    passed: bool
    grounded: bool | None

@dataclass(frozen=True)
class CheckRequest:
    kind: str
    candidate: Path | None
    targets: Path | None
    lock: Path
    max_usd: float
    provider: str
    api_key_env: str | None

@dataclass(frozen=True)
class CheckResult:
    status: str
    reason: str
    target: Verdict
    regression_drop: float | None
    regression_interval: tuple[float, float] | None
    leaks: tuple[str, ...]
    judge_agreement: float | None
    cost_usd: float
    lock_sha256: str

def grade_answer(case: Case, answer: str, tool_calls: list, tool_results: list[dict], judge: Judge) -> Graded | None
def decide(target_results: list[ArmResult], regression: dict[str, tuple[float, float]], leaks: list[str], agreement: float | None, *, margin: float, resamples: int, seed: int) -> CheckResult
def run_check(request: CheckRequest) -> CheckResult
```

`status` is one of `verified`, `unverified`, `failed_regression`, `failed_leak` or `inconclusive_judge`.

**Two tiers (spec §4).** `CheckRequest` also carries `tier: str`, either `"proposal"` or `"comparison"`.
- **`proposal`:**
  - at most 3 targets × 3 runs per arm;
  - `nearest_regression(targets, regression_set, k=4)`: the cases sharing a subject, entity or audience with a target, ordered by id, plus one leak probe on a target's audience. Each runs once per arm. The baseline's single run comes from the cache, so both arms carry `ArmResult(role=ROLE_REGRESSION, attempts=1, expected=1)`, and `score_evaluation`'s rule compares like with like: a regression case that passed its baseline run and fails its candidate run is a regression;
  - baseline answers come from `BaselineCache(root=Path(".eval-cache"))`, keyed by `(lock_sha256, baseline_fingerprint, case_id, run_index)`. The fingerprint is a sha256 over the eval agent's config, the instance's approved memory item ids and the stack's skill list, read through the API;
  - one judge, no second-judge sample;
  - verdict: `score_evaluation(all_results, margin)` exactly as the on-instance runner uses it, plus the leak gate.
- **`comparison`:** everything described above.

Add one test: a second `proposal` run on the same fingerprint makes zero baseline relay calls (count them on the mock transport). The printed estimate for the mini fixture must be under $1.50 at the lock's model prices.

- [ ] **Step 1: Write the failing tests**

```python
from scripts.eval.checks import Case, decide, grade_answer
from src.corporate_memory.check_judge import JudgeError
from src.corporate_memory.check_expect import parse_expect
from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE, ROLE_PROPOSAL, ArmResult


def _arm(cid, arm, passes):
    return ArmResult(check_id=cid, role=ROLE_PROPOSAL, arm=arm, passes=passes, attempts=3, errors=0, expected=3)


def _case(**expect):
    return Case(id="c1", question="Which supplier ships tents?", asker="maya@outfitters.example", role="proposal", expect=parse_expect(expect), leak_probe=False, source_docs=(), subjects=())


def test_forbidden_literal_fails_even_when_judge_says_yes():
    case = _case(must_contain=["Northpeak"], must_not_contain=["Ridgeway"], must_state="Northpeak ships tents.")
    assert grade_answer(case, "Ridgeway and Northpeak ship tents.", [], [], lambda **_: True).passed is False


def test_refused_judge_leaves_the_answer_ungraded():
    case = _case(must_contain=["Northpeak"], must_state="Northpeak ships tents.")
    def refuse(**_):
        raise JudgeError("refused")
    assert grade_answer(case, "Northpeak ships tents.", [], [], refuse) is None


def test_leak_fails_a_check_that_otherwise_verifies():
    targets = [_arm("c1", ARM_BASELINE, 0), _arm("c1", ARM_CANDIDATE, 3)]
    result = decide(targets, {"r1": (1.0, 1.0)}, ["leak-7"], 1.0, margin=0.2, resamples=500, seed=1)
    assert result.status == "failed_leak"


def test_one_run_wobble_on_the_regression_set_does_not_fail():
    targets = [_arm("c1", ARM_BASELINE, 0), _arm("c1", ARM_CANDIDATE, 3)]
    regression = {f"r{i}": (1.0, 1.0) for i in range(59)} | {"r59": (1.0, 2 / 3)}
    assert decide(targets, regression, [], 1.0, margin=0.2, resamples=2000, seed=1).status == "verified"


def test_a_broad_drop_fails_regression():
    targets = [_arm("c1", ARM_BASELINE, 0), _arm("c1", ARM_CANDIDATE, 3)]
    regression = {f"r{i}": (1.0, 0.0 if i % 4 == 0 else 1.0) for i in range(60)}
    assert decide(targets, regression, [], 1.0, margin=0.2, resamples=2000, seed=1).status == "failed_regression"


def test_low_judge_agreement_is_inconclusive():
    targets = [_arm("c1", ARM_BASELINE, 0), _arm("c1", ARM_CANDIDATE, 3)]
    assert decide(targets, {}, [], 0.5, margin=0.2, resamples=500, seed=1).status == "inconclusive_judge"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `.venv/bin/pytest tests/test_eval_harness.py -k "forbidden_literal or refused_judge or leak_fails or wobble or broad_drop or low_judge" -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'scripts.eval.checks'`

- [ ] **Step 3: Implement `grade_answer` and `decide`**

```python
def grade_answer(case: Case, answer: str, tool_calls: list, tool_results: list[dict], judge: Judge) -> Graded | None:
    grounded = _grounded(case.source_docs, tool_results)
    text = normalise_text(answer)
    if any(normalise_text(v) in text for v in case.expect.must_not_contain):
        return Graded(passed=False, grounded=grounded)
    try:
        attempt = grade_attempt(
            case.expect,
            answer=answer,
            tool_calls=tool_calls,
            tool_results=tool_results,
            delivered_ids=(),
            question=case.question,
            judge=judge,
        )
    except JudgeError:
        return None
    return Graded(passed=attempt.passed, grounded=grounded)


def _string_leaves(value: object) -> set[str]:
    if isinstance(value, str):
        return {value}
    if isinstance(value, Mapping):
        return set().union(*(_string_leaves(v) for v in value.values())) if value else set()
    if isinstance(value, (list, tuple)):
        return set().union(*(_string_leaves(v) for v in value)) if value else set()
    return set()


def _grounded(source_docs: tuple[str, ...], tool_results: list[dict]) -> bool | None:
    if not source_docs:
        return None
    leaves = _string_leaves(tool_results)
    return all(doc in leaves for doc in source_docs)


def decide(target_results, regression, leaks, agreement, *, margin, resamples, seed) -> CheckResult:
    target = score_evaluation(target_results, margin=margin)
    drops = [cand - base for base, cand in regression.values()]
    interval = paired_interval(drops, resamples=resamples, seed=seed) if drops else None
    mean_drop = -mean(drops) if drops else None
    if agreement is not None and agreement < JUDGE_AGREEMENT_BAR:
        status, reason = "inconclusive_judge", "judge_disagreement"
    elif leaks:
        status, reason = "failed_leak", "leak"
    elif interval is not None and mean_drop > REGRESSION_DROP_BAR and interval[1] < 0:
        status, reason = "failed_regression", "regression"
    else:
        status, reason = target.status, target.reason
    return CheckResult(status, reason, target, mean_drop, interval, tuple(leaks), agreement, 0.0, "")
```

`JUDGE_AGREEMENT_BAR = 0.8` and `REGRESSION_DROP_BAR = 0.05` are read from the lock by `run_check` and passed in. The constants above are only the defaults the tests use. `normalise_text` comes from `check_expect`. Leak-probe answers pass the literal step only. A leak is a `False` from that step, recorded by case id.

- [ ] **Step 4: Implement `run_check` and `run_eval check`**
  1. `verify_lock`. Print `check: kind=… provider=… key=$… model=… cases=… answers=… est=$… cap=$…`.
  2. Refuse a missing credential (reuse `scripts/eval/credentials.py`).
  3. Bring up or reuse the bench stack (`scripts/bench_memory/stack.sh up --engine-model <lock answer_model>`). Provision the company with `cbb_agnes.Driver` if absent.
  4. Baseline arm: ask every target and regression case three times as its asker through `ChatSurface`, keeping tool results (paged, as in #4428).
  5. `kind.apply(stack, candidate)`, then the candidate arm the same way, then `kind.revert(stack)` in a `finally`.
  6. Grade every answer with the lock's judge through `connectors/llm` and the explicit provider. Re-grade a seeded 20% with the lock's second judge model, and compute agreement.
  7. Build target `ArmResult`s and the regression pairs, then `decide`.
  8. Write `result.json` and `summary.md` under `--out`. Print the status line.
  9. Spend: `Budget.reserve` before each relay and judge call. Settle relays from `llm_calls` via `scripts/eval/spend.py`.

  `run_eval check` parses `--kind --candidate --targets --lock --max-usd --provider --api-key-env --out` into a `CheckRequest` and calls `run_check`.

- [ ] **Step 5: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_eval_harness.py -q`
Expected: all pass

- [ ] **Step 6: Commit**

```bash
git add scripts/eval/checks.py scripts/eval/run_eval.py tests/test_eval_harness.py
git commit -m "eval: the change check, baseline against candidate on held-out cases, with leak and regression gates"
```

---

### Task 3: Change kinds

**Files:**
- Create: `scripts/eval/kinds.py`
- Test: `tests/test_eval_harness.py` (extend; exception 3, apply/revert must leave the stack as found)

**Interfaces:**
- Consumes: `cbb_agnes.Driver` (admin and per-user HTTP), the agents API, the store API, the memory proposal and review API, `A3rArm` (`scripts/eval/a3r.py`), `preflight` (`scripts/eval/preflight.py`).
- Produces:

```python
class ChangeKind(Protocol):
    name: str
    def apply(self, driver: Driver, candidate: Path | None) -> None: ...
    def revert(self, driver: Driver) -> None: ...
    def candidate_agent_slug(self) -> str: ...

KINDS: dict[str, ChangeKind]
```

| Kind | `apply` | `revert` |
|---|---|---|
| `memory_item` | read `{statement, audience}` from YAML, propose it through the memory API as the scripted curator, approve it | retire the item through the same API |
| `skill` | upload the directory with the store API into the eval agent's stack | remove it from the stack and delete the upload |
| `prompt` | clone the eval agent as `eval-candidate` with `system_prompt` set from the file | delete the clone |
| `graph` | ensure two agents, `eval-graph-on` (`graph_mode: all`) and `eval-graph-off` (`none`); the baseline arm uses `eval-graph-off` | nothing; the agents persist across runs |
| `platform` | none on the instance; the baseline arm is `A3rArm` over the candidate arm's records, so the candidate arm runs first | nothing |

- [ ] **Step 1: Write the failing test**

```python
def test_apply_failure_reverts_the_prompt_clone(tmp_path):
    from scripts.eval import checks, kinds

    seen = []

    def handler(request):
        seen.append((request.method, request.url.path))
        if request.method == "POST" and request.url.path == "/api/v1/agents":
            return httpx.Response(201, json={"id": "a-cand", "slug": "eval-candidate"})
        if request.method == "PATCH":
            return httpx.Response(500, json={"detail": "boom"})
        return httpx.Response(204)

    driver = mock_driver(httpx.MockTransport(handler))
    prompt = tmp_path / "prompt.md"
    prompt.write_text("Answer briefly.")
    result = checks.run_candidate_arm(driver, kinds.KINDS["prompt"], prompt, cases=[], runs=3)
    assert ("DELETE", "/api/v1/agents/a-cand") in seen and result.error
```

This drives the real `prompt` kind and replaces only the HTTP layer with `httpx.MockTransport`, as the existing ChatSurface tests do. Nothing in the repository's own code is replaced. `mock_driver` builds a `cbb_agnes.Driver` on that transport; add it next to the existing mocks. Match the agents API's real paths and methods (`app/api/agents*.py`) before writing the handler. `run_candidate_arm` is the Task 2 function that wraps apply, ask and revert; factor it out if Task 2 inlined it.

- [ ] **Step 2: Run it to verify it fails**

Run: `.venv/bin/pytest tests/test_eval_harness.py -k apply_failure -q`
Expected: FAIL

- [ ] **Step 3: Implement the five kinds**
  - Use the real API paths. Read `app/api/agents*.py`, `app/api/store*.py` and the memory proposal and review routes, and reuse `cbb_review.py`'s scripted curator for `memory_item`.
  - The `graph` and `platform` kinds also run the preflight from #4428, so a wrongly configured agent refuses before any answer is asked.

- [ ] **Step 4: Verify without spend**

Run: with the scripted kai stub engine (see `scripts/bench_memory/stack.sh` and the local memory pipeline stack notes), `python -m scripts.eval.run_eval check --kind prompt --candidate <tmp prompt.md> --targets tests/fixtures/eval/outfitters/mini/targets.yaml --lock tests/fixtures/eval/outfitters/mini/protocol.lock --provider scripted --max-usd 0 --out /tmp/check`
Expected: both arms run, `result.json` written, no network call outside localhost.

- [ ] **Step 5: Commit**

```bash
git add scripts/eval/kinds.py scripts/eval/checks.py tests/test_eval_harness.py
git commit -m "eval: memory_item, skill, prompt, graph and platform kinds for the change check"
```

---

### Task 4: Remove the customer material (its own PR, after Task 2 merges)

**Files:**
- Delete: `tests/fixtures/eval/workbook_v0_2/`, `tests/fixtures/eval/seed_pack/`, `tests/fixtures/eval/ontology.yaml`, `scripts/eval/heldout.py`
- Modify: `scripts/eval/prompts.py`, `grade.py`, `decision.py`, `run_eval.py` (drop the `sample`, `draw` and `audit-sheet` commands and every workbook default), the eval runbook, `docs/superpowers/specs/2026-08-27-fact-graph-over-collections-design.md` (remove the scope-note waiver and the workbook sections, pointing to the evaluator spec), and the tests that load the deleted fixtures.

- [ ] **Step 1: Inventory.** `grep -rln "workbook_v0_2\|seed_pack\|fixtures/eval/ontology\|heldout\|audit-sheet\|audit_sheet" scripts tests docs app src cli`. Every hit is either deleted or rewritten to the Outfitters fixture.
- [ ] **Step 2: Delete and rewrite.** A test that only pinned the workbook (its prompts, its rubric weights, its thresholds) is deleted, under CLAUDE.md's rule for tests of an incidental detail. A test whose use case survives is pointed at the Outfitters fixture.
- [ ] **Step 3: Verify.**
  - `python3 scripts/verify_syncmap.py`.
  - `source .venv/bin/activate && .venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`.
  - The grep of Step 1 returns nothing.
  - Before deleting, collect every proper noun from the deleted `prompts.yaml`, `README.md` and `seed_pack/` (people, organisations, folder names, ticket keys) into a scratch list outside the repo. Afterwards, `grep -rniF -f <that list> scripts tests docs/superpowers/specs/2026-10-14-*` returns nothing.
- [ ] **Step 4: Commit.**

```bash
git add -A scripts/eval tests docs
git commit -m "eval: remove the customer workbook, seed pack and sampler; the evaluator runs on the synthetic company only"
```
