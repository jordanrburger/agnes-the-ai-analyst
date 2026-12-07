# Daily mode

A short regression of yesterday's merges on the test instance that runs the
`:daily` build (`<daily-instance>`). The verdict is due within one hour of the
window's start. It does not replace the RC regression: the full or patch run
stays the release gate. It finds new-feature defects and regressions the day
after the merge, while their PRs are fresh.

Settings live in [`../scripts/daily_config.json`](../scripts/daily_config.json):
the window, the agents' hard stop, the row cap per charter, the churn that
earns a PR a second row, the eight daily charters D1–D8 with the code areas
they cover, the pages of the console check, the double-Send modes, the
browser and the waits of the scripted checks.
Change them there, not in this text.

## Starting a run

The operator needs an admin account on `<daily-instance>`, a checkout of this
repository with `uv sync --frozen --extra dev --extra server` done, Google
Chrome installed, and Claude Code opened in the checkout. The skill is
explicit-only, so the operator starts it by name, for example:

```text
/agnes-rc-regression daily on <daily-instance URL>, CLI profile <daily-profile>.
Base: <head of the previous daily run, or a stable-* tag>. Head: the commit of the build the instance reports.
Start every charter agent that has rows at once. File the confirmed findings in Linear (step 7).
Finish with the cleanup of step 9 and tell me the minutes to the verdict and the row counts from daily_report.py.
```

During the run the operator approves the CLI sign-in link the setup prints,
is asked before the run continues past another active run on the instance,
and reviews the cleanup's list before the lead deletes anything.

## Rules

Three rules carry the mode:

- A row written from a changelog tests what the changelog promises. Every row
  also tries one variant next to that path (a legacy or edge input, another
  owner's object, the switch-off path), because a defect sits off the path the
  changelog describes more often than on it.
- A rollout switch that is off on the daily instance is the product customers
  run, so the off path is tested; only the on path is blocked.
- "Within the hour" means a verdict with its coverage: the report counts
  blocked, deferred and unfinished rows next to the verdicts.

## 1. Window and roles

The operator starts the run; the lead agent drives it and is the operator's
only contact, as in step 0 of the skill. One run at a time on
`<daily-instance>`: before writing anything, list users whose email starts
with `rcqa-` or `qad-` and, for every run id that is not this one, check
`/api/admin/users/<id>/activity` for activity in the last 30 minutes, as
precondition 3 of the skill describes. A daily run and a release regression on
one instance measure each other, so either one active stops the run.

The automated daily regression (`rc-regression-daily.yml`) writes to the same
`<daily-instance>` and to qa-baseline, so hold it first. Before anything
writes to `<daily-instance>` or qa-baseline, run the hold block of
keboola/agnes-fleet `.claude/skills/agnes-release/references/fleet.md` §3 (The
release regression) in the foreground with `HOLD_HOURS=4` in place of `HOLD_HOURS=72`. It sets the repository variable
`RC_DAILY_HOLD`, cancels the daily dispatchers already in flight and waits
until no `rc-regression.yml` run is left. Continue only after it printed
`HOLD OK`; a run that ends without it stops here. `HOLD OK` prints the UTC time
the hold ends; run the block again before that time if the session goes on
longer. The hold is never cleared by hand, as that section describes.

| Minute | Step |
|---|---|
| before 0 | setup, personas, guard snapshot, scope (not timed) |
| 0 | `timed_window` starts; charters and scripted checks start together |
| `agent_stop_minute` | every charter agent stops; rows not reached are `deferred: time` |
| `agent_read_until_minute` | nothing an agent writes after this is read |
| until `report_by_minute` | second reproductions of findings, triage, `daily_report.py`, report |
| `window_minutes` | the verdict is published; the lead logs the `verdict` point |

Log the window's start and the verdict to `$RUN/runs.jsonl` when they happen,
so the report measures the window instead of estimating it:

```bash
printf '{"step":"%s","event":"%s","t":"%s"}\n' timed_window start "$(date -u +%FT%TZ)" >> "$RUN/runs.jsonl"
printf '{"step":"%s","event":"%s","t":"%s"}\n' verdict point "$(date -u +%FT%TZ)" >> "$RUN/runs.jsonl"
```

## 2. Setup

The scripts need the repository's environment (`uv sync --frozen --extra dev
--extra server`, which brings httpx and Playwright) and a local Google Chrome,
the browser `browser_channel` names; `PY=.venv/bin/python` below. Run every
command from the repository root.

Run the skill's **Setup** block with two changes: `RUN=~/agnes-rc-runs/$(date
-u +%Y%m%dT%H%M%SZ)-daily`, and one instance in the loop,
`for spec in "daily <daily-profile> <daily-instance>"; do`. That writes
`$RUN/daily.token.json`, `$RUN/daily.env` and `$RUN/daily.auth`; the revoke
loop before it also revokes `daily.token.json` of finished runs. Install the
instance's own CLI into `$RUN/venvs/cli` with the CLI block that follows the
setup, reading `$RUN/daily.env` instead of `$RUN/rc.env`.

```bash
S=.claude/skills/agnes-rc-regression/scripts
PY=.venv/bin/python
RUN_ID=<letters and digits, unique per run>
(set -a; . "$RUN/daily.env"; set +a; $PY -I $S/rc_guard.py snapshot "$RUN/baseline/guard.json")
(set -a; . "$RUN/daily.env"; set +a; $PY -I $S/daily_personas.py --run-id "$RUN_ID" --out "$RUN/state.json")
```

`daily_personas.py` creates `qad-<run_id>-user@<persona_domain>` and
`qad-<run_id>-admin@<persona_domain>` (the admin in the Admin group), signs both in,
and writes their sessions only into `$RUN/state.json` and, for the leak check,
`$RUN/persona-user.token.json` and `$RUN/persona-admin.token.json`, all mode
0600. It prints the persona names, never a credential.

`persona_domain` in the config (default `example.com`, `--persona-domain`
overrides it) must be a domain the instance lets an admin's CLI token create
password accounts for. An instance whose sign-in domains exclude it refuses
the first account; the script then stops before creating anything and says
which setting to change. With super admin mode on, run the setup signed in as
a super admin: the instance withholds the password link from other admins.
`state.json` is written as soon as an account exists, and when setup fails
half way the script hard-deletes the accounts it created, so nothing is left
that cleanup cannot find.

## 3. Scope

The diff is what reached the daily instance since the last daily run. `<base>`
is the head of the previous finished run, which `qa_ledger.py base` prints from
the ledger's `runs.jsonl` ([`ledger.md`](ledger.md); fast-forward the ledger
worktree first); with no row there (the
first run), the last `stable-*` tag before the previous `:daily` promotion. `<head>` is the commit of the build the instance
runs:

```bash
set -a; . "$RUN/daily.env"; set +a
TAG=$(curl -s -H @"$RUN/daily.auth" "$AGNES_RC_URL/api/version" | jq -r .build_tag)
git fetch -q origin main --tags
git rev-parse "$TAG^{commit}"
```

If the build tag does not resolve to a commit, the instance is mid-deploy or
runs an unknown build: stop and tell the operator. Then:

```bash
$PY -I $S/daily_scope.py --run-dir "$RUN" --base <base> --head <head>
```

It classifies every first-parent merge of the range by the code it changes
(`areas` and `title_areas` in the config), skips PRs with no testable surface
(clients, docs, CI, tests), and writes for each charter
`$RUN/scope/must_check_D<n>.md`: one row per PR, a second row for a PR with
churn at or over `second_row_min_churn`, most churn first, rows past
`row_cap_per_charter` tagged `[DEFERRED: over cap]`. `scope/mapping.md` maps
every PR to its rows and `scope/summary.json` holds the counts. A PR whose
area no charter covers is listed as `deferred: no charter`; add the area to a
charter in the config rather than dropping it.

## 4. Charters and scripted checks

Fill [`daily-rules.md`](daily-rules.md) into `$RUN/rules.md`. Start one agent
for every charter whose must-check list has rows, all at once, each with a
one-line prompt written to `$RUN/prompts/daily_D<n>.txt`:

```text
You are charter agent D<n> of a daily QA regression on <daily-instance>. Read and follow $RUN/rules.md exactly (hard stop <UTC>). Your must-check list is $RUN/scope/must_check_D<n>.md; work the rows in order, then stop. Write outputs into $RUN/D<n>/. Use CLI config dir $RUN/cli-config/D<n>. Context: $RUN/scope/mapping.md. The deployed commit is <head>; the diff under test is <base>..<head>.
```

At the same time the lead runs the scripted checks, which stop starting new
checks after `checks_deadline_minutes`:

```bash
$PY -I $S/daily_checks.py --run-dir "$RUN"
```

- **Page console:** every page in `pages` per persona; a console error, page
  error or 5xx fails it, and a page that does not load is `blocked: harness`.
- **Double Send**, in each of `double_send_modes`, among them two clicks on
  the same screen spot 80 ms apart: it fails on more than one user message, on
  any cancel request or cancel frame the second activation sent, and on an
  answer that is not the single word asked for. Counting messages alone would
  pass a send followed by a stop.
- **Stop and reload:** Stop during a long answer, reload, then a follow-up.
  It fails when Stop never became clickable, when neither a cancel request nor
  a stopped turn is recorded, when the composer stays disabled, or when the
  follow-up gets no answer.

Each check and each double-Send mode is isolated: one that cannot run is
`blocked: harness` with the error, never pass, and the others still run. A
browser that does not start is one `blocked: harness` entry. The results are
in `$RUN/checks/results.json`.

While the agents run, the lead keeps the skill's `Monitor` loop of step 4
running against `$RUN/daily.env`, and next to it a probe log that the report
reads, one probe every 20 seconds until the window ends:

```bash
mkdir -p "$RUN/lead"; set -a; . "$RUN/daily.env"; set +a
while true; do
  t=$(curl -s -o /dev/null -w '%{http_code} %{time_total}' -m 20 "$AGNES_RC_URL/api/health" || echo "000 20")
  echo "$(date -u +%H:%M:%S) $t" >> "$RUN/lead/health.log"
  sleep 20
done
```

When each agent finishes, the lead runs both guards. The leak check covers the
operator token and both persona sessions; `verify` allows the run's own admin
persona, which joined the Admin group after the snapshot:

```bash
$PY -I $S/rc_guard.py leakcheck --token-file "$RUN/daily.token.json" --token-file "$RUN/persona-user.token.json" --token-file "$RUN/persona-admin.token.json" <the agent's output file> "$RUN/D<n>"
(set -a; . "$RUN/daily.env"; set +a; $PY -I $S/rc_guard.py verify "$RUN/baseline/guard.json" --allow "qad-$RUN_ID-admin@<persona_domain>")
```

A token hit or drift stops the run as step 4 of the skill describes.

## 5. Findings and triage

A finding is confirmed after two independent reproductions, as in step 5 of
the skill. There is no baseline instance in daily mode, so the class comes
from the code: did the code path change in `<base>..<head>` (`git log
--oneline <base>..<head> -- <path>`, naming the PR)? A finding on unchanged
code is `pre-existing`; on changed code, `regression` when the behaviour
existed before the PR, otherwise `new-feature-defect`. The agent writes the
class and the PR into `findings.jsonl`; the lead corrects them where the code
says otherwise and re-runs every major or blocker once before the report.

The lead's corrections go into `$RUN/triage/lead.jsonl`, one object per line
with `id` and only the fields it changes, as in
[`findings.md`](findings.md#triage-overrides--runtriageleadjsonl); the last
line for an id wins. In daily mode the fields are `severity`, `class`, `pr`,
`repro_count`, `status` and `lead_note`: there is no baseline instance, so
`baseline_result` and `regression_of` do not apply, and a corrected class goes
into `class` with the PR that changed the code path in `pr`. A finding the lead could not reproduce gets its
`repro_count` lowered and a `lead_note` that says why; one that is not a
defect gets `status` `not-a-bug` (or `duplicate`, `resolved`) and leaves the
counts. A failed scripted check that reproduces is a finding too: the lead
writes it in the same format into `$RUN/lead/findings.jsonl` with an `L-F<n>`
id, its evidence under `checks/evidence/`.

## 6. Report and verdict

```bash
$PY -I $S/daily_report.py --run-dir "$RUN"
```

It writes `$RUN/triage/summary.json` and prints what the report states first:

- minutes from the window's start to the verdict, against `window_minutes`,
  marked late when over;
- rows in scope, rows with a verdict (pass and fail), blocked rows by reason,
  rows over the cap, rows `deferred: time` and rows no agent reached
  (unfinished), and the switched-on parts blocked behind an off switch;
- confirmed findings of the charters and the lead, after the lead's
  overrides, regressions first and then by severity, the ids of unconfirmed
  ones, the ones the lead closed and any override whose id no finding has;
- agent-minutes, scripted check results with every failed check and its
  reason, and the instance's health.

`$RUN/report.md` then lists, in this order: the verdict in one line (a
confirmed regression or blocker first), the coverage counts above, the
confirmed findings with id, severity, class, PR and evidence, the unconfirmed
ones, what was not tested and why, and the guard results (no token in any
output, no drift of admins or switches). A daily run and a release regression
test different ranges, so their times and costs are not compared.

Log the `verdict` point when the report is written. A verdict later than
`window_minutes` says so in its first line with the reason.

## 7. Findings in Linear

Confirmed findings are filed as sub-issues of the day's
`Regression tests findings <YYYY-MM-DD>` parent; create it when it does not exist yet (a day with no confirmed finding needs none).
The deterministic daily run files its new findings as standalone issues without a parent; how it
handles repeat findings (which may sit on children of older day parents) is in `docs/RELEASING.md`
(Linear report). Use the title, labels,
project and state of [`linear.md`](linear.md), and attach its `Prompt` before filing the first child
(also on a parent that lacks one). First make its duplicate check,
and give each child the labels it names, the `domain:*` label included. A duplicate gets a comment with the new
evidence instead. Priority follows step 7b of the skill. Unconfirmed findings
stay in the report.

Before any Linear write, the lead writes each issue's title and body to a file
under `$RUN/triage/linear/` and scans it together with every evidence file it
attaches; a hit stops the filing, and the source finding or evidence is fixed,
never the rendered body:

```bash
$PY -I scripts/rc/scan_secrets.py "$RUN"/triage/linear/* <evidence files>
```

## 8. Ledger

After the findings are filed, record the run on the `qa-ledger` branch as
[`ledger.md`](ledger.md) describes. Turn the scope's rows into a rows file,
merge the agents' statuses (a row no agent reached becomes `not-reached`), then
append and publish (`--issues-file` takes a JSON object from row id to Linear issue for failed rows):

Bring the ledger worktree to the published tip first (`ledger.md`); on a day
whose `scope/summary.json` has `rows_in_scope` 0, skip the first two commands
and add `--empty-scope` to the append.

```bash
cat "$RUN"/scope/must_check_D*.md > "$RUN/scope/rows.txt"
$PY -I $S/coverage_final.py --run-dir "$RUN" --rows-file "$RUN/scope/rows.txt"
$PY -I $S/qa_ledger.py append --ledger-dir ~/agnes-rc-runs/qa-ledger --run-dir "$RUN" --instance <daily-profile> --build-tag "$TAG" --base <base> --head <head> --diff-class <class>
```

A day with no verdict (readiness failed twice) appends `--skipped "<reason>"`,
so the next run starts from the same base.

## 9. Cleanup

```bash
(set -a; . "$RUN/daily.env"; set +a; $PY -I $S/daily_cleanup.py --run-dir "$RUN")
(set -a; . "$RUN/daily.env"; set +a; $PY -I $S/daily_cleanup.py --run-dir "$RUN" --delete)
(set -a; . "$RUN/daily.env"; set +a; $PY -I $S/rc_guard.py verify "$RUN/baseline/guard.json")
```

The first call lists what each persona owns (conversations, artifacts) and
the personas; review it, then delete. A listing that fails stops the script
before anything is deleted from there on. A live artifact is moved to the
trash before it is purged. A persona that still owns an artifact afterwards is
kept and listed, because the instance refuses to delete it; name it in
`final_cleanup.md`. The script removes the admin persona from the Admin group
and hard-deletes the personas, which ends their sessions.
`verify`, now without `--allow`, must report no drift.

Then revoke the operator token and remove the run's credential files, as step
10 of the skill does for a release run:

```bash
if $PY -I $S/rc_guard.py revoke "$RUN/daily.token.json"; then rm -f "$RUN/daily.token.json"; else echo "daily PAT NOT revoked: $RUN/daily.token.json kept"; fi
rm -f "$RUN/state.json" "$RUN"/persona-*.token.json "$RUN/daily.env" "$RUN/daily.auth"
find "$RUN" -path '*/cli-config' -prune -exec rm -rf {} +
find "$RUN" \( -name '*token.json' -o -name '*.auth' -o -name '*.env' \) -print
```

The last command prints nothing but a kept token file. The lead then writes
`$RUN/triage/final_cleanup.md`: objects an agent created that the personas do
not own, anything a delete refused, a kept token file, each with the reason,
or `nothing left`. That file marks the run as finished, so the next run's
setup sweep retries a kept token.
