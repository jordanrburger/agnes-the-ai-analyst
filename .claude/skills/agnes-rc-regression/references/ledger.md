# QA ledger

The ledger is two JSON Lines files, `ledger.jsonl` and `runs.jsonl`, on the
orphan branch `qa-ledger` of this repository. The branch shares no history with
`main` and holds only these two files (later also `control.json` and
`handoff/`), so a push to it changes nothing in `main`'s workflows or release.
Anyone with repository access can read it: it holds ids, states and commit
hashes only, never customer data, instance text, evidence bodies or secrets.

`ledger.jsonl` remembers every tested inventory row and its outcome, so the
next run knows what to leave alone and what to re-check. `runs.jsonl` has one
row per run, so the next run knows where the previous one stopped. Both are
append-only; a correction is a new row, the last row for a `row_id` wins.

`$RUN/runs.jsonl` of [`daily.md`](daily.md) step 1 is a different file: the
step log of one run, kept on the operator's machine. The ledger's `runs.jsonl`
is on the branch.

## `runs.jsonl`

One object per line, one line per run (a skipped day is a line too).

| Field | Type | Meaning |
|---|---|---|
| `run_id` | string | the run directory's name unless `--run-id` says otherwise |
| `mode` | `daily` or `weekly` | |
| `date` | `YYYY-MM-DD` | UTC date of the verdict |
| `instance` | string | the instance's profile or host label, never a token |
| `build_tag` | string | `build_tag` of `/api/version`, not "today's `main`" |
| `status` | `ok` or `skipped` | only `ok` rows move the diff base |
| `reason` | string | why a day was skipped (readiness failed, no verdict); empty when `ok` |
| `base` | commit | the diff base the run used |
| `head` | commit | the commit of the tested build; the next run's `base` |
| `diff_class` | `empty`, `docs-tests`, `normal` or `large` | the class `diff_scope.py` assigns |
| `charters_reached` | list of charter ids | charters with at least one pass, fail or blocked row |
| `charters_deferred` | list of charter ids | charters with a row over the cap, deferred for time or not reached |
| `started` | UTC timestamp or null | `window_start` of `triage/summary.json` |
| `ended` | UTC timestamp | `verdict_at`, or the append time when no verdict was logged |
| `duration_minutes` | number or null | `minutes_to_verdict` of `triage/summary.json` |
| `lanes` | object | end of each lane by name (`agents`; `automation` once the automated shards exist), null when the lane did not run |
| `tokens` | integer or null | the run's token total as the operator measured it; null when not measured |

## `ledger.jsonl`

One object per line, one line per row of a run. The first nine fields are the
plan's ledger fields; `run_id` ties a row to its `runs.jsonl` line.

| Field | Type | Meaning |
|---|---|---|
| `row_id` | string | the inventory row (`C1-12`) or a daily scope row (`D2-3`) |
| `charter` | string | the row's `owner` in `coverage_final.csv`, else the agent that recorded it |
| `date` | `YYYY-MM-DD` | as in `runs.jsonl` |
| `instance` | string | as in `runs.jsonl` |
| `build` | string | `build_tag` of the run |
| `commit` | commit | `head` of the run |
| `result` | string | the row's `status` in `coverage_final.csv`: `pass`, `fail`, `blocked:<reason>`, `deferred:<reason>`, `n/a:<reason>` or `not-reached` |
| `issue` | string | the Linear issue for a failed row, else empty |
| `evidence` | string | a repository-relative path or a link, never the evidence text; empty when none |
| `mode` | `daily` or `weekly` | |
| `run_id` | string | the `runs.jsonl` line this row belongs to |

How the next run reads it: a row whose last `result` is `pass` on a commit the
diff did not touch is left alone; `fail` with an `issue` is re-checked when the
issue's fix reaches the build; `blocked`, `deferred` and `not-reached` rows go
first in the next list.

## Using it from a run

`scripts/qa_ledger.py` reads and writes the two files; the operator keeps the
branch checked out as a worktree outside the repository's own checkout:

```bash
S=.claude/skills/agnes-rc-regression/scripts
PY=.venv/bin/python
git fetch -q origin qa-ledger
git worktree add --detach ~/agnes-rc-runs/qa-ledger origin/qa-ledger
```

Read the diff base before the scope step:

```bash
$PY -I $S/qa_ledger.py base --ledger-dir ~/agnes-rc-runs/qa-ledger
```

It prints `head` of the last `ok` row and exits non-zero with a message when
there is none (the first run, which takes the last `stable-*` tag instead).

Append after the report, once `daily_report.py` and `coverage_final.py
--rows-file` have written `triage/summary.json` and `triage/coverage_final.csv`:

```bash
$PY -I $S/qa_ledger.py append --ledger-dir ~/agnes-rc-runs/qa-ledger --run-dir "$RUN" \
  --instance <daily-profile> --build-tag "$TAG" --base <base> --head <head> \
  --diff-class <empty|docs-tests|normal|large> --tokens <total>
```

A day that is skipped appends `--skipped "<reason>"` instead of the coverage
files; its row keeps the diff base where it was. Then publish:

```bash
git -C ~/agnes-rc-runs/qa-ledger add ledger.jsonl runs.jsonl
git -C ~/agnes-rc-runs/qa-ledger commit -m "qa-ledger: <run_id>"
git -C ~/agnes-rc-runs/qa-ledger push origin HEAD:qa-ledger
```

A rejected push means another run wrote first: fetch, rebase the one commit,
push again; never force-push. The ledger-to-hand-off script and the rotation
(`ledger.py`) are separate work and not described here.
