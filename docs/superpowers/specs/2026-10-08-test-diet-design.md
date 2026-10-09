# Test diet: one cleanup PR, a test policy, and a CI budget

Date: 2026-10-08. Status: implemented; section 4 (CI guards) dropped by owner decision on 2026-10-09; test lines reduced by 7.6%, not the 45% target.

## Problem

Agents write tests by default, and the repository asks them to. The result is test code that grows faster than the product, costs context and CI time, and mostly breaks for reasons that are not bugs.

Evidence, measured on `origin/main` at `5c538501e6` and GitHub history:

- **Size.** Test code grew from 184k lines (2026-07-01) to about 1.2M lines (2026-10-09), 6.5x in three months. It is 52% of all code lines. 53,555 Python test functions in 3,082 files, plus 137 web test files.
- **Share per PR.** In the last 150 merged PRs the median test share of added code lines is 67%. 73% of PRs are above 50%. The median is 1.96 test lines per production line.
- **What gets written.** In the 18 PRs where tests weigh most, added test lines are:

  | Kind | Share |
  |---|---|
  | API via TestClient | 34% |
  | Postgres / contract | 15% |
  | Mocked unit | 13% |
  | Static guards over template/JS text | 9% |
  | JS run under node | 8% |
  | Pure unit | 0.2% |

  At least 134 of the TestClient lines assert on HTML markup.
- **Brittleness.**
  - 51% of the 2,650 test files added in the last 90 days were modified later.
  - In a sample of 40 edits to existing test lines, 57% were forced by a change that was not a bug fix (copy, markup, refactor, a hardcoded list). Only 15% followed a real behaviour change.
- **Catch value.** In a sample of 48 failed CI runs over 42 days:
  - **Real catches:** 5 real defects plus 1 cross-PR break. They came from whole-surface checks: render-every-page escaping, registry and drift completeness, the Postgres migration e2e, one CLI-under-subprocess test.
  - **Pure unit:** 0 of 6 failures were real; 5 were flaky timing assertions.
  - **Flaky:** 14 of the 48 failures. Two Postgres tests account for 12 failing runs each.
- **Why agents write them.** In the last 40 PRs no review comment (Devin or human) asked for a test, yet 54% of "Fixed" replies added one. The repository tells them to:
  - `CONTRIBUTING.md:10` ("TDD: write the failing test first"),
  - `.claude/agents/agnes-builder.md:15` ("TDD-first"),
  - the `agnes-conventions` playbooks,
  - `agnes-reviewer-parity` ("no own test → BLOCKING"),
  - the CI-enforced per-route registry `tests/db_pg/test_endpoints_smoke.py:6743`,
  - `.claude/rules/frontend-patterns.md:55` ("its own test"),
  - superpowers plans: 110 of 156 plans in `docs/superpowers/plans/` contain TDD steps.
- **Precedent.** `keboola/kuchari-hackaton` ran with "no unit tests by default; a new test must say why running the app is not enough", and deleted 31 test files in one PR (#661). It had no CI guard, and its test volume crept back from 0.13x to 0.33x of code within the same three days.

## Goals and success metrics

Measured 30 days after merge against the baseline below. Commands are in [Measurement](#measurement).

| Metric | Baseline | Target |
|---|---|---|
| Median test share of added code lines per merged PR | 67% | ≤ 33% |
| Test code lines (Python + web test files) | ~1.16M (1.13M Python, ~0.03M web) | −45% or more |
| Full-suite runner time in the merge queue | ~5.3 runner-hours per run | −15% to −20% |
| Quality: smoke rollbacks, RC regression findings, client-reported bugs (TEAG) | 30 days before merge | no increase |

## Non-goals

- Removing tests from CI or the merge queue. The suite gets smaller; the gate stays.
- Thinning API and Postgres integration tests beyond the markup-asserting ones. They carry most of the real catches and most of the CI time. Their growth is stopped by the budget, not by deletion.
- Deleting the frozen DuckDB↔PG pairs or their contract tests. That is a separate effort.
- Coverage or mutation tooling.

## Decisions taken

1. One cleanup PR (approach B), with the rules and CI guards in the same PR.
2. Delete by category, then confirm each candidate file by agent triage. A manifest records every decision.
3. Include web page tests that assert markup, CLI tests via `CliRunner`, and web vitest tests.
4. Remove the "a module no test names runs the full suite" fallback from PR selection.
5. Per-PR test budget: `max(60, 0.5 x added production lines)`, overridable with the `tests-justified` label.
6. Extend the docker-build smoke run to every parameter-free GET page and route.

## Design

### 1. What is deleted and what is protected

**Candidate categories.** A file is a candidate when the majority of its tests fall into one of these categories:

| Category | Files | Functions | Lines | CI time |
|---|---|---|---|---|
| JS run under node by subprocess | 169 | 9.9% | 10.5% | 7.4% |
| Static guards over template, JS or CSS text | 103 | 4.6% | 4.3% | 1.8% |
| Unit tests, pure or mocked, including timing assertions | 847 | 25.4% | 20.7% | 3.7% |
| Web pages via TestClient asserting markup or copy | 143 | 5.8% | 5.8% | 6.5% |
| CLI via `CliRunner` with a mocked API | 113 | 4.1% | 3.2% | 1.5% |
| Web vitest: copy, markup and trivial component tests | up to 126 | — | ~30k lines | — |

The table is the upper bound before triage: about 50% of Python test functions and 45% of Python test lines. In a mixed file, only the tests in a candidate category are candidates.

**Protected, never deleted:**

- Test files named in `CONTRIBUTING.md` (the sync-map guard column), `CLAUDE.md`, `REVIEW.md`, `scripts/ci/ci_scope.py`, `scripts/verify_syncmap.py`, `tests/test_incident_coverage_matrix.py` and `tests/test_contributing_sync_map.py`.
- Security and invariant tests. These are files whose name matches auth, rbac, csrf, escape, grant, secret, principal, access policy, permission, ssrf, injection, sanitize, traversal, containment, token, vault, redact, audit, scope, policy, incident or regression. Triage also keeps any test that asserts such a property, whatever the file is called.
- `tests/db_pg` contract, migration and schema tests.
- `tests/remote` and `tests/e2e`.
- Whole-surface sweeps: render-every-page escaping, registry and drift completeness, route parity sweeps, the OpenAPI snapshot, the API design rules, audit posture.

**Triage criteria.** Agents read each candidate and decide keep or delete. A candidate is kept when it protects one of these:

1. a regression of a bug that actually happened (the test or its history names the bug);
2. a security or adversarial property;
3. non-obvious logic that running the product does not exercise, such as parsers, SQL validation and rewriting, data transforms in connectors, migrations, and concurrency or atomicity;
4. a contract between two implementations.

Everything else in a candidate category is deleted. When unsure, triage keeps the test and marks it `low-confidence`, so it can be reviewed by hand.

**Manifest.** The manifest is a CSV kept outside the repository, like the tooling that produces it, with these columns:

- `path`,
- `test` (empty for a whole file),
- `category`,
- `decision`,
- `reason` (one sentence),
- `confidence`.

It is the record of why a test is gone.

### 2. Mechanics of the single PR

- **Deletion is generated, not hand-edited.** A one-off script applies the manifest:
  - whole files are removed;
  - tests in mixed files are removed with an AST rewrite;
  - fixtures, helpers and imports left unused in the touched files are removed;
  - ruff fix and format run over the touched files.

  The script stays outside the repository. The PR description says how the manifest was produced.
- **Rebase by regeneration.** Before queueing, the branch is rebased on `main` and the script runs again.
  - Candidate files changed on `main` in the meantime are re-triaged.
  - Other open PRs that edit a deleted file get a modify/delete conflict. Their resolution is to accept the deletion. The team is told this before the PR is queued.
- **Same-PR infrastructure changes:**
  - **CI selection.** `scripts/ci/ci_scope.py:262` no longer returns FULL for a module that no test names. It returns the selected tests plus the repo-wide gates. Merge magnets still run the full suite, and the merge queue still runs the full suite. Re-check `MAX_FILES_PER_TOKEN` and `MAX_SELECTED_TIME_SHARE` (`scripts/dev/impacted_tests.py:70,75`) against the smaller suite.
  - **Durations.** Prune `.test_durations`. Lower the `--min-measured` floors in `.github/workflows/update-test-durations.yml:112-113` to fit the new suite size, otherwise the refresh treats every run as truncated.
  - **Per-route smoke registry.** Replace the hand-written registry in `tests/db_pg/test_endpoints_smoke.py` (`KNOWN_UNTESTED`, `test_every_route_is_covered_or_excluded`) with a generated sweep over every parameter-free route on both backends. Build it on `tests/db_pg/_parity_sweep_util.py`. Remove the matching sync-map row.
  - **Flaky tests.** Fix the two most frequent flaky Postgres tests: the timeout in `tests/db_pg/test_get_status_parity_sweep.py` and the connection count in `tests/db_pg/test_ducklake_pg_catalog.py`.
  - **Smoke run.** `scripts/smoke-test.sh` walks every parameter-free GET page and route from the running image's OpenAPI document, as admin and as analyst, and fails on any 5xx. Today it covers 17 URLs out of 1,004 paths.
  - **Stale references.** Update references to deleted test files in CI scripts, `CONTRIBUTING.md`, `CLAUDE.md` and `.claude/`. Historical plans and specs in `docs/` are left as they are.

### 3. Test policy for agents

A fourth rule is added to "Rules every code change follows" in `CLAUDE.md`. Claude Code reads it, and Codex reads it through `AGENTS.md`. A short form goes into `REVIEW.md` for Devin. The text:

- **Default: no new test.** A change is verified by running it: the existing tests the impacted lane selects, the app, the CLI, the smoke run.
- **A new test is allowed only for:**
  1. a regression of a bug that was actually found, as one test;
  2. a security or adversarial property;
  3. non-obvious logic that running the product does not exercise;
  4. a contract case for an existing frozen DuckDB↔PG pair;
  5. a whole-surface sweep or guard that replaces many tests.

  Extending an existing test is preferred over adding a file. The PR description names the exception used.
- **Never written:**
  - assertions on copy, markup, `id`/`class` or CSS;
  - tests that read template or JS source text;
  - JS run under node from a source slice;
  - wall-clock timing assertions;
  - tests of hardcoded lists or counts;
  - existence-only tests;
  - mocks of the repository's own code;
  - one test per field or variant;
  - docstrings narrating a test's history.
- **A test that fails because of an intended change that is not a bug fix is deleted, not rewritten.** Protected tests are the exception.
- **This overrides** superpowers `test-driven-development` and the TDD steps in `writing-plans`, `executing-plans` and `subagent-driven-development`. Plans contain no test tasks outside the exceptions above.

Agent kit changes:

| File | Change |
|---|---|
| `.claude/agents/agnes-builder.md` | "TDD-first" (line 15 and the description) replaced by the policy |
| `.claude/skills/agnes-conventions/references/{endpoint-rbac,web-page,connector,migration,repo-parity}.md` | "write a test" steps become the question "does this change fall under an exception?" |
| `.claude/agents/agnes-reviewer-rules.md` | checks the policy |
| `.claude/agents/agnes-reviewer-adversarial.md` | `EXISTENCE_ONLY_TEST` becomes blocking |
| `.claude/agents/agnes-reviewer-parity.md` | drops "new PG-only repo without its own test → BLOCKING"; keeps contract tests for frozen pairs |
| `REVIEW.md` | "a missing test is never a finding"; a new test outside the exceptions, or of a banned kind, is blocking |
| `CONTRIBUTING.md` | line 10 rewritten; the CLI↔API parity case mandate and the per-route smoke row removed |
| `.claude/rules/frontend-patterns.md:55` | "its own story and its own test" becomes "its own story" |
| `CLAUDE.md`, "A repeated mistake is fixed in structure" | a guard is preferably a diff check in `scripts/verify_syncmap.py` or a type, not a pytest guard over source text |

`scripts/dev/sync_codex_kit.py` regenerates the Codex layer.

These stay, because each matches an exception: the regression test in `security-finding-fix`, a `tests/remote` test for each confirmed RC finding, and detector tests for `verify_syncmap.py`.

### 4. CI guards

A new diff check runs on pull requests as part of the required `test` check. It must not run in the `agent-rules` job, which is `continue-on-error` (`.github/workflows/ci.yml:320`).

- **Budget.**
  - Test lines are lines added in `tests/**`, `connectors/*/tests/**`, `web/**/*.test.{ts,tsx}` and `web/**/*.spec.ts`, excluding `tests/snapshots/**`.
  - Production lines are lines added in `src/`, `app/`, `cli/`, `connectors/`, `services/`, `scripts/` and `web/src/`, excluding tests.
  - The check fails when test lines exceed `max(min_lines, ratio x production lines)`. Deleted lines do not count.
  - `min_lines = 60` and `ratio = 0.5` live in `pyproject.toml` under `[tool.agnes.test_budget]`.
- **Banned idioms in added test lines:**
  - `node` started by `subprocess`;
  - path literals into `app/web/templates`, `app/web/static` or `web/src`;
  - `perf_counter` or `monotonic` used in an assertion.
- **Override.** The `tests-justified` label skips both checks. The PR description must say why, and Devin checks the reason under `REVIEW.md`. The label is created in the repository as part of this change.
- **Failure message.** It names the counted lines, the limit and the override.

### 5. Verification of the cleanup PR

- The PR stays a draft until the owner says "ready".
- It carries the `full-ci` label: full suite, docker-build and the extended smoke run.
- A Codex review is run.
- A sample of 30 deleted files is checked against the triage criteria by hand before queueing.
- After merge, the nightly RC regression run (`rc-nightly.yml`) and the `release.yml` smoke and rollback are watched.

### Risks and mitigations

| Risk | Mitigation |
|---|---|
| Stable security tests look useless by every metric and get deleted | Protected name list plus a triage criterion; `low-confidence` defaults to keep |
| PRs on modules with no remaining test lose PR-time coverage | The extended smoke run and the always-run gates on every PR; the full suite in the merge queue |
| A giant PR conflicts with work in flight | Deletion is regenerated from the manifest after the rebase; the conflict rule is announced |
| Agents keep writing tests from skills or org-level settings | `CLAUDE.md` rule with an explicit override; the CI budget catches what the rule misses |
| Agents add `tests-justified` themselves | Devin reviews the stated reason; label use is part of the 30-day measurement |
| Real defects that unit tests used to catch locally go unseen (the CI history cannot show them) | Merge-queue failure rate and the quality metrics are compared before and after; a rise reopens the policy |

## Measurement

The baseline and the 30-day check use the same commands:

- **Test share per PR.** Run `gh pr list --state merged --limit 150 --json number`, then `gh api repos/keboola/agnes-the-ai-analyst/pulls/<n>/files --paginate`. Count added lines with the path rules from section 4 and take the median of test lines / (test + production lines).
- **Suite size.** `git ls-files` with the test path rules, then `wc -l`.
- **Merge-queue runner time.** `gh run list --workflow ci.yml --event merge_group --status success`, then the sum of job durations for 20 runs.
- **Quality:**
  - issues labelled `bug` opened by `rollback-on-smoke-fail`,
  - findings in the `rc-nightly` reports,
  - client-reported bugs (TEAG) in Linear,

  each counted for the 30 days before and after the merge.
