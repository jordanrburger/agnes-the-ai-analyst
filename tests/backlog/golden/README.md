# Backlog golden set

Twenty real issues from this repository, graded rule by rule against
`.github/backlog/rules.yml` by hand. They are the reference answers for two
consumers:

- the issue lint (`scripts/backlog/lint_issue.py`, #4149), which must
  reproduce every verdict of a `check: lint` rule;
- the checker's review layer (phase 4), whose `check: review` verdicts are
  compared with the ones here.

Rules version: **v4**, the rules and labels contract of #4156
(`.github/backlog/rules.yml` and `labels.yml`), with `features.yml` from
#4154. v3 drops the feature owner from `features.yml`: whoever is assigned to
an initiative owns the feature (`I2-assignee`). v4 adds the required `Feature switch`
section and `F5-feature-switch` to the feature kind; the six feature cases fail it. Every file records it in
`rules_version`.

`tests/test_backlog_golden_set.py` checks the shape of every file. It does not
read `rules.yml` and does not judge the grades.

## The cases

| Resolved kind | Issues |
|---|---|
| bug | #1037, #293, #1039 (sub-issue of #1040) |
| feature | #2771, #3381, #4148 (sub-issue of #4145), #2763, #2765, #2768 (sub-issues of #2762) |
| task | #1379, #4151 (sub-issue of #4145), #2767, #2770 (sub-issues of #2762) |
| initiative | #3554, #3258 |
| sub-issue, no issue type | #3772 (of #3554), #3839 (of #3258) |
| none (no issue type, common rules only) | #1550, #2151, #3222 |

Bug, feature and task rules are graded only on issues with an issue type, so
those rows are typed issues. The repository has only three issues typed Bug,
so #293 is older than the other cases. The three untyped issues are kept on
purpose, to cover the "no issue type, common rules only" path. No case covers
`pattern-parent`: no issue in the repository has a `## Pattern` section yet.

Most cases are poor by the new rules, because they were filed before the rules
existed; #4148 and #4151 (filed by the agnes-backlog skill) and #3222 are the
stronger ones. #2151 is the one case that fails the sensitive-data rule.

## File format

One file per issue, `<number>.json`:

| Key | Meaning |
|---|---|
| `issue`, `title`, `body` | The issue as filed (redacted, see below). |
| `rules_version` | The rules contract the grades follow. |
| `kind` | The kind resolved by `kind_resolution`, or `null` when the issue has none. |
| `inherits` | For a `sub-issue` with an issue type: the kind of that type (`bug`, `feature` or `task`), whose rules and sections it also gets. |
| `issue_type` | The GitHub issue type, or `null` when none is set. |
| `labels`, `state`, `assignees` | As on GitHub when the case was taken. |
| `has_parent`, `parent`, `sub_issue_count` | The sub-issue links. |
| `priority`, `effort` | The project fields; `null` for every case taken so far. |
| `missing_sections` | Required sections of the kind (and the inherited kind) that the body lacks. |
| `expected` | `{rule id: "pass" \| "fail" \| "n/a"}` for every common rule and every rule of the kind. |
| `reasons` | One line per rule id: required for every `fail` and every `review` verdict. |

## How it was graded

- **Every common rule and every rule of the resolved kind** has a verdict; a
  sub-issue with an issue type also gets the rules of that type's kind.
- **Kind** follows `kind_resolution` in order: initiative (an epic in
  `features.yml`, or sub-issues and no `## Pattern`), pattern-parent,
  sub-issue, then the issue type. An issue with no issue type has no kind,
  so only the common rules apply and `C3-type` fails.
- **Lint rules are graded literally.** A `## ` heading counts as a section
  when it equals the section name or one of its `section_aliases`,
  case-insensitively (`Root cause` counts as `Cause`;
  `Open questions for the design` does not count as `Open questions`).
  Pattern rules (`B2-cause`, `T1-done-when`) are checked inside their section,
  so a missing section fails them. `C1-title-format` needs the pattern
  (one optional `[batch] ` tag), at most 72 characters and 2-7 words after the
  first `: `. `C9-related` also needs the content the rule names: linked issues
  with why they differ, or `None found` plus the searches.
- **Review rules are graded on substance**, not on headings: a regression test
  asked for under `## Fix` passes `B3-regression-ac`.
- **`n/a`** marks a rule whose condition does not hold: `C13-agent-footer`
  when the body has no `Filed via agnes-backlog`, `F4-feature-label` when the
  work belongs to no active feature.
- **The issue is graded as filed**, not as it should have been.

## Redaction

The repository is private, but these cases must not carry client data or
credentials. Client names, instance hostnames, artifact share links, Slack
links, email addresses and secrets are replaced with `[redacted]`. Linear keys
of the `[Team] Agnes` team (`TEAG-<n>`) and their links stay visible so the
cases link back. A grader treats a `[redacted]` client name as present:
`C11-no-sensitive-data` is graded on the original issue, and the reason says
when redaction was involved.

## Adding a case

1. Pick an issue that adds coverage the set lacks (a kind, a rule that only
   ever passes or only ever fails, an ambiguity).
2. Copy title, body, labels, issue type, links and assignees with read-only
   `gh` calls; redact as above.
3. Resolve the kind, grade every common rule and every rule of the kind, and
   write a reason for every `fail` and every `review` verdict. Fill
   `missing_sections` and `rules_version`.
4. Run `.venv/bin/pytest tests/test_backlog_golden_set.py -q`.
5. Ask the rules owner to review the grades in the PR.

When `rules.yml` changes a rule, regrade that rule in every case and update
`rules_version` in the same PR.
