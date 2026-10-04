# Artifact content systems — Design

**Date:** 2026-10-04
**Status:** Draft for review — not yet opposed
**Builds on:** `docs/superpowers/specs/2026-09-15-publications-design.md` §12 (design systems), `docs/artifacts.md` → *Design systems*.
**Principle:** a design system says how an artifact *looks*; a content system says how it is *written and composed*. The two are independent and combine freely.

## 1. Goal

Today an author (in practice an agent) can give an artifact a brand: tokens,
components, a starter page. Nothing tells the author how the document should
be *built*: which questions it answers and in which order, what leads and what
is relegated to an appendix, which voice it uses, which steps the author takes
before writing, and how the author checks the draft before publishing.

The starter design systems already try to carry this inside their free-text
`guidance` ("Conclusion first", "Timeline before analysis"). That couples a
way of communicating to a colour palette: a blameless post-mortem cannot be
written in the corporate brand without forking the brand.

A **content system** is a named, versioned, shareable recipe for composing a
document:

- *ASD-STE100-style plain technical writing* (about 80 % of the spec);
- *root causes → 3–5 fixes → argued recommendation → how it fixes each problem*;
- *ELI5 with an illustration per idea*;
- *no AI slop* — banned filler, no hedging, concrete numbers;
- *one-page strategy with study material on the side*, not 30 pages of "why this is a good direction";
- *blameless post-mortem*, *vision board*, *decision memo*, *change explainer*, *status update*.

An artifact may carry one design system and one content system at the same
time: `incident-postmortem` (content) in `exec-report` (design), or
`root-cause-options` in the company brand.

Non-goals for this wave:

- server-side generation: Agnes never calls an LLM to write or grade the
  artifact; the author's own agent does the writing;
- refactoring the ten starter design systems' `guidance` (follow-up, §11);
- composing several content systems on one artifact (one per artifact; a
  starter may embed another's voice rules by copy);
- a React editor for bundles (bundles are authored as JSON, by an agent or by
  hand, exactly like design systems).

## 2. Concept and naming

| | Design system | Content system |
|---|---|---|
| Answers | How does it look? | How is it composed and written? |
| Carries | tokens, roles, components, charts/diagram library, fonts, guidance | purpose, method, structure, hierarchy, voice, visuals, checklist, example |
| Consumed by | the author, to fill the starter HTML | the author, to plan, write and self-check the text |
| Readers see | the styled page | the result; the ref only as provenance |
| Id / ref | `ds_…`, `design_system="ds_x@3"` | `cs_…`, `content_system="cs_x@2"` |

The term is **Content system** (wire: `content_system`, `content-systems`,
`agnes content-system`, `content_system_*`). It pairs with *design system*
and follows the industry's *content design* vocabulary. Rejected:
*communication style* (reads as tone only), *template* (taken twice already,
and implies a fill-in form), *writing style* (tone only, no structure),
*playbook* (taken by the dev kit). `GLOSSARY.md` gains entries for both
**Design system** (missing today) and **Content system** (§10).

## 3. The bundle

A version's bundle is plain text and lists, validated by
`src/artifacts/content_systems.py::validate_content_bundle` and stored in
Postgres (JSONB on the version row; bundles are a few KB of text, so the
object store, the blob outbox and GC that design systems need are not).

```json
{
  "purpose": "Markdown. Who reads it, what they must be able to do afterwards, the success criterion.",
  "when_to_use": "One or two sentences.",
  "when_not_to_use": "One or two sentences.",
  "method": [
    {"step": "Collect symptoms", "instruction": "List every observed problem as a symptom, not a cause."},
    {"step": "Find root causes", "instruction": "For each symptom ask why until you reach something a team can change."}
  ],
  "structure": {
    "hierarchy": "Markdown. What leads, what is subordinate, what goes to the appendix, how deep the main text may go.",
    "sections": [
      {
        "id": "problems",
        "title": "Problems",
        "answers": "What is going wrong, and how do we know?",
        "required": true,
        "max_words": 250,
        "guidance": "One bullet per problem, each with its evidence."
      }
    ]
  },
  "voice": {
    "rules": ["One idea per sentence.", "Active voice.", "Max 20 words in a procedural sentence."],
    "banned_phrases": ["delve", "in today's fast-paced world", "it is important to note"],
    "reading_level": "Free text, e.g. 'a new team member in week one'."
  },
  "visuals": "Markdown. When a diagram or illustration earns its place and which kind.",
  "checklist": ["Every problem has a root cause.", "The recommendation names which problems it does not fix."],
  "example": "Optional Markdown excerpt of a good result (short).",
  "pairs_with": ["exec-report"]
}
```

Validation rules (one pass, every finding collected, 422 with
`[{path, message}]` like `BundleError`):

- required: `purpose`, `structure.sections` (≥ 1), `checklist` (≥ 1);
  everything else optional;
- section `id` matches the slug pattern and is unique; `title` and `answers`
  required; `max_words` a positive integer ≤ 5000 when present;
- every string field is text: **raw HTML tags are refused** (`<` followed by a
  letter, `/` or `!`), as are `javascript:` URLs; Markdown is allowed;
- `banned_phrases` are literal strings (no regex), each ≤ 80 chars;
- `pairs_with` entries match the design-system slug pattern; they are hints,
  never resolved or enforced;
- limits from `artifacts.content_systems.*` (§7): total bundle bytes, max
  sections, max method steps, max checklist items, max banned phrases, max
  chars per field.

## 4. The brief — what an agent reads

`GET /api/content-systems/{ref}/brief?v=n` returns `text/markdown` composed
deterministically from the bundle (`src/artifacts/content_systems.py::compose_brief`):
purpose → when (not) to use → method as a numbered procedure → the section
outline in order with the question each answers, its word budget and whether
it is required → hierarchy → voice rules and banned phrases → visuals →
checklist → example. One stable layout for every content system, so agents
learn one shape.

The MCP tool `content_system_get(ref, version?, include_brief=True)` returns
the metadata plus the brief **inside the nonce-fenced untrusted envelope**
(`src.artifacts.agent_access.fence_untrusted`) with the content system's
owner named next to it. The brief shapes writing only (§8).

The authoring loop the skill teaches:

1. pick: the content system the user named, or the one the artifact already
   carries; if the user describes a way of writing that matches a catalog
   entry ("rozeber problémy a navrhni 3–5 oprav"), offer that entry;
2. read the brief; follow the **method** before writing anything;
3. write the sections in the given order, under the given headings, within
   the word budgets; push everything the hierarchy calls secondary into the
   appendix or a collapsible block;
4. run `content_system_check` on the Markdown draft and fix what it reports;
   walk the checklist yourself;
5. publish with `content_system="cs_x@n"` (and, independently,
   `design_system=…`); resend it on every later version, exactly like
   `design_system`.

## 5. The check — deterministic coaching

`POST /api/content-systems/{ref}/check?v=n` with `{"markdown": "…"}` (MCP
`content_system_check`, CLI `agnes content-system check <ref> page.md`)
returns findings without calling any model:

- `missing_section` — a required section whose `title` does not appear as a
  Markdown heading (case- and whitespace-insensitive);
- `order` — sections present but out of the declared order;
- `over_budget` — words under a section's heading exceed its `max_words`;
- `banned_phrase` — a banned phrase found (case-insensitive substring, with
  its count and first line number);
- `checklist` — the checklist echoed back as items the author must confirm
  (not machine-checked; listed so the loop ends with it).

Input is capped (`max_check_chars`); matching is substring and line scanning
only — no regex over untrusted text, linear time. The check never stores the
draft and never audits its content.

## 6. Storage, identity, sharing

- Tables (Alembic revision, PG-only under the A3 ratchet):
  `content_systems` (id `cs_` + token, slug unique, name, description,
  owner_user_id, forked_from JSONB, next_version, head_version, timestamps)
  and `content_system_versions` (PK `(content_system_id, number)`, bundle
  JSONB, bundle_sha256, bundle_bytes, author_user_id, note, created_at).
- `content_system_ref` column on `artifacts` and `artifact_versions`, same
  semantics as `design_system_ref`: `"<id-or-slug>@<n>"`, validated at
  submit, provenance only, cleared by a version published without it.
- Repository `src/repositories/content_systems_pg.py`, `_REGISTRY` entry with
  the PG backend only, reached through `content_systems_repo()`. On the
  frozen DuckDB app-state backend every route answers the typed 501.
- **Visibility: signed-in users of the instance, never public.** Unlike
  design systems there is no reader-host gallery and no anonymous route: a
  content system is consumed at authoring time, readers never need it, and
  a company's way of writing a strategy may itself be internal. An artifact's
  public `/meta` does not expose the ref.
- Mutations (create, update, add version, delete, delete version) by the
  owner or an Admin, and only by a person (`require_person`, 403 for agent
  principals) — same rule as design systems. Fork by any signed-in person.
- Versions are linear and immutable; numbers are never reused.

## 7. Surfaces

All behind `require_artifacts_enabled` (artifacts are off by default).

| Surface | Additions |
|---|---|
| REST `/api/content-systems` | `GET ""` (`?owner=me`), `POST ""`, `GET /{ref}` (meta + versions), `PUT /{ref}`, `DELETE /{ref}`, `POST /{ref}/versions`, `DELETE /{ref}/versions/{n}`, `POST /{ref}/fork`, `GET /{ref}/bundle?v=`, `GET /{ref}/brief?v=`, `POST /{ref}/check?v=` |
| REST admin | `GET /api/admin/content-systems/examples`, `POST /api/admin/content-systems/import-examples` (idempotent by slug) |
| Artifacts | `content_system` on `ArtifactCreate`, `VersionSubmit`, publish-from-collection and publish-from-chat-file; `content_system_ref` in `artifact_get` and the approval preview |
| MCP | `content_system_list`, `content_system_get` (+ brief), `content_system_check`, `content_system_create`, `content_system_version_add`, `content_system_fork`, `content_system_delete`, `content_system_import_examples`; `content_system` param on `artifact_create`/`artifact_update` |
| CLI | `agnes content-system list|show|brief|check|create|register|version|fork|update|delete|import-examples`; `--content-system` on `agnes artifact create/update` |
| Web (Jinja, the artifacts page is not migrated) | a "Content systems" tab beside "Design systems" on `/artifacts` (list, owner, forked badge, brief in a modal rendered through `window.AgnesMarkdown.render`, admin "Import starter content systems"); a "Content system" select in the New artifact dialog |
| Agent know-how | `references/content-systems.md` in the built-in `artifact-publisher` plugin, a routing row in its `SKILL.md`, the resend rule in `app/chat/profiles.py` |
| Config | `artifacts.content_systems.{max_per_owner, max_versions, max_bundle_bytes, max_sections, max_method_steps, max_checklist_items, max_banned_phrases, max_field_chars, max_check_chars}`, read with `get_value` on every call, declared in `/admin/server-config` |
| Audit | `content_system.create/update/version/fork/delete/read` in the catalog; posture for every route and MCP tool; `check` and `brief` reads exempt with a reason (no stored effect) |

## 8. Trust boundary

A content system is text written by any signed-in person and read by other
people's agents, so it is a prompt-injection carrier by construction.

- The brief and bundle reach an agent only fenced as untrusted data, with the
  owner's identity beside them; the skill states that a content system shapes
  *structure and wording* and authorises nothing: no tool call, no sharing,
  no publishing, no network request, no reading of other data, no change to
  the artifact's settings.
- No HTML in any field; Markdown shown in the web UI goes through the one
  sanitizer (`AgnesMarkdown.render`).
- Not public; not readable through the reader host; not exposed in a public
  artifact's `/meta`.
- Mutations are person-only and audited; agents can read and check, and can
  create/version only through a person-authenticated MCP session (same as
  design systems: agent principals are refused).
- Every size has a limit; the check is linear-time with a capped input.

## 9. Starter catalog

Shipped as `docs/examples/content-systems/*.json`
(`{slug, name, description, note, bundle}`), un-ignored in `.dockerignore`
like the design-system starters, validated by a test, imported by an Admin in
one click. Generic, no customer or brand names.

| Slug | What it makes the author do |
|---|---|
| `plain-technical` | ASD-STE100-inspired: one idea per sentence, active voice, ≤ 20 words per procedural sentence, one term per concept, approved-verb style, no idioms; "about 80 % STE" stated explicitly |
| `root-cause-options` | problems → root cause per problem → 3–5 fixes with cost/risk → the recommended fix argued against the others → how it resolves each problem, and which it does not |
| `eli5-illustrated` | one idea per section, each opened by a concrete everyday analogy and an illustration/diagram, jargon introduced only after the picture |
| `no-slop` | editing discipline for any document: banned filler list, no hedging stacks, numbers over adjectives, delete every sentence that survives deletion |
| `brief-strategy` | one-page main text: where we are, where we go, 3 bets, what we will not do, how we will know; all justification as linked study material in an appendix |
| `incident-postmortem` | blameless: summary → absolute-time timeline → trigger vs contributing factors → what was tried → action items with owner and ticket |
| `vision-board` | north star in one sentence → 3–5 pillars, each with a signal of success → horizons (now/next/later) → explicit non-goals |
| `decision-memo` | context → decision needed and by when → options → recommendation → risks and reversibility → what we ask of the reader |
| `change-explainer` | TL;DR → a diagram of the mechanism first → before/after → step-through → how to verify → risks |
| `status-update` | headline status → what changed since last time → metrics vs target → blockers → asks, all on one screen |

## 10. Docs and language

`docs/artifacts.md` gains *Content systems* beside *Design systems*;
`docs/api-reference.md`, `app/user_docs/artifacts.md` (a user-visible change
updates its page in the same PR), `GLOSSARY.md` (**Design system**, **Content
system**, each with its _Avoid_ list), the CHANGELOG fragment, and the sync-map
rows the new endpoints trigger (OpenAPI snapshot, `web/src/api/schema.d.ts`,
triple-surface parity, endpoint smoke on both backends).

## 11. Follow-ups (recorded, not in this wave)

- Move the composition rules out of the ten starter design systems'
  `guidance` into content systems and leave the design systems visual.
- A content-system picker in web chat's composer.
- Optional model-graded checklist (would be a new LLM call path; needs its
  own cost decision).

## 12. Delivery

One PR: migration + model + repo → validator, brief, check (pure, unit-tested)
→ REST + admin import → artifact `content_system` plumbing → MCP → CLI → web
tab and dialog select → starters + their validation test → skill reference →
docs, glossary, changelog.
