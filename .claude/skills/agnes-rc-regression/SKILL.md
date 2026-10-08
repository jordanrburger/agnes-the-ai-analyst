---
name: agnes-rc-regression
description: Run the manual release regression of an Agnes release candidate deployed on a test instance — scope from the diff since the last tag, seed, charter agents C1–C8 plus an ISTQB wave, 2-repro findings, regression triage against a baseline instance that runs the previous release (code comparison as the fallback), a bilingual report and an informational comment on the cut PR. Use only when a person explicitly asks to regression-test a release candidate before a release.
disable-model-invocation: true
allowed-tools: Bash, Read, Write, Edit, Grep, Glob, Agent
---

# agnes-rc-regression

The deterministic part of release testing is `tests/remote/` (run from this
repository's nightly workflow once the fleet has deployed the candidate to the
test instance; the fleet only deploys and hands over, and the run never blocks
anything). This skill is
the other part: an exploratory, change-driven regression a person starts by
hand for one release candidate. Its output is information and never blocks the
release; the release owner reads it. The agent never labels, approves, merges
or tags.

Throughout, `<rc-instance>` is the base URL of the test instance that runs the
release candidate, `<baseline-instance>` the base URL of a second test instance
that runs the release customers run now, `<rc>` the release candidate
(e.g. `1.5.0-rc1`), `<prev>` the previous release tag (e.g. `v1.4.0`) and `$RUN`
the run directory, **outside the repository**
(e.g. `~/agnes-rc-runs/<date>-<rc>`). The directory `$RUN/baseline/` and the
charter `baseline` mean the deterministic suite run, not the baseline instance.
Nothing from a run is committed except the
ratchet tests (step 10).

## 1. Preconditions — stop if one fails

1. The RC is deployed on `<rc-instance>`: `curl -s <rc-instance>/api/version | jq '{version, image_tag, build_tag}'`
   matches the cut PR's version and build.
2. Credentials live in one env file per instance outside the repo, mode 0600
   (e.g. `~/.config/<rc-instance>-rc/env` and `~/.config/<baseline-instance>-rc/env`,
   each with `AGNES_RC_URL`, `AGNES_RC_TOKEN` (an admin service-account PAT of
   that instance, ≤ 365 days)). Load it with
   `set -a; . <file>; set +a` inside the command that needs it. **Never print,
   echo, cat, grep or log any value from it**, and never pass one to a subagent
   in a prompt. Check presence with `[ -n "$AGNES_RC_TOKEN" ] && echo set`.
3. The RC source is checked out read-only at the deployed commit
   (`git worktree add --detach $RUN/src <commit>`), and `<prev>` is fetched.
4. The baseline instance is valid (see "Baseline instance" below):
   `curl -s <baseline-instance>/api/version | jq '{version, image_tag, build_tag}'`
   shows `<prev>`, and its `image_tag` and `build_tag` both differ from the
   RC's. If they are the same (or both `unknown`), the baseline comparison is
   invalid: say so in `$RUN/baseline/baseline-instance.md` and in the report,
   skip every baseline step below and classify with the code comparison of
   step 6 only.
5. The deterministic suite has run against both instances with the same test
   code, from the RC checkout (`$RUN/src`), and the compared summary is at hand:

   ```bash
   cd $RUN/src
   (set -a; . <rc-env-file>; set +a
    AGNES_RC_EXPECTED_VERSION=<rc> pytest tests/remote -m "remote and not llm" -p no:cacheprovider \
      --junitxml=$RUN/baseline/junit.xml)
   (set -a; . <baseline-env-file>; set +a
    AGNES_RC_EXPECTED_VERSION=<prev without v> pytest tests/remote -m "remote and not llm" -p no:cacheprovider \
      --junitxml=$RUN/baseline/junit.baseline-instance.xml)
   git diff --name-only <prev>..<commit> -- tests/remote > $RUN/baseline/changed-tests.txt
   python scripts/rc/summarize_junit.py --junit $RUN/baseline/junit.xml \
     --baseline-junit $RUN/baseline/junit.baseline-instance.xml \
     --changed-tests $RUN/baseline/changed-tests.txt \
     --known tests/remote/known_issues.yaml --version <rc> --baseline-version <prev> \
     --out $RUN/baseline/summary.md
   ```

   Each new failure is already classified: regressions (fail on the RC, pass on
   the baseline) come first, then failures the baseline could not run (skipped
   or absent there, or from a test file added or changed since `<prev>`:
   usually a new feature the baseline lacks), then pre-existing ones (fail on
   both), then tests fixed in the RC. A known issue labelled
   `baseline passed: regression` is a regression even though it is known.
   A changed test that is "fixed in RC" simply works. These results are the first
   findings (charter `baseline`).

### Baseline instance

- It runs the release customers run now (`<prev>`), with the same
  configuration as `<rc-instance>`: the same flags and switch values, auth mode,
  chat provider, backend and data sources. Record its non-secret
  `/admin/server-config` into `$RUN/baseline/server-config.baseline-instance.json`
  and list every difference to the RC's in `$RUN/baseline/baseline-instance.md`;
  a difference that explains a result is named in that finding.
- Nothing else is tested on it. It exists to answer "did `<prev>` do the same?"
  for the deterministic suite and for exploratory findings, nothing more.
- Both instances converge on `tests/remote/profiles/regression.yaml` (feature
  switches, non-secret chat and model settings, required groups). With
  `AGNES_RC_URL` and `AGNES_RC_TOKEN` set for one instance,
  `python3 scripts/rc/apply_profile.py` prints what differs and `--apply`
  writes only that, then verifies it. Locked or env-pinned switches,
  infrastructure (each instance's own `project_id`) and secrets are outside
  the profile; it reports them as blocked instead of changing them. A `null`
  leaf left in an overlay is drift too: the script overwrites it only where
  the profile declares that exact path, and otherwise reports it and leaves
  it in place.
- It is seeded the same way as the RC (step 3, with its own env file and the
  same `AGNES_RC_RUN_ID`) and cleaned up the same way (step 11).

## 2. Scope from the diff

Everything that changed since `<prev>` is in scope; nothing else is.

- `git log --first-parent --oneline <prev>..<commit>` → every merged PR
  (`$RUN/scope/prs.tsv`: number, churn, files, title).
- The `## [<version>]` section of `CHANGELOG.md` at the RC commit, verbatim, into
  `$RUN/scope/changelog.md`. Every **BREAKING** bullet gets at least one check.
- New and changed migrations: `git diff --name-only <prev>..<commit> -- migrations/versions/`.
- Switch changes: `git diff <prev>..<commit> -- app/switches.py` (new flags, new
  defaults, locked flags). Record the live values from `/admin/server-config`
  into `$RUN/baseline/server-config.before.json` (non-secret fields only).
- Added routes: route decorators added under `app/api/` and `app/web/`.
- Churn by area (`git diff --stat`) ranks the risk: shared paths every user
  hits (chat turn handling, auth guards, token policy, migrations, query guards,
  sync defaults) rank above new features that are off by default.

Write `$RUN/scope/scope.md` (risk ranking) and one
`$RUN/scope/must_check_C<n>.md` per charter from the templates in
[`references/charters.md`](references/charters.md): each line one executable
check that names a route, persona and expected result, and cites its PR.

## 3. Seed

Reuse the deterministic suite's seed, do not write a second one. Seed both
instances, each with its own env file.
`tests/remote/_seed.py` creates the personas, groups, collections, data package
and grants, all prefixed `rcqa-<run_id>-`. To keep them for the charter agents:

```bash
set -a; . <env-file>; set +a
AGNES_RC_RUN_ID=<run_id> AGNES_RC_KEEP_SEED=1 pytest tests/remote/test_seed.py -m remote -p no:cacheprovider -q
```

`test_seed.py` requests the personas and the seeded tables, so this run
creates them and, with `AGNES_RC_KEEP_SEED=1`, leaves them in place; it creates
no agent. Use a fresh `<run_id>` of letters and digits only: the seed refuses a
run whose personas exist, and the purge in step 11 refuses a run id with any
other character, so that no other run's prefix can start with this one.

Read `tests/remote/_seed.py` for the exact names it creates. Persona
credentials the agents need (passwords, PATs, session JWTs) are minted by the
lead through the admin API into `$RUN/state.json` (mode 0600) with `jq`, so no
value ever reaches the terminal; agents read fields from it inside the same
command that uses them. The baseline instance's persona credentials go into
`$RUN/state.baseline-instance.json` (mode 0600) the same way. Record in
`$RUN/baseline/seed.md` which ids exist on each instance (no secrets).

## 4. Charters

Run C1–C8 as parallel agents, one charter each, each given
[`references/rules.md`](references/rules.md) (filled in for this run) and its
`must_check_C<n>.md`:

| Charter | Area |
|---|---|
| C1 | Route and page sweep (every page per persona, SPA vs `/_legacy` twins, new pages) |
| C2 | RBAC across surfaces (REST, UI, CLI, MCP; grants, packages, sharing) |
| C3 | Auth and tokens (session-only routes, PAT lifetime, redirects, forced password change) |
| C4 | Chat and agents (streaming, uploads, approvals, per-user caps, agent API) |
| C5 | Concurrency (formal-model invariants: one winner + 409s, leases, dedup) |
| C6 | Query, catalog, CLI (guards, metadata disclosure, refresh modes, CLI parity) |
| C7 | Admin, flags, observability (migrations, switch registry, server-config safety, retention) |
| C8 | Medium-risk breadth (new features, marketplace, memory, semantic layer, notifications) |

Then the ISTQB wave, after C1–C8 have reported (it reuses their routes):

| Wave | Technique |
|---|---|
| W2A | Boundary values and decision tables (persona × resource × surface; limits at n−1, n, n+1) |
| W2B | Accessibility (WCAG 2.2 AA via axe + keyboard), compatibility (Chromium/WebKit/Firefox, 375 px), usability |
| W2C | Performance (p50/p95 of the hot routes, a small concurrent load, no stall on pathological input) |

Budget LLM spend: chat checks use the fewest turns that prove the point.

## 5. Findings and confirmation

Each agent writes `$RUN/<charter>/{checklist.md, findings.jsonl, evidence/, cleanup.md}`
in the format of [`references/findings.md`](references/findings.md).
**A finding is confirmed only after two independent reproductions** (`repro_count >= 2`);
the lead re-runs every major or blocker once more before triage. A check that
did not run is `blocked: <reason>`, never `pass`.

**Every exploratory finding is then reproduced on `<baseline-instance>`** with
the same steps and persona before it is classified, and the result goes into
the finding's `baseline_result` (`reproduces`, `does-not-reproduce` or
`cannot-run: <reason>`, with evidence under `$RUN/<charter>/evidence/baseline/`).
Only the reproduction happens there; no new exploration.

## 6. Triage — is it a regression?

For every confirmed finding, decide from evidence, not by impression, whether
it is new in this release. The class comes from the baseline result; the code
comparison is the fallback only when the baseline could not run it (or the
baseline comparison is invalid, precondition 4). The mapping is in
[`references/findings.md`](references/findings.md):

1. `baseline_result: does-not-reproduce` → `regression`; find the PR that
   changed it (`git log <prev>..<commit> -- <path>`) and name it.
2. `baseline_result: reproduces` → `pre-existing`.
3. `baseline_result: cannot-run` (the route, page or flag does not exist in
   `<prev>`) → `new-feature-defect` when the feature is new in `<rc>`;
   otherwise fall back to code: locate the code path (`suspected_area`,
   `file:line` in `$RUN/src`), `git show <prev>:<path>` and a function-level
   diff against the RC, then classify as above or `unknown`.
4. Cluster duplicates under one root cause; record overrides in
   `$RUN/triage/lead.jsonl` (`id` + changed fields) and the clusters in
   `$RUN/triage/triage.md`.

## 7. Report

Build the bilingual report as described in [`references/report.md`](references/report.md):

```bash
python .claude/skills/agnes-rc-regression/scripts/build_report.py \
  --run-dir $RUN --out $RUN/triage/report.html --title "Agnes <rc> regression" --build <image-tag-or-commit>
```

It refuses to write when the page contains anything secret-like. Publish it
privately (or attach it) and link it from the regression comment.

## 8. Regression comment on the cut PR

Post one comment on the release-cut PR (template in `references/report.md`):
the headline, the regressions, what could not be tested, the link to the report
and the junit summary. It states facts only and ends with the line
`Informational: this regression never blocks the release.`
Do not label, approve or queue the PR.

## 9. Rules for agents

The full template is [`references/rules.md`](references/rules.md). The core:
two hosts only (`<rc-instance>`, and `<baseline-instance>` for reproductions),
every created name prefixed
`rcqa-<run_id>-<charter>-`, `@example.com` addresses only, flags restored to
their recorded values, no restarts unless the charter requires one (announced
with a timestamp), secrets never printed, and a permission denial is recorded
as `blocked: permission`, never worked around.

## 10. Ratchet — every confirmed finding becomes a test

The exploratory pass exists to find what the suite does not check yet. A
finding that stays only in a report is found again, by hand, at the next
release. So the pass ends with every confirmed finding either turned into a
test or listed with the reason it cannot be one.

### Where a finding goes

| The finding is about | Module | Marker |
|---|---|---|
| a documented limit or rule (length, range, required field, allowed values) | `test_boundaries.py`, one parametrized case per partition and boundary | `remote` |
| who may see or do what, across personas and surfaces | `test_rbac_matrix.py` (a new cell) or `test_mcp_parity.py` | `remote` |
| an admin setting, a feature switch, server-config behaviour | `test_admin_config.py`; a switch test restores the prior value in `finally` | `remote` |
| authentication, tokens, sessions, redirects | `test_auth_guards.py` | `remote` |
| the query endpoint, guards, formats | `test_query_guards.py` | `remote` |
| a route answering 5xx or leaking access | nothing to write: `test_route_sweep.py` covers every parameter-free GET; add a route to its exclusion list only with a reason | `remote` |
| the CLI | `test_cli.py`, with an isolated HOME per test | `remote` |
| chat turns, streaming, cancel, queueing | `test_chat_turns.py` / `test_chat_stream.py` | `remote`, `llm` |
| content at the upper size limits (near-limit uploads, bulk batches and zips, the largest sample tables, near-cap chat uploads) | `test_content_collections.py` / `test_content_tables.py` / `test_content_chat.py`: a size-dependent test is a standard-size case plus a `heavy`-marked case with the heavy size fixed in it (`pytest.param(..., marks=pytest.mark.heavy)`); the volume is read only by `RemoteConfig` in `_config.py`, and `AGNES_RC_VOLUME=heavy` only lets the `heavy` cases run, it never changes the size of an unmarked one. Run the heavy wave alone: `-m heavy` with `AGNES_RC_VOLUME=heavy` | `remote`, `heavy` |
| a sad-path hypothesis not yet confirmed against an instance (a race, an orphan, a broken file) | `test_sadpath_*.py`; runs only with `AGNES_RC_SADPATH=1`, see "Sad-path hypotheses" below | `remote`, `sadpath` |
| a test that leaves state cleanup cannot remove (store imports that create stub users) | the module of its area; runs only with `AGNES_RC_DISPOSABLE=1`, set only for a run against a throwaway instance and never in the shared env file | `remote`, `disposable` |
| a rendered page (HTML content, a control that must be absent) | `test_findings.py`, asserting on the served HTML | `remote` |
| accessibility, layout at a viewport, browser compatibility | `tests/remote/ui/` (Playwright + axe) | `remote`, `ui` |
| anything else deterministic over HTTP | `test_findings.py`, named after the behaviour, the finding id in the assertion message | `remote` |

### How to write it

1. Assert the **intended** behaviour, not the observed defect. The test fails
   on the current build; that is the point.
2. Name the finding id and the invariant in the assertion message. Use
   `brief(response)` from `tests/remote/_client.py`, never a response body.
3. Create test data through `seeder` fixtures or with the run prefix
   (`remote_config.prefix`) and register its cleanup. A test that changes
   state restores it in `finally`.
4. Add the entry to `tests/remote/known_issues.yaml`, keyed by the node id
   relative to `tests/remote`:
   `<node id>: {finding: <id>, issue: <url or "">, note: <one line>}`.
   The list only shrinks: when a fix lands, the summary shows the entry under
   "now passing", and the fix PR removes it.
5. Run the new test against `<rc-instance>` (it must fail as a known issue,
   not error) and, when comparable, against `<baseline-instance>` (its result
   there confirms the regression class). Run it once with no env: it must
   skip.

### Sad-path hypotheses

A sad-path test asserts the intended behaviour for a defect the code
predicts but no run has reproduced yet. Until a run confirms it, it carries
`@pytest.mark.sadpath` and stays out of the nightly lane: `_config.py` reads
`AGNES_RC_SADPATH` into `RemoteConfig.sadpath_enabled`, and `conftest.py`
skips every `sadpath` test without it. A `disposable` test also needs
`AGNES_RC_DISPOSABLE=1` (`RemoteConfig.disposable`), on a throwaway instance
only. No test module reads either variable itself.

1. Confirmation run, alone, against `<rc-instance>`:
   `AGNES_RC_SADPATH=1 pytest tests/remote -m "remote and sadpath and not disposable" -n0`.
   Add `AGNES_RC_DISPOSABLE=1` and `-m "remote and sadpath"` only against a
   throwaway instance.
2. A test that fails reproduces the hypothesis: file the issue, add the
   `known_issues.yaml` entry for its node id, and remove its `sadpath`
   marker in the same change. It then runs nightly as a known issue.
   `known_issues.yaml` holds confirmed bugs only; an entry for a test that
   still carries `sadpath` fails `tests/test_rc_sadpath.py`.
3. A test that passes disproves it: remove its `sadpath` marker, and it
   becomes an ordinary regression test.
4. A test that skips (the race window was not entered, the delete won)
   proves nothing either way: it keeps `sadpath` until a run reaches it.

A race test waits for the observable state the race needs (for example a
file in `processing`, or an upload and a delete whose requests overlapped)
and skips when it cannot reach it, never passes without it. Every table a
sad-path test can leave behind is removed at teardown through
`_sadpath.track_tables`. A collection-owned table cannot be unregistered
(`409 collection_owned_table`), and one orphaned under a deleted collection
has no file left to delete, so it enqueues the `collections-purge` job for
each collection the test created that still owns a table, waits until those
rows are gone, and reports a matching row registered under any other
collection instead of touching it.

### What stays manual

List these in the report with the reason, never as silent gaps:

- new features without a stable contract yet: explore first, test once the
  behaviour is agreed;
- usability judgements (heuristic review) and anything that needs a human
  verdict;
- behaviour that needs infrastructure the test instances do not have: a
  feature whose switch is locked off there, restarts and takeovers, several
  replicas, external chat channels (Slack, Telegram);
- one-off data problems on a specific instance.

This goes into a normal PR against `main` with a `changelog.d/` fragment
(`### Internal`).

## 11. Cleanup

Each agent deletes what it created and lists what it could not in
`cleanup.md`. Only its owner can delete an Agnes agent profile, so a charter
agent that created one deletes it while the owner's session is still valid.
The lead then removes
everything under the run's prefix on both instances:

```bash
set -a; . <env-file>; set +a
AGNES_RC_RUN_ID=<run_id> python -m tests.remote._purge
```

It lists every kind first and deletes nothing when a listing fails. It then
deletes the artifacts, agents, design systems, knowledge digests, store
entities, contributed skills, semantic sources and models, metrics, memory
items (revoked) and domains, data packages, collections, PATs, users (hard
delete) and groups (with their grants) whose name, slug, title or owner
starts with `rcqa-<run_id>-`, or with `rcqa_<run_id>_` for the SQL-safe
metric and semantic-model names. Issue reports cannot be deleted; the tests
resolve them. It lists the prefix again and exits 1 when anything is left. The lead then
restores flags to
`server-config.before.json`, deletes `$RUN/state.json` and
`$RUN/state.baseline-instance.json`, and records the result
in `$RUN/triage/final_cleanup.md`.
