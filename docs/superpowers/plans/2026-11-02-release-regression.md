# Release Regression and Final Semaphore Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the two RC suites (`rc-acceptance-baseline.yml` + `rc-acceptance.yml`) with one staged release regression whose only Slack output is one final semaphore verdict per release candidate (GREEN, AMBER, RED, or "no verdict" when a stage did not finish), and feed it with a fast slice of the same suite in the merge queue (L1) and a daily full run with a culprit bisect (L2).

**Architecture:** Six PRs. A, B and C are independent and land in any order from `main`; D needs A, B and C; E needs B and C; F lives in keboola/agnes-fleet and lands after D.
- PR A: the semaphore and its scripts under `scripts/rc/` (fingerprint, redaction, shards, classification, verdict).
- PR B: the suite under `tests/remote/` (shard-safe run ids, `remote_fast` marker, seed inventory for the upgrade check).
- PR C: an ephemeral Agnes stack that runs a given image with Postgres and an admin PAT (used by S2, L1 and L2).
- PR D: `rc-regression.yml` with stages S0–S4 and S6, removal of the two old workflows, docs.
- PR E: L1 (merge queue, informational) and L2 (daily, with bisect over `sha-*` images).
- PR F (agnes-fleet): `agnes-release` dispatches `rc-regression.yml`; the Datadog dashboard reads `suite:rc-regression`.

**Tech Stack:** Python 3.13, pytest (+ Playwright, axe-core), GitHub Actions, docker compose, PyYAML, Slack incoming webhook, keboola/test-telemetry-action.

**Spec:** the published analysis "Agnes Release Semafor" (https://claude.ai/artifact/Pco8joT24CV1Jg98ibGDQn, version 3) and the decisions below. Source data: #agnes-release-semafor 2026-10-06 → 2026-10-31.

## Scope rulings (made while planning)

- **S1. No rollout switch.** This is CI and release tooling. No user, admin or agent of an Agnes instance can see or use anything new, and no product behaviour changes (CONTRIBUTING: tooling and test changes are not features). Each PR carries an `### Internal` changelog fragment.
- **S2. Nothing blocks.** The verdict is input for the person who starts the release. No required check, no GO gate, no waiver. L1 is a non-required check.
- **S3. Exploratory QA stays outside the semaphore.** `agnes-rc-regression` keeps filing into its Linear parent. The semaphore is posted when S4 finishes. (Decided by Jan, 2026-11-02.)
- **S4. Upgrade data are synthetic.** S2 starts the previous release's image on the ephemeral stack, seeds it with the `tests/remote` seeder and keeps the seed, swaps in the candidate image, migrates and checks. No instance snapshots. (Decided by Jan, 2026-11-02.)
- **S5. One Slack message per candidate, at the end.** The incoming webhook cannot edit a message or post into a thread, and a bot token would be a new secret for no gain. Stage progress lives in the run's step summary.
- **S6. "No verdict" replaces the colour when a stage did not finish.** The semaphore has three colours; an unfinished S0–S4 posts "no verdict" and names the stage. It is never RED.
- **S7. Both instances run the candidate's test code.** Today the baseline runs `main`'s tests, so any changed test file is "not compared". Running the candidate's tests on qa-baseline removes that class. A test whose node id does not exist in the previous release's tree is "new coverage", not "pre-existing".
- **S8. Scope of the final.** `remote and not sadpath and not disposable`, plus `heavy` (`AGNES_RC_VOLUME=heavy`) and `codex and not llm` (fake model). `sadpath` stays out: its marker says it is an unconfirmed hypothesis. `disposable` runs only on the ephemeral stack (S2 and L2), never on rc-qa or qa-baseline. Phone widths stay out of scope.
- **S9. The final does not bisect.** Bisecting ~500 merges with a deployed instance per probe takes hours. L2 bisects daily over a small range. The final links L2's culprit for the same test when one exists.
- **S10. agent-browser smokes are not in this plan.** They need a password-login user on rc-qa and have failed every night since 2026-10-30. They join when `e2e-nightly.yml` is green again; nothing here depends on them.

## Global Constraints

- No comments in added or changed code; the why goes in the PR body (rule 2).
- One `changelog.d/<slug>.md` fragment per PR, `### Internal` only; never edit `CHANGELOG.md` (rule 3).
- Every image comes from a private registry (rule 20, `docs/container-images.md`): Agnes from `europe-west1-docker.pkg.dev/agnes-fleet-control/agnes-upstream` (`vX.Y.Z`, `sha-<short>`, `daily`), Postgres from `agnes-releases`. No `postgres:16-alpine` from Docker Hub in new compose files.
- Workflows: read-only `permissions` unless a job needs more (and says which), every job has `timeout-minutes`, no `${{ … }}` inside `run:` (pass through `env:`), pinned action SHAs. `tests/test_rc_workflows.py`, `test_workflow_action_pins.py` and `test_workflow_permissions.py` enforce this.
- No report ever leaves a job unscanned. A redacted file is re-scanned; if the re-scan is not clean, it is deleted (today's behaviour) and the stage reports "no verdict".
- Tests: extend the owning `tests/test_rc_*.py` file; no new test file unless a new script has no owner. Pure functions over JSON and junit fixtures; no network (rule 13).
- Run ids must keep matching the purge prefix regex in `tests/remote/_purge.py`; widen it in the same PR that introduces a new shape.
- Words: "release regression", "semaphore", "verdict", "no verdict", "candidate", "baseline". Do not reintroduce "nightly".

## Review Focus

1. **Shards against one instance.** Parallel shards share rc-qa. Each shard needs its own run id (seeded names must not collide), and every shard that toggles instance-wide state (flag sweep, server config, concurrency) runs alone, after the parallel ones. Pinned in Tasks 3 and 9.
2. **Purge still finds every object.** The new run-id shape must match the purge regex, and the purge must run once per shard id even when the shard failed. Pinned in Tasks 5 and 9.
3. **Redaction never leaks.** Redact, re-scan, delete on any remaining hit. A secret inside a junit attribute (not only text) is covered. Pinned in Task 2.
4. **Unfinished never becomes RED.** A missing artifact, a failed install, a timed-out shard, a fingerprint mismatch all yield "no verdict". Pinned in Task 4.
5. **New coverage vs pre-existing.** A candidate failure whose node id is absent from the previous release's tree is "new coverage" (AMBER), even though it also fails on the baseline. Pinned in Task 4.
6. **Profile keys the baseline does not know.** `apply_profile.py` on qa-baseline may meet keys the previous release lacks. They are reported as "unknown on this release" and excluded from the fingerprint comparison, never applied blindly or treated as drift. Pinned in Task 1.
7. **Upgrade uses the exact previous release.** The previous image is `:v<version>` where `<version>` is qa-baseline's `/api/version` version, never `:stable` or `:daily`. Pinned in Tasks 6 and 9.

---

## PR A — Semaphore and scripts (branch `claude/rc-regression-scripts` from `origin/main`, `--no-track`)

### Task 1: Machine-readable profile plan and instance fingerprint

**Files:**
- Modify: `scripts/rc/apply_profile.py`
- Create: `scripts/rc/fingerprint.py`
- Test: `tests/test_rc_apply_profile.py`, Create: `tests/test_rc_fingerprint.py`

**Interfaces:** Produces `apply_profile.py --json` → `{"changes":[…],"in_sync":[…],"skipped":[…],"blocked":[…],"unknown_on_release":[…]}` and `--check` (exit 1 when `changes` is non-empty after an apply). Produces `fingerprint.py --out fp.json` → `{"build_tag","version","profile":{"in_sync":true,"unknown_on_release":[…]},"config_sha256","chat_provider","engine"}` and `fingerprint.py compare a.json b.json` → exit 0 equal, 1 different (prints the differing keys; ignores `build_tag`, `version`, and keys in either side's `unknown_on_release`).

- [ ] **Step 1:** Add `--json` to plan mode. Keep the text output as the default. Add `unknown_on_release`: a profile key that `GET /api/admin/server-config` does not declare.
- [ ] **Step 2:** Add `--check` that re-reads after `--apply` and exits 1 on remaining changes. Leave exit codes 2 and 3 as they are.
- [ ] **Step 3:** Write `fingerprint.py`: read `/api/version` and the server-config overlay through the same client code as `apply_profile.py`, hash the overlay sections the profile touches (sorted keys, secrets and `project_id` excluded as `apply_profile.py` already excludes them), record the chat provider and engine.
- [ ] **Step 4:** Tests: plan JSON for an in-sync, a drifted and an unknown-key fixture; compare equal, compare differing, compare ignoring `unknown_on_release`.

### Task 2: Redact instead of withholding

**Files:**
- Modify: `scripts/rc/scan_secrets.py`
- Test: `tests/test_rc_scan_secrets.py`

**Interfaces:** Produces `scan_secrets.py --redact-in-place FILE…` → rewrites each file with `redact()` applied, re-scans, exit 0 when clean after redaction, 1 when a hit remains (caller deletes), 2 unreadable. Prints `path:line: pattern` per redaction, never the value.

- [ ] **Step 1:** Implement `--redact-in-place` on top of the existing `redact()`. Handle XML attributes and CDATA in junit (escape-safe: redact the parsed text, write back with the same encoding).
- [ ] **Step 2:** Tests: a junit with a bearer token in `<failure message="…">`, one in system-out, one that `redact()` cannot fully clear (exit 1).

### Task 3: Shard definition

**Files:**
- Create: `tests/remote/shards.yaml`, `scripts/rc/shards.py`
- Test: Create `tests/test_rc_shards.py`

**Interfaces:** `shards.yaml` → `{shards: [{id, paths: [...], markers: "...", exclusive: bool}]}`. `shards.py matrix` → JSON for a workflow matrix (non-exclusive shards), `shards.py exclusive` → the exclusive ones, `shards.py check` → collects `tests/remote` with `--collect-only -q` and fails when a node id falls in no shard or in two.

- [ ] **Step 1:** Define shards by area: `api` (route sweep, RBAC matrix, auth guards, query guards, boundaries), `content` (`test_content_*`), `chat` (`test_chat_*`, `test_content_chat.py`), `surfaces` (MCP parity, CLI), `ui` (`ui/`), `codex` (`codex/`, marker `codex and not llm`), and exclusive `instance` (`test_admin_config.py`, `test_concurrency.py`, `test_artifacts_flag_*`). Confirm membership by reading each file's fixtures: anything that writes server config is exclusive.
- [ ] **Step 2:** `check` runs in PR CI through the test, so a new test file without a shard fails fast.

### Task 4: Classification, grouping and the verdict

**Files:**
- Modify: `scripts/rc/semaphore.py`, `scripts/rc/summarize_junit.py`, `scripts/rc/slack_message.py`
- Test: `tests/test_rc_semaphore.py`, `tests/test_rc_summarize_junit.py`, `tests/test_rc_slack_message.py`

**Interfaces:** Consumes a stage directory per stage: `s0/readiness.json`, `s1/{candidate,baseline}.fp.json` + `compare.json`, `s2/upgrade.json` (`{"ok":bool,"checks":[{"name","ok","detail"}],"junit":"…"}`), `s3/<instance>/<shard>/{junit.xml,outcome.json}`, `s4/rerun/<instance>/junit.xml`, `prev_release_nodes.txt` (node ids collected at the previous release's commit), optional `l2-culprits.json` (`{node_id: {pr, sha, url}}`). Produces `result.json` `{verdict: GREEN|AMBER|RED|NO_VERDICT, stage_unfinished, counts{regression, upgrade, pre_existing, known, flaky, new_coverage, passed, total}, findings:[{class, key, node_ids, culprit}], …}`, `summary.md`, the Slack payload, `$GITHUB_OUTPUT` `verdict` and `telemetry_status`.

- [ ] **Step 1:** Replace the single `tests-dir` input with the stage layout above; merge shard junits per instance.
- [ ] **Step 2:** Classes, in order: unfinished stage → NO_VERDICT; S1 compare differs → NO_VERDICT; S2 not ok → `upgrade`; candidate failed then passed on re-run → `flaky`; matches `known_issues.yaml` → `known`; node id absent from `prev_release_nodes.txt` → `new_coverage`; failed twice on the candidate and passed twice on the baseline → `regression`; failed on both → `pre_existing`. Drop `not compared` / `changed` / `shared` (S7 makes them moot); keep the "outside the known match" rule.
- [ ] **Step 3:** Verdict: RED on any `regression` or `upgrade`; AMBER on `pre_existing`, `new_coverage`, known-now-passing; GREEN otherwise; NO_VERDICT as above. Telemetry status: info/warning/error/error.
- [ ] **Step 4:** Group findings by `(test function, page)` for `ui/test_pages.py` ids `<browser>-<width>-<page>`; other tests group by node id. One line per group lists the variants.
- [ ] **Step 5:** Headings and Slack text: "Release regression <tag>: GREEN|AMBER|RED" and "Release regression <tag>: no verdict (<stage>)". Attach `culprit` from `l2-culprits.json`.
- [ ] **Step 6:** Tests: one fixture per class and per verdict, including "S3 shard timed out → NO_VERDICT, not RED", "new coverage fails on both → AMBER", "UI variants → one finding", "flaky → listed, GREEN".

---

## PR B — Suite (branch `claude/rc-regression-suite` from `origin/main`, `--no-track`)

### Task 5: Shard-safe run ids and purge

**Files:**
- Modify: `tests/remote/_config.py`, `tests/remote/_purge.py`
- Test: `tests/test_rc_remote_purge.py`

**Interfaces:** Run id shape `gh-<run>-<attempt>-<role>-<shard>` where role ∈ `cand|base|upg|l1|l2` and shard matches `[a-z0-9]+`. The purge regex accepts it and still accepts every shape it accepts today.

- [ ] **Step 1:** Widen `_PREFIX` in `_purge.py` to the new shape; keep the existing alternatives.
- [ ] **Step 2:** Extend the pinned regex cases in `test_rc_remote_purge.py`.

### Task 6: Seed inventory for the upgrade check

**Files:**
- Modify: `tests/remote/_seed.py`
- Create: `tests/remote/_inventory.py`
- Test: `tests/test_rc_seed_chat_purge.py` (owning seed test)

**Interfaces:** `python -m tests.remote._seed --keep --out seed.json` seeds the standard personas and data under the run id and writes what it created (`{users:[…], groups:[…], grants:[…], collections:[…], tables:[…], skills:[…]}`). `python -m tests.remote._inventory --seed seed.json --out inv.json` reads each object back through the API and records the fields that must survive an upgrade. `python -m tests.remote._inventory diff before.json after.json` exits 1 on a lost or changed object.

- [ ] **Step 1:** Add the `__main__` entry to `_seed.py` reusing the session seeder (no new seeding code).
- [ ] **Step 2:** Write `_inventory.py` with read and diff.
- [ ] **Step 3:** Tests on recorded API fixtures: identical, a lost grant, a renamed group.

### Task 7: `remote_fast` marker

**Files:**
- Modify: `pytest.ini`, the chosen `tests/remote/test_*.py` files
- Test: `tests/test_rc_guard.py` (asserts the marker set is non-empty and has no `llm`, `heavy`, `ui` or `codex` item)

- [ ] **Step 1:** Register `remote_fast: fast slice of tests/remote for the merge queue and the upgrade check (≤ 12 min, no LLM)`.
- [ ] **Step 2:** Mark: route sweep, RBAC matrix, auth guards, MCP parity, flag sweep, query guards, content-store and collection CRUD happy paths. Measure on a local stack; trim to stay under 12 minutes.

---

## PR C — Ephemeral stack (branch `claude/rc-ephemeral-stack` from `origin/main`, `--no-track`)

### Task 8: Run a given image with Postgres and an admin PAT

**Files:**
- Create: `tests/remote/stack/docker-compose.yml`, `tests/remote/stack/instance.yaml`, `scripts/rc/stack.sh`, `scripts/rc/mint_admin_pat.py`
- Test: `tests/test_rc_workflows.py` gains a check that the compose file names only private-registry images

**Interfaces:** `scripts/rc/stack.sh up <image ref>` → stack on `http://localhost:8000`, migrations run, exits when `/api/health` is ready. `stack.sh swap <image ref>` → replaces the app container on the same volumes and re-runs migrations. `stack.sh down`. `mint_admin_pat.py --out env` → writes `AGNES_RC_URL` and `AGNES_RC_TOKEN` for a password admin created by `scripts/seed_e2e_user.py`.

- [ ] **Step 1:** Compose: app image by reference (no build), Postgres from `agnes-releases`, the migrate one-shot from `docker-compose.e2e.pg.yml`, the fake chat agent (`AGNES_RUNNER_FAKE_AGENT=1`), auth on (`LOCAL_DEV_MODE` off, so RBAC tests mean something).
- [ ] **Step 2:** `mint_admin_pat.py`: log in as the seeded admin, `POST /auth/tokens`, write the env file; never print the token.
- [ ] **Step 3:** Verify by running `remote_fast` against the stack locally on the current `daily` image; record the time.

---

## PR D — `rc-regression.yml` (branch `claude/rc-regression-workflow` from `origin/main` after A, B, C, `--no-track`)

### Task 9: The workflow

**Files:**
- Create: `.github/workflows/rc-regression.yml`
- Delete: `.github/workflows/rc-acceptance.yml`, `.github/workflows/rc-acceptance-baseline.yml`
- Modify: `scripts/rc/runs.py` (artifact names), `.test_durations` (drop the old ids)
- Test: `tests/test_rc_workflows.py`, `tests/test_rc_runs.py`

**Interfaces:** `workflow_dispatch` inputs `candidate_tag`, `candidate_digest`, `candidate_commit` (unchanged, so the fleet call changes only its file name). Artifacts `rc-regression-<stage>`. Concurrency groups `rc-instance-rc-qa` and `rc-instance-qa-baseline`, shared with nothing else that writes those instances.

- [ ] **Step 1 — S0 readiness job:** validate inputs (`candidate_inputs.py`), `instance_version.py --expect-build-tag` on rc-qa, read qa-baseline's version (gives `<prev>`), check out the candidate commit and collect node ids at `<prev>`'s commit into `prev_release_nodes.txt`. Fetch the latest L2 artifact `l2-culprits` if present.
- [ ] **Step 2 — S1 align job:** for each instance, `apply_profile.py --apply --check`, then `fingerprint.py`; `fingerprint.py compare`. Reset the seed by running `_purge` for any leftover prefix of earlier runs.
- [ ] **Step 3 — S2 upgrade job** (parallel to S3): `stack.sh up …:v<prev>` → `mint_admin_pat.py` → `_seed --keep` → `_inventory` before → `stack.sh swap …@<candidate digest>` → `_inventory` after + `diff` → `pytest -m "remote_fast or disposable"` with role `upg` → write `upgrade.json`.
- [ ] **Step 4 — S3 suite jobs:** matrix `instance × shards.py matrix`, then a second job for `shards.py exclusive`, run per instance, after the matrix. Candidate's test code on both. Env per shard: run id with role and shard, `AGNES_RC_LLM=1`, `AGNES_RC_VOLUME=heavy`, browsers `chromium,firefox,webkit`, markers from the shard. Codex shard installs the Codex CLI pinned in `tests/remote/codex/README.md`. Each shard: pytest → purge (`if: always()`) → `scan_secrets.py --redact-in-place` → delete on exit 1 → upload.
- [ ] **Step 5 — S4 rerun job:** collect candidate failures across shards; re-run them on both instances twice with role `cand`/`base` and shard `rerun`; purge; redact; upload.
- [ ] **Step 6 — S6 semaphore job** (`needs` all, `if: always()`): download stage artifacts, `semaphore.py`, step summary (re-scanned), one Slack post, telemetry with `suite: rc-regression`, `rc-last-green` on GREEN.
- [ ] **Step 7:** Rewrite `tests/test_rc_workflows.py` around `rc-regression.yml`: the same invariants (read-only permissions, timeouts, no expressions in `run:`, scan before every upload, semaphore `needs` all and `if: always()`), plus purge `if: always()` in every suite job and the exclusive job after the matrix.

### Task 10: Docs and skills

**Files:**
- Modify: `docs/RELEASING.md` (§ RC acceptance suite → § Release regression), `.claude/skills/agnes-rc-regression/SKILL.md`, `.claude/skills/agnes-rc-regression/references/linear.md`, `scripts/rc/candidate_inputs.py` and `runs.py` help text

- [ ] **Step 1:** Describe the stages, the classes, the verdicts, "no verdict", what is in and out of scope (S8), and that nothing blocks (S2). One dispatch command; no baseline dispatch.
- [ ] **Step 2:** The QA skill starts after the semaphore posted and reads `rc-regression-*` artifacts instead of `rc-acceptance-*`; it applies the profile only when the regression did not run.

---

## PR E — L1 and L2 (branch `claude/rc-regression-l1-l2` from `origin/main` after B, C, `--no-track`)

### Task 11: L1 in the merge queue

**Files:**
- Create: `.github/workflows/rc-fast.yml`
- Test: `tests/test_rc_workflows.py`

- [ ] **Step 1:** Trigger `merge_group` and `workflow_dispatch`. Build the image from the merge-group head (`docker build`, cached), `stack.sh up` it, `mint_admin_pat.py`, `apply_profile.py --apply --check`, `pytest -m remote_fast` with role `l1`. Redact, upload junit, write the result to the step summary. Not a required check (S2); the check shows on the PR in the queue.
- [ ] **Step 2:** Keep it under the queue's 60-minute check timeout with margin; record the time on the first ten runs in the PR body.

### Task 12: L2 daily with bisect

**Files:**
- Create: `.github/workflows/rc-daily.yml`
- Modify: `scripts/ci/postmerge_bisect.py`
- Test: `tests/test_postmerge_bisect.py` (owning test)

**Interfaces:** `postmerge_bisect.py triage --good <sha> --runner remote-image` → a `RunAt` that for each probed sha runs `stack.sh up …:sha-<short>`, mints a PAT, applies the profile and runs the given node ids. Output `l2-culprits.json` as in Task 4.

- [ ] **Step 1:** Schedule after `promote-daily.yml` (03:00 UTC). Stack on `:daily`, all shards except `codex` with `AGNES_RC_LLM=0` and `AGNES_RC_DISPOSABLE=1` (the stack is throwaway), re-run failures twice.
- [ ] **Step 2:** Compare with the last green L2 artifact (`rc-l2-last-green`, `{commit, junit}`); new failures go to bisect between that commit and today's on first-parent `main`.
- [ ] **Step 3:** Add `--good` and the `remote-image` runner to `postmerge_bisect.py` without changing the post-merge path's behaviour. Respect `known_issues.yaml` in addition to `tests/quarantine.json`.
- [ ] **Step 4:** Post a culprit to the post-merge Slack webhook (`POSTMERGE_SLACK_WEBHOOK`) only when the state changes, like `postmerge.yml`; upload `l2-culprits.json`; set a commit status `rc-daily` on the daily commit.

---

## PR F — agnes-fleet (branch from keboola/agnes-fleet `main`, after D merges)

### Task 13: Dispatch and dashboard

**Files (agnes-fleet):**
- Modify: `.claude/skills/agnes-release/SKILL.md` (prepare-rc step 7), `.claude/skills/agnes-release/references/fleet.md` §3, `infra/fleet-datadog/rc-regression.tf`

- [ ] **Step 1:** One dispatch: `gh workflow run rc-regression.yml -R keboola/agnes-the-ai-analyst --ref main -f candidate_tag=… -f candidate_digest=… -f candidate_commit=…`. No baseline dispatch. QA starts after the semaphore posted.
- [ ] **Step 2:** Dashboard queries `suite:rc-regression`; keep `suite:rc-acceptance` for history.

---

## Verification

- PR A, B, C: `.venv/bin/pytest tests/test_rc_*.py -q`, `python3 scripts/verify_syncmap.py`, the smoke lane.
- PR C: `remote_fast` green against the stack on the current `daily` image, locally.
- PR D: one `workflow_dispatch` on the current week's candidate (or the last released tag, with rc-qa on it). Success is a single Slack message whose counts match the junits, with no "not compared" class, and the purge leaving nothing (`_purge --dry-run` empty on both instances).
- PR E: three `rc-fast` runs in the queue under 20 minutes; one `rc-daily` run green or with a named culprit.
- Update the artifact's proposal to S3 (QA outside the semaphore) and S8 (sadpath out, disposable only on the ephemeral stack) after PR D merges.

## Deferred

- agent-browser smokes on rc-qa (S10).
- A culprit bisect inside the final (S9).
- Real LLM tests in L2 (cost decision).
