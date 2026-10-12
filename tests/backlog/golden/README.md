# Backlog golden set

Twenty real issues from this repository, graded rule by rule against
`.github/backlog/rules.yml` (version 1) by hand. They are the reference
answers for two consumers:

- the issue lint (`scripts/backlog/lint_issue.py`, #4149), which must
  reproduce every verdict of a `check: lint` rule;
- the checker's review layer (phase 4), whose `check: review` verdicts are
  compared with the ones here.

`tests/test_backlog_golden_set.py` checks the shape of every file. It does not
read `rules.yml` and does not judge the grades.

## The cases

| Kind | Issues |
|---|---|
| bug | #3993, #1550, #1801, #3222, #1174, #2151 |
| feature | #2771, #4127, #3966, #2639 |
| task | #1379, #2810, #3892, #2555 |
| pattern-parent | #3554 |
| initiative | #3258 |
| sub-issue | #3772 (of #3554, bug), #3839 (of #3258, feature), #1039 (of #1040, bug), #4151 (of #4145, task) |

Most are poor by the new rules, because they were filed before the rules
existed; #4151 (filed by the agnes-backlog skill) and #3222 are the stronger
ones. #2151 is the one case that fails the sensitive-data rule.

## File format

One file per issue, `<number>.json`:

| Key | Meaning |
|---|---|
| `issue`, `title`, `body` | The issue as filed (redacted, see below). |
| `kind` | The rules.yml kind the issue was graded as. |
| `inherits` | For a `sub-issue`: the kind whose rules and sections it also gets (`bug`, `feature` or `task`). |
| `issue_type` | The GitHub issue type, or `null` when none is set. |
| `labels`, `state`, `assignees` | As on GitHub when the case was taken. |
| `has_parent`, `parent`, `sub_issue_count` | The sub-issue links. |
| `priority`, `effort` | The project fields; `null` for every case taken so far. |
| `missing_sections` | Required sections of the kind (or the inherited kind) that the body lacks. |
| `expected` | `{rule id: "pass" \| "fail" \| "n/a"}` for every common rule and every rule of the kind. |
| `reasons` | One line per rule id: required for every `fail` and every `review` verdict. |

## How it was graded

- **Every common rule and every rule of the kind** has a verdict; a sub-issue
  also gets the rules of the kind it inherits.
- **Kind.** From the issue type and links as rules.yml defines it. Most issues
  have no issue type; then the kind is inferred from the `bug`/`enhancement`
  label and the content, and `C3-type` fails. #3554 has no `## Pattern`
  section but is graded as `pattern-parent` (one review, one sub-issue per
  finding); the draft `features.yml` also lists it as an epic, so its kind is
  ambiguous under the current definitions. #3258 is graded as `initiative`
  because the draft `features.yml` (#4154) lists it as the memory-rebuild epic.
- **Lint rules are graded literally.** A section counts when its heading is the
  section name, or the name followed by a space or a parenthesis
  (`Open questions for the design` counts as `Open questions`; `Root cause`
  does not count as `Cause`, `Acceptance` does not count as
  `Acceptance criteria`). A pattern rule (`B2-cause`, `T1-done-when`) is
  checked inside its section, so a missing section fails it.
  `C1-title-format` needs the pattern, at most 72 characters and 2-7 words
  after the colon.
- **Review rules are graded on substance**, not on headings: a regression test
  asked for under `## Fix` passes `B3-regression-ac`.
- **`n/a`** marks a rule whose condition does not hold: `C13-agent-footer`
  when the body has no `Filed via agnes-backlog`, `F4-feature-label` when the
  work belongs to no active feature.
- **Assumptions while the contract files are not on main:** `C12-labels-allowlist`
  assumes the existing labels in use stay in `labels.yml`; `features.yml` is
  read from its draft in #4154.
- **The issue is graded as filed**, not as it should have been.

## Redaction

The repository is private, but these cases must not carry client data or
credentials. Client names, links that may grant access (artifact share links,
tracker links whose slug names a client) and tracker keys that may encode a
client name are replaced with `[redacted]`. A grader treats a `[redacted]`
client name as present: `C11-no-sensitive-data` is graded on the original
issue, and the reason says when redaction was involved.

## Adding a case

1. Pick an issue that adds coverage the set lacks (a kind, a rule that only
   ever passes or only ever fails, an ambiguity).
2. Copy title, body, labels, issue type, links and assignees with read-only
   `gh` calls; redact as above.
3. Grade every common rule and every rule of the kind; write a reason for
   every `fail` and every `review` verdict. Fill `missing_sections`.
4. Run `.venv/bin/pytest tests/test_backlog_golden_set.py -q`.
5. Ask the rules owner to review the grades in the PR.

When `rules.yml` changes a rule, regrade that rule in every case in the same PR.
