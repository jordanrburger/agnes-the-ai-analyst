# Brain Artifacts: Final artifacts the Brain knows about

Date: 2026-12-03. Status: design, waiting for approval.

## Part 1: for people

### Why

People mark artifacts Final for very different reasons. Some Final artifacts
matter to the whole company (how Agnes is priced), others are a small incident
write-up. Today Final does nothing for the Brain, so sessions never learn that
the pricing document exists, and people never learn that Final can mean
"this is what the company should use".

We want marking Final to be a small, deliberate act: the owner confirms that
the artifact goes into the Brain, sees what sessions will be told about it,
and sees who it will reach. That teaches people that Final does work on top.

### What changes for people

When an owner marks an artifact Final, a small window asks whether it goes
into the Brain:

```
Mark "Agnes Pricing" as Final
  [x] Add to the Brain
      What the Brain shows about it:
      [ How Agnes is priced: tiers, seats, overage and discounts.     ]
      Reaches: everyone signed in
                                        [Cancel]  [Mark as Final]

  after confirming:  "Added to the Brain · Sales"
```

- Unticking the box gives a plain Final, as today. Small incidents stay out.
- The description is the artifact's summary. Editing it here changes what
  search and the Brain page show.
- The Brain picks the domain. The owner does not choose it.
- An artifact in the Brain shows a small "Brain Artifact" mark.
- Every place in the web app that can mark Final (the viewer, the list, the
  settings, the bulk bar) opens the same window. The command line and agents
  have no window: Final adds to the Brain unless told not to, and the
  command says what it did and how to undo it.

What the Brain does with it:

```
 Owner marks Final ──► Brain Artifact ──► Brain picks the domain
        + confirms                         │
                                           ├─► listed on that domain's Brain page
                                           └─► found first by artifact search,
                                               with its description
```

- **No facts are pulled out.** The artifact stays the source. A session
  finds it by search, sees its title and description, and opens it when a
  question needs it.
- **Nothing is pushed into sessions yet.** About 300 artifacts are already
  Final, and a short pushed list would cost on every session while covering
  only a few of them. Sessions get one standing line telling them Brain
  Artifacts exist and how to search them. How to push the right ones to the
  right person is a later piece of work.
- **Reach.** Search only returns artifacts the person can read.
- **Leaving.** Reopening as Draft or trashing removes it from the Brain. The
  owner, a Domain Owner or an admin can also remove it.

### The ~300 existing Final artifacts

They are added by an admin command run in small batches (for example 20 at a
time), not in one run. Each one gets the same "Brain Artifact" mark, so the
command always knows what is left. Owners can remove theirs afterwards.

### Decided

| Decision | Choice |
|---|---|
| What indexing means | A pointer with a description, no fact extraction |
| Who picks the domain | The Brain |
| Can Final skip the Brain | Yes, the box can be unticked |
| How sessions get it | By search only, nothing pushed for now |
| Existing Final artifacts | Indexed in batches by an admin command |

### Proposed, correct me if wrong

- The owner's confirmation is enough; there is no Brain review step,
  because a Brain Artifact is a pointer, not a stated company fact.
- Only the owner and admins may add an artifact to the Brain. An editor
  who marks Final sees "Ask the owner to add it to the Brain" instead of
  the box.
- The name is **Brain Artifact**. "Brain reference" collides with artifact
  references, and "in the Brain now" is already used elsewhere.
- The window offers "Add to the Brain" only on instances where the Brain
  delivers company memory. Elsewhere Final works as today.
- An artifact whose readers are fewer than the domain's people is still a
  Brain Artifact for its readers, but is not listed on the Brain page, so
  its title does not show to people who cannot open it. The message after
  confirming says so.
- A domain that reaches everyone has no Brain of its own, so its Brain
  Artifacts are listed in the Company Brain. A domain Brain that has no
  pages yet lists them once it has pages; search finds them from the
  start.
- Measuring uses data Agnes already records (counts, artifact opens,
  Brain Score). No new tracking is built for this.

### How we will know it works

Before and after: how many Final artifacts are Brain Artifacts, how often a
session opens a Brain Artifact, and whether the Brain Score questions that
need a Final artifact are answered right more often. The memory budget does
not change.

---

## Part 2: for agents

Read first: `.claude/rules/brain.md`, `docs/artifacts.md#invariants`,
`web/src/patterns/README.md`, `.claude/skills/agnes-conventions/references/command-ux.md`,
`CONTRIBUTING.md#sync-map`.

### Approaches considered

1. **Fact extraction.** Run the artifact through capture → propose → check
   → approve. Rejected by the owner: too much noise, model cost per
   artifact, and incident detail becomes company memory.
2. **One skill per artifact** (SKILL.md per Brain Artifact, like marketplace
   plugins). Rejected: 300 descriptions in every prompt, no shared budget,
   wired only into the web chat sandbox.
3. **A ranked, capped list in the memory bundle** (~20 lines, additive
   budget). Rejected for now by the owner: it costs on every session and 20
   lines cover little of ~300 artifacts. Pushing the right ones to the right
   person is a later design.
4. **Chosen: store and find.** The Brain Artifact state, a search filter and
   boost, a group on the Brain page, and one standing line in the session
   prompt saying Brain Artifacts exist and how to search them.

### State

Alembic revision `0732_artifact_brain` on `artifacts` (Postgres only, A3):

| Column | Type | Meaning |
|---|---|---|
| `brain_state` | text null, check in (`added`, `declined`) | null = never decided |
| `brain_changed_at` | timestamptz null | last add/remove |
| `brain_changed_by` | text null | user id, or `backfill` |
| `brain_domain_id` | text null | domain chosen by the Brain; null = Company |

Partial index on `(brain_state) where brain_state = 'added'`. Add the
columns to `_PUB_COLS_BASE` (`src/repositories/artifacts_pg.py:50`). The
description is not stored: it is the newest non-null `summary` across the
artifact's versions (new versions start with a null summary until the
author or `artifacts-summarize` fills it, `src/artifacts/summaries.py`).

### Server: one choke point

`ArtifactsService._write_settings` (`src/artifacts/service.py:2731`) handles
every Draft↔Final and trash write. Add an optional `brain: bool` and
optional `brain_description: str` to the settings patch:

- Draft→Final with `brain=true`: set `added`, run domain routing, and if
  `brain_description` is given write it as the head version's author
  summary through `set_version_summary`.
- Draft→Final with `brain=false`: set `declined`.
- Draft→Final with `brain` missing: leave `brain_state` null (old clients
  and scripts keep working; the backfill picks these up later).
- Final→Draft and →trashed: if `added`, set null and remove (Reopen asks
  again next time).
- `brain` on an artifact that is not Final: `422 brain_requires_final`.
- Two writes skip the choke point: `restore` (`service.py:3701`, writes
  draft; state was already cleared at trash) and `transfer_import.py:1512`
  (imports keep `brain_state` null). No change needed there.

Add/remove later, without a status change: `PUT /api/artifacts/{id}/brain`
with `{"added": bool, "description"?: str}`. Who may: the owner and admins;
remove also a Domain Owner of `brain_domain_id`. Route policy
`require_resource_access` (manage) plus the Domain Owner check, audit events
`artifact.brain.add` and `artifact.brain.remove` (catalog in
`src/audit_events.py`, posture in `src/audit_posture.py`).

Domain routing: `curator_routing.domain_profiles()` and
`domain_from_wording([title, description], profiles, confident=True)`
(`src/corporate_memory/curator_routing.py:207,239`). No confident match →
null (Company). No model call. Re-route when the description changes.

Availability: the `brain` field and endpoint answer `409
brain_unavailable` unless `artifact_status` and `corporate_memory_v2` are
on. No new switch: the capability rides the switches it depends on.
Listing on Brain pages needs `brain_pages` (which already implies
autopilot); without it, search still finds Brain Artifacts.

The PATCH response and the endpoint return `brain_domain_id`,
`brain_domain_label` and `listed_on_brain_page`, shown after confirming. No
preview endpoint.

### Sessions

Nothing is pushed per artifact; the memory budget and `delivery.py` do not
change. Add one standing line to `config/claude_md_template.txt` next to the
artifact search instruction (`:909`), and its web chat counterpart if the
sandbox prompt is built elsewhere: Brain Artifacts are Final artifacts the
company marked as reference; search them with `artifact_list` and
`in_brain=true` (CLI `agnes artifact list --in-brain "<words>"`) and read one
with `artifact_knowledge`. Search results already carry `head_summary`, which
is the description. Check the template row of the `CONTRIBUTING.md` sync-map.

Not in this change: a per-person pushed list. Ranking inputs it would need
(the person's domains, opens) are noted here for that later design.

### Brain pages

Brain for a Brain Artifact: `audience.domain_brain(brain_domain_id)`; when it
returns None (domain shared with everyone, `audience.py:66`) or the domain is
null, the Company Brain. `_spaces` builds spaces only for audiences with live
pages; a Brain without pages does not list its Brain Artifacts yet (do not
create a space just for them).

`build._spaces` (`src/brain_pages/build.py:613`) appends a "Brain Artifacts"
group to each Brain's members before `curate_space`
(`src/brain_pages/publish.py:155`), or the 5-minute sync removes them. Only
artifacts whose readers include the Brain's whole audience
(`src/brain_pages/audience.py`; per-reader logic in
`src/artifacts/spaces.py:470`) are listed; otherwise D72 would show a locked
title. Respect `MAX_SPACE_MEMBERS`: list the most recently added first.
The confirmation window shows "not listed on the Brain page" when this
applies (the endpoint returns `listed_on_brain_page: bool`).

### Search

`in_brain` filter (not `brain`, which already means Brain Pages,
`artifacts_pg.py:160`): WHERE builder near `artifacts_pg.py:2455`, list
params `app/api/artifacts.py:719`. Boost: a fixed RRF bonus in
`semantic_search.fuse` (`src/artifacts/semantic_search.py:59`) and in the
word `relevance` ordering (`artifacts_pg.py:171`). Surfaces: REST `?in_brain=`,
MCP `artifact_list(in_brain=)` (`foundation_tools.py:18382`), CLI
`agnes artifact list --in-brain` (`cli/commands/artifact.py:1356`).

### Web UI

- Every Draft→Final entry point goes through one shared hook (e.g.
  `useMarkFinal`) that opens the window; none may PATCH `status: final`
  directly. Entry points today: `LifecycleSection`
  (`web/src/features/artifact-viewer/settings/sections.tsx:187`), viewer bar
  (`web/src/features/artifact-viewer/bar.tsx:81`), viewer menu
  (`useArtifactViewer.tsx:2595`), list row menu
  (`web/src/features/artifacts-filters/columns.tsx:889`, `ArtifactsFiltersPage.tsx:1163`),
  `web/src/features/artifact-detail/SettingsPanel.tsx:55`, the bulk bar, and
  the reader status bar on the reader host
  (`app/web/static/artifacts/status-bar.js:431,446`, still served via
  `app/artifacts/pages.py:1384`): plain JS, no React dialog; its Final
  action opens the artifact in the app with the window open
  (e.g. `?mark=final`), instead of PATCHing directly.
- `LifecycleSection` saves on select change; intercept Draft→Final and open a `DialogShell`
  (not `ConfirmAction`, which is for destructive confirms) with the
  checkbox (default on), the description (prefilled with the head summary,
  ≤2000 chars), and reach text from the existing reach summary
  (`app/artifacts/reach_summary.py`). Confirm sends one PATCH with
  `status`, `brain`, `brain_description`.
- Final artifacts show a "Brain Artifact" badge with Remove for those
  allowed.
- Bulk bar "Mark as final" (`web/src/features/artifacts-filters/ArtifactsFiltersPage.tsx:2097`):
  one `DialogShell` for N rows with the checkbox only; each row's PATCH
  carries `brain`. Descriptions are the existing summaries.
- Brain Space shows the new group with no extra page work.
- Hide the checkbox when the server reports `brain_unavailable` (page data).

### CLI and MCP

- `agnes artifact settings --status final` gains `--brain/--no-brain` and
  `--description`. No prompt and no window to confirm: the CLI sends
  `brain=true` unless `--no-brain`, then prints what happened, e.g.
  `Added to the Brain · Sales. Search shows: "<description>". Reaches:
  everyone signed in. Remove: agnes artifact brain remove <id>`. With
  `--no-brain` it prints the command to add it later. An artifact with no
  summary yet is added and the message asks for a `--description`.
- Editors: `_write_settings` with `brain=true` from someone who is not the
  owner or an admin marks Final, leaves `brain_state` null and returns
  `brain_result: "owner_only"`; the CLI and MCP say "Only the owner or an
  admin can add it to the Brain". No error, so an editor's Final still works.
- `agnes artifact brain add|remove <id> [--description]` for later changes.
- MCP `artifact_settings` gains `brain` (default true when setting Final)
  and `brain_description`; the result carries the same message as the CLI so
  the agent tells the person what happened.
- Backfill: `agnes admin brain-artifacts backfill --limit 20 [--dry-run]`.
  Server endpoint `POST /api/admin/brain-artifacts/backfill` (require_admin)
  picks up to `limit` Final, non-trashed artifacts with `brain_state` null
  and at least one summary, oldest Final first, sets `added`
  (`brain_changed_by = 'backfill'`) and routes each. Synchronous: 20
  word-match routings are cheap. Prints each title and domain, and how many
  are left. Artifacts without a summary are listed as skipped; the
  summarize job can fill them before the next run.

### Docs and bookkeeping

`GLOSSARY.md`: add **Brain Artifact** (a Final Artifact its owner or an
admin added to the Brain; it is listed on its Brain's page and found first
by artifact search, with its description; _Avoid_: Brain reference,
indexed artifact, Library).
Update **Final Artifact** to mention it. `docs/artifacts.md` (lifecycle and
invariants), `app/user_docs/artifacts.md` and `app/user_docs/brain.md`,
`.claude/rules/brain.md` step 8 (Deliver), one `changelog.d/` fragment.
`web/src/features/artifact-detail/PARITY.md:275` records the old Library note
as dropped: point it here.

### Verification

Per `brain.md`: a non-admin owner marks an artifact Final with the box on; a
second non-admin who can read it asks a question it answers in a new web
chat and in Claude Code after `agnes pull`; the agent finds it by search and
answers from it; a third person who cannot read it never gets it from search
or the Brain page. An editor marking Final gets the owner-only message. Each
web entry point opens the window. Backfill: `--dry-run`, then two runs of
20, the count left drops by 40. Tests only where `agnes-test-writing`
allows: the state transitions in `_write_settings`.

### Left to the builder

The RRF bonus value, badge placement, copy of the dialog text within the
glossary terms.
