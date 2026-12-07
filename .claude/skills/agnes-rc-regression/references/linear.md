# Findings in Linear

After every QA run, without waiting to be asked: a pre-RC trial (typically the
weekend before the release) and an RC (typically the release day, Monday) each
file under the parent of the day they started, so they normally get one each;
runs that start on the same day share it, one section each. The run's findings, from the deterministic suite
(`rc-regression.yml`, `tests/remote`, precondition 7) and from the charters alike, go to
that one Linear parent issue (a QA epic) on team TEAG, as self-contained child
issues a coding agent can take without the run directory. The suite's failures
reach the filing script only as findings: write each confirmed one to
`$RUN/baseline/findings.jsonl` as a `BL-<nnn>` finding (precondition 7 of
`SKILL.md`, format in `findings.md`), with its evidence under
`$RUN/baseline/` and its plain-language text in
`$RUN/triage/plain/findings_plain.json` like every other finding, before filing. The format follows
the earlier QA epics (label `QA`: TEAG-590, TEAG-687, TEAG-762, TEAG-894);
list them with `linear issue list --team TEAG --all-states --all-assignees --limit all --label QA` (children
carry `QA` too, and so do the parentless issues `scripts/rc/linear_report.py` files and the
day parents it created before it stopped making them: the format reference is the release-run
epics, the top-level ones with a `Prompt` document; a daily-mode parent need not have one and is not
a format reference) and read the most recently created one before filing, and match it where it has moved on.

## The parent

- Create it at the start of the run, so urgent findings can be worked while
  the run continues; a run with no findings keeps it and says so in the
  description, because the release's rollout requires the parent linked. Title
  `Regression tests findings <YYYY-MM-DD>`, the day the run started in
  Europe/Prague (older epics have free-form titles; do not copy them). When a
  parent with that title already exists, a second run of the same day files
  into it rather than creating another, and adds its own section to the
  description (below); labels `Bug` and `QA` (the `QA` label is how the next run finds it);
  no priority (the children carry it); the current cycle; project `Agnes Development`; no
  assignee (never the operator; the children get their owners); state In Progress.
- The description has one section per run: the stage (pre-RC trial or RC),
  the candidate (version or build, commit, image) and the baseline (version, commit), the release issue, a class table (count and
  issue links per class), the clusters (one PR each) and the issues already
  tracked elsewhere. Rewrite only the current run's section as children land;
  a total line above the sections sums them.
- Attach a `Prompt` document (`linear document create --issue <parent>`) before filing children:
  copy the Prompt of the most recent QA epic that has one and change only the epic link and
  title, the candidate build and commit (`git log <commit>..origin/main`), and
  what Urgent means for this release. A second run of the same day adds its
  build and commit to that Prompt instead of replacing them.
  Its *When to stop and ask* sets a child that waits on a decision to the
  `Needs decision` state, never `In Review` or `Needs human`, and it requests
  no Copilot review (Devin is the automated reviewer); fix a copied Prompt
  that says otherwise.

## A child waiting on a decision

A child that needs a decision from a person (a product or UX choice, a
security posture or API contract change, a rollout-switch call, prod data or
infrastructure) is set to the `Needs decision` state with the question in a
comment, and goes back to `In Progress` once the answer is in its comments.

## Priority

| Priority | Findings |
|---|---|
| Urgent | regressions against `<prev>` (`baseline_result: does-not-reproduce`) and release blockers, whatever their severity |
| High | security findings (theme `security`), also when pre-existing |
| Medium | other majors |
| Low | the rest |

File Urgent and High children as they are confirmed during the run; file the
rest after triage. Tell the operator about every Urgent child at once.

## Before filing: duplicates and merges

1. Map every finding to existing TEAG issues: first the children of every
   top-level issue (parent) labelled `QA`, including the one this run files into (an earlier run
   of the same day may have filed the same defect there) (`linear issue list --team TEAG --all-states
   --all-assignees --limit all --label QA`, then each parent's sub-issues, open and closed), then the
   parentless `QA` issues of `scripts/rc/linear_report.py` (each carries an `rc-fingerprint` line), then anything
   else (read the issue, not just its title), into
   `$RUN/triage/linear_map.jsonl`: `{finding, match, match_state, relation,
   why}` with relation `duplicate`, `incomplete-fix`, `related` or null. A
   research agent does this read-only. The previous run's
   `triage/linear_map.jsonl` maps many of the same defects.
2. A `duplicate` (or an `incomplete-fix` whose issue is still open) is not
   filed again: it gets a comment on the existing issue with the new evidence
   zip. An `incomplete-fix` of a Done issue is a new child that links the old
   one.
3. Findings with one root cause that one PR fixes, and findings so similar or
   close that one person fixes them in one change (the same screen, command
   or route, the same kind of defect), are merged into one issue:
   list them in `$RUN/triage/merge.json` as `[{title, why, findings: [ids]}]`
   (first id leads), from the clusters in `triage.md`. Keep a regression out
   of a group of non-regressions, so its Urgent fix can be cherry-picked
   alone.

4. A finding of the deterministic suite names its tests in `tests`
   (or its `key`, `findings.md`). Its issue ends with the `rc-fingerprint` lines the daily
   run's reporter (`scripts/rc/linear_report.py`) writes and looks for, so the
   next run comments on that issue instead of filing it again. `--apply` looks
   the fingerprints up in Linear and refuses to file a finding that is already
   open, or two findings of one run that are the same failure; map or merge
   them. Two runs that file at the same moment are not serialized. When the issue a suite finding duplicates has
   no such line, add the line to its description; `--apply` stops and names the
   line and the issue.

## Filing

`scripts/linear_issues.py` renders every issue body, merged issue and
duplicate comment from `findings.jsonl`, `triage/lead.jsonl`,
`triage/plain/findings_plain.json`, `linear_map.jsonl` and `merge.json`,
zips each finding's evidence (only files inside its own charter directory),
and with `--apply` files them through the `linear` CLI. `--meta` is a JSON
file with the run's facts (`rc`, `commit`, `image`, `rc_host`, `prev`,
`prev_commit`, `baseline_host`, `date`, `parent`, `release`, `prefix`,
`team`, `project`, `cycle`). Priority and class follow the report's
classification (`classify_regression` in `build_report.py`); a finding whose
`release_blocking` starts with "yes" is Urgent.

Every Linear write is recorded in `$RUN/triage/linear/filed.jsonl` before it
is sent (`"confirmed": false`) and again once Linear confirms it, with its
member findings and whether its evidence zip still has to be attached
(`attach_pending`). A later `--apply` skips every finding listed there and
finishes pending attachments first. When a run dies between sending and
confirming, the next `--apply` stops and names the finding: check Linear, then
either set `"issue"` and `"confirmed": true` on that line or delete it. Seed
the ledger with a child filed by hand earlier in the run, one line each, with the finding's `rc-fingerprint` lines (step 4) in its description:
`{"finding": "C4-001", "members": ["C4-001"], "action": "create", "issue": "TEAG-895", "priority": "high", "confirmed": true, "attach_pending": false}`.
A finding with no plain-language text, alone or in a merge group, is listed
and not filed, and `--apply` refuses to run until the text is written; a
duplicate comment does not need it. One run at a time: a lock in `triage/linear/` refuses a second.

Merge groups must be disjoint. A group is filed whole when any member passes
`--priority` / `--confirmed-only`, at the highest priority of its members. A
group with a member already filed on its own is not filed again: the script
names it, and the operator regroups the rest in `merge.json`. The ledger is
replaced atomically, and a pending attachment whose zip is gone is rebuilt
from the evidence or reported, never marked done.

```bash
S=.claude/skills/agnes-rc-regression/scripts
M=$RUN/triage/linear_meta.json
# during the run: only confirmed Urgent and High findings
.venv/bin/python -I $S/linear_issues.py --run-dir $RUN --meta $M --priority urgent --priority high --confirmed-only
.venv/bin/python -I $S/linear_issues.py --run-dir $RUN --meta $M --priority urgent --priority high --confirmed-only --apply
# after triage: everything not yet filed
.venv/bin/python -I $S/linear_issues.py --run-dir $RUN --meta $M
.venv/bin/python -I $S/linear_issues.py --run-dir $RUN --meta $M --apply
```

Review the printed plan and a few rendered bodies before `--apply`. Before any
Linear write, `--apply` scans every body it is about to send and every file in
every evidence zip with `scripts/rc/scan_secrets.py` and stops on a hit; it
renders the bodies again from the run's files, so fix a hit in the source
finding, plain text or evidence, never in the rendered body; for a pending
attachment also delete its `<finding>-evidence.zip` so it is rebuilt. Issue
titles are scanned too, and a hit is never printed. Every selected finding
needs a line in `linear_map.jsonl` (relation null when nothing matches);
`--apply` refuses to run without it. Evidence paths may be relative to the
charter directory or absolute inside it; a listed file that is missing is
reported and left out of the zip and the body, and so is a compressed file
(zip, gzip, bzip2, xz), which the scan cannot read: extract, scan and attach
it by hand. With `--priority`, a finding without plain-language text cannot
be classified and blocks `--apply` like any other missing text. An attachment upload that
times out after Linear stored it is uploaded again on the next run, which
leaves a second copy of the same zip on the issue. A finding triage marked
`status: duplicate` is filed only as a comment on its mapped issue; one that
duplicates another finding of this run is closed as `resolved` instead (a suite
finding first passes its `tests` or `key` to the finding that stays), and
`--apply` refuses a `duplicate` with no open issue to comment on, and counts
as confirmed for `--confirmed-only` when it was reproduced twice. A merge
group missing plain text blocks `--apply` only when the run selects it. Each child carries: a header naming the
finding, candidate, baseline, parent and release; a summary; a fact table
(class, severity, release-blocking, status with reproduction count, baseline
result, surface and route, persona, charter); steps, expected and actual; the
suspected `file:line` at the RC commit, the classification and a suggested
fix; related issues; the evidence zip in Resources; and a pointer to the
parent's Prompt. Labels: `Bug`, `Fix`, `QA`, `Web app` for UI findings or
`Platform` for the rest, and one `domain:*` label: the finding's `domain`, else
the domain of its first test (or its `key`) in `tests/remote/domains.yaml`, else the fallback
`domain:shared`. A merged issue takes the domain of its first finding. Children are filed unassigned; whoever takes one
assigns it to themselves.

Afterwards rewrite this run's section of the parent's description with the
final class table, the clusters and the duplicates, update the total line, and put the parent's link next to the report
link in the release issue.
