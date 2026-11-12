---
name: stale-pr-sweep
description: Sweep the repo's open PRs for ones stuck more than a day, diagnose why each is stuck, ping the author with the one action that unblocks it, and hand back the list only a human can clear. Use when asked to review stale/old PRs, chase idle PRs, or find out why nothing is merging.
allowed-tools: Bash, Read, Write
---

# stale-pr-sweep

A PR in this repo moves on its own once it is ready: Devin reviews it, a clean
verdict auto-approves an org member's PR, armed auto-merge queues it. A PR that
has not moved in a day has fallen out of that chain at a known point. The sweep
finds the point, names it to the author, and hands back only what a person must
click.

The diagnosis is not done here. `scripts/dev/stale_pr_sweep.py` runs the same
classifier an agent runs on its own PR (`scripts/dev/pr_next_step.py`, skill
`pr-next-step`) on every stale PR, so there is one rule table for the whole
chain. To change how a state is diagnosed or what the next step is, change the
classifier; the sweep follows.

## 1. Run it

```bash
python3 scripts/dev/stale_pr_sweep.py              # report only, posts nothing
python3 scripts/dev/stale_pr_sweep.py --json       # {"bridge_stalled": ..., "rows": [...]}
python3 scripts/dev/stale_pr_sweep.py --hours 48   # another staleness limit
```

What it does:

- lists every open PR (`gh pr list --limit 1000`; it refuses to go on when the
  list is as long as the limit, because that list is truncated);
- picks the PRs not updated for `--hours` (24), plus every open PR labelled
  `release-cut`, however fresh;
- classifies each with `pr_next_step`. A PR whose signals cannot be read (a
  fork branch, more than 100 threads or checks) is listed as unknown, never
  guessed;
- routes each one:

| Route | When | What happens |
|---|---|---|
| person | the author is a bot; the classifier's rule for the state says the author cannot clear it (`author_can_clear=False` in `RULES` of `pr_next_step.py`: an approval only a person or another workflow gives, anything about a release cut, a Devin error, a stalled bridge, an unrecognised state); or a wait is past its deadline and escalates (stuck CI, stuck queue, no approval) | listed for you to hand back |
| author | any other ACT or ESCALATE | a comment to the author, with `--post` |
| moving | WAIT inside its deadline (in the queue, stacked on a parent, CI running), or a draft stacked on another PR | listed, nothing posted |
| unknown | the signals could not be read | listed; look at the PR by hand |

## 2. Read the report, then post

The report leads with an open release cut, then a stalled approval bridge (one
line for all PRs, because it blocks every approval), then the person, author,
unknown and moving lists. Read the author list before posting: it is what the
authors will see.

```bash
python3 scripts/dev/stale_pr_sweep.py --post
```

`--post` comments once on each PR in the author list. The comment opens with
`**Stale-PR sweep**` and @-mentions the author. It quotes the classifier's
verdict and step, which are written for whoever works on the PR, the author or
their agent. A draft gets plain words instead: mark it ready if it should ship,
say in the body why it stays a draft, or close it. Every comment ends with a
hidden marker of the state and the head commit. A PR that already carries the
same marker is skipped, so an unchanged PR is not told the same thing every
day; a new push or a new state gets a new comment. A bot's PR is never
commented on.

## 3. Hand back

Give the person who asked for the sweep the person list, with each PR's title
and the step. Those are what only a person can clear: an approval the bridge
never gives (a bot's or an outside collaborator's PR, a security verdict), a
release cut to queue, a stalled bridge. Add the unknown list as unknown.

Three things to read into the person list:

- **A release cut freezes releases.** `daily-cut.yml` skips while any open PR
  carries the `release-cut` label; only its own bot-authored cuts older than
  three days are closed and re-cut (#2330). A cut is queued with
  `gh pr merge <N> --merge --match-head-commit <approved sha>`, once its required checks are green by a person (a
  back-merge also by the release orchestrator), never by armed auto-merge.
- **An outside collaborator** is read from `authorAssociation`
  (`COLLABORATOR`), while the bridge reads the repository's outside
  collaborators. They agree on the open PRs; where they would not (a member
  whose membership is private), the PR goes to a person, never to a wrong
  comment.
- **A dependabot PR red on `lock-check`** bumps a pin and leaves `uv.lock`
  stale. It can never go green as it is: close it, or regenerate the lock on
  its branch.
