---
name: agnes-test-pruning
description: How to delete or merge tests in this repo with evidence, never by name. Covers the five reasons a test goes (it tests code or a contract that no longer exists, it pins an incidental detail, it cannot fail, it duplicates a kept test, it never runs), what stays protected, the evidence each needs, the mutation probe that supplies it, and the bookkeeping (parametrize merges, unused helpers, references). Use when your change makes a test meaningless, when a test you are about to extend turns out to be redundant, and as the deletion step of agnes-test-review.
---

# agnes-test-pruning

The suite only stays useful if tests leave when they stop protecting anything. The default is the
opposite: a change adds a new test and leaves the old one green next to it, because deleting feels
risky. This skill makes deleting safe: every deletion carries evidence, and the evidence is cheap to
produce.

## 1. When a test goes

| Reason | Example | Evidence it needs |
|---|---|---|
| **It tests what no longer exists.** Your change removed the code, the route, the flag, or changed the contract the test pins. | a test of a removed `--legacy` flag; a test asserting the old error code after the change made it 409 | `git grep` shows no production caller of what it tests outside `tests/`, or the test fails for the reason your change intends |
| **It pins an incidental detail.** Copy, markup, an `id`/`class`, CSS, the order of a hardcoded list, the shape of the implementation, JS evaluated from a source slice, a mock of this repository's own code. These are the kinds `CONTRIBUTING.md` → *Tests are the exception, not the default* says are never written. | a test that a label reads "Save"; a CLI test against a mocked API | the kind is on the never-written list in `CONTRIBUTING.md` → *Tests are the exception, not the default*, and the test is not protected |
| **It cannot fail.** No assertion, a tautology, a grep of source text that a rename breaks and a real bug does not. | `assert True`; `"foo()" in Path("app/x.js").read_text()` | a mutation of the line it claims to guard leaves it green (the probe lists it as covering the line, the mutant survives) |
| **It tests the framework, not this code.** FastAPI routing or request validation, Pydantic, SQLAlchemy or another library doing its own job. | a test that a route registered for `GET` answers `GET`; a test that a Pydantic model applies its declared default | the probe finds no mutant in this repository's code that the test kills |
| **It duplicates a kept test.** Every bug it catches, a named kept test catches too. | the same request asserted for status in one test and for status plus body in another | every mutant the candidate kills on its lines is also killed by a named survivor |
| **It never runs.** A skip or env gate no CI lane opts into. | `@pytest.mark.skipif(not os.environ.get("RUN_SLOW"))` with no workflow setting it | the CI config that never enables it |

"The name looks redundant" is never evidence.

## 2. Producing the evidence

Run the mutation probe on the production files the candidate covers, with the candidate and its
suspected survivor as the only tests:

```bash
python3 scripts/dev/mutation_probe.py --paths app/api/foo.py --tests tests/test_foo.py
```

- **Cannot fail:** a mutant on the line the test claims to guard survives with the test in the run.
- **Duplicate:** re-run with the candidate removed from `--tests`; the killed set does not shrink.
- **Obsolete:** `git grep -n "<symbol>" -- ':!tests' ':!connectors/*/tests'` returns nothing, or the
  test fails on your branch exactly because the behaviour it pinned was changed on purpose.

**On a sensitive path** (`app/auth/`, an authorization dependency in `app/api/`, `migrations/`,
`src/repositories/`), the probe's generic mutants are not enough: a test there can be the only guard
of one specific refusal or write. Before deleting it, break by hand the behaviour it asserts (drop
the check, invert the comparison, skip the write), run the area's kept tests, name the one that turns
red, and revert. When none turns red, the test stays.

Paste the evidence into the PR description, one line per deleted test: the reason and the command
output that shows it (the surviving mutant, the survivor's name, the empty grep, and on a sensitive
path the planted break and the kept test that caught it).

## 3. Merge instead of delete

N tests that differ in one literal become one `parametrize` table. Keep every case and give each row a
`pytest.param(..., id="...")` that says what the case is. A merge deletes nothing the suite checked;
it only removes copies.

## 4. What stays even when it looks redundant

- **The only test of a use case.** If a deletion leaves a use case of the feature without a test, it
  is not a deletion, it is a gap. Replace it with a better row first.
- **A row added for a shipped bug,** unless you name a kept test that replays the same triggering
  input.
- **A structural guard**: a codebase-wide scan that forbids a pattern and plants a violation to prove
  it fires. It reads source on purpose; that is what "make CI fail on it" asks for.

## 5. Bookkeeping

- **Ratchet counts.** If the deleted or fixed test was one of the frozen cases in
  `tests/test_value_ratchet_frozen.json`, `tests/test_test_value_ratchet.py::test_frozen_counts_match_the_suite`
  fails until you lower that file's count. Lower it; never raise it to make room for a new case.
- **Helpers.** Delete a fixture or helper your deletions left unused, and nothing else.
- **References.** `git grep` the deleted test's name across the repo: docs, runbooks and other tests
  sometimes cite it.
- Leave `.test_durations` alone: an entry of a deleted test is ignored, and the CI shards pack with
  weights built from the merge queue's own runs (`shard-weights.yml`).

## 6. In the same PR as the change

When your change makes a test meaningless, the deletion belongs to that PR, not to a follow-up. The PR
description lists it under its reason, like any other deletion.
