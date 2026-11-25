---
name: agnes-test-review
description: Review the tests of one area of the repo and cut them down to what protects the area's use cases. Measure the area (tests, CPU seconds, which features have a test, mutation score as an overview), map tests to features and use cases, delete what protects nothing with evidence, merge copies into parametrize tables, replace sleeps, processes and per-test apps, and land it as one PR with a before/after report. Use only when a person explicitly asks to review, prune or speed up the tests of an area, or for the scheduled periodic test review.
disable-model-invocation: true
allowed-tools: Bash, Read, Write, Edit, Grep, Glob, Agent
---

# agnes-test-review

One run takes one area and leaves it with fewer, faster tests that protect at least as much as before.
"Area" is whatever the request names: a feature (artifacts, wallet, SharePoint), a product directory
(`app/api/admin_*`), or a test directory (`tests/db_pg/test_graph_*`). One area is one PR. Two runs in
parallel take areas that share no test file.

The rules for what a good test is and when a test may go are in `agnes-test-writing` and
`agnes-test-pruning`. Read both first; this skill is the procedure that applies them to an area.

## 1. Pick the area

When the request names no area, take the most expensive test files first:

```bash
python3 - <<'EOF'
import json, collections
d = json.load(open(".test_durations"))
by_file = collections.Counter()
for nodeid, seconds in d.items():
    by_file[nodeid.split("::")[0]] += seconds
for path, seconds in by_file.most_common(30):
    print(f"{seconds/60:6.1f} min  {path}")
EOF
```

In the 2026-10 audit, 118 files held half of the suite's CPU time.

## 2. Measure before you touch anything

Record these numbers. They go into the PR description as the "before" column.

1. **Tests**: `pytest <area test files> --collect-only -q | tail -1`, and the test IDs themselves for
   the list check in section 5:
   `pytest <area test files> --collect-only -q | grep '::' | sort > /tmp/area-before.txt`.
2. **CPU seconds**: the sum of the area's `.test_durations` entries.
3. **Features with a test**: which of the area's features (routes, CLI commands, pages, connectors, job kinds) at least one test exercises: `python3 scripts/dev/feature_coverage.py --feature <area path>`, and `--uncovered` for the gaps.
4. **Mutation score**, as an overview, never a target: `python3 scripts/dev/mutation_probe.py --paths <area product files> --tests <area test files> --max-mutants 80 --json /tmp/area-before.json`.

## 3. Map tests to use cases

List the use cases of the area's features: what a user, an admin or an API caller relies on. Sources,
in order: the feature's page in `app/user_docs/`, its routes and CLI commands, its spec in
`docs/superpowers/specs/`. Then put each test (or each parametrize table) next to the use case it
protects. Three things fall out:

- **Tests mapped to no use case**: candidates for deletion.
- **Several tests on one use case**: candidates for one table.
- **Features with no test**: gaps that get basic coverage. Surviving mutants are information for the
  report, not a reason to add tests.

## 4. Decide per test

| Decision | When | How |
|---|---|---|
| **Keep** | it protects a use case and kills a mutant nothing else kills | leave it |
| **Merge** | several tests differ in one literal or one input | one `parametrize` table, every case kept as a row with an id |
| **Delete** | no use case, cannot fail, duplicate, never runs | `agnes-test-pruning`, with its evidence |
| **Speed up** | `time.sleep`, `subprocess`, an own `create_app()`, a fresh Postgres schema per test | the replacements in `agnes-test-writing` section 5 |
| **Rewrite** | it reads source text, mocks the unit under test, or asserts nothing observable | drive the behaviour through its surface and assert the outcome |
| **Gap** | a feature with no test | basic coverage per `agnes-test-writing` (a handful of tests); a surviving mutant alone is not a gap, list it in the report |

Do not change production code. If a test turns out to hide a real bug, stop, report it, and keep the
test.

## 5. Apply and check

1. Work file by file, one commit per file or per merge, so a reviewer can follow each decision.
2. Run the area's test files after each step.
3. Re-run the measurements at the end. No feature may lose its last test, and a deletion must not
   let a mutant survive that a deleted test used to kill; either means the deletion removed
   protection, so restore it or replace it with a better row. Do not add tests to raise the score.
4. Check the test list. Write the IDs you deleted or merged away to `/tmp/area-cut.txt` and the rows
   your merges added to `/tmp/area-added.txt` (both sorted), collect `/tmp/area-after.txt` as in
   section 2, and run:

   ```bash
   comm -23 <(comm -23 /tmp/area-before.txt /tmp/area-cut.txt) /tmp/area-after.txt
   comm -13 <(sort -u /tmp/area-before.txt /tmp/area-added.txt) /tmp/area-after.txt
   comm -12 /tmp/area-cut.txt /tmp/area-after.txt
   ```

   All three print nothing: no test went missing that you did not cut (a neighbour, a parametrize
   row), none appeared that you did not add, and none you cut is still collected. The CPU seconds in
   the report then compare the same tests minus the ones you cut, so a speedup cannot come from tests
   that silently stopped being collected.
5. Then `verify-agnes-change`.

## 6. Report in the PR description

- **Before and after**: tests, CPU seconds, features with a test, mutation score.
- **Deleted**: each test with its reason and its evidence line.
- **Merged**: which tests became which table.
- **Sped up**: what was replaced and the measured gain.
- **Gaps**: use cases without a test and survivors you did not kill, so the next run or the owner of
  the feature can pick them up.

## 7. Fanning out

For a large area, split it by test file and give each file to its own agent with this skill, then
merge their commits into one branch and measure once at the end. Agents never share a file. Use a
mid-sized model with medium effort for the per-file work; the decisions are mechanical once the use
cases are listed.

Test files of a sensitive path (`agnes-test-pruning` section 2) go to two agents in different
batches that do not see each other's verdicts. A test there is deleted only when both say delete;
when they disagree, read it yourself with the product code open, and keep it if unsure.
