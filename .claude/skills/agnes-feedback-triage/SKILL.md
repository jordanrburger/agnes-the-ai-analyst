---
name: agnes-feedback-triage
description: Turn raw user feedback — a Slack channel, a support thread, a pile of reports — into tracked work without filing duplicates or re-fixing what is already fixed. Use when sweeping a client or pilot channel, when handed a batch of reports, or before filing any issue from a user report.
allowed-tools: Bash, Read, Grep, Glob
---

# agnes-feedback-triage

Feedback arrives as prose in a channel. It has to become work that someone can
finish, without filing the same thing twice and without spending a day fixing
what was fixed last week.

## Why this exists

On 15 Sep 2026, a sweep of two channels produced 15 distinct reported problems.
Ten GitHub issues were filed from them.

**Eleven of the fifteen were already fixed on `main` and had simply never
shipped.** The instance was pinned to a branch cut on 8 Sep; 95 PRs merged
after that. Five of the ten new issues were closed the same day, on evidence,
without a line of new code. Four agent runs were spent confirming that fixes
which already existed did in fact exist.

The triage was done against the channel instead of against the code. Everything
below exists to stop that happening again.

---

## Step 1 — Establish what the reporter was actually running

Do this once, before reading a single report. It reframes everything after it.

```bash
# What the instance runs. Ask the instance, do not assume.
curl -s https://<instance>/api/version

# What has merged since that build was cut
gh pr list --repo keboola/agnes-the-ai-analyst --state merged \
   --search "merged:>=<build date>" --limit 200 --json number,title,mergedAt
```

A report from a pinned instance is a report about an **old build**. The date
that build was cut is part of the evidence, as much as the screenshot is.

If that list is long, expect most of the batch to be already fixed. Plan for
closing issues, not opening them.

---

## Step 2 — Deduplicate before classifying

Six people describing one thing is one item, not six. Six people describing
*what looks like* one thing is often several — the loudest complaint in the
15 Sep sweep was "file upload is broken", which was five distinct defects
wearing one coat.

Read for the mechanism, not the words. Two reports are the same item when the
same change would fix both.

Count how many people hit each one and keep the count — it is the only
prioritisation signal in the batch that is not someone's opinion.

---

## Step 3 — Verify against `main`. This is the rule that matters

**Before filing anything, establish whether it still reproduces on current
`main`.**

Verify in a tree that IS `main`, not in whatever branch you happen to have
checked out — `git fetch` alone updates `origin/main` and leaves your working
tree where it was, so a grep or a local run there tests your branch, and a
report can be closed against a fix that is not on `main` at all.

```bash
set -e                                                    # a failed step must stop you, not be walked past
git fetch origin main
TRIAGE_MAIN=$(mktemp -d)                                  # a fresh path every run — a leftover tree from an
git worktree add --detach "$TRIAGE_MAIN" origin/main      # interrupted batch would be an OLD main, silently
cd "$TRIAGE_MAIN"
git rev-parse --short HEAD                                # goes into the evidence: "checked against main @ <sha>"
git merge-base --is-ancestor <suspected-fix-sha> HEAD && echo "already on main"
grep -rn "<the function the fix touched>" app/ src/
# when the batch is done, from outside the tree: git worktree remove "$TRIAGE_MAIN"
```

The path is minted per run on purpose. A fixed path such as `/tmp/triage-main`
survives an interrupted batch, `git worktree add` then refuses it, and the
`cd` that follows walks into the stale tree — detached at whatever `main`
was last time — and records that SHA as if it were current. If you must reuse
a path, `git worktree remove` it first and treat a failed `add` as a stop.

Then, for anything UI-shaped, run it from that worktree:
`.claude/skills/verify-agnes-app/SKILL.md` brings a disposable server up
without real auth or LLM credentials, and its `features/` map says how to
drive each feature. A live run finds what a code read misses, in both
directions — it catches fixes you would have missed, and it catches "fixed"
code that does not actually work.

Know what that harness can and cannot show you. It signs every request in as
one admin user and has no working turn engine (the stub engine speaks the SSE
contract, it does not answer questions). So it verifies **page rendering and
request handling as an admin** — nothing else:

| The report is about… | Verify it with… |
|---|---|
| a page, a form, a 4xx/5xx, a rendering defect | the local harness |
| what a non-admin sees or is refused | view-as at `/admin/access?user=<id>`, or a second user with that role, on a real instance |
| an answer's content, a tool call, a model's behavior | an instance with real LLM credentials — the stub cannot reproduce it |
| Slack, Telegram, CLI, MCP, a scheduled job | that surface's own test harness or a real instance; the web harness never exercises them |

Write down which path you used. "Verified locally" without the path is the
kind of evidence that closed reports wrongly on 15 Sep.

**If it does not reproduce on `main`**: find the commit, comment on the report
with the evidence — PR, SHA, how you checked — and do **not** open a GitHub
issue. *That is a complete outcome, not a failure to deliver.* The repo's
issue-economy rule wants exactly this. Do not invent a fix for a problem that
is already gone. What the report still needs is a **Linear** record in the
`Deploy` lane (the fix exists, the client does not have it yet) — see Step 5
— because Step 6 is still owed: the fix has to reach the reporter, and they
have to be told.

**If it does reproduce**: file the GitHub issue, and say in the body what you
verified, so the next person does not redo it.

Never open a second issue for a problem that already has one. Add the client
and the batch label to the existing issue instead (Step 5).

---

## Step 4 — Sort by who can close it

The lane is not a category, it is an answer to "who finishes this". Get it
wrong and the item sits with someone who cannot act on it.

| Lane | What it is | Who closes it |
|---|---|---|
| **Fix** | code change in this repo | engineering, or a delegated agent — spawns a GitHub issue |
| **Config** | instance setting, grant, connection, env | whoever has instance access |
| **Content** | semantic layer, ontology, context, templates | an owner on the **client's** side |
| **Deploy** | getting merged work onto one instance | whoever ships |
| **Decide** | an open question, not a task | a named decider, with a date |
| **Enablement** | it works; they did not know how | whoever writes it down |

Roughly half of any batch is not code. The lane is what routes it to someone
who can actually act; get it wrong and the item sits with someone who cannot.

**Decide is not a task.** An item whose real content is "we have not chosen
yet" gets a decider and a date, never an assignee who will "look into it".
In Linear it is set to the `Needs decision` state, which is where every issue
waiting on a decision sits; `Needs human` and `In Review` are not used for it.

---

## Step 5 — File it so it survives being read later

**Everything a client says lands in Linear. Nothing else does.**

1. **A client reports something → a Linear issue.** Always, whatever it turns
   out to be — a defect, a setting, a definition, a misunderstanding. This
   does **not** contradict Step 3: the Linear issue is the client-side record,
   and it is what carries the loop-closing in Step 6. A report that no longer
   reproduces on `main` still gets one — in the `Deploy` lane (fixed, not yet
   shipped to them), or `Enablement` (it always worked) — it just never gets a
   GitHub issue.
2. **If it needs code — it still reproduces on `main` — spawn a GitHub issue
   from it and link the two.** The Linear ID goes in the GitHub issue, the
   GitHub link goes in the Linear issue. That is where the work happens — the
   branch, the PR, the agent. Nothing already fixed on `main` gets a GitHub
   issue; that is the ticket Step 3 exists to prevent.
3. **Engineering work nobody outside asked for never enters Linear.** An
   internal bug, a refactor, cleanup you found in passing: GitHub only.

The two are not duplicates, because they **close at different times**:

| | Closes when |
|---|---|
| **GitHub issue** | the PR merges — the code is right |
| **Linear issue** | it reaches that client, and the reporter has been told |

A single tracker cannot hold both states. That is the entire reason there are
two, and collapsing them is how eleven fixes came to exist on 15 Sep without
one of them reaching the person who asked.

Write the Linear issue with:

- `Client: <name>` — one per client that hit it. Several allowed; that is what
  keeps one problem as one issue.
- `Lane: <kind>` — single-select, per the table above.
- the **batch label** — one label per sweep, named for the channel and the
  month (`feedback-sep26`, following the existing `feedback-jun26`), on every
  issue the sweep produced or touched. It is how the batch is found again as
  a whole: "what came out of the September sweep, and how much of it reached
  them" is a filter on that label, not a memory. An existing issue you
  attached a new client to gets the new batch's label as well. The GitHub
  issues the sweep spawns carry the same label. On GitHub a new batch label is
  added to `.github/backlog/labels.yml` in a PR and created with
  `scripts/backlog/sync_labels.py`, never by hand: its name is
  `feedback-<mon><yy>` and its description has the fixed shape
  `<Client|Pilot|User|Internal> feedback round-up, <Month> <YYYY>`, which the
  `feedback-` prefix entry there enforces. Everyone with access to the
  repository sees that description, so it names no person, client or
  instance; who reported what lives in the Linear issue.
- The repro, what you verified and how, and the failing path with file and
  line. Say what you deliberately left out.
- GitHub references as **full links**, never a bare `#1234`. Linear resolves a
  bare number against the wrong repository and does it silently.

**Vendor-neutrality still binds everything that reaches the repo.** The branch
name, commits, code comments, tests and PR body carry **no customer names, no
user names, no customer URLs, no internal hostnames** — the repo is
source-available. Attribution lives in the Linear issue and the internal
channel, not in the diff.

**The PR must carry the Linear issue ID, or it never links back** — the issue
sits in In Progress forever while the work is merged. Two ways, either is
enough:

- the branch name carries it (Linear generates one on every issue), or
- the **PR title or body** carries it — `TEAG-123`, or `Fixes TEAG-123`.

Prefer the PR body. The repo's branches follow their own conventions
(`claude/…`, `zs/…`, `feat/…`), and the identifier drops into the same slot
that used to hold `Closes #123`. Checked on 15 Sep: of the 50 most recent pull
requests on this repo, **zero** were linked to an issue, and not one branch
name carried an identifier. The integration was connected the whole time; it
simply had nothing to match on.

---

## Step 6 — Close the loop, or none of this mattered

A fix is not done when it merges. It is done when it reaches the person who
reported it **and they have been told**.

- For `Lane: Fix`, **Done means merged.** Delivered is the `Lane: Deploy`
  issue for that client.
- When a deploy lands, reply to each original report, by name, in the channel
  where it was made.

This is the step that was missing on 15 Sep. Eleven fixes existed; not one
reporter had been told. They kept hitting the bugs, kept reporting them, and
the repeats were read as new signal.

---

## What good looks like

A batch is well triaged when:

- every item names the build it was observed on;
- duplicates are collapsed and carry a count of who hit them;
- items that no longer reproduce are **closed with evidence** (which `main`
  SHA, which path), not filed as GitHub issues — they sit in Linear's `Deploy`
  lane until they ship;
- every issue the sweep produced carries the batch label;
- every `Fix` issue has a linked GitHub issue, and its PR carries the Linear ID;
- nothing a client never mentioned is sitting on the client board;
- every open item has a lane, and the lane names someone who can actually
  close it;
- nothing that merged is described as delivered.

## Red flags in your own output

| You are about to… | Stop, because |
|---|---|
| file 10 issues from one channel sweep | you have not checked `main` yet |
| write "seems to still be broken" | run it, then write what you saw |
| open a PR with no Linear ID in the branch or body | it will never link back — 0 of the last 50 PRs did |
| open a second issue for a known problem | add the client and this batch's label to the first |
| write "verified locally" | name the path — the local harness is one admin with no turn engine |
| put an internal bug on the client board | nobody outside asked for it — GitHub only |
| report a count you did not recount | the count drifts upward every time |
| call something delivered because it merged | those are different things — that is the whole point |
