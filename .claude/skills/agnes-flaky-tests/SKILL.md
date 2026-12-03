---
name: agnes-flaky-tests
description: How to fix a flaky test in this repo, from its entry in tests/quarantine.json (or a flakiness-score candidate) to a merged fix with the entry removed. Covers measuring the failure rate from CI data, reproducing the failure the way CI runs it, the causes this suite actually has, validating the fix with a number of runs sized to the rate, and the three valid endings (fix, delete, move to a cheaper level). Use when assigned a quarantine ticket, when the flakiness report names a test, or when a merge-queue ejection was classified flaky_single twice.
---

# agnes-flaky-tests

Finding and parking flaky tests is already automated. `scripts/ci/flakiness_score.py` scores every
test from 14 days of CI runs, and `tests/quarantine.json` keeps a flaky test running without letting
it gate, for at most 30 days, with a linked Linear ticket (`CONTRIBUTING.md` → *Flaky-test quarantine*).
This skill is the step between: making the test deterministic, or deleting it, and removing its
entry.

Three rules hold throughout:

1. **Reproduce before you fix.** A fix for a failure you never saw is a guess.
2. **Fix the cause.** A sleep, a longer timeout, a retry, `pytest.mark.flaky` or a weaker assertion
   hides a flake; it does not fix it.
3. **One green run proves nothing.** Validate with as many runs as the measured rate needs.

## 1. Measure

Start from the report, not from a feeling. `quarantine-update.yml` scores every weekday morning and
keeps it in the `flakiness-report` artifact (the weekly `selection-recall-weekly.yml` keeps another
copy in `selection-recall-reports`):

```bash
gh run download -n flakiness-report -D /tmp/flaky \
  "$(gh run list -w quarantine-update.yml -L 1 --json databaseId -q '.[0].databaseId')"
```

`flagged.json` in the same artifact lists the runs in which each flagged test failed and then
passed on the same commit. `flakiness-report.md` gives the test's score (its rate of flaky events per complete run, smoothed
for tests with few runs), the events and the run ids behind them. Read two or three of those runs' logs to confirm it is the same
test failing the same way. Note the rate: a score of 0.05 is about one failure in k = 20 runs.

A test that fails in every run is not flaky; it is broken. `CONTRIBUTING.md` says fix or revert,
never quarantine.

## 2. Reproduce, cheapest first

Locally the quarantine is off, so the test fails normally. Stop at the first step that shows the
failure, and keep the command: step 4 reruns it.

1. **Alone, in a loop:**

   ```bash
   for i in $(seq 20); do .venv/bin/pytest "<node id>" -q -p no:cacheprovider > /dev/null || echo "failed on run $i"; done
   ```

2. **With its file**, to bring in the tests that run before it.
3. **The way CI runs it**: its directory with `-n logical --dist worksteal`, which changes which
   worker runs it next to what.
4. **Under load**: the same with `-n` set to twice the core count, for timing-sensitive tests.

When none of these fails in 3k runs, read the CI logs of the failing runs instead: the failure
message, the shard and the tests that ran in the same worker before it.

## 3. Causes this suite has

| Cause | How it shows | Fix |
|---|---|---|
| A fixed wait | `time.sleep`, a short timeout around a background job | `tests._wait.wait_until` on the condition; a frozen or injected clock when time is the subject |
| Order not guaranteed | rows compared as a list from a query without `ORDER BY`, dict or set order | order the query, or compare as a set |
| The clock | a date boundary, a TTL, "now" read twice | freeze or inject the clock |
| State left by another test | passes alone, fails with its file; app state on `shared_app`, environment variables, module globals, a handle kept open past its `tmp_path` (the invariant `_close_tmp_handles` upholds, explained in `pytest.ini`) | give the test its own object, reset what it changes in its fixture |
| xdist workers colliding | fails only with `-n`; a shared port, file, schema or object name | name it per worker (`PYTEST_XDIST_WORKER`) |
| The outside world | a real network call, a real service | stub it at the boundary |
| A real race in the product | the test is right and the code is not | fix the code; the test stays and becomes its regression test |

## 4. Validate

Run the reproduction command from step 2 N = max(3k, 20) times on the fix, where 1 in k is the rate
from step 1 or from your reproduction, whichever is higher. All N green is the evidence. When you
reproduced the failure only in CI, push the fix and read the next nightly and merge-queue runs as
well.

## 5. End in one of three ways

- **Fixed:** the test is deterministic and still asserts what it did.
- **Deleted:** the test protects nothing another test does not, with the evidence
  `agnes-test-pruning` asks for.
- **Moved down:** the behaviour is checked at a cheaper level that cannot flake the same way, for
  example the API instead of a page, or a function with an injected clock instead of a background
  job. The new test goes in the owner per `agnes-test-writing`.

## 6. Close

In the same PR, remove the entry from `tests/quarantine.json`; `tests/test_quarantine.py` checks the
file. The PR description says the measured rate, the cause, the command and N from step 4, and
closes the Linear ticket the entry links (its ID in the PR title, `TEAG-<n>`). When the fix cannot land before the entry expires,
renew it with a new reason as `CONTRIBUTING.md` describes; never let it lapse while the test still
flakes.
