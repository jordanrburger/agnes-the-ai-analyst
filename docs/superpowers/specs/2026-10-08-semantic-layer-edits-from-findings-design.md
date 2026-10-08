# Semantic-layer edits from findings: verified proposals and semantic annotations

**Status:** Proposed, for review. Design only; nothing here is built. Its
amendments to the memory rebuild spec are adopted there (§11).
**Date:** 2026-10-08
**Author:** Jordan Burger
**Tracking:** #3258 / TEAG-293 (corporate memory rebuild). This design details §5.10 of
[`2026-10-01-corporate-memory-rebuild-design.md`](https://github.com/keboola/agnes-the-ai-analyst/pull/3273)
(on its own branch, not yet on `main`) and proposes amendments to it (§11).
Related: [`2026-08-13-open-semantic-layer-contract-design.md`](2026-08-13-open-semantic-layer-contract-design.md),
[`2026-07-28-semantic-layer-sources-design.md`](2026-07-28-semantic-layer-sources-design.md),
[`2026-08-14-semantic-layer-ui-and-agent-parity-design.md`](2026-08-14-semantic-layer-ui-and-agent-parity-design.md),
[`2026-08-24-semantic-layer-chat-authoring-design.md`](2026-08-24-semantic-layer-chat-authoring-design.md),
[`2026-09-16-next-actions-memory-loop-design.md`](2026-09-16-next-actions-memory-loop-design.md).

## 0. Summary

Most of the valuable memory signals on a real instance are not corporate memory.
They are facts about specific tables and columns: a placeholder value, a column
whose name misleads, two tables that disagree on a vocabulary. These facts belong
in the semantic model's `ai_context` or `description`. Others are fixes to stale
text in the model or glossary. Today Agnes cannot apply either kind when the model
belongs to a sync source, and that is the common case.

This design adds four things to the rebuilt memory loop:

1. **Routing.** A signal or finding that names an object of a semantic model
   becomes an improvement proposal with `target_kind = semantic_model`, not a
   memory item.
2. **Verification against the data.** Each proposed caveat states its claim in a
   closed vocabulary. Agnes runs a fixed, read-only, cost-capped probe for that
   claim before anyone reviews it, and a claim the data refutes is not proposed.
   Text that hard-codes a live count is refused and replaced with a reference to
   a metric or a query.
3. **The edit artefact.** The proposal names one object by a stable address,
   gives the new text, and carries the evidence, including the probe runs.
4. **Applying it to a source-owned model.** The recommendation is a
   **semantic annotation**: an Agnes-owned layer of additions and corrections,
   kept apart from the source's document. It is merged into every read path that
   serves the model, it survives syncs, and it stops being served when the
   source's own text changes underneath it. Annotations are also handed off to
   the source's owner, and Agnes notices when the change lands upstream. Writing
   back through the source itself stays an optional, later route behind the same
   seam (§6.5).

Once applied, the caveat reaches agents through the semantic context they
already read. The stopgap memory item that carried it is retired through a
normal proposal.

## 1. The problem

### 1.1 What a manual cleanup found

On 2026-10-08 an admin curated `<instance>`'s corporate memory by hand from its
memory signals (`GET /api/memory/signals`, prompt version 2), and checked every
candidate fact against the data. The kinds of fact that survived, genericised:

| # | Kind | Where it belongs |
|---|---|---|
| 1 | A sentinel string stands in for NULL in several text columns. | field `ai_context` |
| 2 | Placeholder rows with 1900-era dates inflate an unbounded SUM. | dataset `ai_context` |
| 3 | An undocumented `ENTRY_TYPE` value whose rows carry hours, so a raw sum mixes planned and logged time. | field `ai_context` |
| 4 | A boolean flag is false on rows the business treats as true; identify them by name instead. | field `ai_context` |
| 5 | Two tables use different vocabularies for the same dimension, so a naive join drops rows silently. | relationship or both datasets' `ai_context` |
| 6 | "Current SCD2 row" (`ROW_STATUS = 'C'`) gets read as "active customer". | field `ai_context` |
| 7 | A self-reference FK that is never NULL; no parent means a sentinel row. | field `ai_context` |
| 8 | A status id column that is constant and means nothing. | field `ai_context` |
| 9 | A field that does not exist (no "signed date"), and the documented proxy for it. | dataset `ai_context` |
| 10 | Hard-coded counts in model descriptions and glossary that go stale within days: 7 stated vs 13 live, 62 stated vs 68 live, a glossary 16 vs 45 live. | `description`, glossary definition |

Several signals were wrong when checked. "Status 0 = inactive" was stated for a
column where every row is 0. "Numeric columns are stored as text" was stated
after the source had been retyped. A step that checks a claim against live data
is therefore part of the design, not an extra.

### 1.2 Why it could not be applied

- Both of `<instance>`'s semantic models are owned by the `keboola_metastore`
  source. Every write path refuses a source-owned model with `409 source_owned`
  (`app/api/semantic_models.py::_is_source_owned`, `:424`; raised by the admin
  create, update and delete routes, by `_check_apply` behind
  `POST /api/semantic-models/apply`, and by the moderation replay).
- The only way out is `POST /api/admin/semantic-models/{id}/detach`. Detaching
  takes the whole model out of the sync, so every later upstream change is lost
  until someone reattaches, and reattaching discards the local edits.
- Glossary terms, metric descriptions and column descriptions are projections of
  the document (`src/semantic/projection.py`), so they cannot be edited
  separately either.
- Source adapters are extract-only by contract (`SemanticAdapter.extract(config)
  -> list[str]`, `src/semantic/adapters/__init__.py:34`). The Keboola Metastore
  client is GET-only (`connectors/keboola/metastore_client.py:16`). No source has
  a write path.
- `semantic_feedback` (`src/models/semantic_feedback.py`) records a question, an
  optional SQL and metric id, and a comment. It has no field for the object it is
  about or for proposed text, so it cannot carry an edit.

The admin fell back to two things. One was a **required** corporate-memory item
holding the caveats, because under `corporate_memory.distribution_mode =
admin_curated` only required items reach an agent
(`app/api/memory.py::select_distributable_items`). The other was editing the
upstream model by hand in Keboola. Neither is the product answer. The memory item
duplicates the model and goes stale with it. The manual edit depends on one
person knowing which system owns which text.

### 1.3 What the rebuild already settles

The corporate-memory rebuild (§5.1, §5.10 and decision 15 of its spec) already
says a written-down source that is wrong or silent is fixed in that source, not
in a memory item. Signals prompt version 3 (`claude/memory-signal-quality`,
#3649) adds the `source_gap` kind for this and keeps volatile counts out of
signal statements. M2 (`claude/corporate-memory-m2-proposals`) builds
`improvement_proposals` with a `target_kind` column and a JSONB `payload`.

Four things are left open, and this design closes them:

- how a signal is told apart as a semantic edit rather than memory;
- how its claim is checked against the data;
- what the edit concretely is;
- how it is applied when the source owns the model. Today §5.10 can only file a
  `semantic_feedback` row or open a git PR, so nothing reaches an agent until
  someone upstream acts.

## 2. Goals and non-goals

**Goals**

1. A data caveat that an admin, an agent or the pipeline verifies reaches every
   agent that reads the affected dataset, within one review, whoever owns the
   model.
2. No caveat is applied unless a data probe supports it, or the reviewer
   records why the claim is not checkable against data, or how they checked it
   themselves.
3. No proposed or applied text hard-codes a number that a query can compute.
4. An upstream sync never deletes an applied edit, and an applied edit never
   silently overrides a newer upstream change.
5. The source's owner can see every Agnes edit and take it upstream. Agnes
   notices when it lands.
6. Every deployment gets the same behaviour: any source type, no Keboola
   required, Postgres app-state, runtime configuration.

**Non-goals**

- Writing to any upstream system in the first release (§6.5 keeps the seam).
- Edits to a model's structure: adding datasets, fields, metrics, relationships
  or changing expressions. Annotations change text only. A structural fix stays a
  source change, and a reviewer can hand it off (§6.4).
- Tables that have no semantic model. A caveat about one stays a memory item, as
  the rebuild allows, marked with the table it compensates for (§4.3).
- Replacing `/admin/semantic-layer` or the memory rebuild's review page.

## 3. Options for applying an edit to a source-owned model

| | (a) Write back through the source | (b) Semantic annotation overlay | (c) Proposal queue for the source's owner |
|---|---|---|---|
| Agents see the fix | after upstream accepts and the next sync | on approval | after upstream applies and the next sync |
| Works for | sources that grow a write client: Keboola Metastore first; git needs a forge API; Snowflake semantic views and Databricks metric views need DDL with write credentials | every source, including upload and git | every source |
| On-prem | only where the source supports it | yes | yes |
| New credentials | write scope on the source (the Metastore master token, a git push credential, warehouse DDL rights) | none | none |
| Owner of the text | the source, unchanged | the source owns the document; Agnes owns its annotations; both are labelled | the source |
| Main risk | Agnes becomes a writer to the customer's system of record, across two review processes (the same concern that deferred writing Kai notes back, rebuild decision 11); revision conflicts (parity plan open question O4) | two layers that can disagree | the fix waits on someone outside Agnes, so the stopgap returns |
| Known unknowns | Metastore write API and revision semantics unverified (parity plan O3, O4) | none external | none |

**Recommendation: (b) as the apply path, with (c)'s handoff and landing
detection on top of it. (a) is a later handoff route behind the same seam.**

- (b) is the only option that meets goal 1 on every source and every deployment.
  The rest of the product already accepts this model: data catalogues keep
  ingested metadata and locally edited metadata as separate layers and merge
  them for display, so a re-ingest never wipes a curator's edit. Agnes has a
  narrow version of it already: `app/api/v2_schema.py:120-150` fills blank
  column descriptions from the Ossie document at request time.
- (b) keeps the contract spec's rule that an imported model has one owner. That
  rule exists because a sync used to silently prune fresh local edits. An
  annotation lives in its own table, so a sync cannot prune it. It never
  outranks a newer upstream change: the moment the source's text at the
  annotated address changes, a replacing annotation stops being served (§6.3).
- (c) alone fails goal 1. Its useful part, telling the source's owner and
  tracking whether the change landed, is kept as the annotation's handoff state
  (§6.4).
- (a) is the right end state for a source that supports it. It is not the right
  first step: it covers one source type, needs write credentials and a revision
  rule nobody has decided (open questions O3 and O4 of
  [`2026-08-16-semantic-layer-parity-sequencing.md`](../plans/2026-08-16-semantic-layer-parity-sequencing.md) §6), and makes Agnes's first write into a customer system
  depend on this feature. Once it exists it is one more handoff route, and the
  annotation stays in place until the sync shows the change landed (§6.5).
- Detaching is not an option. It trades one sentence for the whole model's sync.
  An annotation is, in effect, a detach of one attribute of one object, with the
  drift detection detach already has (`source_content_hash` keeps moving after a
  detach, `src/semantic/importer.py:215-237`).

## 4. Routing: semantic edit, memory, open question, or drop

Routing builds on the signal kinds of prompt version 3 and on the improvement
agent (rebuild §5.3). It adds no new detector and no second scoring pass.

### 4.1 Entity resolution

Every signal already carries `entities` (tables, metrics, systems, terms). A
deterministic resolver, `src/semantic/addresses.py::resolve_entities`, matches
them against the **effective** documents (§7.1) that the instance serves. It
matches on dataset name, dataset `source` (the registered table id), field name
within a dataset, metric name, and glossary term, ignoring case, quoting and
schema prefixes. The result is zero or more **object addresses** (§5.1), each
with the matched model's provenance `(source, source_ref, slug)`.

Resolution runs in code. The model only names entities; it never decides whether
an entity exists.

### 4.2 The routing rule

The improvement agent applies these in order, per signal group:

| Signal | Resolves to | Route |
|---|---|---|
| any kind, whose entities resolve only to Agnes's own state (connectors, grants, tokens, registrations, sync status) | — | **drop**. The v3 prompt already excludes these; this is the code backstop. |
| `knowledge_missing` | anything | **open question** for the subject's owner (rebuild §5.10, last paragraph). |
| `source_gap`, `user_taught` or `user_corrected` about how data in a dataset or field is recorded or must be read | ≥ 1 object address | **semantic edit** (`target_kind = semantic_model`). |
| `source_gap` | a registered table no model covers | **memory item** with `compensates_for = table:<id>`, plus a coverage finding that the table has no model (§4.3). |
| `user_taught` or `user_corrected` about a business rule, definition or source of truth that is not one dataset's recording convention | anything | **memory item** (rebuild §5.3, unchanged). |
| a glossary term's definition is wrong or stale | a glossary address | **semantic edit** against that term. |

"About how data is recorded or must be read" is the line between the two stores.
"Bench means `is_bench` in the assignments table" is a business definition: it is
memory, and its entity reference makes it retrievable next to that table.
"`is_bench` is false on some benched people; identify them by name" is a fact
about one column's recording: it is a semantic edit. The improvement agent's
policy carries this rubric with a worked pair like that one. A reviewer can
**re-target** a proposal at review, from semantic to memory or back, because the
rubric will be wrong at the margin. Re-targeting keeps the evidence and records
who changed it.

### 4.3 Tables with no model

A caveat about a table that no semantic model describes has nowhere to go in the
semantic layer. It becomes a memory item, as the rebuild's §5.10 stopgap already
allows, carrying `compensates_for = table:<id>`. The table also appears in the
coverage report's `semantic` domain as uncovered. When a model later covers the
table, the item's caveats become semantic proposals and the item gets a `retire`
proposal (§8.2).

### 4.4 Findings that are not signals

The cleanup in §1.1 was an admin verifying facts by hand. The same entry must be
available directly, without a conversation behind it:

- **Admin finding.** `POST /api/admin/semantic-findings` (and the CLI and MCP
  equivalents in §9) takes a target address or entity names, a statement, an
  optional draft text and an optional claim (§5.2). A finding is already distilled
  and authored by a reviewer, so it does not go through a conversation signal
  and the improvement agent's grouping. It opens an improvement proposal
  directly, with the caller recorded as `reviewer` evidence (M2's evidence kind).
  An open proposal for the same address and `replace_text` refuses a second
  one with `409 duplicate_open_proposal`.
- **Flag.** `flag_semantic_issue` (MCP) and `POST /api/semantic-feedback` keep
  writing a `semantic_feedback` row. Under `corporate_memory_v2` they also write
  a `source_gap` signal that links to the row. The feedback row is resolved when
  a proposal built from it is applied or rejected.
- **Health check.** The stale-count check (§5.4) writes signals of source
  `semantic_health` for the counts it finds stale.

## 5. Verification against the data

### 5.1 Object addresses

A proposal and an annotation point at one attribute of one object:

```
<model provenance>  #  <object path>  /  <attribute>

object path :=  dataset:<name> [ /field:<name> ]
             |  metric:<name>
             |  relationship:<name>
             |  glossary:<term>
             |  model
attribute   :=  description | ai_context | definition        (definition: glossary only)
```

For example, `keboola_metastore/<connection-id>/<slug>#dataset:orders/field:close_date/ai_context`.

Paths use names, not array indexes: indexes move between syncs. Where the
document carries an upstream identity (the Keboola adapter writes `metastore_id`
into each object's `AGNES` extension, `connectors/keboola/semantic_ossie.py:98`),
the annotation also stores it, and resolution prefers it. A renamed object then
keeps its annotations. `src/semantic/addresses.py` is the one parser and resolver
for addresses.

### 5.2 Claims: a closed vocabulary with fixed probes

A proposed caveat states what it claims in a typed form. The improvement agent
fills in the parameters. Code builds the probe; the model never writes SQL that
Agnes runs.

| Claim type | Parameters | Probe (aggregates only) | Supports when |
|---|---|---|---|
| `sentinel_value` | dataset, fields, values | per field: rows, rows equal to each value, NULLs | each value is present in ≥ 1 field and those fields have few or no NULLs |
| `out_of_range_rows` | dataset, field, bound (e.g. `< 1901-01-01`), optional measure | count in range, share of rows, share of `SUM(measure)` | count > 0 |
| `undocumented_value` | dataset, field, value, optional measure | count and measure share for the value; whether the value appears in the field's documented values | present and not documented |
| `flag_mismatch` | dataset, flag field, alternate predicate (field + pattern) | crosstab of flag × alternate predicate | the off-diagonal count > 0 |
| `vocabulary_mismatch` | two datasets, their join fields | distinct-value counts on each side and counts of unmatched values each way (capped list) | unmatched count > 0 on either side |
| `never_null_reference` | dataset, field, optional sentinel | NULL count, count equal to the sentinel, count of self-references | NULLs = 0 and the sentinel (if given) is present |
| `constant_column` | dataset, field | `COUNT(DISTINCT field)` and the value | distinct = 1 |
| `value_marks_subset` | dataset, field, value, the meaning claimed ("inactive") | share of rows holding the value | **never supports**: a share cannot show what a value means. A share of 0 **refutes** (no row holds the value). Any other share is `inconclusive`, with the share as evidence; a share of 1 is flagged `value_on_every_row`, because a value every row holds can only mean the claimed thing if every row really is that thing |
| `missing_field` | dataset, field name or concept, optional proxy field | schema lookup; proxy non-null share | the field is absent from the schema |
| `datatype` | dataset, field, type | schema lookup | the declared type matches |
| `count` | dataset, optional filter (field = value), stated number | `COUNT(*)` with the filter | the live count differs from the stated number, i.e. the text is stale; the edit it leads to removes the number rather than updating it (§5.4) |
| `row_version_semantics` | dataset, version field, value | value distribution | **inconclusive by design**: a probe can show the distribution, never what it means |
| `definitional` | — | none | **not checkable against data** |

Only a probe that checks the **whole** claim can return `supports`. Claim types
whose probe measures something the claim implies but not the claim itself
(`value_marks_subset`, `row_version_semantics`) return at best `inconclusive`,
so a reviewer's verification note is still required (§12) and nothing about a
value's meaning reaches agents on a share alone.

A probe has one of five verdicts: `supports`, `refutes`, `inconclusive`,
`not_checkable` (the claim is `definitional`), or `not_runnable` (no table
access, no mapping from the dataset to a registered table, over the cap, or
budget exhausted). It is stored as a **probe run** (§10) and linked to
the proposal as evidence (`evidence_kind = data_probe`).

What the verdict does:

- `refutes`: the proposal is not opened. The signal stays visible in the
  pipeline view with the refuting run attached. One of §1.1's wrong signals is
  refuted this way: "numeric columns are stored as text" is a `datatype` claim,
  and the source had been retyped.
- `supports`: the proposal opens with the run attached.
- `inconclusive` or `not_checkable`: the proposal opens marked "not verified
  against data", with the reason. A reviewer decides on the other evidence.
  Of §1.1, row 6 lands here, and so do business-meaning claims in general. So
  does the other wrong signal, "status 0 = inactive": it is a
  `value_marks_subset` claim, its probe finds every row holding 0 and flags
  `value_on_every_row`. The reviewer sees that the claim would make every
  customer inactive, and rejects it.
- `not_runnable`: the proposal opens `unverified`, never `verified`, as the
  rebuild's memory checks do when they run out of budget.

The vocabulary grows by adding a row: a claim type, a parameter schema and a
probe builder in `src/semantic/claims/`. A claim the vocabulary cannot express is
`definitional`, which is honest about what was not checked.

### 5.3 How probes run

- **Path.** `app/api/query.py::run_catalog_query`, so every guard on a
  server-side read applies: SELECT-only, RBAC, table access policies, the
  BigQuery scan cap (`bq_max_scan_bytes`), the Databricks returned-bytes cap
  (`max_bytes_per_remote_query`), and the remote-engine routing in
  `src/remote_engines.py`. Probes reuse it; they do not get a second query path.
- **Identity.** Probes run as the **verification identity**: a user an admin
  chooses (`semantic_layer.verification.identity_user_id`), the same pattern
  artifacts use for live data (`src/artifacts/query_runner.py`,
  `data_identity_user_id`). It is never a hidden super-user. If it cannot read a
  table, the probe is `not_runnable: no_table_access` and the proposal says so.
  Without a configured identity, every probe is `not_runnable` and the
  pipeline view says why.
- **SQL.** Built from the probe template. Identifiers come only from the
  effective document and the table registry and are quoted with `quote_ident`.
  Values from the claim are bound literals. No text from a signal reaches the
  query as SQL, which matters because signal text is derived from untrusted
  conversation content.
- **Output.** Aggregates only: counts, shares, and value lists only for columns
  whose distinct count is at most 20, each value truncated to 64 characters. No
  row samples. Reviewers see probe output; agents do not.
- **Cost.** Each probe is capped by the instance's existing per-query caps and by
  `semantic_layer.verification.max_scan_bytes_per_probe` (default 1 GiB),
  whichever is lower. All probes share a daily budget
  (`semantic_layer.verification.daily_probe_limit`, default 200 runs). Every run
  records bytes scanned and engine. A probe on a remote BigQuery table dry-runs
  first and is `not_runnable: over_cap` when the estimate exceeds the cap.
- **Worker.** Probes run in a LIGHT-lane worker job kind, `semantic-probe`,
  idempotent on `(proposal_id, claim_hash, effective_hash)`.

### 5.4 Volatile counts

A count that a query can compute does not belong in prose. Two mechanisms
enforce it:

1. **A lint on proposed text** (`src/semantic/volatile_counts.py`). It runs in
   code on every draft, edit-at-review and applied annotation. A number of 2 or
   more next to a countable noun (`7 instances`, `62 current opportunities`,
   `45 terms`), where the noun resolves to a dataset or a glossary term, refuses
   the text with `volatile_count`. Ordinals, dates, years, identifiers, units of
   measure and numbers inside a quoted value are allowed. The refusal names the
   fix: "count with metric `<name>`" when a metric over that dataset exists,
   otherwise "count with `SELECT COUNT(*) FROM <table> WHERE …`".
2. **A health check over source text** (`stale_counts`, opt-in,
   `semantic_layer.stale_count_check.enabled`). It finds the same patterns in the
   effective descriptions and glossary definitions, probes each one
   (`COUNT(*)` with the filter the text implies, drafted by the improvement
   agent as a `count` claim), and writes a `source_gap` signal for each count
   that differs from live. The proposal that follows **replaces** the sentence:
   it removes the number and points at the metric or the query. It never updates
   the number, which would only go stale again.

## 6. The edit artefact and how it is applied

### 6.1 The proposal

A semantic edit is an `improvement_proposals` row (M2's table, unchanged) with
`target_kind = semantic_model`. Its `action` is one of the rebuild's actions:
`create` adds an annotation, `update` replaces one, `retire` removes one. Its
payload:

```
{
  "address":        "<provenance>#<object path>/<attribute>",
  "upstream_id":    "<metastore_id or null>",
  "op":             "append_caveat" | "replace_text",
  "base_text":      "<the effective text at the address when drafted>",
  "base_hash":      "<sha256 of the source's own text at the address>",
  "base_document_hash": "<the model's content_hash when drafted>",
  "new_text":       "<the caveat, or the full replacement>",
  "claim":          {"type": "...", "params": {...}} | {"type": "definitional"},
  "probe_verdict":  "supports" | "refutes" | "inconclusive" | "not_checkable" | "not_runnable",
  "supersedes_memory_item_ids": ["..."],
  "handoff":        "none" | "export"
}
```

- `append_caveat` targets `ai_context` only. It adds one standalone sentence (or
  short paragraph) to the object's instructions. It never removes source text.
  It covers §1.1 rows 1–9.
- `replace_text` targets `description`, glossary `definition`, or a string
  `ai_context`. It replaces the whole attribute. It covers row 10 and any wrong
  upstream sentence.

Review shows the effective text before and after, rendered as a diff; the probe
runs with their SQL and results; the signals and conversations behind it; the
support count; the directive-scan result (`src/knowledge_directive_scan.py`,
because a caveat reaches agents as an instruction); and the volatile-count lint
result. Auto-approval never applies to `target_kind = semantic_model` (rebuild
§5.10, unchanged).

For a model Agnes owns (`source = manual`, or a detached model), approving
writes the edit straight into the document through `apply_manual_model`, with
the proposal's `base_document_hash` as `expected_content_hash`. That lock
compares whole-document hashes; `base_hash` is per attribute and is used only
for annotation drift (§6.3). No annotation is created
there; the rebuild's §5.10 path is unchanged. Everything below concerns
source-owned models.

### 6.2 Semantic annotations

Approving a semantic edit on a source-owned model writes a
`semantic_annotations` row (§10). An annotation is immutable once written: an
`update` writes a new row that supersedes the old one, and a `retire` changes
the status only. Every version a reader saw is therefore traceable to its
proposal and evidence, the same rule the rebuild applies to memory item
revisions.

| Status | Served | Entered when |
|---|---|---|
| `active` | yes | the proposal is applied |
| `suspended` | no | its base changed upstream, and it replaces text or its claim was not checked against data; or a re-run probe refutes it (§6.3) |
| `landed` | no (the source now says it) | the source's text at the address contains the annotation's text (§6.4) |
| `orphaned` | no | the address no longer resolves: the object was removed or renamed with no upstream id |
| `retired` | no | a `retire` proposal is applied |

### 6.3 Drift: the source always wins on change

Every sync already recomputes the document's `content_hash`. After
`import_documents` stores a model, a new step,
`src/semantic/annotations.py::reconcile_after_sync(model_id)`, re-resolves each
live annotation's address and compares the source's text there with the
annotation's `base_hash`:

- **Unchanged.** Nothing happens.
- **`append_caveat`, base changed, claim checked against data** (the last
  verdict was `supports`). The annotation stays `active` and its probe is
  re-run. A refuting re-run suspends it and opens a `retire` proposal with the
  run as evidence. The improvement agent also compares the caveat with the new
  upstream text. If they contradict, it opens a `resolve_conflict` proposal for
  a person. The caveat stays served until that is settled, because the data
  still backs it.
- **`append_caveat`, base changed, claim not checked against data**
  (`inconclusive`, `not_checkable`, or a reviewer's own verification). The
  annotation becomes `suspended` and an `update` proposal opens against the new
  base. With no data to settle a disagreement, the source wins until a person
  re-confirms.
- **`replace_text`, base changed.** The annotation becomes `suspended`, and the
  source's new text is served. An `update` proposal opens against the new base,
  drafted by the improvement agent, with the old and new upstream text as
  evidence. A newer upstream sentence is never silently overridden.
- **Address gone.** `orphaned`, and a `retire` proposal opens. An object whose
  name changed but whose `upstream_id` matches is re-addressed instead, and the
  move is audited.

Reconciling runs in the sync itself, after the document is stored and before
it is projected, so a projection never uses an annotation set that predates
the document. Suspending
and orphaning stop serving text, but they change nothing a person approved into
something else, so they need no proposal. Each one is audited and shows in
semantic-layer health (§8.3).

### 6.4 Handoff and landing

An annotation is a correction to the source. Its owner should get it.

- **Export.** `GET /api/admin/semantic-annotations/export?source=<id>` returns
  every active annotation for a source. Each entry has the address, the
  `upstream_id`, the current upstream text, the proposed text and a link to the
  proposal. The same content is available as JSON (for tooling) and as Markdown
  (for a person editing the source). Exporting sets `handoff = exported` and
  records who exported and when.
- **Notification.** When a run applies annotations to a source's models, that
  source's owners (admins, plus curators of the domains tagged to the
  connection) get one in-app notification per run, using the same rate rule as
  rebuild §5.10 step 4.
- **Landing.** `reconcile_after_sync` also checks whether the source's text at
  the address now contains the annotation's text, after normalising whitespace
  and case. For `replace_text` it checks equality. If so, the annotation becomes
  `landed` and stops being served, because the source now serves the same words.
  Landing is not a semantic change, so it needs no proposal; it is audited. If
  the upstream wording differs, the agent proposes `retire`, which a person
  confirms.
- **Health.** The semantic-layer health report counts, per source, the
  annotations that are active and not exported, exported but not landed after
  `semantic_layer.annotations.handoff_overdue_days` (default 14), suspended, and
  orphaned (§8.3).

### 6.5 Later: writing back through the source

The seam is a separate protocol, `SemanticWriteBack`, in
`src/semantic/write_back/`. The extract-only adapter contract stays as it is,
because extract-only is what makes adding a source format cheap. A write-back
implementation takes an annotation and returns a handoff reference or a typed
refusal (`revision_conflict`, `unsupported_attribute`, `not_permitted`). An
annotation it writes moves to `handoff = written` and stays `active` until the
next sync shows the change landed. Agents see the same text before and after.

Candidates, in order:

1. **Keboola Metastore.** A PATCH on the object's `(metastore_id, revision)`
   with the existing connection master token from the vault. Before building it,
   three things need an answer: whether the API supports conditional writes, and
   with what semantics (parity plan O3); what happens when the revisions diverge
   (O4, where this design recommends refusing with a 409, matching the parity
   spec's optimistic lock); and the ownership question rebuild decision 11 raised
   for Kai notes.
2. **Git.** Push a branch through the source's existing git credential helper,
   which works with any git host. Opening a pull request needs a forge API
   (GitHub, GitLab, …) and is a second, optional step.

Each implementation is off per source until an admin turns it on
(`semantic_layer.write_back.<source_type>` in `instance.yaml`). Neither is part
of this design's first release.

## 7. Distribution: how agents see an applied edit

### 7.1 One effective document

`src/semantic/effective.py` applies a model's active annotations to its parsed
document, `document_json` (`{"semantic_model": [...]}`). Every content reader
uses that parsed form; the raw YAML in `document` is served only by the export
route (below). `effective_row(row)` returns a copy of a `semantic_models` row
with `document_json` replaced by the effective document and `content_hash`
replaced by the **effective hash**. The source's own hash moves to
`document_content_hash`. The effective hash is the row's `content_hash` when the
model has no active annotations, and otherwise `sha256(content_hash + sorted
active annotation ids)`. A model without annotations is therefore served exactly
as today, hash included.

These are module functions, not repository methods. `semantic_model_repo()` is a
frozen DuckDB↔Postgres pair, and annotations are Postgres-only. On the DuckDB
app-state backend, or with the switch off, `effective_row` returns the row
unchanged.

- An `append_caveat` lands in `ai_context`. A string `ai_context` gains the
  sentence on a new line. A structured one gains it in `instructions`. A missing
  one becomes `{"instructions": "<caveat>"}`. All three are valid under the
  vendored schema, whose `AIContext` is a string or an object with
  `instructions`, `synonyms` and `examples`.
- A `replace_text` replaces the attribute.
- A glossary address resolves inside the model's own `AGNES` extension, not
  in the core document. Glossary terms are not Ossie objects; they are entries
  of the `glossary` array in the JSON string the model's `custom_extensions`
  `AGNES` entry carries in `data` (`projection.py::_glossary_entries`). The
  resolver decodes that string, edits the entry whose `term` matches (or whose
  `metastore_id` matches), and serialises it back. `src/semantic/addresses.py`
  owns this decode and re-encode, so no other code edits the extension's JSON.
- Each annotated core object (dataset, field, metric, relationship, model)
  gains an `AGNES` `custom_extensions` entry `annotations: [{id, op,
  proposal_id}]`. A glossary entry cannot carry its own extension, so glossary
  annotations are listed in the model-level `AGNES` data instead, under
  `annotations` with their `address`. Any reader can then tell which words came
  from Agnes, and a raw export can drop them.
- Validation happens when an annotation is applied (approval refuses with
  `422 effective_document_invalid`) and again when a sync reconciles (§6.3), not
  on every read.

### 7.2 Read paths

Every path that serves a model's content reads through `effective_row`. Most of
them already pass through a few choke points:

| Choke point | Serves |
|---|---|
| `app/api/semantic_models.py::_accessible_valid_documents` | the context endpoint behind MCP `get_semantic_context`; validate-query; `semantic_validation_for_query` in `app/api/query.py` and `query_hybrid.py` |
| `app/api/semantic_models.py::_accessible_valid_rows` | the bundle `agnes pull` renders its cache from; the context endpoint's `model_hashes`; Kai's workspace cache (`app/api/kai.py`) |
| `app/api/semantic_models.py::search_semantic_models` | REST search rows (MCP `semantic_model_search` strips the document) |
| `app/api/semantic_models.py::export_semantic_model` (`GET /api/semantic-models/{slug}.yaml`) | MCP `semantic_model_get`, `agnes semantic-model export` |
| `app/web/semantic_layer_view.py::model_of` | the semantic-layer browse pages and object detail |
| `app/api/v2_schema.py::_ossie_field_descriptions` | `/api/v2/schema` blank-description fill, behind MCP `schema` / `describe` and `agnes schema` / `agnes describe` |
| `src/claude_md.py::_semantic_layer_models` | CLAUDE.md, persona and data-overview semantic sections |
| `connectors/sharepoint/facts_extraction.py::_ontology_models` | the ontology given to claim extraction |
| the two sync sites, `src/semantic/importer.py::import_documents` and `connectors/keboola/semantic_layer.py::sync_semantic_layer` | projection into `metric_definitions`, `glossary_terms`, `column_metadata` |

The export route promises the stored YAML byte for byte, with the hash as its
`ETag`. It keeps that promise for a model with no active annotations. For an
annotated model it serves the effective document re-serialised as YAML, with
the effective hash as `ETag`, so an agent reading through `semantic_model_get`
sees the caveats. `?layer=source` returns the stored bytes and is limited to
reviewers (below).

When a model's annotation set changes, the projection is re-run so that
`glossary_search`, `metric_get` and the catalog see the change. It is re-run for
the model's whole `(source, source_ref)` scope, never for the one model: the
projection owns that whole scope, and projecting one sibling alone would prune
the others' metric and glossary rows. The importer already handles this by
merging every valid sibling document before it projects
(`src/semantic/importer.py:294-308`). That merge is extracted into one helper,
`project_source_scope(source, source_ref)`. It merges the siblings' **effective**
documents, keeps the importer's `partial` rule (an invalid or detached sibling
makes the projection partial), and is called by both the importer and the
annotation apply path.

The `agnes pull` cache stamps each file's header with the model's hash
(`src/semantic/cache_render.py`, `content_hash`), and `agnes semantic-model
cache-status` compares that header with the context endpoint's
`model_hashes` (`app/api/semantic_models.py:1650`). Both switch to
`effective_hash` together. Otherwise every annotated model would report a
change after each cache expiry, or an annotation change would never make the
cache stale. The document's own `content_hash` stays available, unchanged, for
the optimistic lock on `apply_manual_model`.

One reader needs a fix to carry caveats at all. `get_semantic_context`'s compact
form lists datasets, metrics and relationships, not fields
(`src/semantic_context.py:127-140`). It summarises each one as its
`description` when present, and otherwise its `ai_context` (`:56`). So a caveat
on a described object, or on any field, would never reach the compact form. The
compact entry for a dataset therefore gains a `caveats` list. It holds the
dataset's own annotated caveats plus each of its fields' caveats, prefixed with
the field name (`"close_date: …"`). Metric and relationship entries gain their
own `caveats` the same way. The full form needs no change, because it returns
the effective `ai_context` as is.

So that a new reader cannot bypass annotations, the rule is enforced in
structure, not in prose. A static guard (`tests/test_semantic_effective_reads.py`)
walks every production function that reads `document_json` or a row's
`document` key. It fails unless the function calls an `effective_*` helper or is
listed, with its reason, in the guard's allowlist of raw readers. Raw readers
are sync and source management, admin edit routes, prune and coverage bookkeeping,
and functions that only receive rows a caller has already made effective.

`GET /api/semantic-models/{slug}.yaml` takes `layer=effective|source` (default
`effective`), and so does MCP `semantic_model_get`. `layer=source` is limited to
reviewers (admins, and curators of a domain tagged to the model's connection).
A reader with model access gets `403 source_layer_restricted`. The same rule
covers `base_text` wherever it appears (proposal payloads, the annotation list,
the export). Otherwise a `replace_text` that removed a wrong or sensitive
upstream sentence would still hand it to anyone who asked for the source
layer. Annotations are not a redaction control: text that must not be shown
has to be removed upstream. This rule only stops Agnes from re-serving what a
reviewer replaced. The model view in the web UI marks annotated text
with an "Added in Agnes" badge that links to the proposal.

### 7.3 Corporate memory is not involved

An applied semantic edit produces no memory item and nothing in `km_*.md`. Agents
find it where they already look for how to read a dataset. That avoids the
two-copies problem of §1.2, and it means `distribution_mode` (which the rebuild
deletes) never gates a data caveat.

## 8. Retiring the stopgap

### 8.1 Going forward

A semantic proposal may name `supersedes_memory_item_ids`. These are memory
items that carry the same caveat, because a stopgap was created (§4.3, rebuild
§5.10) or because the improvement agent found an overlapping item while
grouping. When such a proposal is applied, the improvement agent opens a
proposal on each named item: `retire` if the item holds only superseded caveats,
`update` with those caveats removed if it holds others too. The rebuild's rule
holds: retirement is never automatic.

### 8.2 The existing stopgap on `<instance>`

The stopgap there is a legacy `knowledge_items` row, approved and required. The
rebuild's cutover imports it as a `memory_items` row with `legacy` provenance
(rebuild §6). After that:

1. An admin runs `agnes admin semantic findings from-memory-item <id>` (the REST
   route is in §9). Each caveat in the item's statement becomes an admin finding
   (§4.4) that carries `supersedes_memory_item_ids = [<id>]`.
2. Each finding is resolved, probed and proposed as normal, so the caveats are
   re-verified against today's data rather than copied over.
3. As the proposals are applied, §8.1 opens the `update` and then `retire`
   proposals on the item.

Until this design's first slice ships, the stopgap item stays required, and
`distribution_mode` stays `admin_curated` on that instance.

### 8.3 Health

`compute_semantic_layer_health` gains these findings, each mutable through the
existing `semantic_health_mutes` scopes:

- `annotations_suspended`: per model, with the proposal to re-draft;
- `annotations_orphaned`;
- `annotations_handoff_overdue`: active, and either not exported, or exported
  and not landed within the window;
- `annotation_invalid`: the effective document failed validation;
- `stale_counts`: from §5.4;
- `memory_items_compensating`: memory items with `compensates_for` whose table
  now has a model.

## 9. Surfaces

Every new route has an audit posture (`src/audit_posture.py`), a catalogued
action, a CLI command, an MCP classification and a `docs/api-reference.md`
entry, per the `CONTRIBUTING.md` sync-map. Every route is Postgres-only and
answers `501 requires_postgres_backend` on the DuckDB app-state backend.

### 9.1 Review

Semantic edits are reviewed in the rebuild's one proposal queue and its routes
(`/api/memory/proposals*` in M2, whatever their final name). This design adds no
second review queue. It adds:

- the `target_kind=semantic_model` filter;
- the payload renderer (§6.1);
- a `retarget` action (§4.2), which carries the evidence over and is gated like
  approve;
- reviewer rights: admin, or a curator of a domain tagged to the model's
  connection (rebuild decision 3).

### 9.2 New routes

| Route | Gate | Purpose |
|---|---|---|
| `POST /api/admin/semantic-findings` | admin or curator | submit a finding (§4.4) |
| `POST /api/admin/semantic-findings/from-memory-item/{item_id}` | admin | split a stopgap item into findings (§8.2) |
| `POST /api/admin/semantic-probes/preview` | admin or curator | run one claim's probe and return the verdict, storing no proposal (counts against the daily budget) |
| `GET /api/admin/semantic-probes?proposal_id=` | admin or curator | probe runs for a proposal |
| `GET /api/admin/semantic-annotations` | admin or curator | list with status and handoff, filterable by source and model |
| `GET /api/admin/semantic-annotations/{id}` | admin or curator | one annotation, its versions and proposal |
| `GET /api/admin/semantic-annotations/export` | admin | handoff export (§6.4) |
| `GET /api/semantic-models/{id}/annotations` | model read access | the annotations a reader of the model is shown: address, op, text, proposal link; never `base_text` |
| `GET /api/semantic-models/{slug}.yaml?layer=` | model read access; `layer=source` reviewers only | existing route, new parameter (§7.2) |

Retiring an annotation goes through a `retire` proposal, not a route of its own.

### 9.3 CLI

- `agnes admin semantic findings submit|from-memory-item`
- `agnes admin semantic probes preview|list`
- `agnes admin semantic annotations list|show|export`
- `agnes semantic-model export --layer source|effective`
- `agnes semantic-model annotations <id>`

Review uses the rebuild's `agnes admin memory proposals …`, with
`--target semantic_model`.

### 9.4 MCP

Read-only, except that writing a signal is allowed, as in the rebuild:

- `semantic_model_get` gains `layer`.
- `get_semantic_context` carries `caveats`.
- `flag_semantic_issue` gains optional `target` (an address or entity names) and
  `proposed_text`, and writes a signal as well as the feedback row (§4.4).
- No MCP tool approves, applies, retires or runs a probe. An agent must not
  grade or land its own changes, and probes spend the instance's query budget.
  Findings, probes and annotations are classified `_EXEMPT` with that reason.

### 9.5 Web

- The rebuild's improvement page (`/admin/improvement`, React). Its *Source
  gaps* section lists semantic proposals and annotations by source and model,
  with status, handoff and probe verdicts, and offers the export.
- The semantic model view: "Added in Agnes" badges, and a toggle between the
  source and effective layers.
- `/admin/semantic-layer` health: the findings in §8.3.
- User docs: the semantic-layer page under `app/user_docs/` explains annotated
  text and the badge, in the PR that switches the feature on.

### 9.6 Audit actions (`src/audit_events.py`)

| Action | Written when |
|---|---|
| `semantic_finding.submit` | a finding is submitted, directly or from a memory item |
| `semantic_probe.run` | a probe runs, with the verdict, bytes scanned and the identity used |
| `semantic_annotation.apply` | a proposal writes an annotation |
| `semantic_annotation.supersede` | an `update` replaces an annotation |
| `semantic_annotation.retire` | a `retire` proposal is applied |
| `semantic_annotation.suspend` | drift suspends an annotation (§6.3) |
| `semantic_annotation.orphan` | an annotation's address stops resolving |
| `semantic_annotation.readdress` | an annotation is re-addressed through its upstream id |
| `semantic_annotation.land` | the source now serves the annotation's text |
| `semantic_annotation.export` | a handoff export is downloaded |
| `improvement_proposal.retarget` | a reviewer changes a proposal's target (owned by the rebuild's catalogue if it adds one) |

All of them go through `log_safe`. None records probe output values, only
verdicts and counts.

## 10. Data model

All new state is Postgres-only Alembic revisions, under the A3 ratchet, reached
through `*_repo()` factories registered with the `PG` backend only.

| Table | Columns |
|---|---|
| `semantic_annotations` | `id`; `model_source`, `model_source_ref`, `model_slug` (provenance, not a foreign key, so an annotation outlives a pruned model as `orphaned`); `address`; `upstream_id`; `op`; `text`; `base_hash`; `base_upstream_revision`; `status`; `proposal_id`; `supersedes_id`; `handoff` (`none` / `exported` / `written`), `handoff_ref`, `handoff_at`, `handoff_by`; `created_by`, `created_at`, `status_changed_at` |
| `semantic_probe_runs` | `id`; `proposal_id` (nullable for a preview), `annotation_id` (nullable); `claim_type`, `claim_params` (JSONB), `claim_hash`; `effective_hash`; `sql_text`; `identity_user_id`; `engine`; `verdict`, `verdict_reason`; `result` (JSONB, aggregates only); `bytes_scanned`; `ran_at` |

One partial unique index allows only one `active` or `suspended` annotation per
`(model_source, model_source_ref, model_slug, address, op = replace_text)`.
Several `append_caveat` annotations may share an address.

`memory_signals` gains no columns. An admin finding is a row with source
`admin_finding`, and the target address travels in its `entities`.
`semantic_feedback` gains a nullable `signal_id`. `memory_items` gains a nullable
`compensates_for` (rebuild §5.10 already describes it; this names the column).

## 11. Proposed amendments to the rebuild spec

The rebuild spec's single writer is the KIO session (PR #3273). This design does
not edit that spec. These six amendments were proposed there and **adopted on
2026-10-08** (commit `ed59a2581d`, decision row 17 of the rebuild spec). Row 17
records that amendment 1 still needs sign-off from the semantic layer's owner on
this PR, because it changes how source-owned models behave.

1. **§5.10 step 3 (Apply).** For a source-owned model, approving writes a
   semantic annotation (this design, §6). A pull request against a git-bound
   source and a `semantic_feedback` row are no longer the apply step. The handoff
   (§6.4) replaces them, and source write-back moves to a later handoff route
   (§6.5). The memory-item stopgap stays only for tables that no model covers
   (§4.3).
2. **§5.10 step 2 (Proposal).** A semantic proposal carries a typed claim and a
   data probe (§5) in place of a memory check. A refuted claim opens no
   proposal. Memory checks may later run with a candidate annotation applied to
   the effective document, the semantic equivalent of the §5.4 candidate
   overlay. That is not needed for the first release.
3. **§5.3.** The improvement agent applies the routing rule of §4.2 and records
   `supersedes_memory_item_ids` (§8.1).
4. **§6.** `target_kind` takes one value for the whole semantic layer,
   `semantic_model`, and the object type lives in the address. That replaces the
   three values `semantic_model`, `metric` and `glossary`. Glossary terms and
   metrics are objects of the model document, and one apply path serves all
   three.
5. **§7.** The *Source gaps* section shows annotation status and handoff
   (§9.5), and the review queue gains `retarget` (§9.1).
6. **§4 / `GLOSSARY.md`.** Add **Semantic Annotation** and **Data Probe** (§13).

## 12. Slices

Each slice ships behind the switch `semantic_annotations`
(`semantic_layer.annotations_enabled`, off by default; a `Switch` in
`app/switches.py`). With the switch off, `effective_document` returns the
source's document unchanged and no proposal of this target kind is opened.
Stored annotations are kept, so turning the switch off and on again is safe.

1. **Effective document and annotations.** `semantic_annotations`,
   `src/semantic/addresses.py`, `src/semantic/effective.py`, every choke point in
   §7.2 moved to it with the static guard, the compact-context `caveats` fix,
   both sync sites projecting effective documents, the scope re-projection on
   apply, admin findings, apply and reject from M2's review queue (with a
   `target_kind` filter), and the volatile-count lint. Probes do not exist yet,
   so every finding is `unverified`. Approving one requires the reviewer's
   verification note, which says how they checked it or why it is not checkable
   against data (goal 2). This is how §1.1's admin verified by hand. Approval
   without a note answers `422 verification_note_required`, and the note is
   stored as the proposal's `decision_note`. The drift rule of §6.3 is in this
   slice too: with no probes, every annotation is in the "not checked against
   data" branch, so any change to its base suspends it, and an address that no
   longer resolves orphans it. This alone fixes §1.2's blocker. Two limits keep
   the slice small. Only admins review semantic proposals; curators come with
   slice 4, which needs the domain tags anyway. Findings target source-owned
   models only (`422 model_not_source_owned`); proposals against an Agnes-owned
   model (§6.1) also come with slice 4, when the pipeline can produce them.
   Depends on M2.
2. **Probes.** `semantic_probe_runs`, the claim vocabulary, the verification
   identity and budgets, preview. A probe `supports` verdict then replaces the
   reviewer's note as the default, and the note stays required for anything a
   probe did not support.
3. **Sync reconcile.** The data-backed drift branch (re-probe, contradiction
   check), landing, re-addressing, the health findings, export and
   notification.
4. **Routing in the improvement agent.** §4.2, `flag_semantic_issue` → signal,
   `supersedes_memory_item_ids`, stopgap conversion (§8.2). Depends on M2b.
5. **Stale-count check** (§5.4, part 2).
6. **Write-back routes** (§6.5), each after its open question is settled.

## 13. Vocabulary

Proposed for `GLOSSARY.md` (in a new *Semantic Layer* area). They are added by
the first implementation PR, not by this design PR. That is the rebuild spec's
rule (its §4: the terms describe shipped behaviour, so they land with it).
These names are also still under review here, and a term added to the glossary
before review settles it would have to be renamed there too:

- **Semantic Annotation**: Agnes's own addition to, or correction of, one
  attribute of one object in a semantic model that a source owns. It is kept
  apart from the source's document, shown to every reader of the model with its
  origin labelled, and stops being shown when the source's text changes under it
  or the source adopts it. _Avoid_: override, patch, local edit, annotation
  (alone; a Session Annotation is a different thing).
- **Data Probe**: a fixed, read-only query that checks one typed claim about a
  dataset's values (a placeholder value, a constant column, an unmatched
  vocabulary) and returns a verdict with aggregate evidence. _Avoid_: check
  (alone; a Memory Check is different), test, validation.
- **Effective document**: a semantic model's document as readers receive it,
  meaning the source's document with its active Semantic Annotations applied.
  _Avoid_: merged model, overlay.

The memory-rebuild term **Improvement proposal** is reused unchanged.

## 14. Testing

- **Structure.** The static guard of §7.2 (no direct document reads outside the
  allowlist). A contract test that every reader in §7.2 returns an applied
  caveat for an annotated model and the source's text with the switch off.
- **Schema.** `effective_document` output validates for every `ai_context`
  shape (absent, string, structured) and for both ops. A deliberately invalid
  annotation is withheld and reported.
- **Sync.** Against recorded source documents: an unchanged base keeps an
  annotation; a changed base suspends any annotation whose claim was not
  checked against data, which in slice 1 is every annotation; from slice 3, a
  changed base under a data-backed `append_caveat` keeps it active and re-probes
  it; a removed object orphans; a renamed object
  with an upstream id re-addresses; upstream adopting the text lands it; a sync
  that prunes the model leaves the annotations `orphaned`, never deleted; a
  `safe_prune` empty run changes nothing.
- **Probes.** One DuckDB fixture per claim type with a supporting case and a
  refuting case. These include §1.1's two wrong signals: a column retyped from text
  to numeric (`datatype` refutes), and a status column where every row holds 0
  (`value_marks_subset` is `inconclusive` with `value_on_every_row`, never
  `supports`). A `value_marks_subset` case with a share between 0 and 1 must
  also come back `inconclusive`. Identifier quoting, with
  hostile names. Bound literals, with hostile values. The per-probe cap, the
  daily budget, `no_table_access`, and a missing identity.
- **Volatile counts.** The three §1.1 phrasings are refused. Dates, years,
  ordinals, identifiers, units and quoted values pass. The refusal names a
  metric when one exists.
- **End to end.** With a real Postgres and a recorded LLM, the path runs: admin
  finding → probe `supports` → proposal → approval → annotation. Then a
  different user's `get_semantic_context` and `agnes pull` cache both carry the
  caveat. A memory item named in `supersedes_memory_item_ids` gets a `retire`
  proposal.
- **Backend.** Every new route answers the typed `501` on DuckDB app-state, and
  appears in the parity sweep's `_PG_ONLY_ROUTE_EXEMPTIONS` with a reason.

## 15. Constraints check

- **On-prem parity.** No cloud-provider service. Probes run on the existing
  query path against whatever engines the customer connected. Annotations work
  for every source type, including upload and git, and need no Keboola
  connection. Write-back (§6.5), when built, is per source and off by default.
  The design adds no outbound destination; a write-back route would add one row
  to `docs/on-prem-deployment.md` Appendix A when it is built.
- **Runtime configuration.** The switch above, plus `instance.yaml` keys in a
  new editable `semantic_layer` section, declared in `_KNOWN_FIELDS` and
  classified in `_SECTION_BASELINE_EFFECT`, all read on every call:
  - `verification.identity_user_id`;
  - `verification.max_scan_bytes_per_probe`;
  - `verification.daily_probe_limit`;
  - `stale_count_check.enabled`;
  - `annotations.handoff_overdue_days`;
  - `write_back.<source_type>` (§6.5, later).

  There is no new environment variable and no new secret: a write-back route
  reuses the connection's vaulted credential.
- **A3.** Two new tables, Postgres-only. One nullable column each on
  `semantic_feedback` and `memory_items`, both already Postgres-only. No DuckDB
  repository, no `src/db.py` step.
- **No customer data.** This spec and its fixtures use generic table and column
  names. Probe results live only in the instance's own Postgres and are shown
  only to reviewers.

## 16. Open questions

1. **Verification identity.** The design uses an admin-chosen service account,
   as artifacts do. The alternative is the reviewing admin's own identity, which
   needs no setup but makes a probe's result depend on who opened the proposal.
   Recommendation: the service account, with a clear `not_runnable` when it is
   unset.
2. **Annotations on Agnes-owned models.** Writing the edit into the document
   (§6.1) keeps one mechanism per ownership. Using annotations everywhere would
   make the history uniform, at the cost of a second way to edit a model Agnes
   already owns. Recommendation: document edits for Agnes-owned models.
3. **Fuzzy landing.** Landing is detected only on contained or equal text. Should
   the improvement agent judge paraphrases, which would be cheaper for reviewers
   but is model judgement on a step that stops serving text? Recommendation: no.
   A paraphrase produces a `retire` proposal for a person.
4. **Metastore write semantics** (parity plan O3, O4) gate §6.5's first route
   and nothing else.
