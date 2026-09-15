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

```bash
git fetch origin main
git merge-base --is-ancestor <suspected-fix-sha> origin/main && echo "already on main"
grep -rn "<the function the fix touched>" app/ src/
```

Then, for anything UI-shaped, run it: `.claude/skills/local-chat-ui/SKILL.md`
brings the server up without real auth or LLM credentials. A live run finds
what a code read misses, in both directions — it catches fixes you would have
missed, and it catches "fixed" code that does not actually work.

**If it does not reproduce**: find the commit, comment on the report with the
evidence — PR, SHA, how you checked — and close it. *That is a complete
outcome, not a failure to deliver.* The repo's issue-economy rule wants exactly
this. Do not invent a fix for a problem that is already gone.

**If it does reproduce**: file it, and say in the body what you verified, so
the next person does not redo it.

Never open a second issue for a problem that already has one. Add the client
label to the existing issue instead.

---

## Step 4 — Sort by who can close it

The lane is not a category, it is an answer to "who finishes this". Get it
wrong and the item sits with someone who cannot act on it.

| Lane | What it is | Who closes it | Tracker |
|---|---|---|---|
| **Fix** | code change in this repo | engineering | GitHub **and** Linear if a client waits |
| **Config** | instance setting, grant, connection, env | whoever has instance access | Linear only |
| **Content** | semantic layer, ontology, context, templates | an owner on the **client's** side | Linear only |
| **Deploy** | getting merged work onto one instance | whoever ships | Linear only |
| **Decide** | an open question, not a task | a named decider, with a date | Linear only |
| **Enablement** | it works; they did not know how | whoever writes it down | Linear only |

Roughly half of any batch is not code. Filing a GitHub issue for a config
change is noise, and it puts the item where the person who can fix it will
never look.

**Decide is not a task.** An item whose real content is "we have not chosen
yet" gets a decider and a date, never an assignee who will "look into it".

---

## Step 5 — File it so it survives being read later

**GitHub issue** — the engineering problem. Repro, what you verified and how,
the failing path with file and line, and what you deliberately left out.

- This repo is source-available: **no customer names, no user names, no
  customer URLs, no internal hostnames** — not in the title, body, tests,
  commits or PR. Describe the reporter as "a user on a pilot deployment".
  Attribution stays in the internal channel.
- Label it with the feedback batch (`feedback-<mon><yy>`), following the
  existing `feedback-jun26` / `feedback-jul24` convention.

**Linear issue** — the commitment to a client. Who asked, which lane, priority,
and whether it was **delivered**.

- `Client: <name>` — one per client that hit it. Several allowed; that is what
  keeps one problem as one issue.
- `Lane: <kind>` — single-select.
- Write GitHub references as **full links**, never a bare `#1234`. Linear
  resolves a bare number against the wrong repository and does it silently.

One link, one direction: Linear points at GitHub. Never a two-way sync.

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
- items that no longer reproduce are **closed with evidence**, not filed;
- every open item has a lane, and the lane names someone who can actually
  close it;
- nothing that merged is described as delivered.

## Red flags in your own output

| You are about to… | Stop, because |
|---|---|
| file 10 issues from one channel sweep | you have not checked `main` yet |
| write "seems to still be broken" | run it, then write what you saw |
| file a GitHub issue for a grant or a setting | it will sit where nobody can fix it |
| open a second issue for a known problem | add a client label to the first |
| report a count you did not recount | the count drifts upward every time |
| call something delivered because it merged | those are different things — that is the whole point |
