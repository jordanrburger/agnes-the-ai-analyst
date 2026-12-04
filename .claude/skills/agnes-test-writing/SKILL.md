---
name: agnes-test-writing
description: How to decide whether a change needs a test at all, and how to write the few that do. Tests are the exception, not the default (CONTRIBUTING.md); this skill covers the decision (is the feature covered, does the change fall under a named exception), where a test goes (extend the owning test), how many (a handful, never one per line or variant), the shape of a test that can fail, the speed rules (no time.sleep, own create_app() or needless subprocess), what a bug fix adds, and the kinds that are never written. Use before writing or changing any test, when fixing a bug, and when reviewing a PR that adds tests.
---

# agnes-test-writing

The rule is in `CONTRIBUTING.md` → *Tests are the exception, not the default*. This skill is how to apply
it. Most changes need **no new test**: they are verified by running them (the existing tests the lane
selects, the app, the CLI, the smoke run). A few need one, and those must be able to fail.

## 1. Does this change need a test?

Answer in this order and stop at the first that fits:

1. **The feature has no test yet, or the change adds a new feature.** Add basic coverage: the main
   use case, one refusal and one boundary. That is a handful of tests, at the level that is cheapest
   to make real: an end-to-end call through the API, the CLI or the page counts, a unit test does not
   have to exist. Never one test per line, per field or per variant.
2. **The change falls under a named exception:** a bug that was actually found, a security or
   adversarial property, non-obvious logic that running the product does not exercise (a parser, SQL
   validation or rewriting, a connector's data transform, a migration, concurrency), a contract case
   for an existing frozen DuckDB↔PG pair, or a whole-surface sweep that replaces many tests. Write the
   one test the exception needs.
3. **Otherwise: no new test.** If the feature is covered and the change is not an exception, an
   existing test may be extended with a row or adjusted, nothing more.

Name the case you used (new feature, uncovered feature, or which exception) in the PR description.

To see whether a feature is covered, run
`python3 scripts/dev/feature_coverage.py --feature <path or name>`. It reads the latest measurement
of `main` and, without one, says it fell back to a static proxy; it names the tests that cover the
feature and which case applies. `--uncovered` lists every feature with no test.

## 2. When an existing test fails after your change

- **The test protects a use case that still exists and its expected outcome changed on purpose:**
  update the expected value in that test. Do not add a second test next to it.
- **The test pinned an incidental detail** (copy, markup, an id, the order of a hardcoded list, the
  shape of the implementation): delete it, do not rewrite it.
- **The test is protected** (security and invariant tests, the guards named in `CONTRIBUTING.md`,
  `CLAUDE.md` and `REVIEW.md`, the `tests/db_pg` contract, migration and schema tests, `tests/remote`,
  `tests/e2e`, the whole-surface sweeps): fix the code or the test, never delete it.
- **Your change made a test meaningless** (it tests removed code or a contract that no longer holds):
  delete it in the same PR. `agnes-test-pruning` has the evidence a deletion needs.

## 3. Where it goes

- **Extend the owning test.** A new case is a `pytest.param` row in its table or a function in its
  file. A new test file only for a new feature or a new production module.
- **One table, many cases.** Cases that differ in one input are rows of one parametrized test with
  `pytest.param(..., id="...")`, not copies. A table is not conditional logic; a test whose
  assertions branch on its input (`if` in the body) is two tests, or two tables.
- **Search before you add.** A review round that asks for a test is answered by finding the owner
  first; review rounds and parallel fixes are how this suite got twin tests.

## 4. The shape of a test that can fail

- **Call the real thing at its boundary**: the shipped endpoint, CLI command or page through the app.
  Never a mock of this repository's own code, never a copy of production code in the test, never JS
  evaluated from a slice of its source.
- **Assert the observable outcome exactly**: the returned value, the status plus the error code, the
  row written. `is not None`, `isinstance`, `len(x) >= 0` and a bare `200` are not assertions about
  behaviour.
- **Make a wrong implementation unable to pass by coincidence**: seed decoys, seed the value a
  hard-coded constant would get wrong, and pair a negative check with a positive control.
- **Prove visibility as a non-admin.** Admin short-circuits every check.
- **Await what you check.** A coroutine that is created and never awaited does not run, and the
  test passes without checking anything; `await` it in an `async def` test or run it with
  `asyncio.run`.
- **No comments, no docstrings.** The name states the behaviour; an issue id goes in the name or the
  `pytest.param` id.

## 5. Speed

**`time.sleep` only with a real reason.** It is Python's `waitForTimeout`: wait for the condition
with a deadline, never for a fixed time. 845 slow tests sit in files that wait for a fixed time,
34 minutes in total.

```python
from tests._wait import wait_until

wait_until(lambda: job_repo().get(job_id).status == "done", timeout=5)
```

A test whose subject is time itself uses an injected or frozen clock.

**No `create_app()` of your own.** Request `shared_app`, or `seeded_app` for the seeded role users
and tokens; `seeded_app_fresh` only for a test that runs the ASGI lifespan itself. 297 slow tests
build the app themselves, 18 minutes.

**`subprocess` only at a process boundary**: a shell script, signal handling, the exit code of a real
binary. 695 slow tests start processes, 33 minutes.

**Postgres**: where a test needs only the tables, take the module-scoped `pg_engine_with_schema`
instead of a fresh schema per test (about 1.2 s each).

## 6. Fixing a bug

The use case where the bug happened gets one test that replays what triggered it: the exact
payload, SQL, frame order or file from the report.

- Put it in the owner, as a row of the existing table where one exists, with the issue in its id
  (`id="TEAG-215-cancel-before-first-token"`).
- One test, at the lowest layer that replays the input. Not one per layer, not a source-text twin.
- Execute, never grep: run the code and assert the outcome. Grepping for the fixed line catches a
  revert of that exact line and nothing else.

## 7. Is the code you change already protected?

`python3 scripts/dev/mutation_probe.py` injects small bugs into the product lines your branch changed
and runs only the tests that execute them. Use it as a diagnostic when you decide whether the
existing tests protect what you change, and when you delete a test. A surviving mutant is
information, not a task: never add a test only to kill a mutant. The mutation score is an overview
the weekly report shows, never a target.

## 8. Never written

`tests/test_test_value_ratchet.py` fails CI on the kinds it can detect in a new test: no assertion,
a copy or near copy of another test in the same file, a read of one source file with a string
assertion, a fixed sleep, a started process, an own app, a comparison of whole rows read before a
migration call with whole rows read after it. Never raise a count in
`tests/test_value_ratchet_frozen.json` to get past it.

| Kind | Instead |
|---|---|
| An assertion on copy, markup, `id`/`class` or CSS | nothing, or an end-to-end check of the behaviour the markup serves |
| A test that reads template, JS or Python source text, or `inspect.getsource` | run the code and assert the behaviour |
| JS evaluated from a source slice | an end-to-end check through the page |
| A wall-clock timing assertion | nothing; measure performance outside the suite |
| A test of a hardcoded list or count, or a constant beside its declaration | test the behaviour the list or constant drives |
| An existence-only test, or a test with no assertion | assert the outcome the use case depends on |
| A mock of this repository's own code, or a CLI test against a mocked API | call the real endpoint through the app |
| A test of the framework: FastAPI routing or request validation, Pydantic, SQLAlchemy or a library doing its own job | test the behaviour of this code that relies on it |
| One test per field or variant, or a copy with one literal changed | one parametrized table |
| A docstring narrating the test's history | the issue id in the name or the param id |
| `time.sleep`, an own `create_app()`, a needless `subprocess` | section 5 |
| A check at a phone width: a viewport below 768 px, a phone breakpoint, a mocked phone media query | nothing; phone widths are not tested until the mobile interface is supported |

## 9. Before you push

- The PR description names the case each new test uses (new feature, uncovered feature, or which
  exception). No new test is a fine answer.
- New tests sit in their owners, as rows where a table exists, and there are a handful of them.
- Tests your change made meaningless are deleted in the same PR.
- You know what the PR adds to the suite's CPU time. Run the test files you added or changed with
  stored durations and compare them with the recorded ones:

  ```bash
  .venv/bin/pytest <test files you added or changed> -n 0 -q -p no:cacheprovider \
      --store-durations --durations-path /tmp/pr-durations.json
  python3 - <<'PY'
  import json
  new = json.load(open("/tmp/pr-durations.json"))
  old = json.load(open(".test_durations"))
  print(f"{sum(new.values()) - sum(old.get(k, 0) for k in new):+.1f} s")
  PY
  ```

  If it is a minute or more, tell the person you work for before pushing.
- Then run the lanes per `verify-agnes-change`.
