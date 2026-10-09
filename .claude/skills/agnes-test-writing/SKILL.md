---
name: agnes-test-writing
description: How to write or change a test in this repo. A test belongs to a feature and protects one of its use cases; it earns its place by catching a bug no other test catches, measured by the mutation probe. Covers finding the owning test, maintaining it instead of adding a new one, the shape of a good test, the speed rules (no time.sleep, subprocess or create_app() without a reason), what a bug fix adds, and the antipatterns with what to write instead. Use before writing or changing any test, when fixing a bug, and when reviewing a PR that adds tests.
---

# agnes-test-writing

**A test belongs to a feature, not to a line.** Every feature has one owning test module with a table
of the use cases a user, an admin or an API caller depends on, plus a row for every bug we actually
shipped. A test exists to protect one of those use cases. A test that only raises coverage, repeats
another test, or checks the text of the source is not written.

The measure is the **mutation score**: inject a small bug into the code (flip a comparison, swap
`and`/`or`, return `None`) and see whether a test turns red. A test earns its place by catching a
mutant on its lines that no other test catches. Line coverage is not a measure here: a test without an
assertion covers lines too.

Two questions decide every test, and the PR description answers both:

1. **Which use case of which feature does it protect?**
2. **Which mutant, or which shipped bug, turns it red that no existing test catches?**

## 1. Before you write

1. **List the feature's use cases.** What does a user, admin or API caller rely on? Keep it to the
   handful that matter: the main path, each boundary, each refusal, each bug we shipped.
2. **Find the owning test of each.**
   - `git grep -n "<function_or_route>" tests/ connectors/*/tests`.
   - `python3 scripts/dev/impacted_tests.py --json` lists the test files your diff touches.
3. **Write only what is missing.** A missing use case becomes a new `pytest.param` row in the owner's
   table, or a new function in the owner's file. A new test file is only for a new feature or a new
   production module, and the PR description says which.
4. **Maintain, do not add.** When your change alters behaviour, change the rows of the owning test.
   Never leave the old test green and add a new one next to it.
5. **Delete what your change made meaningless,** in the same PR: a test of removed code, of a
   contract that no longer holds, or one that a parametrized row now covers. Use
   `agnes-test-pruning` for the evidence a deletion needs.
6. **Search before you add.** A review round that asks "add a test for X" is answered by grepping the
   owner for X's input first. Review rounds and parallel fixes are how this suite got twin tests.

## 2. The shape of a good test

- **Call the real thing.** Exercise the shipped function, endpoint, CLI command or JS at its real
  boundary.
  - Never test a copy of production code pasted into the test.
  - Never re-implement shipped JS in Python.
- **Run shipped JS under node** with the existing harnesses and a fake DOM
  (`tests/fixtures/dom_shim.js`, `tests/_transcript_js.py`, `tests/_status_bar_rules_js.py`), and
  assert on the resulting node tree, never on source text.
- **One table, many cases.** `@pytest.mark.parametrize` over the equivalence classes, both sides of
  each boundary and the hostile inputs, with `pytest.param(..., id="...")`. The body is one action and
  one exact assertion. Models:
  - `tests/test_jira_validation.py::TestIsValidIssueKey::test_invalid`: 22 hostile keys, one assertion.
  - `tests/test_security.py::TestQuerySecurity::test_blocks_sql_introspection`: 53 SQL variants sent
    with a non-admin token.
  - `tests/test_artifacts_mcp.py::test_ui_parity_tool_reaches_its_route`: 27 rows of (tool, args,
    verb, url, body).
- **Assert the observable outcome exactly.** Equality on the returned value, the status plus the error
  code, or the row written. `is not None`, `isinstance`, `len(x) >= 0`, `"a" in out or "b" in out`
  and a bare `200` are not assertions about behaviour.
- **Make the wrong implementation unable to pass by coincidence.** Seed decoys (`'report_v2'` must
  not match `'reportXv2'`), seed the value a hard-coded constant would get wrong, and pair every
  negative test with a positive control.
- **Prove visibility as a non-admin.** Admin short-circuits every check, so a visibility claim asserted
  only as admin passes when the gate is gone.
- **Use an oracle where one exists.** A parser or scanner is checked against the real engine over
  seeded hostile input, as in `tests/test_query_scanner_matches_duckdb_lexer.py`.
- **No comments, no docstrings.** The test name states the behaviour; an issue id goes in the name or
  the `pytest.param` id.

## 3. Speed: what agents must not do without a reason

The audit of 2026-10 measured where the suite's 503 CPU minutes go. Three habits cost the most, and
each has a paved replacement.

**`time.sleep` only with a real reason.** It is Python's `waitForTimeout`: wait for the condition,
with a deadline, never for a fixed time. 845 slow tests sit in files that wait for a fixed time,
34 minutes in total.

```python
time.sleep(2)
assert job_repo().get(job_id).status == "done"
```

becomes

```python
from tests._wait import wait_until

wait_until(lambda: job_repo().get(job_id).status == "done", timeout=5)
```

A real reason is a test whose subject is time itself (a TTL, a backoff schedule), and even then a
frozen or injected clock is better than sleeping.

**`subprocess` only at a process boundary.** Start a process only when the process itself is under
test: a shell script, signal handling, the exit code of a real binary. Otherwise call the code
directly, or the CLI through `CliRunner`. 695 slow tests start processes, 33 minutes.

```python
subprocess.run([".venv/bin/agnes", "catalog", "--json"], capture_output=True)
```

becomes

```python
from typer.testing import CliRunner
from cli.main import app

CliRunner().invoke(app, ["catalog", "--json"])
```

**No `create_app()` of your own.** The app is built once per session: request `shared_app`, or
`seeded_app` for the seeded role users and tokens. `seeded_app_fresh` is only for a test that runs
the ASGI lifespan itself. 297 slow tests build the app themselves, 18 minutes.
`tests/test_shared_app_contract.py` enforces this for fixtures.

**Postgres.** Where a test needs only the tables, take the module-scoped `pg_engine_with_schema`
(schema once per module, rows truncated between tests) instead of a fresh schema per test. A fresh
schema costs about 1.2 s per test.

## 4. Fixing a bug

The goal is that a bug fixed once does not ship again. The use case where the bug happened becomes a
row in the feature's table, and that row replays what triggered the bug.

1. **Replay the triggering input**: the exact payload, SQL, frame order or file from the report.
2. **Put it in the owner.** Prefer a new row in the existing table, with the issue in its id
   (`id="TEAG-215-cancel-before-first-token"`), so the history survives without a docstring.
3. **One test, at the lowest layer that replays the input.** Not one per layer, not a source-text
   twin next to the behaviour test, not the same test in both the PG-only file and the contract file.
4. **Execute, never grep.** Run shipped JS under node, run the script against a real file or port,
   render the template and assert on the output. Grepping for the fixed line catches a revert of that
   exact line and nothing else.
5. **Crash fixes assert the result**: the exit code, the message and the state left behind, not
   `"Traceback" not in result.output`.
6. **Check it with the mutation probe** on your diff (section 5). If the fix's line has a surviving
   mutant, the row does not protect the use case yet.

## 5. Measure: the mutation probe

Before you push, run the probe on your diff:

```bash
python3 scripts/dev/mutation_probe.py              # mutants on the product lines your branch changed
python3 scripts/dev/mutation_probe.py --json /tmp/mutants.json
```

It maps each changed line to the tests that execute it, injects one mutant per line, runs only those
tests, and reports killed and surviving mutants. For every survivor, do one of two things:

- **Kill it**: add the assertion or the parametrize row that turns it red.
- **Argue it is equivalent**: the mutation cannot change observable behaviour (for example `>=` on a
  value that can never equal the bound). Say so in the PR description, one line per survivor.

Put the score and the list of survivors you argued away in the PR description. Lines no candidate test
executes are listed separately: a changed line no test runs is a use case you have not covered.

CI runs the same probe on every ready PR that changes product code and shows each survivor as a
warning on the diff. Handle those warnings like local survivors: kill each one or argue it is
equivalent in the PR description.

## 6. Antipatterns and what to write instead

| You see | Why it is worthless | Write instead |
|---|---|---|
| A test with no assertion ("must not raise") on a path that never raised | nothing can turn it red | assert the returned value or the state left behind |
| `assert True`, `... or True`, `assert f(x) == f(x)`, an expected value computed by the code under test | tautology | a known literal expected value |
| A copy of a test with one literal changed | N times the code, same protection | one `parametrize` table |
| A snippet of one production file asserted present (`'var targetTop = ' in src`, `inspect.getsource`) | red on a rename, green on a real bug | run the code (node harness, render, `TestClient`) and assert the behaviour |
| `assert CONSTANT == 30` beside its declaration | restates the declaration | test the behaviour the constant drives, at its boundary |
| The unit under test patched, the test asserts the mock's own return value | tests the mock | patch only the collaborator at the boundary |
| `assert_called_once_with(<the args the test just passed>)` and nothing observable | mirrors the implementation | assert the request sent, the row written, the output printed |
| Asserts inside `for x in items:` or `if fixture_ok:` with no non-empty check | vacuous when the data is missing | assert the collection is non-empty first, or seed it |
| A skip or env gate no CI lane opts into | never runs | make it run in CI or delete it |
| `test_x_full.py`, a second file per fix | twin tests drift | extend the owner |
| A status-only check (`== 200`) beside a test of the same request that checks the body | strict subset | delete the subset |
| A visibility claim checked only as admin | admin bypasses the gate | a non-admin primary assertion |
| A test of code that lives only in the test file, or a hand-copied replica of production code | the real code is untested | extract the code into a function and test that |
| `time.sleep`, `subprocess`, an own `create_app()` without a reason | minutes of CPU per run | section 3 |

## 7. Before you push

- Every new or changed test names the use case or bug it protects, and sits in the owning file as a
  table row where a table exists.
- Tests your change made meaningless are deleted in the same PR.
- The mutation probe on your diff has no survivor you did not kill or argue away.
- No `time.sleep`, `subprocess` or own `create_app()` without the reason in the PR description.
- No comments, no docstrings.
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

  A busy machine inflates the number, so read it as an order of magnitude. Put it in the PR
  description. If it is a minute or more, tell the person you work for before pushing, and look at
  section 3 first.
- Then run the lanes per `verify-agnes-change`.
