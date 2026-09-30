---
name: agnes-rc-regression
description: Run the manual release regression of an Agnes release candidate deployed on a test instance — scope from the diff since the last tag, seed, charter agents C1–C8 plus an ISTQB wave, 2-repro findings, regression triage in code, a bilingual report and a go/no-go comment for a person to decide on the cut PR. Use only when a person explicitly asks to regression-test a release candidate before a release.
disable-model-invocation: true
allowed-tools: Bash, Read, Write, Edit, Grep, Glob, Agent
---

# agnes-rc-regression

The deterministic part of release testing is `tests/remote/` (run by the fleet
after every deploy of the test instance, never blocking anything). This skill is
the other part: an exploratory, change-driven regression a person starts by
hand for one release candidate. Its output is information. **A person decides**
with the label `rc-decision: go` or `rc-decision: no-go` on the release-cut PR;
the agent never labels, approves, merges or tags.

Throughout, `<instance>` is the test instance's base URL, `<rc>` the release
candidate (e.g. `1.5.0-rc1`), `<prev>` the previous release tag (e.g. `v1.4.0`)
and `$RUN` the run directory, **outside the repository**
(e.g. `~/agnes-rc-runs/<date>-<rc>`). Nothing from a run is committed except the
ratchet tests (step 10).

## 1. Preconditions — stop if one fails

1. The RC is deployed on `<instance>`: `curl -s <instance>/api/version | jq '{version, commit}'`
   matches the cut PR's version and head commit.
2. Credentials live in an env file outside the repo, mode 0600
   (e.g. `~/.config/<instance>-rc/env` with `AGNES_RC_URL`, `AGNES_RC_TOKEN`
   (an admin service-account PAT, ≤ 365 days)). Load it with
   `set -a; . <file>; set +a` inside the command that needs it. **Never print,
   echo, cat, grep or log any value from it**, and never pass one to a subagent
   in a prompt. Check presence with `[ -n "$AGNES_RC_TOKEN" ] && echo set`.
3. The RC source is checked out read-only at the deployed commit
   (`git worktree add --detach $RUN/src <commit>`), and `<prev>` is fetched.
4. The deterministic suite has run once against the RC and its summary is at
   hand: `pytest tests/remote -m "remote and not llm" -p no:cacheprovider --junitxml=$RUN/baseline/junit.xml`,
   then `python scripts/rc/summarize_junit.py --junit $RUN/baseline/junit.xml --known tests/remote/known_issues.yaml --version <rc>`.
   Its new failures are the first findings (charter `baseline`).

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

Reuse the deterministic suite's seed, do not write a second one.
`tests/remote/_seed.py` creates the personas, groups, collections, data package
and grants, all prefixed `rcqa-<run_id>-`. To keep them for the charter agents:

```bash
set -a; . <env-file>; set +a
AGNES_RC_RUN_ID=<run_id> AGNES_RC_KEEP_SEED=1 pytest tests/remote/test_smoke.py -m remote -p no:cacheprovider -q
```

Read `tests/remote/_seed.py` for the exact names it creates. Persona
credentials the agents need (passwords, PATs, session JWTs) are minted by the
lead through the admin API into `$RUN/state.json` (mode 0600) with `jq`, so no
value ever reaches the terminal; agents read fields from it inside the same
command that uses them. Record in `$RUN/baseline/seed.md` which ids exist
(no secrets).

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

## 6. Triage — is it a regression?

For every confirmed major or security-relevant finding, decide in code, not by
impression, whether it is new in this release:

1. Locate the code path (`suspected_area`, `file:line` in `$RUN/src`).
2. `git show <prev>:<path>` and a function-level diff against the RC. Did the
   route exist? Is the logic identical?
3. Classify: `regression` (worked in `<prev>`, broken now; name the PR),
   `pre-existing` (same code in `<prev>`), `new-feature-defect`, or `unknown`.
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
privately (or attach it) and link it from the decision comment.

## 8. Decision comment on the cut PR

Post one comment on the release-cut PR (template in `references/report.md`):
the headline, the regressions, what could not be tested, the link to the report
and the junit summary. It states facts only and ends with the line
`Decision: a person labels this PR rc-decision: go or rc-decision: no-go.`
Do not add the label yourself.

## 9. Rules for agents

The full template is [`references/rules.md`](references/rules.md). The core:
one host only (`<instance>`), every created name prefixed
`rcqa-<run_id>-<charter>-`, `@example.com` addresses only, flags restored to
their recorded values, no restarts unless the charter requires one (announced
with a timestamp), secrets never printed, and a permission denial is recorded
as `blocked: permission`, never worked around.

## 10. Ratchet — every confirmed finding becomes a test

For each confirmed finding that can be checked deterministically:

1. Add a test in the matching `tests/remote/test_*.py` module (every module
   sets `pytestmark = pytest.mark.remote`; use the fixtures in
   `tests/remote/conftest.py` and tunables from `tests/remote/_config.py`).
2. If the defect ships as a known issue, add
   `<node id relative to tests/remote>: {finding: <id>, issue: <url or "">, note: <one line>}`
   to `tests/remote/known_issues.yaml`. That list only shrinks: an entry that
   starts passing shows up as "fixed? remove from known_issues.yaml" in the
   summary, and is then removed.
3. Findings that need a browser or an LLM verdict stay in the report and get a
   one-line reason why they have no test.

This goes into a normal PR against `main` with a `changelog.d/` fragment
(`### Internal`).

## 11. Cleanup

Each agent deletes what it created and lists what it could not in
`cleanup.md`. The lead then removes the seed (re-run
`pytest tests/remote/test_smoke.py -m remote` with the same `AGNES_RC_RUN_ID`
and without `AGNES_RC_KEEP_SEED`: the seed is idempotent and the teardown
deletes everything under the run's prefix; list the prefix afterwards to prove
it), revokes every persona PAT it minted, restores flags to
`server-config.before.json`, deletes `$RUN/state.json`, and records the result
in `$RUN/triage/final_cleanup.md`.
