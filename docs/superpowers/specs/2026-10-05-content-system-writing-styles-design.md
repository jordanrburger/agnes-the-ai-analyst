# Content systems: writing styles, three new document types, examples as artifacts — Design

**Date:** 2026-10-05
**Status:** Draft for product-owner review (revision 2: adversarial review by GPT-6 Astra against the code folded in).
**Builds on:**
- `docs/superpowers/specs/2026-10-04-artifact-content-systems-design.md` (content systems, refs, the check);
- `docs/superpowers/specs/2026-09-15-publications-design.md` §12 (design systems, starter import);
- PR #3438 (content-systems page, v2 starters, `runbook`, worked examples).

**Principle:** an artifact is shaped on three independent axes. The **document type** says which
questions the document answers and in which order. The **writing style** says how every sentence
is written. The **design system** says how it looks.

## 1. Goal

Today a content system is a document type only: an outline of sections with word budgets. The
practice that makes AI output most readable is often not the outline but the *sentence*: a
controlled language such as ASD-STE100 (short sentences, one instruction per sentence, active
voice, one meaning per word), plain language for a lay reader, or an answer-first executive
register. None of that can be selected today, and it cannot be combined with a document type
("a data report written in simple technical English").

This change adds:
1. **Writing styles** — a second kind of content system, selectable next to the document type on
   every artifact version, with a sentence-level check.
2. **Three document types** — `company-strategy`, `product-feature`, `e2e-test-plan`.
3. **Worked examples as real artifacts** — HTML pages with charts and diagrams that an admin
   publishes in one action, and one showcase artifact that renders the same original article in
   every writing style behind a switcher.

## 2. Decisions (product owner, 2026-10-05)

1. Writing style is a **second axis**, combinable with the document type (not one more item in the
   document-type list).
2. Add **Company strategy**, **Product feature description** and **E2E test plan**.
3. Worked examples become **published Agnes artifacts** with visualisations.
4. Everything ships in **one PR**.

## 3. Names

| Where | Term |
|---|---|
| Umbrella, page title, API family, CLI group, Store kind | **Content system** (unchanged) |
| A content system of kind `structure` | **Document type** |
| A content system of kind `style` | **Writing style** |

The `/artifacts/content-systems` page groups its cards under *Document types* and *Writing
styles*. The **New artifact** dialog shows three selects: *Document type*, *Writing style*,
*Design system*, each optional. The existing API field `content_system` keeps its meaning (the
document type); the new field is `writing_style`. `GLOSSARY.md` gains *Document type* and
*Writing style* and amends *Content system* to name both kinds (via `agnes-domain-language`).

## 4. Shape: one pipeline, two schemas

A writing style is a content system: the same payload file (`content-system.json`), the same
Store skill shape, guardrail, versioning, digest pinning, resolver, visibility rules and
`agnes/<slug>@<n>` starter namespace. What differs is the schema.

- The payload gains an optional top-level `kind`. Absent means structure and **stays absent** in
  the normalised JSON, so every historical payload, manifest and digest is byte-identical (a
  regression test re-resolves every shipped starter version and a pinned Store ref). A style
  payload carries `"kind": "style"`.
- `validate_payload` dispatches on `kind`. A style payload is validated by its own validator and
  must not contain `sections`, `lead`, `method`, `hierarchy` or `variants`.
- `kind` is immutable across versions of one Store item. It is enforced at the shared Store
  version-write boundary, so the payload endpoints, generic ZIP uploads, import and restore paths
  all refuse a change with `422 content_system_kind_changed`; removing the payload cannot evade
  it. Every writer is tested.
- Everything that reads a payload dispatches on kind: expansion (starters inject `voice` only into
  structure payloads), `summary()`, brief rendering, generated `SKILL.md`, the marketplace plugin
  projection, the gallery cards. Style responses define their own fields; `sections` is never
  assumed.
- **Legacy rendering is frozen.** The Store guardrail requires `SKILL.md` to equal the renderer's
  output, so structure rendering (brief, selection description, `SKILL.md`) stays byte-for-byte
  as today. Style wording is a separate rendering branch.
- Starter slugs share one namespace; a style slug may not equal a type slug.
- `ResolvedContentSystem` gains `content_kind` (`structure` | `style`); the existing `kind`
  field (starter | store provenance) is unchanged. `list_available` returns both kinds and takes
  an optional `content_kind` filter; `GET /api/content-systems` takes `?kind=structure|style`.
- `selection_description` is unchanged for structure; the style branch says "Use only when the
  user chose the … writing style".
- Filtering by kind happens before pagination.

### 4.1 Style payload (schema 1, ≤ 8 KB canonical JSON)

```json
{
  "schema": 1,
  "kind": "style",
  "skill": {"name": "content-system-plain-language", "title": "Plain language", "description": "…"},
  "purpose": "…",
  "when_to_use": "…",
  "when_not_to_use": "…",
  "languages": ["en"],
  "sentence": {"max_words_in_lists": 20, "max_words_in_paragraphs": 25},
  "paragraph": {"max_sentences": 6},
  "avoid": [{"text": "in order to", "use": "to"}],
  "advisory": ["passive_voice", "progressive"],
  "rules": ["Give one action per instruction.", "Use the same term for the same thing."],
  "examples": [{"before": "You should proceed to select Save.", "after": "Select Save."}],
  "checklist": ["Facts, numbers, conditions and warnings survive the rewrite."]
}
```

- `languages`: ISO 639-1 codes, at least one. A style is offered for any document but its brief
  and check state the languages it was written for.
- `sentence.max_words_in_lists` and `sentence.max_words_in_paragraphs`: integers 5–200;
  `paragraph.max_sentences`: integer 1–200; booleans rejected; an omitted limit disables that
  check. The names say what the checker can actually see (a list item or a paragraph), not a
  claimed sentence meaning.
- `avoid`: at most 150 entries, `text` 1–60 chars, `use` optional (≤ 60 chars). Matching is
  case-insensitive on word boundaries; it is a suggestion, never an automatic replacement.
- `advisory`: a closed enum of heuristic checks: `passive_voice`, `progressive` (English only).
  Unknown values fail validation.
- `rules`, `checklist`: required, 1–25 items. `examples`: 0–8 pairs.

### 4.2 No variants for styles

A strict and a lite flavour are two separate styles, not variants. It avoids pinning a variant on
the artifact version and keeps the check deterministic from the ref alone.

## 5. Starter writing styles (`agnes/<slug>@1`)

| Slug | Title | Languages | Sentence limits (lists / paragraphs) | Paragraph |
|---|---|---|---|---|
| `simple-technical-english` | Simple technical English | en | 20 / 25 | 6 |
| `simple-technical-english-strict` | Simple technical English (strict) | en | 20 / 25 | 6, plus the full rule set |
| `plain-language` | Plain language | en | 20 / 25 | 5 |
| `plain-language-cs` | Srozumitelná čeština | cs | 20 / 25 | 5 |
| `concise-executive` | Concise executive | en | — / 25 | 4 |
| `explainer` | Explainer | en | — / 30 | 6 |

- **Simple technical English** is the "80 % of the way" register: short sentences, explicit actor,
  one instruction per sentence, active voice in instructions, one term per concept, no
  progressive tenses in instructions. The strict flavour adds conditions before actions, numbered
  steps for every procedure, no noun clusters above three words, and a warning/caution format.
- **Intellectual property.** ASD-STE100 is copyrighted; a free download is not a licence to
  redistribute its dictionary, definitions or examples. The starters are independently written:
  our own rules, our own examples and our own short avoid→use list. They never name a compliance
  level, never claim "STE compliant", and say in their purpose that they are *inspired by*
  controlled-language practice. No ASD dictionary content is shipped.
- **Concise executive** puts the implication and the ask first *inside* the document type's lead
  or first section; it never reorders sections.
- **Explainer** introduces each unfamiliar term before use, links cause to effect and uses one
  concrete example per concept, without inventing evidence.

## 6. Artifact refs: a writing-style slot

Storage (the next Alembic revision after the actual head, Postgres-only like the rest of
Artifacts; the matching `src/models/artifacts.py` columns and constraint, repository projections
and inserts; a DuckDB app-state instance keeps answering the typed `501`):
- `artifacts.writing_style_ref`;
- `artifact_versions.writing_style_ref`, `artifact_versions.writing_style_digest`;
- CHECK `ck_artifact_versions_writing_style_pinned`: `(ref IS NULL) = (digest IS NULL)`;
- `_mirror_head_refs` mirrors the new column too, including the pinned-head recovery path.
- Regression tests cover inheritance, approval preview, pin/unpin of the head and version delete
  with both slots set.

Semantics are exactly those of `content_system` (spec 2026-10-04 §6): `RefChange` omitted /
clear / replace; inherit on omit with `verify_pinned`; errors `422 writing_style_invalid` and
`409 writing_style_unavailable`. The resolver helper is generalised over the slot instead of
copied. **Kind is enforced:** a style ref sent as `content_system`, or a type ref sent as
`writing_style`, is `422` with a hint naming the right field.

Surfaces gaining the field:
- REST: `ArtifactCreate.writing_style`, `VersionSubmit.writing_style`, the artifact and version
  output models, and the two other create paths (`collections.py`, `chat_session_files.py`);
- CLI: `agnes artifact create --writing-style`, `agnes artifact version --writing-style /
  --no-writing-style`;
- MCP: `artifact_create(writing_style=)`, the version tool's `writing_style` /
  `clear_writing_style`;
- chat approval preview (Python and JS): inherited / replaced / cleared, like the content system;
- reader `/meta`: `writing_style`, with the same visibility rule as `content_system`;
- web: the third select in the New artifact dialog.

## 7. Precedence

The brief and the plugin skill state one rule set, compiled once:

1. Facts, numbers, conditions, warnings and quoted material are preserved by every style.
2. The **document type** owns sections, their order, presence and word budgets, the lead and
   required visuals.
3. The **writing style** owns sentence construction, vocabulary, tone and paragraph length. Where a
   type's voice rule and the style disagree on wording, the style wins.
4. The **design system** owns presentation.
5. A style never removes a section or relaxes a budget.

## 8. The style check

`src/content_systems/style_check.py`: `check_style(payload, markdown, *, ref, digest, language)`,
deterministic, no network, no LLM. The existing result model keeps every field it has today (ref,
digest, checker version, draft hash, `line`, `words`, `max_words`, …); style findings add typed
fields `kind` (list item / paragraph), `observed`, `limit`, `suggestion`, and the result adds
`segmenter_version`, `effective_language` and `skipped_checks`. One request checks one ref; the
endpoint dispatches on its kind.

- **Extraction.** Markdown is parsed into blocks that keep their ancestry and source line.
  Excluded: fenced and inline code, URLs, HTML comments (markers), headings, table cells, block
  quotes. List items (nested included) use `max_words_in_lists`, paragraphs
  `max_words_in_paragraphs`.
- **Segmentation.** Sentences split on `.`, `!`, `?` followed by whitespace and an upper-case or
  digit start, with a fixed abbreviation list per language (en, cs) and no split inside numbers
  (`3.5`, `1.5 %`), quoted sentence starts handled. Versioned as `segmenter_version`.
- **Findings (all `warning`):**
  - `sentence_too_long` — per sentence over its block kind's limit;
  - `paragraph_too_long` — sentences per paragraph over `paragraph.max_sentences`;
  - `avoid_word` — each hit with its suggested `use`;
  - `passive_voice`, `progressive` — English heuristics, only when listed in `advisory`, labelled
    advisory; skipped with an `info` `not_checked` finding when the document is not English.
- **Language.** An optional `language` (ISO 639-1) is exposed consistently in the function, REST,
  CLI (`--language`) and MCP. Without it the language is `unknown`: sentence, paragraph and
  avoid-list checks still run, language-dependent ones (advisory heuristics, the abbreviation
  list) are reported in `skipped_checks`. No automatic detection in this version.
- **Wording.** A clean result says "Configured checks passed", never "compliant".

Surfaces: `POST /api/content-systems/check`, CLI `agnes content-system check <ref> --markdown
page.md [--language cs]` and MCP `content_system_check(…, language=)` dispatch on the ref's kind;
an agent checks the type and the style in two calls. Nothing blocks a publish. Listing gains a
kind filter on every surface: `GET /api/content-systems?kind=`, `agnes content-system list
--kind`, `content_system_list(kind=)`.

## 9. Three new document types

Starters built through the existing source YAML + `scripts/build_content_system_starters.py`,
with the v2 fragments (`reader-contract`, `evidence-status`, `cite-inspected`, `no-filler`, …),
section `guidance`, an optional `appendix`, and a worked example each.

**`company-strategy`** — an enduring direction for a planning horizon (not a pre-read for one
decision, which is `strategy-brief`): `changes` (when-earlier-version), `direction`, `situation`,
`choices` (where to compete, how to win, what we decline), `capabilities`, `allocation`,
`execution`, `measures` (baseline, target, date, guardrail), `review` (assumptions, failure
signals, reconsideration triggers), `appendix`.

**`product-feature`** — a user-facing capability contract (not a reviewer-facing change to a
system, which is `design-proposal`): `changes`, `summary`, `need`, `scope` (users, scenarios,
exclusions), `journey`, `behavior` (states, permissions, defaults, limits, errors), `acceptance`
(observable examples), `release` (eligibility, dependencies, migration, staged exposure),
`measurement` (outcome measures, open questions), `appendix`.

**`e2e-test-plan`** — a reproducible plan for validating complete user journeys (results go in
`findings-report`): `changes`, `objective`, `setup` (builds, integrations, accounts, roles,
configuration), `data` (fixtures, isolation, reset, teardown), `coverage` (risks and requirements
mapped to scenario ids), `scenarios` (preconditions, actions, observable outcomes), `failures`
(denial, interruption, retry, duplication, recovery), `execution` (owners, evidence, defect
records), `exit` (pass thresholds, blocking defects, approval owner), `appendix`.

The worked examples continue the Copper Finch Meals scenario so all nine read as one company.

## 10. Worked examples as artifacts

### 10.1 What ships

`src/content_systems/starters/examples/` holds, per document type, the Markdown source (already
there) **and** an HTML page: a self-contained, designed rendition of the same text with inline
SVG charts and diagrams (no external scripts or fonts; the reader host's CSP allows nothing
else). Visuals follow each type's `visuals` guidance, e.g. the data report's trend with interval,
the design proposal's before/after flow, the living register's status summary, the runbook's
decision tree, the strategy's allocation chart, the feature's journey diagram, the test plan's
coverage matrix.

Inline scripts are allowed on the reader host and the document runs in an opaque sandboxed
origin, so the showcase switcher is inline DOM-only JavaScript: no storage, no parent access, no
network, the fragment value validated against the known style slugs. Self-containment is a
portability choice; the reader CSP is not relaxed. Switching and deep links are browser-tested
under the production reader headers.

A **style showcase**: one original article, *"Pilot a daily data-freshness alert"* (illustrative
data: 12 datasets, a 09:00 deadline, a 30-minute grace period, a seven-day pilot; an explanation,
a procedure, a warning, a timeline chart and a routing diagram), written once per starter style
as Markdown (each checked against its style in tests) and assembled into one HTML artifact with a
style switcher. Facts, section order, charts and diagrams are identical across renditions; only
the prose changes. No text from third parties is used.

### 10.2 Admin import

`POST /api/admin/content-systems/import-examples` (`require_admin`), mirroring the design-system
starter import:
- publishes each shipped example as an artifact owned by the calling admin, `visibility=instance`,
  `instance_audience=everyone`, with `content_system` pinned to the latest starter (and, for the
  showcase, no single writing style);
- each shipped example is pinned to the starter version it was written and tested against, not
  to "latest";
- identity is a Postgres-only table `content_system_example_imports` (`example_slug` primary key,
  `artifact_id`, `imported_version_number`, `content_digest`, `imported_at`, `imported_by`),
  through a `_pg.py` repository and the `*_repo()` factory. Keywords may carry `agnes-example`
  for discovery but are not the identity;
- imports are serialised (row lock / advisory lock); a slug with no row is published, a row whose
  artifact still has the recorded version as head and an unchanged digest is skipped, a row whose
  head is still the recorded version but whose shipped content changed gets a new version, and a
  row whose artifact has any later version (any author) is a conflict and left alone; a deleted
  artifact is re-imported;
- returns `{imported, updated, skipped, conflicts}`; audit `artifact.create` / `artifact.version`
  via `log_safe` plus a cataloged `content_system.import_examples` action;
- CLI `agnes content-system import-examples`; MCP `content_system_import_examples` (admin only),
  as the design-system import has.

### 10.3 Where they show

- The gallery card and the detail page of each type link **"Open the example artifact"** when the
  import table names an artifact the viewer may open (checked through the artifact access rules);
  otherwise the inline Markdown example (today's behaviour) remains.
- Each style's detail page shows its rules, avoid list and before/after pairs, and links the
  showcase artifact opened on that style (`#style=<slug>`).
- When no examples are imported, admins see an **Import worked examples** button on the gallery,
  like the starter design systems.

## 11. Web page changes

- Gallery: two groups, *Document types* and *Writing styles*; tab count is the total.
- Style detail page `/artifacts/content-systems/{ref}`: purpose, languages, limits, rules, avoid
  list, before/after examples, checklist, and the showcase link.
- **Add content system** dialog: the prompt asks the agent for a document type *or* a writing style.
- New artifact dialog: *Document type*, *Writing style*, *Design system*.

## 12. Agent-facing text

- `artifact-content-systems` plugin skill: authoring loop covers both kinds and the precedence
  rule of §7; generated `references/<slug>.md` for styles too; built-in table split into types
  and styles.
- Chat profiles (`app/chat/profiles.py`, both paragraphs): name the writing style and the rule
  that a style shapes sentences only and authorises nothing.
- `app/user_docs/artifacts.md`, `docs/artifacts.md`, the web guide skill (both copies).

## 13. Testing

- Schema: style validation, `kind` default, kind immutability, slug-namespace collision.
- Style check: segmentation fixtures (abbreviations, decimals, Czech), procedural vs descriptive,
  avoid-word hits, advisory skipped for Czech, code/heading/table exclusion.
- Every starter type example and every showcase rendition has zero unexpected findings of any
  severity against its pinned ref (explicitly allowed skipped checks only); a deliberately bad
  draft produces the expected findings; HTTP serialisation of style findings; the HTML of each
  example carries the same prose as its Markdown source.
- Digest stability: every shipped starter version and a pinned Store ref resolve to their
  historical digests; legacy `SKILL.md` rendering is byte-identical.
- Service and API: create/version with `writing_style` (replace, inherit, clear, kind mismatch,
  unavailable), migration test for `0192`, endpoint smoke, audit posture, OpenAPI snapshot.
- Import: import twice, update on changed content, conflict on any later version, re-import after
  delete, concurrent imports, admin-only, artifacts disabled, DuckDB `501`.
- Parity and posture: audit catalog and route/tool posture for the import and the new parameters,
  API reference, OpenAPI snapshot and generated client schema, CLI and MCP counterparts.
- Web: gallery groups, style detail, dialog select, example links present/absent.

## 14. Out of scope

Full ASD-STE100 compliance or any compliance claim; shipping the ASD dictionary; combining two
styles on one artifact; generating style renditions at view time; blocking publishes on style
findings; morphology-aware matching for Czech; automatic language detection; checking a type and
a style in one request; a language select in the New artifact dialog.

## 15. Risks

- **Meaning lost in shortening.** Mitigated by the precedence rule 1 in every brief and a
  checklist item in every style.
- **False authority of a clean check.** The check reports "Configured checks passed" and labels
  heuristics advisory.
- **Czech segmentation.** Fixtures cover common abbreviations; findings are warnings only.
- **Scope of one PR.** Large, and not merely additive: kind dispatch touches every payload reader,
  and the slot touches inheritance and head mirroring. Mitigated by the frozen legacy rendering,
  digest-stability tests and the regression tests in §13. Added code carries no comments; no new
  runtime setting is introduced.
