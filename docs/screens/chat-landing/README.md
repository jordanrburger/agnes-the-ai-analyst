# Chat landing — the state matrix, rendered

Review evidence for the chat landing redesign (PR #2389). Every image below is
a capture of the real page on a seeded local instance, one per cell of the
state matrix. Each was taken by a harness that reads the page's own
`data-landing-state` / `data-landing-role` and the selected agent's `state`,
and refuses to save a capture that disagrees with the cell it claims to be —
so no cell here was inferred from the code that produced it.

The images are embedded, so opening this folder on GitHub scrolls the whole set
in one page. (Relative image paths render inline even though the repo is
private; an absolute URL would not — GitHub's image proxy cannot reach a
private blob, which is why the PR body links here instead of showing them.)

The three audiences are the three the page resolves (`_chat_landing_role`):
**admin** (instance admin), **owner** (a non-admin who owns agents), **user**
(owns none). Numbered files are matrix cells; `x`-numbered ones are the
per-agent states and the behaviours (the switcher open, a click that failed, a
narrow viewport, the scale case).

---

## Admin

### Empty instance — setup
![Admin on an empty instance: the heading names the job, one filled button](admin-1-empty-instance.jpg)

### Sources connected, no agents shared yet
![Admin with data but no agents](admin-2-no-agents.jpg)

### Agents available, first session
![Admin's first session with an agent selected](admin-3-first-session.jpg)

### Returning, with history
![Admin returning: no onboarding, suggestions and recent work](admin-4-returning.jpg)

### A source is failing
![Admin sees which source cannot be read, and the route to check it](admin-5a-degraded-source.jpg)

### Data present, no suggestions authored
![Admin on readable data nobody has written a question against](admin-6-unauthored.jpg)

### No authored question anywhere — derived from the metric definitions
The state nearly every real instance is in, because until this branch nothing
in the product could write an authored question. The row is built from the
canonical metric definitions: a trend where the definition declares a grain and
a time column, the current value where it declares neither. Captured on a
second instance whose packages have had `example_questions` cleared, so this is
the fallback rendering rather than a seeded special case. It renders the
first-visit copy (that instance's journey has nobody asking anything yet),
which is also the moment these questions matter most — the first screen of a
new deployment, before any admin has written one.

![The four suggestions derived from metric definitions](admin-7-derived-from-metrics.jpg)

### The same, at 420px
![The derived suggestions at 420px](admin-7b-derived-narrow-420.jpg)

### The agent can't inherit what its owner holds
An admin-built agent scoped to a package no group of theirs is granted. The
reader can open that data in the Library; their agent cannot read it, because
an agent's authority is its owner's group grants intersected with their stack,
with no admin short-circuit. The questions are withheld either way — the turn
would refuse them — and the line says it as the asymmetry rather than as a
revocation, which is what it said until review caught it.

![This agent can't reach Scale Bucket 25, though you can](admin-x10-not-inherited.jpg)

### Agent pointed at an empty package
![The agent's data exists but has nothing in it](admin-x1-scope-empty.jpg)

### Agent's data no longer exists
![The packages the agent was given are gone](admin-x2-scope-gone.jpg)

### Agent declares no scope
![An agent that reaches whatever its owner reaches](admin-x3-unscoped.jpg)

### The agent switcher, open
![The switcher marks the agents that cannot answer from data right now](admin-x4-switcher-open.jpg)

### A ready agent
![Named reach, named skills, four validated suggestions](admin-x5-agent-ready.jpg)

### 420px
![The landing at 420px](admin-x6-narrow-420.jpg)

### A clicked suggestion that could not start
![The inline failure with its retry, under the row that was clicked](admin-x7-click-failure.jpg)

### Scale — 25 packages, 15 skills
![The reach line names four and counts the rest](admin-x8-scale-25-buckets.jpg)

### Scale at 420px
![The same agent at 420px](admin-x9-scale-25-narrow.jpg)

---

## Owner (a non-admin who owns agents)

### Empty instance
![An agent owner on an empty instance — no setup actions they cannot take](owner-1-empty-instance.jpg)

### First session
![An owner's first session](owner-3-first-session.jpg)

### Returning
![An owner returning](owner-4-returning.jpg)

### Their access was revoked
![The owner no longer has access to the data their agent uses](owner-5b-access-revoked.jpg)

### A source is failing
![An owner is told the data is unavailable and who can fix it](owner-5c-degraded-source.jpg)

### Data present, no suggestions authored
![An owner on readable data with no authored questions](owner-6-unauthored.jpg)

### A ready agent
![An owner's ready agent](owner-x1-agent-ready.jpg)

---

## User (owns no agents)

### Empty instance
![A user on an empty instance — nothing shared with you yet](user-1-empty-instance.jpg)

### Nothing shared with them
![Sources exist; none of them are this reader's](user-2-no-agents.jpg)

### First session
![A user's first session](user-3-first-session.jpg)

### Returning
![A user returning](user-4-returning.jpg)

### 420px
![A user's landing at 420px](user-x1-narrow-420.jpg)

---

30 captures, 2.1 MB. Every one except the two scale captures
(`admin-x8` / `admin-x9`, whose content this branch did not change) was re-shot
against the current head. These are review artefacts, not documentation — delete the
directory after the PR merges if you would rather not carry them
(`git rm -r docs/screens/chat-landing`).
