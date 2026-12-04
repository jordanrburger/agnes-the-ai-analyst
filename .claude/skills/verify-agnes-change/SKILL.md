---
name: verify-agnes-change
description: Verification loop for a change in this repo — run the deterministic sync-map + guard checks, fix what fails, re-run until clean, and only then spend an LLM review. Use before claiming a change is done, before committing, and before opening or updating a PR.
allowed-tools: Bash, Read, Edit, Grep
---

# verify-agnes-change

A verification loop: check your own work, fix what fails, check again. Stop only
when a gate passes — never because you ran out of patience with it.

The gates are ordered by **cost, cheapest first**. That ordering is the whole
point: every finding a script can produce is a finding an LLM reviewer should
never have to spend tokens on. `/agnes-review` is the last gate, and by the time
it runs it should only be looking at things that need judgment — architecture,
coupling, whether an abstraction earns its keep.

## The loop

For each gate in order:

1. Run the command.
2. If it fails → fix the cause, then **re-run that same gate**. Do not advance.
3. When it passes, move to the next gate.

Fixing a later gate can break an earlier one. If you edit code after gate 2,
restart from gate 1 — it costs seconds.

Never report a gate as passing from memory or inference. Paste the command's
actual output. If you did not run it, say so.

## Gate 1 — sync-map (instant, no venv)

```bash
python3 scripts/verify_syncmap.py
```

Covers the `CONTRIBUTING.md` sync-map rows that have **no CI guard**: an
unregistered `ResourceType`, a missing `changelog.d/` CHANGELOG fragment, a new
boolean scope flag, `query_mode='remote'` without `_remote_attach`, and (as a
WARN) a new entity-scoped endpoint with no authz dependency.

- Exit 1 = at least one BLOCKING finding. Fix it; these are all mechanical.
- WARN findings need a decision, not obedience. An entity-scoped route that
  authorizes inside the handler body is fine — confirm that it does, then move
  on. Say in your summary which WARNs you cleared and why.
- Exit 2 = the verifier could not run (bad base ref, not a git repo). That is a
  broken gate, not a pass.

Default base is the merge-base with `origin/main`. Use `--base HEAD` to check
only uncommitted work mid-task, and `--json` when you want to process findings
programmatically.

## Gate 2 — the guards your diff touches

These are static (AST/inspection) but not free — pick by what you changed
instead of running all of them:

| You touched | Run |
|---|---|
| `src/repositories/`, `src/db.py`, `migrations/` | `tests/db_pg/test_repo_method_parity.py tests/test_repository_registry.py tests/test_backend_split_guard.py tests/test_db_schema_version.py` |
| `app/api/`, `app/auth/` | `tests/test_route_auth_guard.py tests/test_documentation_api_triple_surface.py tests/test_api_docs_coverage.py` |
| `cli/`, MCP tools | `tests/test_cli_api_parity.py tests/test_mcp_tool_parity.py` |
| `app/web/`, templates | `tests/test_design_system_contract.py` |
| `connectors/` | `tests/test_verify_syncmap.py` plus the connector's own tests |

A red migration check (`DuplicateTable`, `KeyError` on a revision,
`migration-reparented`, head order, roundtrip) or a boot refused on an unknown
revision: use the table in `docs/migrations.md` → *A revision on more than one
branch* before editing any `down_revision`.

```bash
.venv/bin/pytest <selected files> --tb=short -q
```

These guards are ratchets. When one fails on a *pre-existing* entry rather than
your change, do not widen its allow-list to make it quiet — that converts a
guard into decoration. Confirm on a clean tree (a detached worktree at
`origin/main` — never a bare `git stash`, the stash stack is shared across
worktrees) and note it.

## Gate 3 — the tests for the behavior you changed

A linked worktree gets its own `.venv`, synced from `uv.lock`, from the
`SessionStart` hook (`scripts/dev/worktree-link-shared.sh`). If it is still
missing (`uv` was not on `PATH`, or the hook did not run), run that script on
the worktree, or create the venv with the install line in `CONTRIBUTING.md` →
*Dependencies — `uv.lock` is what ships*, before running a lane. A stub `.venv`
with no `bin/` (left by an earlier `uv run`) is left alone: `rm -rf .venv` in
the worktree first. The post-edit quality hook
runs `ruff --fix` and format over the whole edited file, so check `git diff` for
changes you did not make before committing.

One lane, the smoke lane. **It is not the full suite** — CI runs the smoke set
and the impacted lane on the PR, a stratified ~30% sample of the touched areas
there when the diff is too broad to target (never the full suite on a PR unless
someone adds the `full-ci` label), and the full suite in the merge queue.
Running a broad suite locally as well is what turns a two-line fix into a
two-hour merge.

```bash
.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q
```

- **`--lane smoke`** runs the curated smoke set (`SMOKE_TESTS` plus the
  always-run guards and repo-wide gates in `scripts/dev/impacted_tests.py`):
  the app boots and serves, the route parity sweeps, the OpenAPI snapshot and
  API design rules, the CLI help and CLI↔API parity, the audit and registry
  guards. One to two minutes at `-n 4`; it is never too broad to run.
- **`--lane impacted`** is the opt-in for the test files your branch's diff
  plausibly touches (it always includes test files you edited):
  `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`.
  When the diff is too broad to target — a merge magnet like `src/db.py`, or a
  match set covering more than a quarter of the suite's runtime — it stops
  before collection and says why; run the smoke lane and push.
  `python3 scripts/dev/impacted_tests.py --json` shows the selection and the
  reason without running anything.
- **The fast lane and the whole suite** stop the same way outside CI. They are
  not local gates; `--broad-local` runs one anyway, for reproducing a CI failure
  a narrower run will not show.

It prints the lane in the pytest header and a kept/deselected line in the
summary. Quote that line, not just "green": a lane passing is a different claim
from the suite passing, and the difference is the whole point of the gate.

Your `git push`, `gh pr create` and `gh pr ready` then pass the pre-push gate
(`scripts/dev/pre_pr_guards.py`): the guards lane plus the inline-style ratchet,
the suite CPU budget, ruff and the web precheck, each only when the diff
touches its area, each within `check_timeout_seconds` in `pyproject.toml`, on
the commit the command sends. Commit and push in separate commands: `git commit
&& git push` is refused, since the gate cannot check a commit that does not
exist yet. A failing check refuses the command; fix it and run the command again rather
than reaching for `AGNES_SKIP_PRE_PR_GUARDS=1`, which is logged. A check
reported NOT RUN (time limit, no `.venv`, `web/node_modules` not on the
branch's pinned versions) did not run: fix the environment if you can, since
CI will run it. `CONTRIBUTING.md` → *Verification loop* has the table.

Failures in code you touched: fix before pushing. Failures unrelated to your
diff: confirm they reproduce on a clean branch (a detached worktree at
`origin/main`, never a bare `git stash`), note them in the PR body, do not
block on them.

**Run the full suite locally only when** CI is red and the failure will not
reproduce under a narrower run — with `--broad-local` and `-n 4`. A merge-magnet
change (`src/db.py`, `src/repositories/__init__.py`, `tests/conftest.py`,
`app/main.py`, `pyproject.toml`) gets a sample of every area from CI on the PR
and the full suite in the merge queue without asking. "I want to be sure" is not a reason — CI is already computing that
answer, in parallel, for free.

For a behavior change, drive the requested scenario through its normal entry
point on the integrated candidate before marking the PR ready. Use a local
instance (`verify-agnes-app`) when it reproduces the relevant conditions. A UI
change is verified through the UI-change flow
([`agnes-ui-flow`](../agnes-ui-flow/SKILL.md)); `gh pr ready` waits for it.
Use a test deployment of the candidate when the outcome depends on an external
integration, deployment wiring or other condition the local run cannot reproduce;
which instance that is and who agrees to it:
[`CONTRIBUTING.md` → Dev workflow](../../../CONTRIBUTING.md#dev-workflow), step 2.
Record the revision, environment, action and observed result in the PR. Fix
failures on the same PR and repeat the affected scenario; a later commit that
changes behavior repeats it too.

When the change alters behaviour a `tests/remote/` test asserts (find them with
`grep -rn '<route path, command or switch>' tests/remote`), update those tests in
the same PR and run those tests against the local instance with the settings
the daily run uses ([`docs/RELEASING.md`](../../../docs/RELEASING.md), *Scope*:
`AGNES_RC_LLM=1` for an `llm` test outside `tests/remote/codex/`, `AGNES_RC_VOLUME=heavy`
for a `heavy` one; `AGNES_RC_SADPATH=1`, `AGNES_RC_DISPOSABLE=1` and a real-model
`codex` `llm` test are local opt-ins for probes the daily run excludes, a disposable
one only on a throwaway instance), plus `AGNES_RC_URL`,
`AGNES_RC_TOKEN` (an admin PAT) and an `AGNES_RC_RUN_ID` of letters and digits that
you keep, so `tests/remote/_purge.py` can remove what an interrupted run left:
`.venv/bin/pytest -m remote -p no:xdist -rs tests/remote/<file>::<test>`. `-m remote`
overrides the default marker expression in `pytest.ini`, which deselects the suite.
The selected test must pass, not skip; one that reproduces a confirmed defect
recorded in `tests/remote/known_issues.yaml` must xfail the recorded way.
The daily release regression otherwise reports the intended change as a
regression ([`docs/RELEASING.md`](../../../docs/RELEASING.md#keeping-the-suite-in-step-with-the-product)).

## Gate 4 — review (judgment only)

```
/agnes-review
```

Only now. Gates 1–3 have already removed everything mechanical, so treat any
finding here that a script could have caught as a gap in gate 1 — and say so, so
the check gets added rather than re-litigated by hand next time.

Then apply the repo's standing review rules: fix findings, resolve the
corresponding review threads, and re-run this loop from gate 1 before merge.

## When a gate has no check

If you find yourself hand-verifying the same invariant twice, it belongs in
`scripts/verify_syncmap.py`, not in your working memory. The bar for adding one:
it must be decidable from the diff without judgment, and it must fail loudly
with `file:line` and the mirror surface that is missing. Add the detector plus
its tests in `tests/test_verify_syncmap.py` — both positive and negative cases,
so the next person can tell a real rule from a lucky regex.

Rules that genuinely need judgment stay with the reviewers. Do not turn a
reviewer into a linter, or a linter into a reviewer.
