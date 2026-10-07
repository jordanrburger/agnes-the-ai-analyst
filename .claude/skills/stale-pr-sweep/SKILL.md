---
name: stale-pr-sweep
description: Sweep the repo's open PRs for ones stuck more than a day, diagnose why each is stuck, ping the author with the one action that unblocks it, and hand back the list only a human can clear. Use when asked to review stale/old PRs, chase idle PRs, or find out why nothing is merging.
allowed-tools: Bash, Read, Write
---

# stale-pr-sweep

A PR in this repo moves on its own once it is ready: Devin reviews it, a clean
verdict auto-approves an org member's PR, armed auto-merge queues it. A PR that
has not moved in a day has fallen out of that chain at a known point. The sweep
finds the point, names it to the author, and escalates only what a human must
click.

## 1. Collect

```bash
gh pr list --state open --limit 1000 \
  --json number,title,author,isDraft,body,labels,createdAt,updatedAt,mergeable,mergeStateStatus,reviewDecision,autoMergeRequest \
  --jq 'sort_by(.updatedAt)[]'
```

The limit must exceed the open-PR count or the sweep silently misses the
oldest. Prove it at the same limit — a bare `gh pr list --json number --jq
length` caps at 30 and can never vouch for a larger fetch:

```bash
gh pr list --state open --limit 1000 --json number --jq length
```

A result equal to the limit means the list was truncated; raise both.
`body` and `labels` are not optional: step 3 reads the body to tell an
explained draft from an abandoned one, and `daily-cut.yml` keys on the
`release-cut` label, never on the title.

Stale = `updatedAt` older than 24 h. For each stale PR also pull:

- review threads, resolved and unresolved — GraphQL `reviewThreads { isResolved
  isOutdated resolvedBy{login} comments(first:1){nodes{author{login}}} }`. The
  bridge counts **every** Devin thread that is unresolved or was resolved by the
  PR's own author (or by nobody it can name), outdated or not, so `isOutdated`
  is context for the author, never an exemption;
- Devin's latest verdict — `gh api repos/{repo}/pulls/N/reviews`, filtered to
  `devin-ai-integration[bot]`, dropping bodies that say "This report is out of
  date";
- the head SHA, and the failing check **names** via `gh pr checks N` —
  `mergeStateStatus` says a PR is blocked but never which check is red. Treat
  `FAILURE`, `ERROR` and `CANCELLED` as red; `PENDING` means CI never finished,
  which is a different message to the author; `SKIPPED` and `NEUTRAL` are not
  red.

## 2. Read the bridge's own verdict

Do not re-derive why a PR was not approved. `.github/workflows/devin-clean-approves.yml`
logs one line per PR every 10 minutes:

```bash
gh run list --workflow=devin-clean-approves.yml --event schedule --limit 1 \
  --json databaseId,createdAt,status,conclusion --jq '.[0]'
```

Check that run before trusting it, on three axes:

- **`--event schedule`.** The workflow takes an optional `pr` input on manual
  dispatch, so the newest run overall can cover a single PR; only a scheduled
  run walks every open PR.
- **`conclusion == "success"` and `status == "completed"`.** Ask for the newest
  scheduled run and then test its conclusion — do **not** filter with
  `--status success`, which silently hands back an older passing run and hides
  the failure.
- **Age.** The schedule is every 10 minutes, so a newest scheduled run older
  than about half an hour means the bridge is stalled, not quiet.

If the run is missing, red or stale, the bridge's view is **unknown for every
PR**: report that the bridge itself is down, and skip verdict-based
classification rather than commenting from an obsolete snapshot. A stalled
bridge is its own answer to "why is nothing merging".

Then read the log:

```bash
gh run view <databaseId> --log | grep -E '#[0-9]+:'
```

If a stale PR has no line in a log that passed all three checks, its state is
**unknown** — say so and look at the PR directly. Never infer a verdict from
the log's silence.

That log is the authority on `draft; skip`, `author X is a Bot`, `author X is an
outside collaborator`, `found N potential issues`, and `head moved on`.

## 3. Classify and act

| State | Diagnosis | Action |
|---|---|---|
| Draft, no reason in the body | No Devin review, so no verdict, no approval, no queue | Comment: `gh pr ready N`, close it, or state why it is draft and who unblocks it |
| Draft, reason stated (safety net, CI vehicle, stacked on another PR) | Legitimate | Comment asking only whether it is still needed |
| Ready, Devin verdict lists issues, threads open | Findings unaddressed. An outdated thread still counts — the bridge does not check `isOutdated` | Comment: address them and resolve every thread, outdated ones included |
| Ready, a Devin thread was resolved by the PR's own author | The bridge counts only threads Devin or someone other than the author resolved (#3619) | Comment: ask a teammate to read the rebuttal, then unresolve the thread and resolve it again under their own account |
| Ready, threads all resolved, head **is** the commit Devin reviewed | Bridge needs the head to move past the reviewed commit | Comment: push anything (a rebase will do) |
| Ready, clean, approved, no auto-merge | Nobody armed the queue | Comment: `gh pr merge N --merge --auto` |
| Ready, clean, author is a bot or an outside collaborator | Bridge skips both by design | **Escalate.** Only a human approval clears it |
| Ready but red or conflicting | CI or rebase | Comment naming the failing check or the conflict |

Post one comment per PR with `gh pr comment N -F <file>`, in English, opening
with `**Stale-PR sweep**` and @-mentioning the author. Say what is blocking and
the single next action. Never comment on a bot's PR — nobody reads it.

## 4. Hand back

Report a table of what only the human can do: bot-authored and outside-collaborator
PRs needing a manual approval, superseded bot PRs to close, and dependabot PRs
that can never go green (a pin bump that leaves `uv.lock` stale fails `lock-check`
forever). Add any PR the bridge log never mentioned, as unknown rather than guessed.

Lead with anything blocking releases. `daily-cut.yml` skips while **any open PR
carries the `release-cut` label** — the label, not a `release:` title; only its
own bot-authored cuts on a `release-cut/v*` branch older than three days are
closed and re-cut — so an unapproved cut freezes every release behind it until
the next run closes and re-cuts it after three days (#2330). Check it directly:

```bash
gh pr list --label release-cut --state open --json number,title,updatedAt
```
