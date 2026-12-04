---
title: Skill review findings
summary: What each advisory finding on a skill means, why it matters and how to fix it.
section: Building with {{ brand }}
order: 21
---

## What the findings are

{{ brand }} reviews every skill for craft, not only for safety: whether its
description says when to use it, whether it does one job, whether its body
is lean, and whether a similar skill already exists. Each problem it finds is
a **finding** with a rule ID (`SL002`, `SL010`, `SL011`, `SL012`, or a
`QC-…` quality check) and a severity, `info` or `warn`.

Findings are advisory. They never block publishing and never change who can
see a skill; fixing them makes the skill easier to find and easier for an
agent to pick correctly.

You see them:

- in the Builder, when it checks a draft before you save;
- on your skill's edit page, as the findings of its latest review, each with
  a **Guideline** link to its section on this page;
- as an admin, for every skill on [Store lint](/admin/store/lint), where you
  can dismiss a finding or audit all skills again.

The habits that avoid most findings are in
[Writing a good skill](/documentation/skills-and-plugins#writing-a-good-skill).

## Rule catalogue

### SL002 — bloat

**Fires when** the skill body is longer than the limit, 8,000 characters
unless your admin has changed it.

**Why it matters:** a body that long is hard to read and usually means the
skill is doing too much, explains too much, or carries reference material
that belongs in separate files.

**How to fix it:**

1. Check that the skill has one clear purpose. If the body describes several
   independent workflows, split it into separate skills.
2. Move procedural detail into reference files beside `SKILL.md` and upload
   the folder as a `.zip`. The body should motivate and point, not repeat the
   whole walkthrough.
3. Keep one or two representative examples; move edge cases to the reference
   files.

### SL010 — craft review

**Fires when** an AI review of the skill finds it wanting on at least one of
three points:

- **Trigger clarity** — the description does not say *when* to use the skill.
  The finding includes a suggested one-sentence rewrite.
- **Single purpose** — the skill bundles several unrelated jobs.
- **Confirmed duplicate** — an existing skill does substantially the same
  thing, not just with similar words.

**How to fix it:**

1. **Trigger clarity:** use the suggested rewrite, or write your own sentence
   that names the situation in which the skill applies.
2. **Single purpose:** split the skill along its separate jobs, or narrow the
   description to the one it is really for.
3. **Confirmed duplicate:** improve the existing skill instead of publishing
   a near-copy, or sharpen your description so the difference is obvious.

When the AI review is not available on your instance, SL011 and SL012 run in
its place.

### SL011 — trigger phrase

**Fires when** the AI review is not available and the description contains no
trigger phrasing such as "use when", "use this when", "triggers on",
"activates when" or "invoke when".

**Why it matters:** an agent decides whether to load a skill by reading its
description. "Helpers for the billing pipeline" gives it nothing to match;
"Use when reconciling invoices against the ledger" does.

**How to fix it:** lead the description with the situation that should make
an agent reach for the skill, and be concrete about it. Adding a bare "Use
when needed" silences the check but helps nobody.

### SL012 — duplicate candidates

**Fires when** the AI review is not available and a text search over the
published skills (name, description and body) finds skills close to yours.
They are candidates to look at, not confirmed duplicates.

**How to fix it:**

1. Open the listed skills in [Plugins](/plugins). If one already covers your
   need, improve it instead of publishing a near-copy.
2. If yours is genuinely different, say what sets it apart in its
   description, for example "Like X, but for Y".
3. If the existing skill is maintained by a team, talk to its author.

## Quality checks

`QC-…` findings come from basic checks on the skill's files:

| Finding | What it means |
|---|---|
| `QC-DESCRIPTION_TOO_SHORT` | The description has fewer than 20 characters. |
| `QC-MISSING_PRIMARY_DOC` | The skill has no Markdown file at all (`SKILL.md`, `agent.md`, `README.md` or any other `.md`). |
| `QC-DOC_TOO_SHORT` | The main file's body has fewer than 200 characters. |
| `QC-LOREM_IPSUM` | A file still contains "lorem ipsum" placeholder text. |
| `QC-INSERT_PLACEHOLDER` | A file contains a placeholder such as `<INSERT_NAME_HERE>`. |
| `QC-TODO_FLOOR` | A file has a line that holds only a `TODO` marker. |

Fix the file the finding names and save again.

## For admins: tuning the review

The thresholds live in the `guardrails` block of the instance configuration:

- `lint_max_body_chars` (default 8000) — the body length above which SL002
  warns.
- `lint_duplicate_top_n` (default 5) — how many similar skills the duplicate
  search returns, for SL010 to confirm or SL012 to list.
- `lint_audit_min_interval_hours` (default 144) — the minimum gap between two
  full audits of all skills, unless the audit is forced.
