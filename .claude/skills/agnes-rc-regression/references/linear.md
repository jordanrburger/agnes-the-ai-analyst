# Findings in Linear

Only when the operator asks for it in this session. The run's findings go to
one Linear parent issue (a QA epic) on team TEAG, as self-contained child
issues a coding agent can take without the run directory. The format follows
the earlier QA epics (label `QA`: TEAG-590, TEAG-687, TEAG-762, TEAG-894);
read the newest one before filing, and match it where it has moved on.

## The parent

- Create it as soon as the operator asks, before the run ends, so urgent
  findings can be worked while the run continues. Title
  `RC <rc> (<build>) findings against <prev-version>`; labels `Bug`, `QA`;
  priority Urgent; the current cycle; project `Agnes Development`; assigned to
  the operator; state In Progress.
- The description names the candidate (version, commit, image) and the
  baseline (version, commit), the release issue, a class table (count and
  issue links per class), the clusters (one PR each) and the issues already
  tracked elsewhere. Rewrite it as children land.
- Attach a `Prompt` document (`linear document create --issue <parent>`):
  copy the Prompt of the previous QA epic and change only the epic link and
  title, the candidate build and commit (`git log <commit>..origin/main`), and
  what Urgent means for this release.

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

1. Map every finding to existing TEAG issues (children of the QA epics and
   anything else; read the issue, not just its title) into
   `$RUN/triage/linear_map.jsonl`: `{finding, match, match_state, relation,
   why}` with relation `duplicate`, `incomplete-fix`, `related` or null. A
   research agent does this read-only. The previous run's
   `triage/linear_map.jsonl` maps many of the same defects.
2. A `duplicate` (or an `incomplete-fix` whose issue is still open) is not
   filed again: it gets a comment on the existing issue with the new evidence
   zip. An `incomplete-fix` of a Done issue is a new child that links the old
   one.
3. Findings with one root cause that one PR fixes are merged into one issue:
   list them in `$RUN/triage/merge.json` as `[{title, why, findings: [ids]}]`
   (first id leads), from the clusters in `triage.md`. Keep a regression out
   of a group of non-regressions, so its Urgent fix can be cherry-picked
   alone.

## Filing

`scripts/linear_issues.py` renders every issue body, merged issue and
duplicate comment from `findings.jsonl`, `triage/lead.jsonl`,
`triage/plain/findings_plain.json`, `linear_map.jsonl` and `merge.json`,
zips each finding's evidence, and with `--apply` files them through the
`linear` CLI. `--meta` is a JSON file with the run's facts (`rc`, `commit`,
`image`, `rc_host`, `prev`, `prev_commit`, `baseline_host`, `date`, `parent`,
`release`, `prefix`, `team`, `project`, `cycle`). It records every created
issue and comment in `$RUN/triage/linear/filed.jsonl` and skips what is
there, so a re-run never files twice; seed that ledger with children filed by
hand earlier in the run.

```bash
S=.claude/skills/agnes-rc-regression/scripts
python3 -I $S/linear_issues.py --run-dir $RUN --meta $RUN/triage/linear_meta.json
python3 -I $RUN/src/scripts/rc/scan_secrets.py $RUN/triage/linear/*.md
python3 -I $S/linear_issues.py --run-dir $RUN --meta $RUN/triage/linear_meta.json --apply
```

Review the printed plan and a few rendered bodies before `--apply`, and scan
every body and zip for secrets. Each child carries: a header naming the
finding, candidate, baseline, parent and release; a summary; a fact table
(class, severity, release-blocking, status with reproduction count, baseline
result, surface and route, persona, charter); steps, expected and actual; the
suspected `file:line` at the RC commit, the classification and a suggested
fix; related issues; the evidence zip in Resources; and a pointer to the
parent's Prompt. Labels: `Bug`, `Fix` and `Web app` for UI findings or
`Platform` for the rest.

Afterwards rewrite the parent's description with the final class table, the
clusters and the duplicates, and put the parent's link next to the report
link in the release issue.
