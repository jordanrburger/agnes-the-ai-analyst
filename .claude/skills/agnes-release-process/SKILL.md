---
name: agnes-release-process
description: Rules for opening a PR, the CHANGELOG fragment, the release-cut PR, and the post-merge tag + GitHub Release. Use before opening a PR, before merge, when handling a release-cut, and when picking the calendar version of a cut.
---

# Agnes release process

Working summary of the rules in `docs/RELEASING.md`, the master document.
This skill is invoked by the main agent during planning, by
`agnes-reviewer-rules` during review, and by `agnes-releaser` during a
manual/emergency release-cut. When the rules below conflict with
`docs/RELEASING.md`, that document wins — update this skill.

## When this skill applies

- Opening a PR
- Reviewing a PR (confirming it does NOT carry a release-cut)
- Handling `.github/workflows/daily-cut.yml`'s PR, or cutting an emergency
  release by hand
- Post-merge tagging + GitHub Release

## Ticket before PR creation

Before creating any PR, including a draft or a manual release-cut, follow
`CONTRIBUTING.md` → [PR ticket requirement](../../../CONTRIBUTING.md#pr-ticket-requirement).
Use the ticket already established in the task. If it is missing or ambiguous,
explicitly ask the user which ticket the PR belongs to and wait for the answer.
If no ticket exists, require ticket creation unless a concrete exception
justifies proceeding without one. Every PR body includes `## Ticket` with
the full Linear ticket link or `No ticket — <specific reason for the
exception>` in place of the link, in that same section. Use
`.github/pull_request_template.md` even when passing a custom PR body.

## CHANGELOG discipline

Every PR that changes **user-visible behavior** MUST add a CHANGELOG
**fragment**: one file `changelog.d/<slug>.md` with `### Added` / `### Changed` /
`### Fixed` / `### Removed` / `### Internal` headings and bullets (format:
`changelog.d/README.md`). Breaking changes are prefixed `**BREAKING**`. Never
write the bullet into `CHANGELOG.md`: its `## [Unreleased]` is assembled by the
cut, and `tests/test_changelog_integrity.py` rejects an inline bullet with the
fix. One file per PR is what removed the conflict that fired on every `main`
sync (#2295).

Doc-only PRs (`docs/**`, README) typically do not need a bullet. Apply
judgment based on the diff — if the docs change describes new behavior that
should have shipped with a code change, the *code* PR carries the bullet.

The CHANGELOG entry is part of the PR that introduces the change — never a
follow-up PR.

## Release-cut is a dedicated cut PR — feature PRs never cut

**A feature/fix PR never bumps `pyproject.toml`, never touches `server.json`'s
version field, and never renames `## [Unreleased]`.** It only ever adds a
`changelog.d/` fragment. This is deliberate: the old rule (the release-cut ships in whichever
PR happens to land last with content in `[Unreleased]`) raced two PRs against
the same version number and produced a duplicated `## [X.Y.Z]` CHANGELOG
heading on merge — see `docs/RELEASING.md` § CHANGELOG merge hazards for the
failure signature.

The cut is centralized: `.github/workflows/daily-cut.yml` runs only when
dispatched with the exact calendar version (`-f version=YYYY.W.P`, see below),
folds `changelog.d/` into `CHANGELOG.md`, rewrites it + `pyproject.toml` +
`server.json` to that version, deletes the shipped fragments, and opens a PR
labeled `release-cut`. Starting a release and taking it to every instance is
the `agnes-release` skill in keboola/agnes-fleet; it is what dispatches the
cut. It does not arm auto-merge — `release-cut-approve.yml`
approves the PR once its content verifies and starts its parked CI run; a
human then queues it once its required checks are green (`gh pr merge <N> --merge --match-head-commit <approved sha>`), which pins the queue entry
to that commit. Without `RELEASE_CUT_APPROVE_TOKEN` the human also approves
it and starts the run. It cuts one at a time, but an open cut of an untagged version older
than three days is closed by the next run and re-cut on current `main` (a released back-merge from `release-branch-cut.yml` is never closed): a
bot-authored PR can never clear `main`'s approval rule on its own, and one
unnoticed cut used to freeze every following one (#2330).

**The release is automatic except for queueing the cut.** `release-cut-approve.yml` approves the cut
and starts its CI (only when its diff touches nothing
outside `CHANGELOG.md`, `pyproject.toml`, `server.json`, `uv.lock` and
`changelog.d/`), and `tag-release.yml` triggers on the version bump landing on
`main` — tag, GitHub Release, MCP-registry publish, no dispatch. The approval
step needs the `devin-bridge` environment's `RELEASE_CUT_APPROVE_TOKEN`; without it
that workflow no-ops and the cut waits for a human. Never hand-run
`tag-release.yml` unless the automatic run failed.

**The cut does not gate CLI upgrades.** `release.yml` stamps the CalVer build
id onto the version as a PEP 440 local segment before `uv build`
(`scripts/ci/stamp_build_version.py`), so the wheel is strictly newer on every
push to `main` whether or not a cut has landed. Never "fix" a stalled release
by hand-bumping `pyproject.toml` in a feature PR — that is still forbidden,
and it is no longer what unblocks anyone.

The cut arithmetic is pure functions in
`scripts/release_cut.py`; use it directly for a manual/emergency cut instead
of hand-editing:

```bash
python3 scripts/release_cut.py --version 2026.42.0 --dry-run --json   # inspect the plan first
```

To write a cut by hand, run the guarded recipe in `docs/RELEASING.md`
§ Emergency path, never `release_cut.py --version` on its own.

With a version that passes the checks, nothing pending (no fragment, empty
`[Unreleased]`) is a no-op (nothing written, exit 0).

### Reviewing a PR for this rule

`agnes-reviewer-rules` checks: does this PR touch `pyproject.toml`'s
`version`, `server.json`'s `version`, or rename `## [Unreleased]`? If yes AND
the PR is not itself labeled `release-cut`, that is Missing (a feature PR
must not carry a cut) — ask the author to drop those hunks; the bullet alone
is enough.

## The version (for the cut PR only)

Agnes is versioned `YYYY.W.P`: the ISO year and week of the cut's date in
Europe/Prague without a leading zero, then the number of the cut in that week
from 0. The first cut of week 42 of 2026 is `2026.42.0`, a second one that week
`2026.42.1`. There is no minor, patch or major bump; a fix is the next cut.
Dispatch `gh workflow run daily-cut.yml -f version=2026.42.0` (or, without
Actions, the guarded recipe in `docs/RELEASING.md` § Emergency path). The script refuses a
version that is not `YYYY.W.P`, whose year and week are not today's in
Europe/Prague, or that is not above the current `pyproject.toml` version. The
cut ships the entire current `[Unreleased]` content and every fragment. A
hotfix on `release/YYYY.W` uses `--patch --version YYYY.W.P`: the next patch of
the branch's version, in its own week, refused on any other branch.
Once `release/YYYY.W` exists, every later version of that week is such a patch,
never a cut from `main`: `daily-cut.yml` refuses it, and a cut by hand runs
`docs/RELEASING.md` § Emergency path, which checks `scripts/ci/release_branch_absent.sh <version>` first and stops when it fails.
A patch takes the branch's version plus one; if that tag exists, stop and ask. To get more of `main` onto
one instance before the next week's release, pin a `main` build (a
`rel-dev-trial-*` manifest on `release_channel = "none"`, preferred when a
patch would carry too many commits), or let a test instance follow a tag
(`follow_tag`); `docs/RELEASING.md` § A later version of a week.
A patch that carries an Alembic revision whose parent is not the release's head
needs that revision lifted on `main` first, never a plain cherry-pick or a
re-parent on the release branch only:
`docs/migrations.md` § A migration a patch release carries. For a cherry-pick
or merge between `main` and another branch that instances deploy from:
`docs/migrations.md` § A revision on more than one branch.

## Landing PRs: the merge queue

A finished PR goes **ready** (`gh pr ready <N>`), never draft: Devin reviews
ready PRs and ignores drafts, and the approval that lets a PR enter the queue
comes from Devin's verdict. Arm the CI monitor's autofix (Claude Code desktop's
CI popover, or `ccd_pr set_monitor` with `auto_fix` + `address_comments`) so
review comments and CI failures wake the session, and arm auto-merge. The
monitor does not see the merge queue: an ejection (CI failing on the
merge-group branch, a conflict with a PR queued ahead) leaves the PR head green
and auto-merge off, and nobody is told. Babysit your own queued PRs with the
`merge-queue-babysit` skill (`scripts/ci/mq_triage.py`). Draft is
for work that is actually unfinished or that you deliberately do not want
merged. **The release-cut PR is the exception:** `daily-cut.yml` does not arm
auto-merge; `release-cut-approve.yml` approves the cut once its content
verifies and starts its CI (see above), and a human queues it.
`agnes-releaser` never runs `gh pr merge` on it — queueing the cut is a
human's step and approving it the workflow's (or, without its token, a
human's); the agent has neither role.

Since 2026-09-07 a GitHub merge queue on `main` lands ready PRs — the
hand-driven merge trains are retired. Queue a PR with
`gh pr merge <N> --merge --auto` (or "Merge when ready"); the
queue tests `main` + the queued PRs once on the `merge_group` event and merges.
Entry needs one approving review, evaluated by the queue (bypass does not
apply): for an organization member's PR a clean Devin verdict supplies it
automatically; an outside collaborator's PR needs a human approval, and the
cut PR is approved by `release-cut-approve.yml` (a human only while its token
is missing). `main` no longer requires an up-to-date branch, so never merge `main` into a PR
because `main` moved. The cut PR rides the same queue, queued by hand (never `--auto`) once its checks
are green: queue it after the feature PRs you want in that version; a fragment merged later rides the next
cut. If a cut PR of an untagged version conflicts with `main`, close it and re-dispatch
`daily-cut.yml` rather than resolving by hand; a released back-merge is resolved by merging `main` into it, never closed. Full text:
`docs/RELEASING.md` → *Landing PRs through the merge queue*.

## Post-merge sequence

After the cut PR is merged to `main`, two things happen on their own and
neither needs a step from you. `release.yml`'s ordinary push-to-main build
publishes `:stable` / `:stable-YYYY.MM.N`. And `tag-release.yml` triggers on
the same push: its `detect` job finds the commit in that push whose
`pyproject.toml` version changed, so it creates the `vX.Y.Z` tag, dispatches
`release.yml` on it (which builds and smoke-tests `:vX.Y.Z` from the tagged
commit, the image the fleet cuts its release from, and moves no `:stable`,
`:rapid` or `:daily` tag), publishes the GitHub Release with the CHANGELOG
section as its body, and pushes `server.json` to the MCP registry. It tags that commit, not main's HEAD, so a PR merged in
the same merge-queue push or right after the cut cannot divert it.

Dispatch by hand ONLY to repair a run that failed:

```
gh workflow run tag-release.yml -f tag=vX.Y.Z -f target=<cut merge commit>
```

Check before you do — `gh run list --workflow=tag-release.yml --limit 3`.
Re-dispatching is idempotent and repairing: an already-tagged-and-released
version is a no-op, a tag without its Release gets the Release, and a tag
pointing at a different commit refuses. The no-op includes the image: when
only `:vX.Y.Z` is missing, dispatch `gh workflow run release.yml --ref vX.Y.Z`
(only for a tag whose own `release.yml` has the version tag build) and check
its `smoke-test`. When the image exists and only `smoke-test` failed, re-run
that run's failed jobs (`gh run rerun <run id> --failed`) instead; a new build
is refused by the existing image. The Latest badge goes only to a release whose
tag has a `release.yml` run with a passed `smoke-test`: once it passed, dispatch
`tag-release.yml` again as above; the badge goes to the highest calendar version
whose tag passed, so the repaired one only if none higher did.
When `build-image` timed out, the `release.yml` run it started (linked in its
summary) is still running: wait for it rather than dispatching another.

Never tag or release before merge, except through `release-branch-cut.yml`, which tags the cut on its release branch and back-merges it after.

## Post-merge auto-rollback

On every `main` push, GitHub Actions `release.yml` builds the `:stable`
image and a `smoke-test` job pulls it and runs a docker-compose stack.
If the smoke test fails:

- `rollback-on-smoke-fail` calls `rollback.yml`, which re-points `:stable`
  and `:rapid` to the previous known-good build. `:daily` is not touched —
  roll it back with `promote-daily.yml -f source_tag=stable-YYYY.MM.N`.
- A tracking issue labeled `bug` is opened with the failing image, the
  commit SHA, the deprecated tag, and the rollback target.

Success signal after merge: `smoke-test` green AND `rollback-on-smoke-fail`
skipped. If rollback fires, the merge shipped a broken image to GHCR —
investigate the tracking issue before any further push.

Manual rollback, forced target, and weekly tag-pruning operator commands
live in `docs/RELEASING.md`.

## Infra module tags are not guaranteed to propagate

`propagate-infra-tag.yml` only opens a PR bumping `keboola/agnes-infra-template`,
and it skips with a warning when `TEMPLATE_REPO_TOKEN` is unset, leaving the
update to Renovate. After publishing an `infra-vX.Y.Z` tag, check that the
template's `?ref=infra-v…` pin moved. Deployments pinned outside the template
need their own bump.

## Tests before push

Run `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`
before every push, plus `--lane impacted` or the test files you changed by path
when you want the tests your diff touches.
CI runs the smoke set and the impacted lane (or a stratified sample) on the PR
and the full suite in the merge queue — running a broad suite
locally too is what makes a merge cycle take hours, and the root `conftest.py`
stops one unless `--broad-local` is passed. Failures in code you touched: fix before pushing.
Failures unrelated: confirm they reproduce on a clean branch, note in the PR
body, do not block.

A **release-cut PR** is no exception: the merge queue runs the full suite on it
like on every other entry, so do not run a broad suite locally for it.
