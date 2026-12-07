# Releasing & deploying

The full release process for Agnes. CLAUDE.md carries the short version; this
doc is the operational reference. Read it linearly the first few times — once
internalized, the order matters less, but the **non-obvious gotchas never go
away**.

## Changelog discipline — non-negotiable

**Every PR that adds, removes, or changes user-visible behavior MUST add a
CHANGELOG fragment (`changelog.d/<slug>.md`) in the same PR.** No exceptions, no follow-ups, no "I'll do it
after merge". User-visible = anything an operator, end-user, or downstream
integrator can observe: CLI flags / output / exit codes, REST endpoints /
payloads / status codes, web UI, `instance.yaml` schema, env vars,
`extract.duckdb` contract, Docker / compose / Caddyfile knobs, default
behaviors, breaking changes, security fixes.

**How:**
- Create `changelog.d/<slug>.md` (any unique name; the branch slug works) with
  `### <Group>` headings and bullets — the format is `changelog.d/README.md`.
  Never write the bullet under `## [Unreleased]` in `CHANGELOG.md`: that
  section is assembled by the release cut, and `tests/test_changelog_integrity.py`
  rejects an inline bullet. One file per PR is what makes two PRs unable to
  conflict on the changelog (#2295: 34 of 37 conflicts across two long runs).
- The cut folds every fragment into `[Unreleased]` in filename order, renames
  the section, and deletes the fragment files — so the released `CHANGELOG.md`
  looks exactly as before.
- Group by `### Added` / `### Changed` / `### Fixed` / `### Removed` /
  `### Internal` (Keep-a-Changelog sections).
- Mark breaking changes with `**BREAKING**` at the start of the bullet —
  operators grep for that string before bumping the pin.
- Reference the relevant doc/runbook if one exists (e.g.
  `see docs/auth-groups.md`), don't restate it.
- Internal-only changes (refactors, test additions, dependency bumps without
  behavior change) go under `### Internal` — still log them, just keep them
  terse.

Reviewers should bounce PRs that touch user-visible behavior without a
changelog update — same way they'd bounce a PR with no test changes for new
logic.

## Release-cut is a dedicated cut PR — non-negotiable

**Feature PRs never bump `pyproject.toml`, rename `## [Unreleased]`, edit
`CHANGELOG.md`, or touch `server.json`'s version field. They only ever add a
`changelog.d/` fragment** (see the Changelog discipline section above).
The version bump + CHANGELOG rename is cut on demand by
`.github/workflows/daily-cut.yml`, dispatched with the release's calendar
version (§ The version: `YYYY.W.P`); it has no schedule. It opens a PR labeled
`release-cut` for a human to review and merge, and never merges or tags
anything itself. Starting a release and taking it to the instances is the
`agnes-release` skill in keboola/agnes-fleet: it dispatches this workflow with
the version, waits for the tag and its image, and rolls the release out. The cut
rewrites `uv.lock`'s own version line in place, exactly as it does
`pyproject.toml`'s — the image installs from the lock behind CI's blocking
`lock-check`, and a cut PR that skipped this would fail its own checks. It
does not run `uv lock`: a newer uv on the runner rewrites the lock's
`revision` header, and `release-cut-approve.yml` then refuses the cut because
`uv.lock` differs beyond the version line (this froze the 1.5.0 cut).

This replaces the old rule ("the release-cut ships in the same PR that earns
the version"), which made whichever PR happened to land last-with-content in
`[Unreleased]` also own the version bump — in practice, whichever PR won the
race to merge. Two PRs racing for the same version number produced a
duplicated `## [X.Y.Z]` heading once merged (see § CHANGELOG merge hazards
below, kept for the rare manual-cut case), a recurring failure mode across
15–25 hand-cut releases/day. Centralizing the cut removes the race at the
root: there is exactly one writer of the version number and the rename.

**One cut at a time, but never forever.** `daily-cut.yml` refuses to cut, and
the run fails, while any open PR carries the `release-cut` label (a run with
nothing to cut fails too, so a green run always opened a cut PR), because two open cuts would fight over the
same CHANGELOG rename. That guard used to have no way out: a cut is authored
by `github-actions[bot]`, `devin-clean-approves.yml` excludes bots by design,
and `main` requires an approving review — so an unnoticed cut waits for a
human click indefinitely and every following cut waits behind it (#2330 sat
nine days with 137 fragments stacked up). A cut PR is disposable and
regenerable while its version is untagged, so one open longer than **three days** is now closed by the next
run, which then cuts fresh on current `main` (a back-merge of a released
branch cut is never closed: the run refuses instead, see § Cutting on a release branch). Nothing is lost: the
fragments it carried are still in `changelog.d/` and ride the replacement.

### The build stamps its own version — the cut is not in that path

`pyproject.toml`'s `[project] version` is the product version a human chooses,
and it moves only when a cut lands. That is the right cadence for release
notes and the wrong one for software distribution, because **`agnes
self-upgrade` installs only when the server's wheel is strictly newer than the
installed one** and is a silent no-op otherwise (`cli/update_check.py`,
`cli/commands/self_upgrade.py`). While the version sat still, every push kept
publishing a newer wheel under the *same* version and nobody's CLI moved: one
unapproved cut (#2330) did exactly that for nine days before anyone noticed.

So `release.yml` appends the CalVer build id it already claims to the package
version as a PEP 440 **local segment**, right before `uv build` runs
(`scripts/ci/stamp_build_version.py`, wired through the Dockerfile's
`AGNES_BUILD_ID`):

```
0.101.0  +  2026.09.124   ->   0.101.0+2026.09.124
```

The ordering is what makes this safe, and it is asserted in
`tests/test_stamp_build_version.py`:

| | |
|---|---|
| `0.101.0+2026.9.123 < 0.101.0+2026.9.124` | every push is an upgrade |
| `0.101.0+2026.9.500 < 0.101.0+2026.10.1` | `N` resets monthly; the month wins |
| `0.101.0+2026.9.999 < 0.102.0` | a real cut still outranks every build |
| `0.101.0+2026.9.124 < 0.101.0+2026.9.123` is **false** | a rollback never prompts a downgrade |

A late cut is now a *documentation* delay and nothing more — analysts keep
getting CLI updates either way.

**Every workflow that publishes an image stamps, from one source of
monotonicity.** `image-rich.yml` also builds and serves the CLI wheel, so
leaving it unstamped would freeze its instances' analysts on an old CLI in
exactly the way described above, just on another channel. Both workflows derive `N` from the same place — the Actions run id,
`$(date -u +%Y.%m).${GITHUB_RUN_ID}`.

That uniformity is load-bearing, not tidiness. An analyst has one CLI install
and points it at whichever instance they are working against, so the versions
different channels advertise must be commensurate. Using `release.yml`'s
CalVer `N` for the stamp would put a number in the hundreds against a variant's
timestamp in the billions: a CLI installed from a rich image would outrank
every later stable build of the same base version and silently stop upgrading
the moment its owner switched instances.
`tests/test_stamp_build_version.py::TestOrderingAcrossChannels` pins this.
The image *tag* still uses the CalVer `N`; only the version stamp uses the
run id.

**Not the commit timestamp**, which the first version of this used. Commit
time is author-controlled, has one-second resolution, and is neither unique
nor monotonic — this repository's own first-parent history contains both
failure modes: two commits share `1788873905`, and `ebfb8d690` is 237 seconds
*earlier* than its parent `19fcbabb6`. Either makes a newer build advertise a
version that is not strictly greater, which is exactly the condition under
which `agnes self-upgrade` does nothing. Run ids are assigned by GitHub,
increase repository-wide and are never reused;
`TestWhyNotTheCommitTimestamp` keeps the reasoning attached to the code.

Each variant also passes the **stamped** value as `AGNES_VERSION`, not the
bare one. The Dockerfile stamps the wheel from `AGNES_BUILD_ID`, but
`AGNES_VERSION` is a separate build arg feeding `/api/version` and
`/cli/install.sh`; a bare value there would disagree with `/cli/latest` and
with the installed package's own metadata on the same image.

`AGNES_BUILD_ID` is still empty by default, so a plain local `docker build`
does not stamp and never advertises a CLI version it did not earn.

The package is not published to any index, which is what makes a local segment
free here — PyPI would reject one.

### What is automatic, and the one step that is not

Every step but one runs itself once the bot credential in *The approval is
automatic too* is configured. The one left to a person is putting the cut in
the merge queue:

| Step | Who |
|---|---|
| Fold `changelog.d/` fragments, bump `pyproject.toml` + `server.json`, open the cut PR | `daily-cut.yml`, dispatched with the version (by the fleet's `agnes-release` skill) |
| Approve it against the commit verified, and start its parked CI run | `release-cut-approve.yml`, once `RELEASE_CUT_APPROVE_TOKEN` exists — a human until then |
| Queue it | **a person** — `gh pr merge <N> --merge --match-head-commit <approved sha>` once its checks are green and the approval names the current head (a back-merge from `release-branch-cut.yml`: also the release orchestrator) |
| Merge it | the merge queue, once the required checks pass on `main` + the cut |
| Tag `vX.Y.Z`, create the GitHub Release, publish `server.json` to the MCP registry, dispatch the `:vX.Y.Z` image build | `tag-release.yml`, fired by the version bump landing on `main` |

`tag-release.yml` used to be dispatch-only, and at this repo's throughput
nobody ran it: tags, Releases and registry publishes simply did not happen. It
now also triggers on a push to `main` that touches `pyproject.toml`, and its
`detect` job proceeds only when that push actually **changed** the version, so
a dependency bump or a tool-table edit is a no-op. It tags the commit that
moved the version, found among every commit the push brought to `main`
(`scripts/ci/find_version_bump.py`), rather than main's HEAD: the merge queue
can land the cut together with later pull requests in one push, and the head
commit alone then shows no version change. Manual dispatch still works and is
the repair path; pass `-f target=<the cut's merge commit>`, since the default
target is main's HEAD.

**Two releases at once.** Firing automatically makes overlap possible where a
hand-dispatched workflow made it unlikely, so two details exist for it. The
concurrency group is keyed **per release** (`tag-release-${{ needs.detect.outputs.tag }}`,
the version being tagged, on the job rather than the workflow), never
workflow-wide: an Actions group holds one running and one pending run and a
new run *replaces* the pending one, so a single group would let an unrelated
`pyproject.toml` push evict a queued release, which would then never be tagged
at all. And the **Latest** badge is settled by a separate `reconcile-latest`
job that asks *which published release is highest*, not *am I highest* —
comparing and editing are two operations, so a run asking about itself can
read the tags, pause while a newer release claims the badge, and resume with a
stale answer. The global question re-reads immediately before it writes, so it
cannot go stale; every release is created as not-latest and that job assigns
the badge. It gives the badge only to a release whose tag has a `release.yml`
run with a passed `smoke-test`: the highest such calendar version
(`vYYYY.W.P`), or nobody new, so a version whose image failed its smoke test
never takes it. Releases from before calendar versions are not candidates:
their tags never had a version tag build. It runs after `build-image`, which waits for the `release.yml`
run it dispatched on the tag and fails when that run's `smoke-test` did not
pass.

**The approval is automatic too, once a bot credential exists.**
`release-cut-approve.yml` approves the cut, and what makes that safe is that
a cut is a *generated* diff with an exactly known shape — so it is checked
structurally rather than trusted. It approves only a PR that is open, not a
draft, labelled `release-cut`, authored by `github-actions[bot]`, on a
`release-cut/vX.Y.Z` branch in this repository, **and whose content
`scripts/ci/verify_release_cut.py` confirms is a cut**.

That last check is about content, not paths, and the difference is the whole
security property. A path allowlist looks sufficient and is not:
`pyproject.toml` and `uv.lock` have to be on it, because a cut bumps the
version in them — so a writer who force-pushed the open cut branch could keep
the PR bot-authored, keep every path allowed, and add a dependency or repoint
a locked package. The verifier instead asserts what a cut may *do*:

| File | What a cut may change |
|---|---|
| `pyproject.toml` | the `[project] version`, strictly upward, plus the re-stamped `released_changelog_sha256`. Nothing else. |
| `server.json` | `version` only, and it must equal pyproject's new one. |
| `uv.lock` | this project's own version entry only — no package, hash or URL. |
| `changelog.d/` | deletions only. |
| `CHANGELOG.md` | content not asserted here; `released_changelog_sha256` and `tests/test_changelog_integrity.py` already pin it, and the queue runs them on the cut. |

An attacker would have to produce files differing from the base in nothing but
the version, which is the same thing as not attacking.
`tests/test_verify_release_cut.py` exercises each attack directly. Approval is not merge: the PR
still goes through the merge queue, which builds `main` + the PR and runs the
required checks.

**The approval covers a commit, not a pull request.** `main`'s ruleset has
`dismiss_stale_reviews_on_push: false`, so a review outlives any push to the
branch it approved. Polling alone cannot fix that — between an approval and
the next poll there is a window in which a force-push inherits it. Three
things close it together:

- the approval is granted through the reviews API with an explicit
  `commit_id`, so it *records* which commit was verified;
- every poll compares that commit against the current head and **withdraws**
  the approval the moment they differ, rather than re-deriving anything;
- the cut is **queued by a person, never by the approver** (a back-merge
  from `release-branch-cut.yml` may also be queued by the release
  orchestrator, the agent running the `agnes-release` skill for the release
  owner), and a merge-queue entry is pinned to the commit it was made at — so
  a branch that moves afterwards is dropped from the queue instead of riding
  a check it never had. What whoever queues closes is the gap before the next
  poll: queue only when the approval names the current head commit, and
  pin the queue command to it (`gh pr merge <N> --merge --match-head-commit
  <approved sha>`), so a push between the check and the command is refused.

That last point is why `daily-cut.yml` deliberately does **not** arm
auto-merge. Auto-merge is a standing instruction to merge whenever the gates
pass, and a later force-push inherits it along with the approval.

**Every failure is fatal, on purpose.** A poller that shrugs off a failed
review lookup, a verifier that could not run, or a failed dismissal leaves a
live approval on content nothing checked — and does it silently. Each of those
marks the run red and stops touching that PR. A red scheduled run is a signal;
an approval nobody verified is not.

**Optional hardening.** None of this stops a writer from force-pushing the cut
branch in the first place; it only stops the result being approved. A ruleset
restricting pushes to `release-cut/*` to the Actions app would remove the
attempt as well as its payoff, and is worth doing if the release ever becomes
a higher-value target.

It needs a *second* identity, because GitHub refuses to let an account approve
its own pull request and the cut is authored by the Actions token. That
identity is the `devin-bridge` environment's `RELEASE_CUT_APPROVE_TOKEN`. **Until
that secret exists the workflow does nothing and says so** — it never falls
back to the Actions token — and the cut needs one human approval as before.

To enable it:

1. Create (or reuse) a machine user in the organization and give it **write**
   access to this repository. A human's PAT works but ties the release to one
   person's account; a machine user is the point.
2. As that user, create a fine-grained PAT scoped to this repository with
   **Pull requests: read and write** and **Actions: read and write**. The
   token never pushes; it approves the PR with the first permission and
   starts the parked `pull_request` run with the second (§ A cut PR's CI
   arrives parked). A token carrying only the first still approves, and the
   cut then waits on the click instead of the review. Do not add
   **Contents**: it is what a merge-queue entry needs, and the approver
   deliberately never queues the cut.
3. Add it as `RELEASE_CUT_APPROVE_TOKEN` under *Settings → Environments →
   `devin-bridge` → Environment secrets*, and set that environment's
   deployment-branch policy to **main only**. The policy is what stops a
   workflow copy on any other branch from ever reading the token.
4. `gh workflow run release-cut-approve.yml` to confirm — the log names the
   identity it approves as.

**Do not point `devin-clean-approves.yml` at this token, or any person's.**
The two approvers need opposite identities. The bridge approves *humans'* PRs,
so it must not be a human — `github-actions[bot]`, which it falls back to, is
exactly right. This workflow approves the *bot's* PR, so it must not be that
bot. They therefore read different secrets, and sharing one breaks whichever
it does not suit: setting `DEVIN_BRIDGE_TOKEN` to a person's PAT made the
bridge approve as that person, which then failed on that person's own PRs with
"Can not approve your own pull request" — and because the failure was fatal,
every PR after it in that run went unprocessed too.

### The version: `YYYY.W.P`

Agnes is versioned by the calendar. `YYYY.W` is the ISO year and week of the
cut's date in Europe/Prague, without a leading zero; `P` counts the cuts in
that week from 0. The first cut of week 42 of 2026 is `2026.42.0`, any further
cut that week `2026.42.1`, `2026.42.2`. There is no minor, patch or major
bump: a fix is simply the next cut. The version keeps three numeric parts, so
everything that reads `X.Y.Z` (the CHANGELOG headings, `pyproject.toml`,
`server.json`, `tag-release.yml`) still parses it, and `2026.42.0` sorts above
`1.6.0`.

The cut is dispatched with the exact version
(`gh workflow run daily-cut.yml -f version=2026.42.0`; the fleet's
`agnes-release` skill computes it from the cut date and the `v*` tags already
in that week). `scripts/release_cut.py` refuses a version that is not
`YYYY.W.P`, whose year and week are not today's in Europe/Prague, or that is
not above the current `pyproject.toml` version. Every pending fragment ships
in the cut. The one exception is a hotfix cut on a release branch:
`scripts/release_cut.py --patch --version YYYY.W.P` on `release/YYYY.W` cuts
the next patch of the version that branch carries, in its own week.
A patch that carries an Alembic revision whose parent is not the release's head
first lifts it on `main`: see
[`migrations.md`](migrations.md#a-migration-a-patch-release-carries).

### A later version of a week

Once `release/YYYY.W` exists, every later version of week `W` is a patch on
that branch (`release_cut.py --patch`), never a cut from `main`.
`daily-cut.yml` and `release-branch-cut.yml` both refuse a week-`W` version
while the branch exists (`scripts/ci/release_branch_absent.sh`, which also
stops when it cannot read the remote). A cut from `main` in that week would
share the version numbers with the branch but not its code: in 2026.49, `.0`
to `.5` lived on `release/2026.49` while `.7` and `.8` were cut from `main`,
so the branch can still cut `.6`, but the patch after it, `.7`, is already
tagged from `main`, and the next release had to be tested from both lines.

To get changes onto one instance before the next week's release, pick one of:

| Option | What | When |
|---|---|---|
| A. A pinned `main` build | A `rel-dev-trial-*` fleet manifest of one `main` build (`stable-YYYY.MM.N`), pinned on the instance with `release_channel = "none"` and no `follow_tag` (a set one overrides the pin); outside the fleet, the instance pins that build's image. No version, no tag. | Preferred when a patch would carry too many commits or migrations. |
| B. `follow_tag` | The instance follows `daily`, `stable` or a `dev-*` tag (`release_channel = "none"`, `auto_upgrade = true`) and runs whatever that tag names. | Test and internal instances only: the instance pulls a build without waiting for its tests to pass. |
| D. A patch | Cherry-picks on `release/YYYY.W`, cut with `release_cut.py --patch`; a migration with a parent the release lacks is lifted on `main` first ([`migrations.md`](migrations.md#a-migration-a-patch-release-carries)). | A few fixes. |

With A or B the instance has every migration of that build, so it cannot go
back to the release line. It rejoins only on a release that carries every
revision it has applied (the release manifest's `alembic_revisions`), and only by hand, since no stage rollout moves an
instance on `none`. The way back is `references/main-build.md` step 6, in
full: the upgrade test from the pinned build, the check for a lifted head,
then the `stable` stage's release and platform pair (Kofola and Cuesta: their
own release steps), verification and `post_steps`. A
test instance already on `none` pins a release by setting `release` and
clearing `follow_tag` in one pull request, and follows a tag only with
`auto_upgrade = true`. The fleet procedures are keboola/agnes-fleet's
`agnes-release` skill: `references/main-build.md` for A and B,
`references/hotfix.md` for D.

A patch takes the branch's version plus one (`--patch` accepts nothing
else). If a tag already holds that number, fetch the branch and look at what
the tag points at before anything else: another patch may have landed, or a
cut from `main` took it. Decide with the operator; never skip a number.

### Ticket before PR creation

Before an agent opens any PR, including a draft or a manual release-cut,
follow [the PR ticket requirement](../CONTRIBUTING.md#pr-ticket-requirement).
If the task does not establish its ticket, explicitly ask the user and wait
for the answer. The PR body's `## Ticket` section contains the Linear ticket
link or, in place of the link, `No ticket — <specific reason for the
exception>`. Without a concrete exception, a missing ticket must be created
before the PR is opened.

### Landing PRs through the merge queue

Since 2026-09-07 `main` has a GitHub **merge queue** (ruleset *Merge queue on
main*: merge-commit method, `ALLGREEN` grouping, up to five entries per group,
60 min check timeout; the `internal` team can bypass it — see the last bullet
below for when that is legitimate)
and its "require branch up to date" rule is off. This is the automated form of the merge train that used to land
most of `main` as `Train N: #…`; the hand-driven train is retired.

- **Ready is the entry to the whole pipeline, not just to the queue.** Devin
  reviews ready (non-draft) PRs and ignores drafts, and everything downstream
  hangs off its verdict: clean verdict → `devin-clean-approves.yml` approves an
  organization member's PR → armed auto-merge puts it in the queue. A finished
  PR left in draft gets none of it. So: `gh pr ready <N>`, turn on the CI
  monitor's autofix (Claude Code desktop's CI popover, or `ccd_pr set_monitor`
  with `auto_fix` + `address_comments`) so the session is woken on CI failures,
  merge conflicts and review comments, and arm auto-merge once `pr-next-step`
  says so, after Devin's verdict. The only manual step
  left is addressing what the review finds. The monitor does not see the merge
  queue: CI there runs on `gh-readonly-queue/main/pr-<N>-<sha>` branches, so an
  ejection (`failed_checks`, or a conflict with a PR queued ahead) leaves the
  PR head green and turns auto-merge off. `mq-ejection-comment.yml` then
  comments the cause and the next step on the PR, from
  `python3 scripts/ci/mq_triage.py triage <N>`; the `merge-queue-babysit` skill
  (`mq_triage.py own`, then `triage <N>`) watches your own PRs in a loop and
  acts on the class. Exception: on a PR that already
  carries an approval from an earlier head (back to draft and out again, or
  commits pushed after the bridge approved), arm auto-merge only once Devin's
  status is on the current head — a person's approval survives a push here
  (`dismiss_stale_reviews_on_push: false`) and the bridge withdraws its own only
  when its next run sees the new head, so arming early can queue an unreviewed
  head.
- **Queue a ready PR** with `gh pr merge <N> --merge --auto`
  or "Merge when ready" in the UI (GitHub deletes the head branch after the queue merges it (repo setting *Automatically delete head branches*).) The queue creates a temporary branch with
  `main` + the queued PRs, `ci.yml` runs on that `merge_group` event, and the
  required checks (`test`, `docker-build`) must pass on the merged result
  before it lands. A group in which one entry fails is re-formed without it.
- **Do not update a PR's branch because `main` moved.** BEHIND is the normal
  state between queue runs; the queue tests the combination.
- **One approving review gates entry to the queue**, evaluated by the queue
  itself — ruleset bypass does not apply inside it. For an organization
  member's PR a clean Devin verdict supplies that approval
  (`.github/workflows/devin-clean-approves.yml`, added in #2339: approves on "No Issues
  Found", dismisses its approval when a later verdict lists issues), so the
  gate is CI green + Devin clean. The approval holds only while Devin has
  analysed the current head: Devin's own "Devin Review" commit status on the
  head is `success` and at least two minutes old (only a status the Devin app
  itself created counts, never one merely named like it), and its description
  says the analysis completed (`DEVIN_ANALYSED_RE` in the workflow, `^Completed
  analysis`): a `success` that says the review was skipped, as Devin posts when
  it has no credits, is not an analysis and approves nothing. A push moves the
  head, so the bridge dismisses its approval on the push (#3619) and approves
  again once Devin's status lands on the new head — the ruleset's "dismiss
  stale reviews on push" stays off, because Devin often re-analyses a head
  without posting a new review. Findings you fixed count as addressed once
  every Devin thread is resolved — by Devin, by you after replying with your
  reasoning, or by anyone — and Devin has analysed the head without a new
  issue posted at it. A finding answered without a push (the description, a question,
  a won't-fix) counts too once Devin's review of the current head has a resolved
  thread for every finding it counted, so no empty commit is needed. A head Devin
  never analysed still needs a fresh verdict or a person. An outside collaborator's PR needs a human approval. The cut PR is
  approved by `release-cut-approve.yml` instead (its commits are
  `github-actions[bot]`'s own, which the bridge cannot self-approve), and by
  a person only while that workflow has no token. A blocked PR names that
  approver.
- **Raising the root `CLAUDE.md` size cap needs a person.** `tests/test_claude_md_router.py` caps the
  router at `MAX_LINES` / `MAX_BYTES`. When a PR enters the queue that raises either value, assigns it
  anywhere but its one plain `NAME = <int>` line, deletes the file, or changes anything else in that
  file (the assertion that uses the cap included), `.github/workflows/claude-md-cap-guard.yml`
  (`pull_request_target` on `enqueued`, so it runs the copy on `main`, never the PR's, and compares
  against the default branch) takes it back out with a comment unless a person, not Devin's bridge or
  another bot, approved the PR's current head. Approve, then queue it again. Lowering the cap or
  leaving the file alone is never stopped.
- **The cut PR rides the same queue.** Queue it after the feature PRs you
  want in that version have landed. A fragment merged after the cut PR opened
  is a new file under `changelog.d/` and does not collide with the cut branch;
  it rides the next cut. A cut PR of an untagged version that *does* conflict with `main` (one
  cut before fragments existed, or a hand-edited `CHANGELOG.md`) is closed and
  `daily-cut.yml` re-dispatched (a released back-merge is resolved instead, see § Cutting on a release branch) — never hand-resolved, since a hand-resolved
  cut is exactly the collision class the cut PR exists to prevent.
  `daily-cut.yml` will not open a second cut PR while one is open (it checks
  for the `release-cut` label first).
- **Bypassing the queue is the exception, and you say why.** Members of the
  `internal` team can merge directly (`gh pr merge <N> --merge --admin`, or
  the "bypass rules" checkbox), which skips the queue and the review rule;
  classic branch protection still requires `test` and `docker-build` green,
  so a bypass merge is "not re-tested against current `main`", never
  "untested". Legitimate reasons: a hotfix, or a PR Devin never ANALYSED after its
  last push (no "Devin Review" status on the head) and so has no approval.
  A rebased PR whose head Devin did analyse is not such a case — the bridge
  approves it once every thread is resolved. Put the
  reason in the merge commit or a PR comment. Everything else goes through the
  queue with `gh pr merge <N> --merge --auto`.
- **Changing the queue's behaviour** (merge method, group size, timeout) is a
  ruleset edit (`gh api repos/<owner>/<repo>/rulesets/<id>`), not a per-PR
  flag; `--merge` on the `gh` command line only has to be *a* method so `gh`
  runs non-interactively.

### Post-merge safety net: hourly full suite, bisect, revert PR

`.github/workflows/postmerge.yml` runs hourly on weekdays (06-20 UTC) and on
`workflow_dispatch`. It looks up `main`'s head and skips when a `ci.yml` run on
that exact SHA already passed every `test-shard` and `test-pg` job (the merge
queue's run, the nightly or an earlier hourly run); the check counts jobs, so a
queue run that only ran a selected set of tests never counts. Otherwise it
dispatches `ci.yml` with `suite_only=true` (the full suite without the image
build, the wheel check, lint, `rich-extras` and `docker-e2e`), waits for it, and
on a red result a triage job (`scripts/ci/postmerge_bisect.py`):

1. reads the failing node ids from the failed shards' logs;
2. re-runs them on the head; a test that passes the second time is flaky, is
   reported and never bisected; a test matched by an unexpired entry of
   `tests/quarantine.json` (optional; node id, node-id prefix or file) is skipped;
3. finds the newest commit before the head with a full green run and bisects
   the first-parent history between the two, running only the failing tests at
   each step (each step retries once before it counts as a failure);
4. names the culprit merge commit and PR. A test that already fails on the last
   good commit has no culprit in range and is reported as such.

The last job then opens a revert PR (`revert/<pr>-<short sha>`, `git revert -m 1`)
reviewed by and assigned to the owner, mentioning the culprit PR's author.
Nothing is merged automatically, at most 4 revert PRs open per day, and a
release-cut PR is never reverted by the bot.

**A red nightly is triaged too.** The hourly run never runs `rich-extras`, so a
nightly-only red would otherwise find no culprit. When the scheduled `ci.yml`
run fails a `test`, `test-shard`, `test-pg` or `rich-extras` job, its
`nightly-triage` job dispatches `postmerge.yml` with `run_id` set to that run
(`dry_run` follows `POSTMERGE_LIVE`). The adopt step waits up to
`POSTMERGE_ADOPT_WAIT_S` for the run's test jobs to finish, not for the slower
Docker E2E. When `rich-extras` failed, triage takes only its failures and
installs exactly what that job installs (`dev server docling embeddings`, no
`extraction`), so a test cannot pass on a parser the nightly does not have; the
shard failures of the same run are left to the hourly run. The last good commit
is then one whose scheduled or dispatched run passed `rich-extras` as well as
every shard, searched `POSTMERGE_NIGHTLY_LOOKBACK` commits back. A run
started with `run_id` (the nightly or by hand) reports only the bisect result,
never writes `postmerge-state` and never posts the green message, so the hourly
state of `main` stays what the hourly runs saw.

Slack, not an issue, carries the news, through the `POSTMERGE_SLACK_WEBHOOK`
secret (an incoming webhook of the channel that should get these messages; when
it is unset the nightly run's `CI_NIGHTLY_SLACK_WEBHOOK` is used), and only when
the state of `main` changes:
a message when `main` turned red (failing tests, the ones that passed on the
re-run named as flaky, link to the run); a bisect result (culprit merge and PR
with the revert PR link, or why none was opened: cap reached, release cut,
revert does not apply, no culprit in range, more than 40 failures meaning an
infrastructure break), repeated on a red `main` only when the culprit differs;
a message when `main` is green again. A green head after a green head, and a
skip because the head already has a full green run, post nothing unless they
turn a red state green. A dry run sends the same messages prefixed `[dry-run]`
and open nothing.

The previous state is the artifact `postmerge-state` (`state.json`: state, head,
run, reported culprits; 7 days retention) that every run uploads; the next run
reads the newest unexpired one. No artifact counts as unknown: treated as not
red, so a red head still posts the first message.

Configuration is repository variables, not code: `POSTMERGE_OWNER` (default:
`default_owner` of `tests/quarantine.json`, else `jhvlk-keb`) is the revert PR's
assignee and reviewer; `POSTMERGE_LIVE=true` turns scheduled runs
from dry run to live. A manual dispatch has its
own `dry_run` input, true by default. A PR opened with `GITHUB_TOKEN` does not
start `pull_request` CI; set the secret `POSTMERGE_BOT_TOKEN` (a fine-grained
token or app token with contents and pull-requests write) and the job uses it
instead.

### The pull-request test selector: `PR_SELECTION`

`ci.yml`'s `decide` job picks what a pull request runs. The repository
variable `PR_SELECTION` chooses the selector:

| Value | A pull request runs |
|---|---|
| unset, empty, `impacted` or anything else | the impacted lane and the stratified sample, as before |
| `coverage` | `scripts/ci/coverage_select.py` on the diff, against the latest `coverage-map` artifact built on `main` by `coverage-map.yml` |

Set it with `gh variable set PR_SELECTION --body coverage`, unset it with
`gh variable delete PR_SELECTION`; it takes effect on the next run of any PR,
no code change. The `full-ci` label, the full-suite triggers in
`scripts/ci/selection_rules.json`, the docs lane and an unclassifiable diff
behave the same under both values; `PR_FULL_SUITE` below decides whether a
full-suite trigger runs the full suite on the pull request. With `coverage`, `decide` fetches the newest
of the last five successful `coverage-map.yml` runs that still holds its
artifact; none available means the rule layer alone selects, and the step
summary says so. The summary also names the selector, the selection size
(files and test ids) and its share of the recorded runtime. Merge queue
entries and pushes are not affected by this variable.

### The full suite on pull requests: `PR_FULL_SUITE`

A pull request can end up with the full suite (10 `test-shard` and 10
`test-pg` jobs) without anyone asking for it: a full-suite trigger of the
coverage selector, a selection too long to hand to the test jobs, an ejection
retest that could not be planned, an unclassifiable diff or a selector error.
The merge queue runs the full suite for every entry anyway. The repository
variable `PR_FULL_SUITE` decides whether the pull request runs it too:

| Value | A pull request that would run the full suite |
|---|---|
| unset, empty or anything but `queue-only` | runs it, as before |
| `queue-only` | runs the smoke set, the test files it changed and what the selector chose for the rest of the diff; the merge queue is the only full run |

With `queue-only`, `decide` passes `--pr-full-suite queue-only` to
`scripts/ci/ci_scope.py`, which never plans the full suite for a pull request
and caps every selection at 75% of the recorded runtime (`PR_SELECTION_CAP`).
A selection over the cap, or too long for the test jobs, is cut to the smoke
set, the changed test files while they fit under the cap, and a sample of the
rest seeded by the head SHA, up to 30% of the recorded runtime. An
unclassifiable diff or unreadable `.test_durations` runs the smoke set in one
`test-shard` and one `test-pg`. A selection under the cap, the docs lane, a
draft's light lane, the `guards` job, merge-queue entries and pushes are not
affected. Two things still run the full suite on the pull request: the
`full-ci` label, and an ejection retest whose files cannot all run (it could
not be planned, or the files the merge queue left failed or unfinished do not
fit under the cap). Those files are never sampled out, because
`ejection-retest` and `scripts/ci/queue_reentry_guard.py` read a green run as
proof that they ran. The `decide` step
summary has a `Pull-request rule` line with the rule that applied and what was
left for the merge queue.

The variable assumes the merge queue runs the full suite. With
`MERGE_QUEUE_SCOPE=selected` the queue runs the uncapped selection, and the
full suite only on a full-suite trigger and in the CQ+ share.

Set it with `gh variable set PR_FULL_SUITE --body queue-only`; delete it
(`gh variable delete PR_FULL_SUITE`) and the next run of any pull request
behaves as before. No code change.

What to measure while it is on, per calendar week:

- **Runner-minutes of full pull-request runs.** List the `ci.yml` runs of the
  week with `gh api "repos/<repo>/actions/workflows/ci.yml/runs?event=pull_request&created=<from>..<to>" --paginate`,
  read each run's jobs (`actions/runs/<id>/jobs?filter=all`), keep the runs with
  20 or more `test-shard` and `test-pg` jobs and sum `completed_at - started_at`
  over all their jobs. Measured before the switch (22 November to 5 December
  2026): 161,327 minutes in 607 runs, 80,664 a week. Target: under 45,000 a
  week.
- **Share of unsuccessful merge-queue runs.** Of the week's `ci.yml` runs with
  `event=merge_group`, the share whose `conclusion` is not `success`. Measured
  before the switch: 92 of 1,155, 8.0%. Delete the variable if the share is
  above 10% two weeks in a row.

### The package cache of the lock install

`ci.yml` jobs that run `scripts/ci/install-from-lock.sh` download and unpack
the whole pinned set on every run: the script passes `--no-cache` to uv, which
is right for the image (a cache in a layer only makes it larger) and leaves
`setup-uv`'s cache empty in CI. The repository variable `CI_LOCK_INSTALL_CACHE`
changes that for `test-shard`, `test-pg`, `queue-guards`, `guards`,
`docs-tests`, `docker-e2e` and `mypy`:

| Value | The lock install |
|---|---|
| unset or anything but `true` | downloads every package, as before; no cache is restored or saved |
| `true` | sets `INSTALL_UV_CACHE` for the script, which then drops `--no-cache`, and restores the uv cache keyed by `uv.lock` and `pyproject.toml`; a miss downloads as before |

Only `lock-install-cache` writes that cache, and it runs only for a `push` to
`main` or the nightly `schedule`, so the packages in it were installed by code
already on `main`. Every other job, pull requests and merge-queue entries
included, restores with `save-cache: false`. GitHub also scopes a cache to the
ref that saved it: a pull request can read `main`'s caches but nothing it saves
is visible to the merge queue or to `main`. A key is never overwritten once
saved.

`setup-uv` puts the runner's OS release (`ID` and `VERSION_ID` of
`/etc/os-release`) and the Python it finds into the cache key, not the runner
label. `lock-install-cache` therefore runs once per distinct image the reading
jobs use: once on the self-hosted runners, whose scale sets all run one image,
and on both `ubuntu-latest` and `ubuntu-24.04` when the jobs fall back to
GitHub-hosted runners, one after the other so the second skips the install when
both names are the same release. A reading job moved to an image no writer leg
uses never hits the cache; add that image to the writer's matrix.

Set it with `gh variable set CI_LOCK_INSTALL_CACHE --body true`; the next push
to `main` fills the cache and later runs read it. Compare the `Install uv` and
`Install dependencies` step durations of the merge-queue shards before and
after; if the restore costs more than the download did, delete the variable
(`gh variable delete CI_LOCK_INSTALL_CACHE`).

### The merge queue's test set

By default a `merge_group` run runs the full suite, as it always has. The
repository variable `MERGE_QUEUE_SCOPE` switches it:

| Value | A merge-queue entry runs |
|---|---|
| unset, empty or anything but `selected` | the full suite (the docs lane for a markdown-only entry) |
| `selected` | the pull-request selector's selection of the entry's own diff, with base re-check and CQ+ |

Set it with `gh variable set MERGE_QUEUE_SCOPE --body selected`; delete it
(`gh variable delete MERGE_QUEUE_SCOPE`) and the next queue run runs the full
suite again. No code change, no ruleset edit. Revert order if the queue starts
letting breakage through: delete the variable first, then fix the rules.

With `selected`, `decide` calls `scripts/ci/ci_scope.py --queue-scope selected
--cq-plus-percent N --coverage-map <map>` on the entry's diff
(`merge_group.base_sha`..`head_sha`), which is the selection a pull request gets
under `PR_SELECTION=coverage` (`scripts/ci/coverage_select.py`, the latest
`coverage-map` artifact of `main`, the rule layer alone when there is none; the
selector in use is not read from `PR_SELECTION`). A full-suite trigger from
`scripts/ci/selection_rules.json` or an unclassifiable diff still runs the full
suite. `docker-build`, `lock-check`, the web jobs and `queue-guards` are
unchanged. The rest of this section applies to `selected` only:

- **Failing selected test.** The shards of a selected run finish (no fail-fast,
  `--maxfail` 11) and keep their JUnit report as `queue-junit-*`. `base-recheck`
  collects the failing node ids and re-runs them on `merge_group.base_sha`
  with that commit's own lockfile: at most 10 tests, a 12 minute step, one
  rerun per test. The entry passes only if every failing test also fails there;
  the job summary lists them. A new test file, a collection error, a timeout, a
  missing report or more than 10 failures is the entry's, and `test` fails as
  before. A full-scope run keeps fail-fast and the immediate ejection.
- **CQ+.** A hash of the head SHA (`MERGE_QUEUE_CQ_PLUS_PERCENT`, default `10`)
  picks entries that also run the full suite in `cq-plus-shard` and
  `cq-plus-pg`: `continue-on-error`, outside `test`'s `needs`, so they never
  hold or eject an entry. Their JUnit reports are `ci-results-cq-plus-shard-N`
  and `ci-results-cq-plus-pg-N`, so telemetry tells them from the gate's
  `test-shard` / `test-pg`. A failure there is a test the selection missed:
  read it, then add the path rule that would have selected it
  (`scripts/ci/selection_recall.py`).
- **Push to `main`.** As in the default mode, `decide` skips the run
  (`scope=tested`) when a merge-queue run of the same SHA passed its `test`
  job (`scripts/ci/queue_job_passed.py`). Under `selected` that job ran a
  subset, so the full suite on `main` is the post-merge run, not the queue;
  turn `selected` on only when that run is live (`POSTMERGE_LIVE`). A bypass
  merge has no queue run and still runs the full suite on its push. A queue run
  that selected a subset has fewer `test-shard` and `test-pg` jobs than the full
  matrix (`MAIN_SHARDS`, `PG_SHARDS`), so a check that counts full matrices
  never takes it for a full run.

### Cutting on a release branch: `release-branch-cut.yml`

The alternative to the cut PR, for when the merge queue must not hold the release back. It tags
the cut before its back-merge reaches `main`; everything else in this document that says a tag
follows the merge describes the cut-PR path. The repairs under Post-merge: tag + Release apply to
both, with `target` = the cut commit on `release/YYYY.W` for this path.
`gh workflow run release-branch-cut.yml -f version=YYYY.W.P [-f commit=<main commit>]`:

1. takes `main`'s head or the named commit, and refuses one without a successful `ci.yml` and
   `frontend-gates.yml` run and a `release.yml` run whose `smoke-test` passed (a docs-only push
   builds no image: pick the newest commit that has one);
2. refuses while `release/YYYY.W` exists (one cut from `main` per week; a later fix of the week is
   a patch on that branch, `release_cut.py --patch`) or a `release-cut` PR is open;
3. runs `release_cut.py --version` on that commit and commits the cut;
4. runs the full `ci.yml` on the cut commit from `ci/cut-vYYYY.W.P-autopilot` (the suffix keeps
   `release.yml` from building a `:dev` image for it), and stops on anything but success;
5. creates `release/YYYY.W` at the cut and dispatches `tag-release.yml` for it: tag, GitHub
   Release, the `:vYYYY.W.P` build and its `smoke-test`;
6. opens the back-merge PR `release-cut/vYYYY.W.P` into `main` and dispatches
   `release-cut-approve.yml` for it, so the approval does not wait for its `*/10` schedule, which
   retries any cut a run left unapproved;
   the release orchestrator queues it once that approval names the current head and its CI is
   green, pinned to that commit (`gh pr merge <N> --merge --match-head-commit <approved sha>`), or
   a person does, like any cut PR. Nothing in the release waits for it, and its
   merge tags nothing: `tag-release.yml` sees `vYYYY.W.P` on an ancestor of the merge and keeps it.

While a released cut is not merged back, both this workflow and `daily-cut.yml` refuse to cut
(`scripts/ci/unreconciled_release_cuts.sh`: a `v*` tag or a `release/*` branch that `main` does
not contain and that holds a cut commit of this workflow, marked with a `Release-Branch-Cut:`
trailer; the branch exists before the tag, so a run
cancelled mid-publication still holds the lock). Never close a back-merge PR: its version is
released, and its fragments would ship again. When one conflicts with `main`, merge `main` into
`release-cut/vYYYY.W.P` and resolve there (the tagged cut stays its ancestor), then have a person
approve it, since the resolution is outside what `release-cut-approve.yml` verifies.

A run that stops after creating the release branch cannot be re-run (the branch exists).
`release/YYYY.W` and `release-cut/vYYYY.W.P` both point at the cut commit: repair the tag with
`gh workflow run tag-release.yml -f tag=vYYYY.W.P -f target=<that commit>` (and the image as
under Post-merge below), then open the back-merge by hand:
`gh pr create --base main --head release-cut/vYYYY.W.P --title "release: YYYY.W.P" --label release-cut`.
`release-cut-approve.yml` approves only a bot-authored PR, so a hand-opened one needs a person's
approval.

### Post-merge: tag + Release

Merging the cut PR to `main` triggers `release.yml`'s ordinary push-to-main
build (`:stable`, `:stable-YYYY.MM.N`), and `tag-release.yml` dispatches the
`:vX.Y.Z` build of the cut commit once it has created the tag — no extra step
needed for either image.
The semver tag + GitHub Release are created automatically as well:
`tag-release.yml` fires on the push to `main` that changed
`pyproject.toml`'s version (its `detect` job proves the version moved — see
§ What is automatic, and the one step that is not). If that run ever fails,
the repair is the manual dispatch the cut PR's body also carries:

```bash
gh workflow run tag-release.yml -f tag=vX.Y.Z \
  -f target=$(gh pr view <cut PR> --json mergeCommit --jq .mergeCommit.oid)
```

A hotfix on `release/YYYY.W` is tagged the same way: a push to that branch that
moves `pyproject.toml`'s version (the `release_cut.py --patch` commit) fires
`tag-release.yml`, and a dispatch may name a `target` reachable from
`release/YYYY.W` for a `vYYYY.W.P` tag. A push event runs the branch's own copy
of the workflow, so a release branch cut from a tag older than this rule, and
the first push of a new branch whose tip is not the cut commit, tag nothing:
dispatch it from `main` instead
(`gh workflow run tag-release.yml -f tag=vYYYY.W.P -f target=<cut commit>`). The version, CHANGELOG and first-parent
checks are the same as on `main`; the tag's image build pushes only
`:vYYYY.W.P`, never `:stable` or `:rapid`, and the Latest badge goes to the
highest version whose tag passed `smoke-test`, which may be the patch while a
newer release has not passed it. Release branches have no ruleset yet, so anyone who can push
to one can have a commit tagged: until one exists, push to `release/**` only
through a reviewed pull request.

A re-run for a Release that is already published dispatches no image build,
so when only the image is missing (`build-image` failed, or no `release.yml`
run on the tag started) the repair is `gh workflow run release.yml --ref vX.Y.Z`
instead, for a tag whose own `release.yml` has the version tag build (any tag
cut after it landed); check that its `smoke-test` passed. When the image exists
and only its smoke test failed, re-run that run's failed jobs
(`gh run rerun <run id> --failed`) instead: a new dispatch is refused by the
existing image. Once `smoke-test` passed, re-dispatch `tag-release.yml` with the
same `-f tag=vX.Y.Z -f target=<cut merge commit>` as above; its
`reconcile-latest` then gives the badge to the highest calendar version whose
tag passed `smoke-test`, which is the repaired one only if no higher version
passed. When `build-image` itself timed out, the
`release.yml` run it dispatched (linked in its summary) keeps running: wait for
it instead of dispatching another, and re-dispatch `tag-release.yml` once its
`smoke-test` passed, since nothing reconciles the badge when it finishes late.
A version image is never
replaced: `release.yml` refuses a tag whose `:vX.Y.Z` already exists, so the
`vX.Y.Z` build tag names one image, and a broken one is fixed by the next cut.

(Name the cut's merge commit. `target` defaults to `main`'s current HEAD,
which is wrong whenever anything merged after the cut, including a PR the
merge queue landed in the same push; validation then refuses it.)
`tag-release.yml` validates the tag against `pyproject.toml` and the
`CHANGELOG.md` section at the target commit before creating anything
server-side; re-dispatching is safe (see the workflow's own comments for the
repair semantics). The
rest of the post-merge sequence (rollback-on-smoke-fail, manual rollback,
weekly pruning) is unchanged — see below.

`tag-release.yml`'s last step also publishes `server.json` (if present at the
target commit) to the community MCP registry via `mcp-publisher`, OIDC-
authenticated — no secret to manage. It is best-effort and never fails the
release; see [`docs/mcp-registry-listing.md`](mcp-registry-listing.md) §
Publishing for what that step does and how to run it by hand if it didn't.

### Emergency path when Actions dispatch isn't available

`scripts/release_cut.py` (unit-tested in `tests/test_release_cut.py`) is the
same pure logic `daily-cut.yml` calls — run it directly when you need a cut
from an environment that can push branches but can't dispatch a workflow:

```bash
(
  set -euo pipefail
  version=2026.42.0   # this week's next YYYY.W.P
  repo=keboola/agnes-the-ai-analyst
  urls="$(git remote get-url origin; git remote get-url --all --push origin)"
  while read -r url; do
    [ "$(gh repo view "$url" --json nameWithOwner --jq .nameWithOwner)" = "$repo" ]   # every fetch and push URL of origin is the canonical repository, not a fork or mirror
  done <<< "$urls"
  body=/path/to/body.md   # the PR template, its Ticket section filled in
  git fetch origin '+refs/heads/main:refs/remotes/origin/main' '+refs/heads/release/*:refs/remotes/origin/release/*' --tags
  if [ "$(git rev-parse --is-shallow-repository)" = true ]; then git fetch --unshallow origin; fi   # the back-merge check needs full history
  main_sha="$(git rev-parse --verify 'refs/remotes/origin/main^{commit}')"
  git worktree add --detach "../cut-$version" "$main_sha"
  cd "../cut-$version"   # the checks below run from canonical main, not the starting checkout
  trap 'cd - >/dev/null; git worktree remove --force "../cut-$version"' ERR
  scripts/ci/release_branch_absent.sh "$version"   # stops while release/2026.42 exists
  scripts/ci/unreconciled_release_cuts.sh "$main_sha" >/dev/null   # stops while a branch cut is not merged back
  open="$(gh pr list --repo "$repo" --label release-cut --state open --json number --jq '.[].number')"
  [ -z "$open" ]   # stops while a cut PR is open
  python3 scripts/release_cut.py --version "$version" --dry-run --json | python3 -c 'import json,sys; sys.exit(json.load(sys.stdin).get("noop", False))'   # stops on a refused version or nothing to cut
  git switch -c "release-cut/v$version"
  trap - ERR
  python3 scripts/release_cut.py --version "$version"
  git add CHANGELOG.md pyproject.toml server.json uv.lock
  git add -A changelog.d   # the cut deleted the shipped fragments — stage the deletions
  git commit -m "release: $version"
  git push origin "HEAD:refs/heads/release-cut/v$version"
  gh pr create --repo "$repo" --base main --head "release-cut/v$version" \
    --label release-cut --title "release: $version" --body-file "$body"
)
```

This path is for when Actions cannot run; while they can, a shell does not
share the cut workflows' concurrency group, so use `daily-cut.yml` instead.

`--dry-run --json` prints the computed plan (next version, the bullets it
would ship) without writing anything — use it to sanity-check before
committing. With a version that passes the checks, nothing pending (no
fragment, empty `[Unreleased]`) is a no-op (exit 0, nothing written).

## Release workflow — concrete recipe

### Happy path — feature PR (5 steps, no cut)

```bash
# 1. Branch from a fresh checkout. iCloud Drive worktrees randomly hang
#    on git operations — use a fresh shallow clone in /tmp instead.
cd /tmp && git clone --depth 50 --branch main \
  https://github.com/keboola/agnes-the-ai-analyst.git agnes-<topic>
cd agnes-<topic> && git checkout -b zs/<branch-name>

# 2. Make the change + tests. Run the AREA pytest while iterating
#    (e.g. `pytest tests/test_X.py -p no:xdist -q`).

# 3. Add a CHANGELOG fragment: changelog.d/<slug>.md with
#    `### Added|Changed|Fixed|Removed|Internal` headings + bullets
#    (format: changelog.d/README.md). Mark BREAKING with **BREAKING** prefix.
#    Do NOT touch CHANGELOG.md, pyproject.toml or server.json — the cut PR
#    folds the fragments in and owns the version.

# 4. Commit the change(s).

# 5. Run the smoke lane, not a broad suite (CI runs the smoke set and the
#    impacted lane on the PR and the full suite in the merge queue; see
#    CONTRIBUTING.md → "Test lanes — what to run locally, and what CI
#    runs"), with the venv activated:
#    `.venv/bin/pytest tests/ connectors/ --lane smoke --tb=short -n 4 -q`
#    plus `--lane impacted` or the test files you changed, by path.
#    A failure unrelated to your diff: confirm it reproduces on a detached
#    worktree at origin/main and note it in the PR body.

# 6. Push branch + open PR + queue it (the merge queue lands it once the
#    required checks pass on main + this PR; the queue's own merge method
#    applies, see § Landing PRs through the merge queue):
#    git push -u origin HEAD
#    gh pr create --repo keboola/agnes-the-ai-analyst \
#      --head <branch> --title "<...>" --body "<...>"
#    gh pr merge <N> --repo keboola/agnes-the-ai-analyst \
#      --merge --auto
```

Step 5's lanes are described in [`CONTRIBUTING.md` → *Test lanes*](../CONTRIBUTING.md#test-lanes--what-to-run-locally-and-what-ci-runs).

That's it for a feature PR — no version bump, no tag, no Release. The cut
(and everything after it) is a separate PR; see § Release-cut is a dedicated
cut PR above.

### Picking the version for a cut

See § The version: `YYYY.W.P` above: this week's year and week, and `P` one
above the highest `vYYYY.W.*` tag of the week (0 when there is none).
That rule is for a cut from `main`. While `release/YYYY.W` exists, the week
has no cut from `main` left and a patch takes the branch's version plus one:
see § A later version of a week.
`scripts/release_cut.py` reads the CURRENT version straight out of
`pyproject.toml` and refuses one that is not above it — since only the cut PR
itself ever writes that field, there is no drift to reconcile.

### Authoring expectations on the PR

- **Approval to enter the queue.** The ruleset requires one approving review,
  evaluated by the queue itself, so nobody's bypass helps and GitHub still
  forbids self-approval. For an organization member's PR the approval comes
  from Devin's clean verdict (`.github/workflows/devin-clean-approves.yml`,
  added in #2339): fix what Devin flagged, push, wait for the re-review. The
  approval falls on every push and comes back once Devin has analysed the
  new head, and falls to a later Devin review that lists issues. An outside
  collaborator's PR needs a person other than the author to approve
  (`gh pr review <N> --approve`); the cut PR is approved by
  `release-cut-approve.yml`, and needs that person only while the workflow
  has no token.
- **Other people's PRs you're taking over**: dismiss any prior
  CHANGES_REQUESTED reviews (yours or someone else's) before the queue will
  take the PR; after pushing your fixes, wait for Devin's verdict (member PR)
  or get the human approval.
- **Devin Review**: not a required status check, but no longer advisory for a
  member's PR — its verdict IS the approval. Read its findings; a verdict that
  lists issues keeps the PR out of the queue until the next clean one.

### CI quirks you WILL hit

- **`gh pr checks` glosses CANCELLED as `fail`.** When you force-push (rebase,
  amend), GitHub auto-cancels the in-flight `Release` workflow run on the older
  SHA. Those cancelled jobs show up as "fail" in the PR's check summary and tab
  forever, even after newer runs succeed. **Look at the conclusion column, not
  just the count.** Rule of thumb: if the same check name appears with both
  `pass` and `fail` rows, the `fail` row is from an older auto-cancelled SHA.
  Verify with `gh api repos/keboola/agnes-the-ai-analyst/commits/<sha>/check-runs`
  — the raw API distinguishes `cancelled` from `failure` truthfully.
- **(Historical, pre-2026-09-07) branch protection's "strict" mode cached a
  cancelled `test` as blocking** even after newer `test` runs succeeded;
  the fix was to re-run the cancelled `Release` run (`gh run rerun <run-id>`).
  The strict (up-to-date) rule is off now and the merge queue owns the
  "tested against current `main`" guarantee, so this block can no longer
  occur. Kept because PRs #273, #281, #285, #286 in the history reference it.
- **Required checks** (per branch protection): `test` + `docker-build` only.
  Other workflows (`cli-wheel-clean-install`, `build-and-push`,
  `Release`-pipeline) are advisory — green/red doesn't gate merge. Devin Review
  is not a required check either, but its clean verdict is what supplies the
  approving review an organization member's PR needs to enter the queue (see
  § Landing PRs through the merge queue).
- **`--admin` is not a general escape hatch.** Only members of the `internal`
  team can bypass the ruleset (`gh pr merge --admin` or the "bypass rules"
  checkbox — see § Landing PRs through the merge queue for when that is
  legitimate); for everyone else the flag does nothing, so fix the underlying
  block instead.
- **A cut PR's CI arrives parked, not missing.** `release-cut-approve.yml`
  starts it; see § A cut PR's CI arrives parked below.
- **`lint-workflows.yml` is advisory.** Triggered on changes to
  `.github/workflows/**` or `scripts/ops/**.sh`. Runs `actionlint` on
  workflow YAMLs + `shellcheck --severity=warning` on freestanding ops
  scripts. The `actionlint` step has `continue-on-error: true` initially
  (pre-existing inventory has info-level findings); flip to fail-fast
  once the repo is actionlint-clean. The `shellcheck` step IS blocking at
  warning+ severity — info/style findings ride through, real bugs break
  CI.

### A cut PR's CI arrives parked

`daily-cut.yml` opens the cut PR as `github-actions[bot]`, and GitHub queues
the `pull_request` workflow run of a bot-opened PR in **`action_required`**
— created, but not started. While it sits there `test` and `docker-build`
never report, so `gh pr merge` answers:

    405  Repository rule violations found
         2 of 2 required status checks are expected

Nothing is broken and no special privilege is involved: the run exists and
is waiting for **Approve and run workflows**.

**`release-cut-approve.yml` gives that click**, in the same poll in which it
verifies the cut's content and on the same commit — the diff it just
accepted is a version bump plus `changelog.d/` deletions, so the workflows
it starts cannot be anything but `main`'s own. On a healthy cut nobody sees
this state for longer than one poll. Seeing it persist means the approver is
unconfigured or failing, not that the PR is wrong; read its log.

**Which identity gives the click matters.** The REST form,
`POST /repos/{owner}/{repo}/actions/runs/{run_id}/approve`, answers

    403  Resource not accessible by integration

to an *integration* token — the `actions: write` permission an app can be
granted does not cover starting a parked run, and there is no scope to add.
A **user** PAT with write access answers `200`, which is why the approver
spends `RELEASE_CUT_APPROVE_TOKEN` on this and never `github.token`. That
PAT needs **Actions: read and write** as well as pull-request write; without
it the approver logs `could not start parked run` every poll and the cut
waits for a person after all. By hand, that person's command is:

    gh api -X POST repos/<owner>/<repo>/actions/runs/<run_id>/approve

Cutting by hand with `scripts/release_cut.py` and opening the PR under your
own identity side-steps the parking entirely — the rule keys on who opened
the PR, not on what the branch contains, so that run starts immediately.
0.97.0 shipped this way, and § Emergency path when Actions dispatch isn't
available above is the same route.

**Until 2026-09-07 the same 405 had a second, unrelated cause: a branch that
was behind.** Branch protection's "require branches to be up to date" rule
evaluated the required checks against the CURRENT base, so a PR whose `test`
and `docker-build` were green — but whose head predated the latest `main` —
was refused with that identical message, and the fix was to update the branch.
That rule is off now and the merge queue tests the merged result itself, so a
PR reading `mergeable_state: behind` is not refused: queue it. If you still
see the 405 on a behind PR, the cause is the parked-run one above (check
`blocked` and the never-reported checks), never the staleness. Worth stating
because the message names neither cause, so the one that comes to mind is
whichever you debugged last — and this one no longer exists.

**Do not reach for `gh workflow run ci.yml` instead.** It looks like the
obvious workaround and it is not one. A `workflow_dispatch` run does put
green check-runs on the PR's head SHA — 18 of them on the 0.97.0 cut,
`test` and `docker-build` among them — and the merge is refused anyway with
that same message. Tested on two separate cut PRs (#2144, #2159). The
required contexts want the run from the `pull_request` event; the dispatched
one does not stand in for it. The dispatch is still useful for *checking* a
cut's content before approving, but it does not open the gate.

Two things that make this easy to misdiagnose:

- `mergeable_state` reads **`blocked`** in this state. Everywhere else in
  this repo that means "review required", and here it does not — nothing
  about approving the PR will clear it.
- The check tab looks *empty* rather than red, so it reads as "CI never ran"
  rather than "CI is waiting for you".

For the record of what a healthy cut looks like: on 0.96.0's cut the
`pull_request` run was created at `06:15:52`, the same minute the bot pushed
the branch, and shows `run_attempt: 2` — the attempt bump is the approve/
re-run click, not a second push.

### Recovery when something derails

- **Force-pushed and lost auto-merge?** GitHub *usually* preserves auto-merge
  across force-pushes for the same PR; if it cleared, just re-run
  `gh pr merge <N> --merge --auto` to re-queue it. Never for a release cut:
  a cut is queued only by hand, once its checks are green.
- **A cut PR went stale (merge conflict against a newer `main`)?** If its version is not tagged, close the
  stale cut PR and re-dispatch `daily-cut.yml`; a released back-merge is never closed (§ Cutting on a release branch) rather than resolving the
  conflict by hand (see § Landing PRs through the merge queue above).
  Closing the PR leaves its `release-cut/vX.Y.Z` branch behind on the
  remote; there is nothing to clean up first — the branch is workflow-owned,
  and the re-dispatch force-pushes over it when it is given the same version.
- **Wrong version number tagged?** Release tags never move and a version
  image is never replaced, so the version is spent: cut the next one.

### CHANGELOG merge hazards

**Since #2295 a feature PR does not touch `CHANGELOG.md` at all** — its entry
is a `changelog.d/` fragment, folded in by the cut. A `main` merge into a
feature branch therefore no longer has a `CHANGELOG.md` side of yours to
relocate, and neither failure mode below can start from a feature PR. The
section stays for the cut PR itself and for branches that predate fragments.

**The dedicated cut PR (above) eliminated failure mode 2 below, not failure
mode 1.** Feature PRs never rename `[Unreleased]` or bump the version, so two
branches can no longer claim the same version number — that is the collision
class, and it is gone. Failure mode 1 is a different animal and is *not* rare:
it needs only a merge, and on 2026-09-01 it happened four times in one day,
once in a ~1160-line merge, each caught by hand. That is what the automated
backstop under mode 1 exists for (#1918).

Merging `origin/main` into a long-lived feature branch touches `CHANGELOG.md`
on both sides almost every time — main keeps cutting releases while your
branch keeps adding `[Unreleased]` bullets. Two distinct failure modes show up
here; know which one you're looking at before you start editing.

**1. Bullet placement drift (the common one).** After the merge, a bullet you
added under `[Unreleased]` ends up living under the version section main just
released instead — because your bullet and main's release-cut both touched
the same region of the file and the merge resolved textually rather than
semantically. The fix is mechanical: move the bullet back up into
`[Unreleased]`. No headers are damaged; only bullet placement is wrong.

**Automated backstop for failure mode 1.** `tests/test_changelog_integrity.py`
checks a sha256 of the whole RELEASED region (everything from the first
`## [X.Y.Z]` heading to EOF) against a digest `scripts/release_cut.py` stamps
into `pyproject.toml`'s `[tool.agnes] released_changelog_sha256` at every cut.
A bullet landing in an already-released block — exactly the damage above —
changes that region's bytes and fails CI on the next push, even though it
disturbs no heading and creates no duplicate (the file's other five guards,
all scoped to `[Unreleased]`, stay green on it). Find the drift with `git diff
origin/main -- CHANGELOG.md`, move the bullet back up into `[Unreleased]`, and
push again — the stored checksum only ever needs recomputing by a real cut. If
an edit to released history is instead deliberate and reviewed (a rare,
explicit exception), rebaseline it with `python scripts/release_cut.py
--rebaseline`, which recomputes and rewrites only the stored digest and cuts
nothing.

**2. Version-number collision (worse — malformed section, not just misplaced
content).** Symptom: after the merge, `git status` reports no conflict, but
the resulting `CHANGELOG.md` has a single `## [X.Y.Z]` section containing
bullets from **two unrelated changes**, frequently with a duplicated
subsection header (e.g. two `### Fixed` headers stacked back to back under
the same version).

- **Root cause.** A parallel/twin agent session (or another engineer) working
  the *same* feature branch independently ran its own release-cut process —
  bumping `pyproject.toml` and renaming that branch's `## [Unreleased]` to
  `## [X.Y.Z]` — without knowing `main` had already claimed and shipped that
  exact version number via a different PR. Both sides of the eventual merge
  now have a heading line that reads `## [X.Y.Z]`. Git's default merge
  strategy (`ort`) matches that line as "the same" section on both sides and
  interleaves the two bodies instead of raising a conflict, so the merge
  completes cleanly and silently produces a malformed changelog.
- **How to detect.**
  - `grep -n "^## \[" CHANGELOG.md` — every version header must appear
    exactly once. A version header that repeats, or shows up more than once
    in the output for the same `X.Y.Z`, is the signature of this bug.
  - Within the suspect version's block, count subsection headers, e.g.
    `grep -c "^### Fixed"` restricted to that block — more than one means two
    sections got interleaved under a single version header.
  - `grep -c "<distinctive phrase from your branch's own bullet>"` and the
    same for a distinctive phrase from main's real release bullet — each
    should be exactly 1. Zero means a bullet got dropped; both present under
    one duplicated-header block confirms the collision.
- **Fix pattern.**
  1. `git show origin/main:CHANGELOG.md` to pull the ground-truth content for
     the colliding version section.
  2. Diff that ground truth against the same section in your branch's
     `CHANGELOG.md` to see exactly which lines are your branch's own and
     which are main's.
  3. Move your branch's own new bullets **out** of the released version
     section and **into** `## [Unreleased]` (create it above the released
     section if the merge removed it).
  4. Restore the released version's section to match `origin/main` verbatim
     — same bullets, same subsection headers, duplicate header removed.
  5. Drop any local `pyproject.toml` version bump your branch made for that
     version — main already owns the release for that number; your branch
     shouldn't carry a redundant bump for a version it didn't actually cut.
  6. Re-run the detection greps above: each version header count is 1, no
     duplicated subsection headers, and your branch's own bullets are back
     under `[Unreleased]`.
- **Prevention.** Treat "I just cut a release-cut commit on this
  long-lived branch" as a signal to immediately fetch and check whether
  `main` claimed that exact version number in the meantime — *before*
  merging main into the branch. If it did, drop your local release-cut
  (bump + rename) and let the branch go back to accumulating under
  `[Unreleased]`; the real release-cut for your branch's own changes happens
  later, against whatever version number is actually next.

## Deploy workflows

Two separate release.yml-style workflows produce GHCR images. Pick the one that
matches what you're shipping.

### `release.yml` — auto-build on every push

Runs on **every** push to **every** branch — except a push whose diff only
touches `docs/**`, root-level `*.md`, or `LICENSE` (a `decide` job replicates
the old `paths-ignore` semantics via `scripts/ci/docs_only_change.py`), which
renders `build-and-push` as a neutral SKIPPED check and produces no image at
all. A docs-only push to `main` therefore does not publish a new `:stable`.
A zero-diff branch-create (a fresh branch off `main` with no extra commits)
still builds, so a dev VM pinned to a `:dev-<slug>` floating tag always gets
an image.
- Push to `main` → `:stable`, `:stable-YYYY.MM.N` (CalVer).
- Push to non-main `<prefix>/<branch>` → `:dev`, `:dev-YYYY.MM.N`,
  `:dev-<branch-slug>`, and (when prefix isn't a Git Flow convention)
  `:dev-<prefix>-latest` alias.
- Dispatch on a `vX.Y.Z` tag → `:vX.Y.Z` only (in GHCR and, when it is
  configured, in the Artifact Registry mirror, one push so both carry the same
  digest), built from the commit the tag names. `tag-release.yml` dispatches it when it creates or publishes the tag,
  never for a release that was already published, and only when the tag's own
  `release.yml` has this path (an older tag would run its old workflow and
  publish a dev image, so it gets a warning and no build). The run refuses a
  tag whose `:vX.Y.Z` already exists in either registry, so the image is
  never replaced (a run that landed the GHCR tag but not the mirror's is
  therefore not re-runnable: cut the next version);
  `gh workflow run release.yml --ref vX.Y.Z` only builds a missing one, and
  only for a tag whose own `release.yml` has this path. Runs
  on a version tag queue instead of cancelling each other. The image carries
  `AGNES_BUILD_TAG=vX.Y.Z`, `AGNES_COMMIT_SHA=<that commit>` and
  `AGNES_VERSION=X.Y.Z+<year>.<month>.<run id>`, and the run refuses a tag
  whose `pyproject.toml` version differs. It claims no CalVer tag, moves no
  `:stable`, `:rapid`, `:daily` or `:dev-*` tag, and runs `smoke-test` but never `rollback-on-smoke-fail` or
  `e2e-bind-mount`. This is the image the fleet cuts a release from: it reads
  those three values and requires the run's own `smoke-test` job to have
  passed.

VMs that pin to a floating tag (`:dev`, `:dev-<prefix>-latest`) auto-upgrade
within ~5 min via the cron in `agnes-auto-upgrade.sh`. Convenient for
per-developer dev VMs; **footgun for shared dev VMs** (last pusher wins,
regardless of who).

On a role-split (m-tier) VM, that same cron performs a sequential
`/readyz`-gated rolling recreate instead of one-shot `docker compose up -d`:
`worker`+`gateway` recreate first, then each named `api` replica one at a
time, gated on its own readiness before the next is touched. A hard failure
of the `worker`+`gateway` recreate itself, or any single replica never
reporting ready within the bounded timeout, aborts the rollout (webhook
alert, non-zero exit) **without** touching the remaining replicas — they
stay on the previous image and keep serving. See
[`DEPLOYMENT.md`](DEPLOYMENT.md) → *Multi-process* for the full mechanism,
including the `agnes-db-backup.sh` `pg_dump` + restore-canary coverage for
the on-VM Postgres side-car.

**Where the jobs run.** With the repository variable `AGNES_CI_SELF_HOSTED`
set to `true`, the Linux jobs of `release.yml` run on the self-hosted ARC scale
sets on GKE that `ci.yml` uses, and on `ubuntu-latest` otherwise: `decide` and
`identity` on `agnes-ci-4gb-1cpu`; `smoke-test` and
`e2e-bind-mount` on `agnes-ci-4gb-1cpu-docker`, the only scale set with a
Docker daemon (a Docker-in-Docker sidecar that shares the pod's network, so
`localhost:8000` reaches the compose stack, and its `/tmp`, so the bind-mount
test's `/tmp/agnes-data` is the same directory for `sudo` and for Docker).
`smoke-test` pulls its Docker Hub images (the Postgres side-car) while logged
in with `DOCKERHUB_USER`/`DOCKERHUB_TOKEN`,
as `ci.yml`'s `docker-build` does, because the runner nodes share public IPs
and anonymous pulls are rate-limited per IP. `build-and-push` always runs on
`ubuntu-latest`: it pushes a ~1.4 GiB image to GHCR on every branch push, and
from the cluster that upload is billed as internet egress (~$45–50 a day), about
twice the GitHub-hosted minutes it uses (~$26 a day). `macos-app` stays on `macos-15`,
and `rollback.yml` stays on `ubuntu-latest` so the path that restores
`:stable` does not depend on the runner cluster being up. Unsetting the
variable moves every job back to GitHub-hosted runners.

**Auto-rollback on smoke failure.** On `main` pushes, after `:stable` is
published, the `smoke-test` job pulls the just-built image and runs
`scripts/smoke-test.sh` against a docker-compose stack. If
that job fails, the `rollback-on-smoke-fail` job calls the reusable
`rollback.yml` workflow (see below) which re-points `:stable` and `:rapid`
to the previous known-good build, marks the failed image as `:deprecated-*`,
and opens a tracking issue labeled `bug`.

The workflow's concurrency group is one per ref, but `cancel-in-progress`
is off on `main` (#2735). A run on `main` that has started always completes:
by the time the next merge lands, `build-and-push` has usually already
published `:stable`/`:rapid`, and cancelling the run at that point killed
`smoke-test` and left `rollback-on-smoke-fail` skipped, so an image reached
every rapid-channel instance without the only automatic gate finishing.
Main pushes now queue instead: GitHub runs one at a time, keeps at most one
pending run, and a newer push replaces a pending one that has not started
(that commit publishes nothing of its own and is carried by the newer build).
The queue is also what keeps the floating tags monotonic: two overlapping main
builds could otherwise finish out of order and the older one would re-point
`:stable`/`:rapid` back to itself. Feature branches keep cancelling
superseded runs, which is the force-push dedup the group was written for.

### `rollback.yml` — reusable + manual rollback

Two entry points:
- **`workflow_call`** from `release.yml`'s `rollback-on-smoke-fail` job
  (auto-rollback path above).
- **`workflow_dispatch`** for manual operator rollback when something
  breaks post-deploy that the auto smoke-test missed.

**Manual rollback** — flip `:stable` and `:rapid` back to a previous good build:

```bash
gh workflow run rollback.yml \
  --repo keboola/agnes-the-ai-analyst \
  -f failed_image_tag=stable-YYYY.MM.N
```

By default `target_image_tag` resolves by walking back through `stable-*`
git tags newest-first and picking the first that does NOT already carry a
`:deprecated-<stripped>` GHCR alias (i.e. wasn't previously auto-rolled-
back). That prevents cascading failures from re-pointing the rapid channel at a
known-broken image. To force a specific target:

```bash
gh workflow run rollback.yml \
  --repo keboola/agnes-the-ai-analyst \
  -f failed_image_tag=stable-2026.05.531 \
  -f target_image_tag=stable-2026.04.474
```

Notes:
- The workflow does NOT delete the failed git tag (CalVer immutability is
  preserved) — only the `:stable` and `:rapid` aliases are re-pointed (in
  GHCR, and in the Artifact Registry mirror when it is configured; never
  `:daily`) and the failed image gains a `:deprecated-*` audit alias in GHCR
  and, when it is configured, in the mirror (copied by digest and verified).
- Re-tag order is `:stable`/`:rapid` recovery first, then `:deprecated-*` audit, so
  a mid-step interruption leaves production healthy with at-worst missing
  audit metadata.
- Concurrency: `cancel-in-progress: false` (overrides the caller workflow's
  cancellation policy) so a rollback is never killed mid-flight.
- To keep a build out of every fleet cut without rolling anything back, mark
  it by hand: `gh workflow run rollback.yml -f failed_image_tag=vX.Y.Z -f
  mark_only=true` (a `stable-YYYY.MM.N` tag works too). It writes only
  `:deprecated-vX.Y.Z` (or `:deprecated-YYYY.MM.N`), by digest, into GHCR and
  the mirror, re-points nothing and opens no issue. Use the workflow rather
  than a local `docker` push: only these workflows write the app's tags to the mirror.

### `promote-daily.yml` — the daily delivery channel

Two delivery channels share one build pipeline. The channel an instance
follows is the tag its `AGNES_TAG` names — nothing else on the VM records it:

| Channel | Pin (`image_tag`) | Upgrades |
|---|---|---|
| rapid | `rapid` | every `main` merge, within ~5 min |
| daily | `daily` | once a day, at 03:00 UTC |

`:stable` is the older name of the rapid channel and still moves with it on
every `main` merge (both tags are pushed by `release.yml`, and `rollback.yml`
re-points both). Keep it for instances already pinned to it; pin `rapid` for
anything new. The `stable-YYYY.MM.N` CalVer tags are unrelated — they name a
BUILD, not a channel, and keep that prefix.

`:standard` is the older name of the daily channel. `promote-daily.yml`
re-points it together with `:daily`, both on the schedule and on a
`source_tag` rollback, in GHCR and in the Artifact Registry mirror. Each tag
is a carbon copy of the promoted manifest (`--prefer-index=false`), so all of
them carry the build's own digest, and the workflow verifies every one before
reporting success. Keep it for instances already pinned to it; pin `daily` for
anything new.

### Artifact Registry mirror

`release.yml`, `image-rich.yml`, `promote-daily.yml` and `rollback.yml` also
publish to a private Artifact Registry repository when all five repository
variables are set: `AR_LOCATION`, `AR_PROJECT`, `AR_REPO`, `AR_WIF_PROVIDER`
(the full Workload Identity provider resource name) and `AR_WRITER_SA` (the
service account holding `roles/artifactregistry.writer` on that repository).
With any of them unset, every workflow skips the mirror. The workflows
authenticate through GitHub OIDC and Workload Identity Federation
(`id-token: write`); no service-account key is stored in GitHub. Every image
tag these workflows publish to GHCR is also written to the mirror in the same
push or copy, so a run writes the same digest to both: the channel
tags (`stable`, `rapid`, `daily`, `standard`, `dev`), the CalVer, `vX.Y.Z`,
`sha-*`, `dev-<slug>` and `dev-<prefix>-latest` tags, the `image-rich.yml`
variants, and the `deprecated-*` markers; `rollback.yml` re-points `stable`
and `rapid` in both. The two registries are not written atomically:
- a run that fails part-way fails red and can leave them apart. Re-running a
  rollback or a promotion with the same inputs brings the moved tags back
  together. Re-running a `release.yml` branch or `main` build claims a new
  CalVer tag, so it realigns the floating tags but leaves the first run's
  CalVer tag missing from the registry it never reached. A `vX.Y.Z` build
  cannot be re-run once its GHCR tag exists and is fixed by cutting the next
  version;
- two runs that publish the same floating tag at once (two `image-rich.yml`
  dispatches with the same channel and suffix) can each succeed and still
  leave that tag on different builds in the two registries, so dispatch rich
  builds one at a time.

Tags published before a workflow started mirroring them (2026-10-18 for
most, later for `sha-*` and the `-rich` variants) are not backfilled. `ghcr-retention.yml` deletes GHCR versions older than 7
days; the mirror repository's retention is set where it is defined.

`promote-daily.yml` runs daily and re-points `:daily` and `:standard` (GHCR,
plus the Artifact Registry mirror when configured) at the digest `:rapid` holds
at that moment, 03:00 UTC — 05:00 CEST / 04:00 CET. Nothing changes on the VM:
`agnes-auto-upgrade.sh` keeps its 5-minute tick (self-healing included) and
sees a new `:daily` digest once a day. A build that `rollback.yml` reverts
before 03:00 UTC never reaches daily instances. A build still in its smoke test
at 03:00 UTC can be promoted before it is rolled back; revert `:daily` as shown
below.

**Promote now** instead of waiting for 03:00 UTC:

```bash
gh workflow run promote-daily.yml \
  --repo keboola/agnes-the-ai-analyst
```

**Roll `:daily` back** — `rollback.yml` re-points only the rapid channel, so a
bad build already promoted is reverted by promoting a known-good CalVer tag:

```bash
gh workflow run promote-daily.yml \
  --repo keboola/agnes-the-ai-analyst \
  -f source_tag=stable-YYYY.MM.N
```

`source_tag` accepts `rapid` or `stable-YYYY.MM.N`; a tag carrying a
`:deprecated-*` alias from a prior rollback is refused, and so is a build the
registry cannot confirm.

**Moving an instance between channels:** set `image_tag` to `rapid` or
`daily`. The startup script preserves an existing `AGNES_TAG` in
`/opt/agnes/.env`, so on a running VM also set `AGNES_TAG` there; the next
auto-upgrade tick picks it up.

`GET /api/version` separates the two: `delivery_channel` is the tag the
instance follows (it equals `image_tag`, because a deployment's `.env` sets
`AGNES_TAG` to that tag and `env_file` beats the image's own `ENV`),
`build_tag` is the immutable tag of the build it runs (CalVer, or
`sha-<commit>-<suffix>` for a rich image), and `channel` is the BUILD
channel baked in at build time (`stable`/`dev`) — the same on both delivery
channels.

### Config hash — which host config an instance runs

`GET /api/version` also returns `config_hash`: a sha256 over the host config
files of the release the instance's stack was last recreated from — the compose
files, `Caddyfile`, `static/maintenance.html` and
`scripts/ops/agnes-compose-file.sh` (the list is
`agnes_release_config_files` in that script). It is what the migration gate
([#4400](https://github.com/keboola/agnes-the-ai-analyst/issues/4400), D1)
compares: an instance whose `config_hash` equals the hash of release N's files
runs N's compose, not an older refresh that failed best-effort. `unknown` means
the instance never recorded one (not run by the boot or auto-upgrade scripts,
or booted before this existed). The hash is taken over the pristine files the
image ships, before per-instance edits (the data-app subdomain wiring of the
`Caddyfile`), and excludes `docker-compose.gcp-logging.yml`, so two instances
on one release report the same value.

Compute the expected value for a release from its image (needs only `docker`,
a registry login and bash):

```bash
docker run --rm --entrypoint bash "$IMAGE_REPO:$TAG" -c \
  '. /opt/agnes-host/scripts/ops/agnes-compose-file.sh && agnes_config_hash /opt/agnes-host'
```

The host side records it with the same function: the boot startup script writes
`/data/state/config-hash` and `agnes-auto-upgrade.sh` rewrites it on the tick
that recreates the stack (or finds no config drift). The app reads that file on
every request, so a refresh shows without a restart. It is a file in the state
directory, not an `.env` variable, because the startup script rewrites `.env` on
every boot and an `env_file` value is only read when a container is created.

A refreshed `Caddyfile` reaches Caddy through a recreate of the `caddy`
container, never through a reload. Compose mounts the Caddyfile as a single
file, and the refresh replaces that file, so a running container keeps reading
the copy it mounted at start: a reload would load the old file, and a plain
`docker compose up -d` leaves `caddy` running because its definition did not
change. At the end of every tick `agnes-auto-upgrade.sh` compares the file
inside the running `caddy` container with `/opt/agnes/Caddyfile` and recreates
`caddy` when they differ. Expect a few seconds of refused connections on the
tick that does it: about 2.5 s measured on a GCE VM.

### `ghcr-retention.yml` — daily GHCR retention

Cron `30 4 * * *` (04:30 UTC) + `workflow_dispatch`. Runs
`scripts/ci/ghcr_retention.py`, which deletes every version of
`ghcr.io/keboola/agnes-the-ai-analyst` created more than 7 days ago, except:

- a version tagged `stable`, `rapid`, `daily`, `standard` or `dev`, whatever
  its age, because `smoke-test`, `promote-daily.yml`, `rollback.yml` and the CI
  layer cache read them;
- a version tagged `deprecated-*`, because `rollback.yml` and
  `promote-daily.yml` read the marker to skip a known-bad build;
- an untagged version that is a child of a version the run keeps. Every build
  is an OCI index with an image manifest and an attestation manifest as
  untagged children, and deleting a child breaks the index that is still
  tagged.

A version that a kept version or any version younger than 7 days references,
directly or through another index, is never deleted, as far as the listing at
the start of the run shows: an index published during the run that references
an old manifest is not seen. A manifest the run cannot read stops it before
anything is deleted. Tagged versions go first, then untagged ones, each newest
first; for the images `release.yml` pushes (a tagged index with untagged image
and attestation manifests) an index is deleted before the manifests it
references. Right before each DELETE attempt, retries included, the run reads
the version again; if it gained a tag since the listing, the plan is stale and
the run stops. The read and the DELETE are two API calls, so a re-tag that
lands between them is not caught: a rollback or a promotion to a build older
than 7 days that runs at the same time as retention can lose its image.
`rollback.yml` picks the newest `stable-*` build without an age limit, so after
a gap of more than 7 days between main builds even the automatic rollback can
pick such a build.

A run deletes at most 5,000 versions, one a second at most. GitHub may also
limit writes to about 500 an hour; the run then waits as the response tells it
to (at least a second, and up to 5 minutes at a time when it does not say)
and stops starting new requests after 240 minutes; the job itself is cancelled
at 250. A throttled run deletes about 2,000. The fifth network error or 5xx
on one request fails the run; rate-limit responses are waited out separately
until the deadline. The next
day's run continues where it stopped; a run that stops early says so in its
summary and still succeeds. Any other API error fails the run.

**Preview** (the default for a manual run; lists what would be deleted):

```bash
gh workflow run ghcr-retention.yml --repo keboola/agnes-the-ai-analyst
```

**Delete now** instead of waiting for 04:30 UTC:

```bash
gh workflow run ghcr-retention.yml --repo keboola/agnes-the-ai-analyst -f dry_run=false
```

A deleted version can be restored for 30 days with
`gh api -X POST /orgs/keboola/packages/container/agnes-the-ai-analyst/versions/<id>/restore`.
An image is pullable again only when its index and the manifests it references
are all restored. The run log lists every version it tried to delete as
`deleting <id> <digest> <tags>`, written before the DELETE: restore the index, read its child digests with
`docker buildx imagetools inspect --raw ghcr.io/keboola/agnes-the-ai-analyst@<index digest>`,
and restore the versions the log lists with those digests.

Not covered yet (TEAG-1789):

- CalVer git tags (`dev-YYYY.MM.N`, `stable-YYYY.MM.N`) are no longer pruned;
  `release.yml` pushes one per build.
- The workflows that read GHCR still read it rather than the Artifact Registry
  mirror: `release.yml` (smoke test, `e2e-bind-mount`, layer cache),
  `rollback.yml`, `promote-daily.yml`, `image-rich.yml`,
  `native-runtime-release.yml` and the `ci.yml` layer cache. A manual rollback
  or promotion to a `stable-*` build older than 7 days therefore fails until
  they read the mirror.
- The `ghcr.io/keboola/agnes-the-ai-analyst` fallback in the compose files,
  the host scripts and the module's `image_repo` default stays.

### `ci-cost-report.yml` — daily and weekly Actions cost and quality report

Two crons + `workflow_dispatch`: `30 4 * * *` (every day 04:30 UTC) reports a
1-day window, `0 5 * * 1` (Mondays 05:00 UTC) a 7-day window; a manual run takes
the window length as the `days` input (default 7). Both post to the same Slack
channel, headed "CI daily" or "CI weekly". It runs
`scripts/ci/actions_cost.py`, which lists every workflow run created in the N
whole UTC days that ended at the start of yesterday (so every run in the window
has finished, and consecutive windows of the same length meet exactly), and the
N before for the change, fetches each run's jobs (reruns included,
`/actions/runs/{id}/attempts/{n}/jobs`), rounds each job up to a whole minute
(skipped jobs cost nothing), prices it from its runner labels (Linux 2-core
$0.006, macOS $0.062, Windows $0.010, larger Linux runners by core count) and
counts a job on a self-hosted runner (the ARC scale sets on GKE behind
`AGNES_CI_SELF_HOSTED`: runner group other than `GitHub Actions`, or, for a
job that never got a runner, labels that are not an `ubuntu-`/`macos-`/`windows-`
image) as $0 GitHub spend, listing its minutes separately because they are paid
on the cloud bill; then it
reports total minutes and dollars, the monthly run-rate (N-day spend / N x 30;
a daily run-rate swings with weekends, so read the trend from the weekly one),
the split by workflow, event and job (matrix legs grouped), runs per merged PR
and the change against the previous window. Quality comes from the same API
data: merge-queue pass rate, median and p90 queue wall time, nightly green
nights and runs that needed a rerun. Test-level numbers from the Keboola
test-results tables are skipped with a notice while those tables are not
configured.

The estimate is the default figure. If the token can read the billing usage API
(`/organizations/<org>/settings/billing/usage`, which `GITHUB_TOKEN` usually
cannot) that figure is shown as the source of truth beside it. `GITHUB_TOKEN`
is limited to about 1,000 API requests an hour, and the repository runs
thousands of workflow runs a week, so the script spends a request budget
(`--max-requests`): when fetching every run would exceed it, runs are sampled
per (workflow, event, conclusion), extrapolated by stratum, and the report says
so. Job results are cached per run id (`actions/cache`, shared by the daily and
weekly runs), so the previous window is free after the first run and the weekly
report mostly reads jobs the daily runs already fetched. Each window length
keeps its own stored previous window (`report-latest-<N>d.json`).

One job (`contents: read`, `actions: read`) writes the step summary, uploads the
full markdown report and JSON as the `ci-cost-report-<N>d` artifact, and posts one
Slack message through the same incoming webhook as the nightly report (secret
`CI_NIGHTLY_SLACK_WEBHOOK`): N-day spend, monthly run-rate against the budget
(red when above, green otherwise), change against the previous window, the top
five cost drivers, the quality figures and whether the numbers were sampled.
The message is checked with `scripts/rc/scan_secrets.py`; on a hit it is rebuilt
without job names and still sent. No issue is created or closed any more.

The setting is a repository variable, not an `instance.yaml` key, because it
configures a workflow, not the app: `CI_MONTHLY_BUDGET_USD` (default 3000).
Change it under Settings, Secrets and variables, Actions, Variables; the next
run reads it. Run it now with
`gh workflow run ci-cost-report.yml -f days=1` (or `-f days=7`); run the script locally with
`python3 -m scripts.ci.actions_cost --days 7` (needs a signed-in `gh`, Python 3.13).

### Release regression: `rc-regression.yml`

The deterministic regression of a build. It runs on two kinds of build, chosen
by the `target` input:

- **A release candidate** (`target: rc-qa`, the default): the `agnes-release`
  skill in keboola/agnes-fleet dispatches it once the fleet has deployed the
  candidate to rc-qa.
- **The daily build** (`target: daily`): `rc-regression-daily.yml` dispatches
  it after each successful `Promote :daily` against the daily instance (qa-butter, repository variable
  `RC_DAILY_URL`), which follows `:daily` and auto-upgrades every five minutes.

One dispatch runs everything, including the comparison with qa-baseline (the
instance that runs the release customers run now); there is no separate
baseline run to start first. The only Slack output is one verdict message per
run, posted at the end; its heading says "Release regression" for a release
candidate and "Daily regression" for the daily build.

- **Inputs.** `candidate_tag`, `candidate_digest`, `candidate_commit`, and
  `target` (`rc-qa` or `daily`). The target picks the instance the candidate
  runs on: rc-qa with `RC_QA_URL` / `RC_QA_ADMIN_PAT`, or the daily instance
  with `RC_DAILY_URL` / `RC_DAILY_ADMIN_PAT`; a missing one stops the run in S0,
  never falls back to the other instance. Both kinds share qa-baseline, so one
  run at a time owns the target and qa-baseline (concurrency group
  `rc-instance-rc-qa-and-qa-baseline` for both kinds, because a job-level group would
  serialise the shards of one run). A running run is never cancelled, but GitHub
  keeps one queued run per group: a second dispatch while one is running and
  another is queued replaces the queued one. The run name ends in
  `on <target>`.
- **Daily dispatch.** `rc-regression-daily.yml` runs when a `Promote :daily`
  run (`promote-daily.yml` on the default branch of this repository, started by its schedule or a manual dispatch) completes with success (a failed or cancelled
  promotion dispatches nothing), and on `workflow_dispatch`. The promotion
  trigger runs on the default branch; a manual dispatch runs on the ref you
  select. Either dispatches `rc-regression.yml` on its own ref. It first
  reads the repository variable `RC_DAILY_HOLD`: empty or malformed fails the
  run with an error naming it, `none` lets it proceed, and a UTC time
  `YYYY-MM-DDTHH:MM:SSZ` holds the daily regression until then (skipped, exit
  green, the end of the hold in the step summary; a time in the past lets it
  proceed). A release holds it because the release regression, exploratory
  QA and cleanup use qa-baseline, and QA and cleanup do so outside GitHub's
  concurrency group. The hold is never cleared by hand; it only expires, so
  an abandoned release, a hotfix or a trial never leaves the daily regression
  off, and one release finishing cannot end another release's hold. A release
  sets the hold to three days ahead (keeping a later time already set),
  re-runs that step before the hold ends when QA or cleanup takes longer, and
  never clears it. The full procedure (fail fast on an unreadable variable,
  cancel the dispatcher runs that started before the hold, wait until no
  dispatcher and no `rc-regression.yml` run is unfinished) is in
  keboola/agnes-fleet `.claude/skills/agnes-release/references/fleet.md` §3.
  Next it reads the build the promotion put on `:daily` from the
  `daily-promotion-<attempt>` artifact of the promotion run's attempt (`daily-promotion.json`: build tag, digest,
  commit): `promote-daily.yml` resolves the source tag to a digest once, writes
  the record from that digest's image config (`AGNES_BUILD_TAG`,
  `AGNES_COMMIT_SHA`) and uploads it before it moves `:daily` and `:standard`
  to exactly that digest, and keeps it for `DAILY_PROMOTION_RETENTION_DAYS`. A
  promotion that fails after the upload leaves a record, but its run is not
  successful, so nothing reads it. An image that names no valid build tag and
  commit (a rollback to an old build) is still promoted, with a warning and
  no record, and the daily regression of that promotion fails closed. The promotion trigger reads the artifact of
  the promotion run that triggered it; a manual dispatch reads the record of
  the newest successful `promote-daily.yml` run on the default branch started
  by its schedule or a manual dispatch, never an artifact of the same name from
  another workflow or branch, and fails when that run or its record is missing.
  The dispatcher validates the three values
  again and never talks to the registry. It skips, saying so in its step
  summary and exiting green, when that build tag equals the tag of the most
  recent successful daily run (`rc-regression.yml` dispatched with
  `target=daily`, run name ending in ` on daily`, among the last
  `RC_RECENT_RUNS` successful dispatches) on the same ref and that run's
  semaphore reached a GREEN, AMBER or RED verdict (a no-verdict run, such as
  an S1 mismatch, does not count, and neither does a run whose semaphore
  artifact expired or cannot be read: the build is tested again). It also skips when
  a `rc-regression.yml` run is queued or running, because a queued daily run
  would replace a queued release run; it checks that before the wait and
  again right before the dispatch. The busy check is best effort: GitHub
  keeps one pending run per concurrency group, so a release dispatched in the
  seconds between the last check and the daily dispatch can still be
  replaced; the hold removes that window during releases. Between the two
  checks it waits up to `RC_DAILY_WAIT_ATTEMPTS` × `RC_DAILY_WAIT_DELAY_S`
  (about an hour) for the daily instance's `/api/version` to name that build
  tag, fails when it never does, and dispatches `rc-regression.yml` with
  `target=daily`.
- **Stages.** Progress of each stage is in the run's step summary, not in Slack.
  - **S0 readiness.** For `target=daily`, refuses to start while
    `RC_DAILY_HOLD` holds a time in the future, so a direct dispatch of a
    daily run cannot touch qa-baseline during a release. Two gaps remain, so
    never start a daily run by hand during a hold: a direct dispatch still
    enters the shared concurrency group before S0 refuses it and can replace
    a queued release run, and "Re-run failed jobs" reuses a passed S0. A manual promotion or
    rollback of `:daily` while a daily run is testing qa-butter is not
    detected: later shards test the new build under the old candidate's name,
    so do not move `:daily` by hand while a daily run is in progress. Validates the inputs, requires the target instance's `/api/version` to
    name the candidate's build tag (the digest is recorded as handed over, not
    checked against the instance), reads qa-baseline's version to learn the
    previous release `<prev>` (refusing a qa-baseline that runs the candidate),
    and lists the test ids of qa-baseline's build into `prev_release_nodes.txt`
    so a test that did not exist there is "new coverage". The build is the
    commit of the Release run named by the last field of the version's local
    segment, or the `v<prev>` tag when the version names no build. It takes `tests/remote/shards.yaml` from the candidate's tree and
    checks that every test file of the candidate is in exactly one shard; a
    mismatch is "no verdict (S0)". A candidate whose tree has no
    `tests/remote/shards.yaml` was cut before the release regression reached
    its release branch (the 2026.45 hotfixes are such candidates); S0 names
    that and the tests do not run. It also fetches the newest `l2-culprits` artifact, when one exists.
  - **S1 align.** Removes what earlier attempts of the run left, applies
    `tests/remote/profiles/regression.yaml` to both instances
    (`apply_profile.py --apply --check`), fingerprints them and compares the
    fingerprints. Instances that differ stop the run with no verdict: the
    comparison would be meaningless. The comparison leaves out what says
    nothing about the candidate: build tag and version; per-instance identity
    and endpoints (`instance.slug`, object-store locations, AI gateway
    endpoints, leaves named `project_id`: `PER_INSTANCE_PATHS`,
    `PER_INSTANCE_PATTERN` and `NEVER_HASHED_LEAVES` in
    `scripts/rc/fingerprint.py`); a switch unless both
    releases have it and one instance pins it (sets it, or reports it locked); a setting unless both releases
    have it and one instance configures it; settings and config values under
    profile keys unknown on either release; and keys the candidate lists as retired (a leftover
    `chat.bootstrap_marketplace` on the baseline, for example). A retired key
    is skipped by name, whatever the baseline sets it to: when a failing
    test exercises that behaviour, compare the baseline's effective behaviour
    with the candidate's for the same test case. Within the
    sections the profile touches, a captured config value present on only one
    instance, or with a different effective value, still stops the run.
    So does a profile that was applied but needs a restart (`apply_profile.py` exit 3): the record says "restart
    pending on <instance>" and nothing is restarted.
  - **S2 upgrade.** Not part of the run yet: it is tracked in
    [TEAG-1254](https://linear.app/keboola/issue/TEAG-1254). The semaphore is
    called with `--no-upgrade-check`, so a missing upgrade record is not "no
    verdict" and the summary says the upgrade check is not enabled.
  - **S3 suite.** The candidate's `tests/remote` runs on the target instance and on qa-baseline,
    split into the shards of `tests/remote/shards.yaml` (`api`, `content`,
    `chat`, `surfaces`, `ui`, `codex`) that run in parallel on each instance,
    then the exclusive shards (`instance`: anything that changes server
    configuration or concurrency) alone on each instance after the parallel
    ones. Every shard has its own run id
    `gh-<run>-<attempt>-<cand|base>-<shard>`, purges what it seeded even when it
    failed and redacts its report before it is uploaded (deleting it when the
    redaction cannot clear it).
  - **S4 rerun.** Every test that failed on the candidate is run up to twice
    more on both instances, one job per instance and shard (the exclusive
    shards after the others). A run that cannot change the verdict is skipped:
    the baseline does not re-run a test that already failed on it in S3, and
    the second pass skips a test the first pass settled (passed on the
    candidate, failed on the baseline).
  - **S6 semaphore.** Reads every stage's artifact (`rc-regression-s0` …
    `rc-regression-s4-*`) and posts the verdict.
- **Scope.** `remote and not sadpath and not disposable`, with `AGNES_RC_LLM=1`
  and `AGNES_RC_VOLUME=heavy` (the `heavy` tests), plus `codex and not llm`
  (a fake model). `sadpath` stays out: it is an unconfirmed hypothesis.
  `disposable` tests run only on the ephemeral stack (S2), never on the target instance or
  qa-baseline. Phone widths are out of scope until the mobile interface is
  supported. UI pages run in Chromium, Firefox and WebKit at 768 and 1440 px.
  Resolved issue reports cannot be deleted and stay.
- **Classes of a failure**, in the order they are tried: `flaky` (failed, then
  passed on the re-run, or a known test that failed outside its `match` once and
  only the known way on every re-run, unless qa-baseline passed it and the entry is not
  `intermittent`, which is a `regression`: listed, no effect on the colour), `known` (matches
  `tests/remote/known_issues.yaml`), `new coverage` (the test id is not in
  qa-baseline's build), `regression` (failed twice on the candidate, passed twice on
  qa-baseline), `pre-existing` (failed on both), and `upgrade` (S2 failed; only once S2 is part of the run). A
  known test that fails outside its `match` is a `regression` ahead of `new coverage` when qa-baseline ran it and
  only passed or failed the known way. Every failed UI page variant of one test is one finding.
- **Verdict.**
  - **RED**: any `regression` or `upgrade`.
  - **AMBER**: any `pre-existing`, `new coverage`, or a known issue that now
    passes (remove it from `known_issues.yaml`; an `intermittent` one does not
    count).
  - **GREEN**: none of the above.
  - **No verdict**, naming the stage: a stage did not finish (a missing or
    unreadable artifact, a failed install, a shard that timed out, an
    unredactable report, instances whose fingerprints differ). It is never RED:
    a run that did not finish says nothing about the candidate. The message
    says "the tests did not run" when S0 or S1 stopped the run and "the tests
    did not finish" when a later stage did, lists only the first stage that
    did not finish (the later ones never started) and shows no finding counts.
  - A shard that did not finish on qa-baseline alone, while every candidate
    shard finished, does not stop the run: S4 re-runs every candidate failure
    of that shard on qa-baseline (a partial qa-baseline report settles
    nothing), and the candidate's failures are classified from those re-runs.
    The unfinished qa-baseline shard is listed under "Did not finish", and
    GREEN becomes AMBER because any known issue in that shard could not be
    checked against qa-baseline. A missing or unreadable S4 result is still no verdict
    (S4), with the qa-baseline shard listed after it.

  Entries in `tests/remote/known_issues.yaml` run as non-strict xfails. Every
  entry names its open tracker in `issue` (`TEAG-<n>` or `<owner>/<repo>#<n>`)
  and a `note`, and usually a `match` regular expression: a failure that the
  expression does not find is an ordinary failure. PR CI checks the format
  (`tests/test_rc_known_issues.py`).
- **Where it goes.** Slack #agnes-release-semafor (secret
  `RC_SEMAPHORE_SLACK_WEBHOOK`) for both kinds, the run's step summary, the
  `rc-regression-semaphore` artifact, `rc-last-green` on GREEN (release
  candidates only: a daily run never writes it), test telemetry
  (`service:agnes-rc-regression`, `suite:rc-regression`, `env` the target),
  and Linear. keboola/agnes-fleet draws the telemetry on a Datadog dashboard,
  which shows release runs only (`env:rc-qa`); daily runs are tagged with
  their own target and are not on it.
- **Linear report.** After the verdict is posted, `scripts/rc/linear_report.py`
  files the findings of `result.json` in Linear team TEAG, project
  `RC_LINEAR_PROJECT_ID`, for both kinds; every text it writes names the kind
  ("Daily regression run …" or "Release regression run …", from `run_kind` in
  `result.json`), with the run link, the candidate and the run date (the
  Europe/Prague date the first attempt of the GitHub run started, so a re-run
  keeps the date). New issues have no parent; a repeat finding can still get a
  comment on an existing child of an older day parent. A finding of a filed class (`regression`, `pre_existing`,
  `new_coverage`, `upgrade`) becomes an issue labelled QA, Bug and the
  `domain:*` label `scripts/rc/domains.py` maps its test to (an upgrade
  check that is not a test takes `RC_LINEAR_UPGRADE_DOMAIN`). Findings of
  filed classes with the same key (the same test failing in several
  browsers, say) are one item: one issue or comment that lists every class,
  node id, variant and message, titled after the most severe class (upgrade,
  regression, pre-existing, new coverage). Each issue
  carries an `rc-fingerprint` of the finding key, so a later run comments on
  the newest open issue with the same fingerprint instead of filing it again, and
  files a new issue related to the newest one when all of them are closed (the fingerprint
  lookup covers the whole team, so an issue moved to another project still
  counts). Once the new issues of a run would exceed `RC_LINEAR_MAX_NEW`,
  every new finding of that run goes instead into one summary issue per
  `domain:*` label, which lists each finding with its fingerprint. Every
  issue and comment it writes carries a line `rc-run: <run url> <fingerprint>`
  for each finding it covers; a
  finding whose matched issue (open or closed) already has its exact line in
  its description or a comment is counted as already reported, so re-running
  the same GitHub run neither comments twice nor re-creates an issue it
  created that was closed since, and a shared summary issue does not hide a
  finding the earlier attempt did not report. Issue URLs in the plan and the
  summary are `https://linear.app/<workspace>/issue/<identifier>`, without
  the title slug. In `dry-run` the summary and the log say "would create" and
  "would comment". Known limits: a re-run of a run that failed half-way
  through filing an over-cap run may file the rest individually; an over-cap
  summary issue carries no relation to a closed predecessor (the summary
  names it in the text); a relation to a closed predecessor that failed to be
  written is not repaired on a re-run; the lookup reads the first 50 matching
  issues and their first 100 comments each; findings of one class and key
  keep one message (the semaphore groups browsers before the reporter sees
  them); a manual dispatch after an older promotion run was re-run reads the
  newest successful run by creation, not the one that moved `:daily` last. A
  culprit is linked only when it is a pull request URL of this repository.
  The report runs after the semaphore artifact and telemetry are kept, with
  its own 10-minute limit. The repository variable `RC_LINEAR_REPORT_MODE` picks the
  mode: `off` (the summary says "Linear report off"), `dry-run` (reads Linear,
  writes nothing to Linear, only its local plan and summary) or `on`; an empty or other value fails the
  step. The plan (actions, keys, fingerprints, titles, labels and issue identifiers and URLs, no Linear text) is kept as `linear-plan.json` in the `rc-regression-linear-plan` artifact, the
  summary is appended to the step summary once the secret scanner passes it,
  and a failed report fails the semaphore job.
- **Configuration.** Variables `RC_QA_URL`, `RC_DAILY_URL`, `RC_DAILY_HOLD`, `RC_BASELINE_URL`,
  `RC_LINEAR_REPORT_MODE`, `RC_LINEAR_PROJECT_ID`; secrets `RC_QA_ADMIN_PAT`,
  `RC_DAILY_ADMIN_PAT`, `RC_BASELINE_ADMIN_PAT`, `RC_SEMAPHORE_SLACK_WEBHOOK`,
  `RC_LINEAR_API_KEY` (read in `dry-run` too), and the test telemetry URLs.
- **It never blocks a release.** The verdict is input for the person who
  starts the release: no required check, no gate, no waiver. The exploratory
  half of release testing is the `agnes-rc-regression` skill; it starts after
  the semaphore has posted and reads this run's `rc-regression-*` artifacts.

Dispatch by hand only when the release skill is not driving the release:

```bash
gh workflow run rc-regression.yml --ref main -f candidate_tag=<tag> -f candidate_digest=<sha256:...> -f candidate_commit=<40 hex>
```

Run the daily regression now (it applies the same hold and skip rules as the automatic trigger):

```bash
gh workflow run rc-regression-daily.yml --ref main
```

Hold it only with the hold block in keboola/agnes-fleet `.claude/skills/agnes-release/references/fleet.md` §3: it keeps a later time already set, never clears the hold, cancels in-flight dispatchers and waits until no regression runs. Do not set `RC_DAILY_HOLD` by hand.

#### Adding a test to the suite

A test here is written with the fix of the defect it replays; the regression
skill files issues and writes no tests. It asserts the intended behaviour and
names the issue in its assertion message, using `brief(response)` from
`tests/remote/_client.py`, never a response body. Test data comes from `seeder`
fixtures or the run prefix (`remote_config.prefix`) with its cleanup registered,
and a test that changes state restores it in `finally`. A size-dependent test is
a standard-size case plus a `heavy`-marked case with the heavy size fixed in it;
`AGNES_RC_VOLUME=heavy` only lets the `heavy` cases run. A test that leaves state
cleanup cannot remove runs only with `AGNES_RC_DISPOSABLE=1`, on a throwaway instance.

A `known_issues.yaml` entry is keyed by the node id relative to `tests/remote`:
`<node id>: {issue: <TEAG-n or owner/repo#n>, note: <one line>, match: <regex>}`.
`intermittent: true` (only with a `match`) marks a defect that fails only some
of the time on any build: a pass on qa-baseline then does not make its failure a `regression`, and
a pass on the candidate does not ask to remove the entry.
An entry is added only for a confirmed defect (a reproduced sad-path
hypothesis, or a defect a PR exposes but does not fix), and the fix PR removes it.

#### Keeping the suite in step with the product

A PR that changes behaviour a test here asserts (a route's status code,
permission or payload, a CLI command or MCP tool, a page, a switch default, the
meaning of a seeded fixture) updates that test in the same PR; find them with
`grep -rn '<route path, command or switch>' tests/remote`. Otherwise the next
daily run reports the intended change as a regression. An intended change never
goes in `known_issues.yaml`; a defect the PR exposes but does not fix gets an
entry naming its issue. `scripts/verify_syncmap.py` warns when the OpenAPI
snapshot changes an operation whose path the suite mentions and no file under `tests/remote/`
changed; a permission or default behind an unchanged contract is left to review
(`CONTRIBUTING.md` sync-map).

**Sad-path hypotheses.** A sad-path test asserts the intended behaviour for a defect the code
predicts but no run has reproduced yet. Until a run confirms it, it carries
`@pytest.mark.sadpath` and stays out of the acceptance run: `_config.py` reads
`AGNES_RC_SADPATH` into `RemoteConfig.sadpath_enabled`, and `conftest.py`
skips every `sadpath` test without it. A `disposable` test also needs
`AGNES_RC_DISPOSABLE=1` (`RemoteConfig.disposable`), on a throwaway instance
only. No test module reads either variable itself.

1. Confirmation run, alone, against `the test instance`:
   `AGNES_RC_SADPATH=1 pytest tests/remote -m "remote and sadpath and not disposable" -n0`.
   Add `AGNES_RC_DISPOSABLE=1` and `-m "remote and sadpath"` only against a
   throwaway instance.
2. A test that fails reproduces the hypothesis: file the issue, move the test
   to an ordinary module of its area without its `sadpath` marker, and add the
   `known_issues.yaml` entry for its new node id, all in the same change. It then
   runs in the acceptance run as a known issue, unless another marker such as
   `disposable` still gates it. Every test left in a `test_sadpath_*.py` module
   must carry `sadpath` (`tests/test_rc_sadpath.py`).
   `known_issues.yaml` holds confirmed bugs only; an entry for a test that
   still carries `sadpath` fails `tests/test_rc_sadpath.py`.
3. A test that passes disproves it: move it to an ordinary module the same way,
   and it becomes an ordinary regression test. A moved test that keeps
   `disposable` also has its old node id replaced with the new one in
   `DISPOSABLE_NODES` of `tests/test_rc_sadpath.py`; this applies to step 2 too.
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

### Module versioning

The customer-instance Terraform module under `infra/modules/customer-instance/`
is published as `infra-vMAJOR.MINOR.PATCH` git tags (separate from app CalVer
tags). Bump on any module-API change; downstream infra repos pin to the tag in
their `source = "github.com/keboola/agnes-the-ai-analyst//infra/modules/customer-instance?ref=infra-v1.X.Y"`.

After merging a module change to `main`, publish the tag with the script —
never `git tag` by hand:

```bash
scripts/release-infra-module.sh infra-vX.Y.Z          # --dry-run to rehearse
```

Or run the **Release infra module** workflow (`workflow_dispatch`), which wraps
the same script.

The tag it creates points at a commit whose tree holds *only* `infra/modules`,
so a consumer that adds `&depth=1` fetches ~600 KB instead of cloning the
repository (measured: 11 s against 148 s). Every module keeps its original path
inside that tree — `customer-instance` and `cloud-pg` ship together, because
`cloud-pg`'s README has consumers pin both to the same tag — so a pin without
`&depth=1` resolves exactly as before. Existing consumers need no change, and
adopting the flag is per-repo and optional:

```hcl
source = "github.com/keboola/agnes-the-ai-analyst//infra/modules/customer-instance?ref=infra-vX.Y.Z&depth=1"
```

The published commit carries its source commit as parent, so `git log infra-vX.Y.Z`
still shows where the module came from.

Because that tree holds only the module, it carries no `.github/workflows`, and
GitHub reads a tag push's workflows from the tagged commit — so pushing the tag
starts no workflow run at all. Propagation is therefore asked for by name:
`propagate-infra-tag.yml` takes a `workflow_dispatch` with the tag, the workflow
dispatches it after the push, and the script does the same when `gh` is
available (otherwise it prints the command).

The workflow runs on the built-in `GITHUB_TOKEN` and needs no secret: GitHub starts
no run from a tag that token pushes, but it does start one from its
`workflow_dispatch`, which is what the propagation uses.

### Replacing a VM after a startup-script change

Module sets `lifecycle { ignore_changes = [metadata_startup_script] }` on
`google_compute_instance.vm` so normal `terraform apply` doesn't churn running
VMs. To propagate a startup-script update, trigger the consumer's apply workflow
manually with the VM resource address — typical workflow_dispatch input is
`recreate_targets='module.agnes.google_compute_instance.vm["<vm-name>"]'`.

## Appendix: CHANGELOG entry skeleton

Copy this into `changelog.d/<slug>.md`. Drop the sections you don't need; keep
the Keep-a-Changelog order.

```markdown
### Added
- New feature description.

### Changed
- Change description. **BREAKING** prefix + migration steps if operator-facing.

### Fixed
- Bug fix description.

### Removed
- **BREAKING** removed feature — what replaces it.

### Internal
- Refactors, test additions, dependency bumps with no behavior change.
```

The cut PR (`.github/workflows/daily-cut.yml`) folds every
`changelog.d/` fragment into `## [Unreleased]`, renames it to
`## [X.Y.Z] - YYYY-MM-DD`, deletes the fragments, and adds a fresh empty
`## [Unreleased]` on top — never a feature PR. CI publishes the matching
`stable-YYYY.MM.N` image tag for the cut PR's merge commit (see Deploy
workflows above).

## Slack release digest (optional)

`.github/workflows/release-digest.yml` posts **one aggregated Slack message a
day** (cron 04:00 UTC) summarizing every GitHub Release created since the
previous successful digest run — grouped Added/Changed/Fixed/Removed
highlights, per-version links, and a link to the full `CHANGELOG.md`. Quiet
days post nothing; a skipped night is caught up automatically on the next run
(the window is derived from the workflow's own run history, no stored state).

Opt in by setting the **`SLACK_RELEASE_WEBHOOK`** repository secret to a Slack
Incoming Webhook URL for the target channel. Without the secret the scheduled
run is a dry-run (payload printed to the job log only). Manual test:
`gh workflow run release-digest.yml -f since=2026-01-01T00:00:00Z` — with the
`since` input you control the window explicitly. The formatter lives in
`scripts/release_digest.py` (stdlib-only; unit tests in
`tests/test_release_digest.py`).

## CI test results in Keboola Storage

Every CI run keeps its shard JUnit reports as `ci-results-*` artifacts for 30 days. When CI completes, `.github/workflows/ci-test-results.yml` (a `workflow_run` workflow, so a cancelled merge-queue run is recorded too) stores them in Keboola Storage through `scripts/ci/test_results_upload.py`, for every event (merge queue, `main` push, nightly, manual): table `test_results` holds only failed, errored and passed-on-rerun rows; table `test_runs` holds one row per run and job (event, `tests_run`, `tests_failed`, `tests_passed_on_rerun`), so a pass is implied by a test that ran in a run that recorded no failure for it; table `changed_files` holds the files each merge-queue run changed. The node ids of the tests each job ran (a shard that stops at its first failure lists only what it ran) are kept as gzipped lists in the `collected-tests-<ci-run-id>-<attempt>` artifact of the `CI test results` workflow run (`collected-tests-<job>-<shard>.txt.gz`, 30 days), never as Keboola rows. The upload is skipped while its secret is not set, and it never affects the gate.

One-time setup, by a person with access to the chosen Keboola project:

1. Create a bucket in the project (for example `in.c-agnes-ci-test-results`). The tables are created by the first upload.
2. Create a Storage API token that is not the master token, with write access to that bucket only and nothing else.
3. Run `gh secret set KEBOOLA_CI_TEST_RESULTS_STORAGE_TOKEN` and paste the token when prompted.
4. Run `gh variable set KEBOOLA_CI_TEST_RESULTS_API_URL` (the stack URL, `https://connection.<stack>.keboola.com`; only a GCP-hosted stack is supported) and `gh variable set KEBOOLA_CI_TEST_RESULTS_BUCKET` (the bucket id).
5. Verify without writing rows: `KEBOOLA_STORAGE_TOKEN=... KEBOOLA_API_URL=... KEBOOLA_BUCKET=... python3 scripts/ci/test_results_upload.py --check`, with the token read from your password manager into the variable, never typed into shared history. It checks the token, the bucket and its write permission, and reports each table as existing or to be created. Add `--create-tables` to create the three empty tables now, which also proves the token can create them (no rows are written).

### Durable backups in Keboola Files

GitHub artifacts expire (the collected-test lists after 30 days, the coverage map after 90), and predictive test selection needs months of history, so two workflows also copy them to Keboola Storage Files through `scripts/ci/keboola_files.py` (`upload --path --tag ... [--permanent] [--once-tag]`, `prune --tag ... --keep N [--unique-tag-prefix P]`), using the same token, API URL and Storage client as the results upload:

- `ci-test-results.yml` uploads one `collected-tests-<run-id>.tar.gz` per run that executed the full suite, tagged `agnes-ci`, `collected-tests`, `run-<id>`, `event-<event>`. Nightly and manual runs and every non-successful queue or `main` run are always kept; a successful queue or `main` run is kept at most once a day (`--once-tag daily-sample-<date>`), because ~2,300 queue runs a month would be ~27,000 files a year. The once-a-day check lists before it uploads, so two runs finishing together can both upload a sample; prune (`--unique-tag-prefix daily-sample-`) then deletes every file but the oldest per `daily-sample-<date>` tag before keeping the newest 1,500. The backup runs in its own `backup` job after `store`, from the `collected-tests-*` artifact, so it can never take time from the results upload.
- `coverage-map.yml` uploads `coverage-map.json.gz` tagged `agnes-ci`, `coverage-map`, `commit-<sha>`, pruned to the newest 52 (a year of weekly maps).

Files are uploaded with `isPermanent=1`, because Keboola deletes non-permanent files after its retention period. If the token is refused permanence, the upload degrades to a plain file with a warning (it then expires on Keboola's schedule). The token needs "Files: restricted access" only; it lists and deletes only its own files. The list endpoint matches files carrying any of the given `tags[]`, so the script keeps only the files carrying all of them, and treats a response that is not an array of files as an error: a warning, and that command then neither uploads nor deletes anything. Every step is `continue-on-error`, skips with a notice while the secret or variables are absent, and never affects the job that produced the data. Retrieve a file with the Storage UI (Files, filter by tag) or `GET /v2/storage/files?tags[]=coverage-map`.

### Selection data: flakiness score, shadow recall

The scripts below sit on top of the stored results and feed the work on predictive test selection; the project's one coverage map is the function-level map of `scripts/ci/coverage_map.py`, not a table here. Both skip with a notice while the Keboola configuration above is absent, and none can fail a gate.

- **`scripts/ci/flakiness_score.py`.** Reads the last 14 days (`--days`) of `test_results`, `test_runs`, `changed_files` and gives each test a score, the posterior mean of its flaky-event rate under a Beta prior. A flaky event is a failure that passed on rerun in the same run (weight 1), a failure on a head commit that another complete attempt of the same commit did not fail (weight 1), or a failure in a run whose changed files do not touch the test's own file and that a later complete run did not fail (weight 0.5). Passes are not stored: a pass is a complete attempt with no failure row for the test, and the denominator of the score is the number of complete runs. An attempt is complete when its `test_runs` rows cover the expected shard roster (the jobs and shards present in at least half of the recorded attempts of the same event) and each has `tests_run` above zero, so a missing shard report never turns into passes. It writes `flakiness-report.json` and `flakiness-report.md`: the top candidates (at least `--min-events` 2 events and `--min-score` 0.03) with the run ids that are the evidence, and suggested `tests/quarantine.json` entries. It never edits that file; a person opens the issue, fills in `issue` and adds the entry.
- **`scripts/ci/shadow_recall.py` and the weekly Slack message.** Replays every recorded run (nightly, manual, `main` push, merge queue) through the selector of the checkout it runs in, with the run's recorded changed files (a nightly or `main` run's diff is taken from its base commit or the previous run's commit), and compares the selection with the run's failures. The failures are those of the run's latest complete attempt, so a rerun that recovered a failure replaces it; a run with no complete attempt (a merge-queue run that stopped at its first failure) contributes the failures it recorded and is dropped when it recorded none. Failures of quarantined or flaky-scored tests, failures the previous run already had, failures any run of the run's base commit had (the queue entry ahead, however late its results were recorded), and tests whose file no longer exists are not counted. Neither are failures of a test that passed on rerun, or failed on a commit another complete attempt passed, in at least two runs of the window, nor failures of a test that failed as a new failure under at least three pull requests that did not change its file, within 24 hours of the failure being judged (`--shared-breakage-prs`, `--shared-breakage-hours`; the `multi_culprit` bar of `mq_incidents.py`, so three independent defects of one test spread over weeks still count): those are flakes or a breakage every entry shared, such as a test that reads the clock, which a `selected` queue clears through `base-recheck` and no selection can be faulted for. Nor is a failure counted when another complete merge-queue run of the same pull request's code (the second parent of its queue commit, so a re-queue with a different base still matches) recorded the test's file as run, with no failure of that file in that run; only a complete queue run counts, because a queue run runs whole test files and only a complete one has reported every shard, so the file's record means the failing test ran: the code passed that test, so the failure came from the base, the queue entry ahead or a flake, not from the change (`passed_on_same_code` in the excluded counts). It reports change-level recall (runs with a real failure where the selection contained at least one failing test file, and where it contained all of them), test-level recall, and the selection size as a share of the recorded runtime, per event and overall, plus the missed runs, newest first, and the missed pull requests, most severe class first and newest first within a class. It replays every recorded run of the window (`--days`, 28; `--max-runs N` keeps only the newest N, for a quick local try) and opens the report with the window's start, the first and last recorded run and the run count per event, so a report that covers less than it names shows it. Each missed failure is classified: `flaky` (it passed on rerun in the same run), `time_bomb` (it also failed on the run's base or on a main-line run within `--shared-breakage-hours`), `real_gap` (none of those, and the run is complete or the failing test's own shard recorded its results), or `unknown` (the failing shard left no `test_runs` row). A full-scope merge-queue run stops at its first failure and cancels its other shards (fail-fast, `--maxfail 1`), and a cancelled shard keeps no report, so most runs with a real defect are never complete; the failing shard itself keeps its report before it cancels the run, which is why a failure is judged by its own shard (TEAG-2826: in the 24 November 2026 replay, 69 of the 78 runs either selector missed had two or more shards cancelled, and no shard ended `failure`). `.github/workflows/selection-recall-weekly.yml` runs both scripts on Mondays (job timeout 300 minutes; the 28-day replay of 2,207 merge-queue runs took 231 minutes before each worker started caching its `git grep` results) and sends one Slack message through the `CI_NIGHTLY_SLACK_WEBHOOK` secret, built by `scripts/ci/recall_slack.py` the way the nightly and cost reports are (secret scan, rebuilt without test names on a hit); the message is red when the selector pull requests use (the `PR_SELECTION` repository variable: `coverage`, otherwise the impacted lane) missed a real failure, and green otherwise; for `coverage` the verdict is the pull-request lane, replayed with `--sample-hot-scopes` the way a PR runs it, and it is `incomplete` (red) unless every run with a real defect was evaluated; the other selector's numbers and misses, and the full coverage selection the merge queue and the gate use, are listed without changing the colour, and the full tables stay in the `selection-recall-reports` artifact. A manual dispatch (`gh workflow run selection-recall-weekly.yml --ref <branch>`) replays the same window with that branch's selector and keeps the reports as the artifact, but sends to Slack only with `-f post_to_slack=true`. The same run also replays `scripts/ci/coverage_select.py` over the same runs (`--coverage-select`: every run with a real defect up to `RECALL_COVERAGE_MAX_DEFECT_RUNS`, 200, newest first, and the report says how many the cap left out, plus 60 green runs spread over the window for size), using the newest successful `coverage-map` artifact of `coverage-map.yml` on `main`, or its rule layer alone when none exists yet, and says which in the message. Both selectors are scored side by side on the runs both could evaluate (the coverage selector needs the run's base and head commits in the checkout; a squashed or deleted commit counts as not evaluated). The gate for switching selectors reads straight from the message: at least 30 red runs with a real defect and 0 misses over 2 to 4 weeks. The selector is applied to the current tree, not to the tree of each historical commit, so a very old change is judged by today's file layout.
- **`scripts/ci/mq_incidents.py` and `scripts/ci/mq_log_history.py`.** Group merge-queue failures into incidents. An entry's `base_sha` is the `head_sha` of the entry ahead of it, so a failure the entry ahead already had is a cascade of that entry; the first entry to fail a test is the culprit and every later entry that inherits the failure is counted under it. The dataset (`mq-incidents.json` and `.csv`) holds, per incident, the culprit run and PR, the failing tests and files, the cascade size a flaky verdict with its reasons and two more marks: `mass` (the culprit broke at least `--mass-files`, default 50, test files at once, so any test would have caught it) and `requeue_of` (the same PR failing the same test again after it was re-queued is the same defect, not a new incident). The flaky reasons are: `rerun_green` (a later attempt of the run passed the failing job without the test), `passed_elsewhere` (another run of the same head commit passed that job without the test) or `multi_culprit` (the test is a new failure under at least `--multi-culprits`, default 3, different PRs that did not change its file). `--replay` adds whether the PR-lane selectors (impacted, and coverage with `--coverage-map`) would have run a failing test, so an incident none of them catch is marked `full_suite_only`. `--from-dir` reads CSV exports instead of Keboola; `--history-dir` adds exports built by `mq_log_history.py` from the job logs of `ci.yml` merge-queue runs (read through the `gh` CLI), for the days before the tables existed; runs Keboola already has win.

To read the weekly message: a falling change-level recall means the selector missed a real failure, and the listed run ids say which; a high all-failures gap with a good change-level number means partial misses; a median size near 100% means the selector falls back to the full suite too often. Run the scripts by hand with `--from-dir <dir>` over `<table>.csv` exports to try a change without Keboola.
