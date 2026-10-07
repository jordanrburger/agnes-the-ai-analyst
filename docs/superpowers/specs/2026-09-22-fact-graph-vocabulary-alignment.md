# Fact graph — vocabulary alignment

**Date:** 2026-09-22
**Status:** proposal (stage 1). Nothing is implemented. Stage 2 is the
mechanical change and does not start until this is agreed.
**Subsystem:** the fact graph over Collections
([2026-08-27-fact-graph-over-collections-design.md](2026-08-27-fact-graph-over-collections-design.md)).

## 1. The problem

Agnes's graph names two things the opposite of the way the knowledge-graph
industry names them.

**`facts` holds entities.** The table's columns are literally `(id, type)`.
In RDF, Wikidata and property-graph vocabulary alike, a node is an *entity*
or a *resource*; the *assertion about it* is the fact. Agnes calls the node a
"fact" and calls the assertion a "claim" — inverted at the root, and the root
is the table name.

**`subject` means "a node or an edge".** `_subject_status`, `subject_kind`,
`subject_id` ([facts_pg.py](../../../src/repositories/facts_pg.py)) and the
design doc's §2 all use it for the union of the two. In RDF, "subject" is
specifically the first position of a triple. The reuse actively misleads
anyone arriving with KG background — which, for this subsystem, is most of
its intended audience.

Everything else surveyed maps cleanly and is **out of scope** (§4).

## 2. The mapping

### 2.1 What the head noun should be

The brief proposed `facts` → `entities`. **Recommend `nodes` instead**, for
two independent reasons.

**`entity` is already taken in Agnes, prominently.** It means a Store / Flea
Market entity: the `store_entities` table, `store_entity_votes`,
`store_lint_entity_state`, ten `/api/store/entities/*` routes, `agnes store`
CLI commands, and 353 occurrences in
[app/api/store.py](../../../app/api/store.py). An `entities` table beside
`store_entities`, and `/api/entities` beside `/api/store/entities`, would
trade a wrong name for a colliding one — a reader could not tell which
subsystem a bare "entity" belongs to.

**`node` is the accurate term for the model Agnes actually implements.**
This is a *property* graph, not an RDF triple store: nodes and edges are
both typed, both carry `attrs`, and an edge is a first-class subject with
its own surrogate id and its own evidence. The property-graph vocabulary
(Neo4j, TinkerPop, Gremlin, Cypher) for that is node/edge. "Entity" is
RDF/Wikidata's word for a *different* data model. Choosing `nodes` is not a
compromise to dodge the collision — it is the more precise of the two.

It is also, quietly, what the codebase already says:

- the producer wire contract already ships `{"nodes": [...], "edges": [...]}`
  (design doc §7.0) — the schema is the thing that disagrees, not the wire;
- `edges` is already the sibling table name, so `nodes`/`edges` closes the
  pair;
- `node` appears 131× in `facts_pg.py` and 62× in the SharePoint producer,
  and `_resolve_alias()` already takes a parameter called `node_id`;
- `fact_type_map`'s own docstring reads *"every fact (node) type AND every
  edge (relationship) type"* — the code is already glossing its own name.

### 2.2 What the union of node-and-edge should be called

`subject` → **`element`**. In TinkerPop, `Element` is precisely the base type
of `Vertex` and `Edge`; it is the standard word for this union. (Neo4j calls
it "entity", which is a second reason not to spend "entity" on nodes.)
`graph_object` is a coinage with no standard behind it.

Worth stating plainly, because it affects how much churn is justified:
**`subject` is more defensible than `facts` is.** A claim genuinely is *about*
its subject, and RDF reification has an `rdf:subject`. The indefensible part
is narrower — `subject_kind ∈ {'fact','edge'}` is a *type discriminator*
named after a triple position. So this half of the rename is the one to cut
first if the reviewer wants to reduce scope.

### 2.3 Full mapping table

Legend — **I** = internal only, no caller outside this repo can observe it;
**W** = wire-visible, something outside this repo breaks.

| # | Now | Proposed | | Notes |
|---|---|---|---|---|
| **Schema — tables** |
| 1 | `facts` | `nodes` | I | |
| 2 | `fact_aliases` | `node_aliases` | I | |
| 3 | `fact_alias_sources` | `node_alias_sources` | I | |
| 4 | `fact_collection_membership` | `node_collection_membership` | I | |
| 5 | `fact_collection_type_counts` | `node_collection_type_counts` | I | |
| 6 | `fact_collection_stats` | `graph_collection_stats` | I | counts nodes *and* edges — `graph_`, not `node_` |
| 7 | `facts_ingest_runs` | `graph_ingest_runs` | I | |
| 8 | `facts_llm_cache` | **unchanged** | — | extraction-stage cache, not a graph table — see §4 (corrected during stage 2; the original proposal renamed this, contradicting its own rule) |
| 9 | `edges` | `edges` | — | **unchanged** |
| 10 | `claims` | `claims` | — | **unchanged** (§4) |
| 11 | `corrections` | `corrections` | — | **unchanged** |
| 12 | `edge_collection_membership` | `edge_collection_membership` | — | **unchanged** |
| **Schema — columns** |
| 13 | `claims.fact_id` | `claims.node_id` | I | |
| 14 | `node_aliases.fact_id` | `node_aliases.node_id` | I | |
| 15 | `node_collection_membership.fact_id` | `.node_id` | I | |
| 16 | `corrections.subject_kind` | `corrections.element_kind` | I | values change too — see 27 |
| 17 | `corrections.subject_id` | `corrections.element_id` | I | |
| **Python** |
| 18 | `src/repositories/facts_pg.py` | `graph_pg.py` | I | |
| 19 | `src/models/facts.py` | `src/models/graph.py` | I | |
| 20 | `FactsPgRepository`, `facts_repo()` | `GraphPgRepository`, `graph_repo()` | I | `_REGISTRY` key `facts` → `graph` |
| 21 | `Fact`, `FactAlias`, `FactAliasSource` | `Node`, `NodeAlias`, `NodeAliasSource` | I | |
| 22 | `FactNotFound` | `ElementNotFound` | I | |
| 23 | `FactsQueryTimeout` | `GraphQueryTimeout` | I | |
| 24 | `_subject_status`, `_subject_kind` | `_element_status`, `_element_kind` | I | |
| 25 | `count_visible_facts_*`, `merge_facts`, `split_fact`, `collection_facts_summary`, `corpus_facts_version` | `…_nodes_…` / `merge_nodes` / `split_node` / `collection_graph_summary` / `corpus_graph_version` | I | |
| **MCP tools** |
| 26 | `fact_search`, `fact_type_map`, `fact_facets`, `fact_neighbors`, `fact_claims`, `fact_edges` | `graph_search`, `graph_type_map`, `graph_facets`, `graph_neighbors`, `graph_claims`, `graph_edges` | **W** | `graph_`, not `node_`: three of the six are not node-scoped (`_edges` lists edges, `_claims` takes a node *or* edge id, `_type_map` lists both type families). Naming them `node_*` would repeat the category error being fixed. |
| **REST** |
| 27 | `/api/facts/*` | `/api/graph/*` | **W** | incl. `…/corrections/{kind}/{id}`, where `kind`'s **values** go `fact`\|`edge` → `node`\|`edge` |
| 28 | `POST /api/facts/neighbors` body `subject_id` | `element_id` | **W** | same field on MCP `graph_neighbors` |
| 29 | `GET …/corrections` response `subject_kind`/`subject_id` | `element_kind`/`element_id` | **W** | |
| 30 | run-report `subjects_created` / `subjects_deleted` | `elements_created` / `elements_deleted` | **W** | ingest response body |
| 31 | ingest body `{documents, full_documents, nodes, edges}` | **unchanged** | — | already correct — the producer needs no change here (§4) |
| **CLI** |
| 32 | `agnes facts search\|type-map\|facets\|neighbors\|edges\|claims` | `agnes graph …` | **W** | |
| 33 | `agnes admin facts stats rebuild` | `agnes admin graph stats rebuild` | **W** | |
| **Config** |
| 34 | `facts.enabled`, `AGNES_FACTS_ENABLED` | `graph.enabled`, `AGNES_GRAPH_ENABLED` | **W** | operator-visible; read both, prefer new (§5) |
| 35 | `facts.visibility_mode`, `AGNES_FACTS_VISIBILITY_MODE` | `graph.visibility_mode`, … | **W** | as above |
| 36 | `extraction.facts.*` | **unchanged** | — | names the extraction *stage*, not the graph (§4) |
| **Prose** |
| 37 | "claim" in docs | "claim (statement)" on first use per doc | — | gloss only, no identifier changes |

## 3. Internal vs externally visible — stated plainly

**Internal only (rows 1–25).** Table names, column names, Python
identifiers, module paths. Nothing outside this repo reads the Postgres
schema or imports these modules. These are free, modulo the deploy window
(§5).

**Externally visible (rows 26–35).** Each breaks a real caller:

| Surface | Who breaks |
|---|---|
| MCP tool names | Every LLM in an agent sandbox (the names are pinned in [docs/agent-workspace-prompt.md](../../agent-workspace-prompt.md)); `chat.js` keys its tool-call labels off the exact strings (`fact_search: "Searched the knowledge graph"`, +22 refs) and would silently fall back to generic rendering; any third-party MCP client; stored eval tool-chain traces (`tests/test_eval_tool_chain.py`, `scripts/eval/metrics.py`) |
| `/api/facts/*` | **The external producer repo** — `POST /api/facts/ingest` is its only write path. Also the four `scripts/e2e/unstructured/*.py` probes and any `agnes` CLI already installed on an analyst laptop |
| Correction path `{subject_kind}` values | Any stored admin tooling calling `PUT /api/facts/corrections/fact/<id>` |
| CLI verbs | Analyst muscle memory and any scripts; an installed CLI keeps working against its own server version only |
| Config keys | Every `instance.yaml` and every `.env` on a live instance with the feature on |

Audit action strings (`facts.search`, `facts.ingest`, …,
[src/audit_events.py](../../../src/audit_events.py)) are a **fourth**
category: renaming them is trivial — `LEGACY_ALIASES` exists for exactly
this and already carries one precedent (`co_session_fork`) — but historical
`audit_log` rows keep the old strings forever. Proposed: rename the
`CATALOG` keys, add the six `LEGACY_ALIASES` entries, leave history alone.
Note that `mcp_tool.*` is a `DYNAMIC_ACTION_PREFIXES` entry, so renaming the
MCP tools changes `mcp_tool.fact_search` → `mcp_tool.graph_search` in new
audit rows automatically, whether or not we touch the catalog.

## 4. What deliberately does not change

- **`claim`** — defensible as the brief says. Wikidata's "statement" is
  closer and the NLP fact-verification literature does say "claim"; both
  senses point at the same object. Glossed as "statement" on first use in
  prose (row 37), no identifier churn.
- **`claim.attrs`** ≈ value + qualifiers. **`claim.quote` + `corpus_file_id`**
  ≈ Wikidata "reference" / PROV-O provenance. **`claim.corpus_id`** ≈ a named
  graph. **`audience`** ≈ a security label. All correct; left alone.
- **`edges`** — already right, and renaming it to `relationships` would
  churn the one table that needs no defence.
- **`corrections`** — a human verdict on an element. Not a KG term, and no
  KG term fits better.
- **The producer ingest body** (row 31). It already says `nodes`/`edges`.
  The single most valuable property of choosing `nodes` is that the
  producer's *payload* needs no change at all — only its URL moves, and
  that is covered by an alias (§5).
- **The whole extraction stage keeps `facts` vocabulary** — `extraction.facts.*`
  config (row 36), `facts_llm_cache` + `facts_prompt` (their repositories,
  models and `_REGISTRY` keys), `connectors/sharepoint/facts_extraction.py`,
  `facts_prompt.py`, the `sharepoint-facts-extraction` job kind, and every
  `facts_pass_*` / `facts_job*` / `facts_progress` / `FACTS_EXTRACT*`
  identifier. These name the pipeline that *produces* the graph, which is a
  different concern; renaming them would suggest a coupling that does not
  exist. The boundary rule: **the graph is renamed, the stage that fills it
  is not.** The only thing `facts_extraction.py` changes is the URL it POSTs
  to.
- **Historical `audit_log` rows** (§3).

## 5. Migration and rollout cost

### 5.1 The deploy window is real, and views close it

Role-split instances upgrade by a sequential `/readyz`-gated **rolling
recreate** ([scripts/ops/agnes-auto-upgrade.sh:764](../../../scripts/ops/agnes-auto-upgrade.sh),
:1038): the one-shot `migrate` service runs first, then worker/gateway/api
replicas are replaced one at a time. So the **old image serves traffic
against the new schema** for the length of the rollout. A bare
`ALTER TABLE facts RENAME TO nodes` would 500 every fact-graph read and
every ingest for that window.

Closed with auto-updatable compatibility views — one per renamed table,
restoring both the old table name and the old column names via `AS`.
**Verified empirically against PostgreSQL 16.11**, including the case that
looked most likely to fail:

| Old image's operation, run through a compat view | Result |
|---|---|
| `SELECT` / plain `INSERT` / `DELETE` | works |
| `SELECT`/`UPDATE` of a column renamed via `AS` | works |
| `INSERT … ON CONFLICT (type, natural_key) DO UPDATE` | works |
| `INSERT … ON CONFLICT (COALESCE(fact_id, edge_id), corpus_file_id, quote_hash) DO NOTHING` — inference against the **functional** unique index, through the view | works, **and still dedups** (1 row, not 2) |

That last row is the one that decides the design: `add_claim()`'s upsert is
the hot write path, and it infers a functional index. It resolves correctly
through the view, so no expand/contract dual-write column dance is needed
anywhere.

### 5.2 Two revisions, one release apart

- **Revision A** (ships with the rename): renames rows 1–17, renames the
  indexes and constraints that carry the old names (`idx_facts_type`,
  `idx_claims_fact_id`, `ck_claims_fact_xor_edge`,
  `uq_claims_subject_file_quote`, …), and creates one compatibility view per
  renamed table. Pure metadata in Postgres — no table rewrite, no lock held
  for data.
- **Revision B** (next release): `DROP VIEW` ×8. Nothing else.

`downgrade()` bodies are required and round-tripped by
`test_full_chain_roundtrip` / `test_pairwise_roundtrip`; both revisions are
trivially reversible. No `rename_table` precedent exists in the 154 existing
revisions, so this is a first — worth a reviewer's eye on Revision A
specifically.

**A3 ratchet: clear.** Renaming the `_REGISTRY` key (row 20) does not trip
the PG-first ratchet. `tests/test_repository_registry_pg_first_ratchet.py`
pins only *DuckDB-backed* keys (`_FROZEN_DUCKDB_REGISTRY_KEYS`), and the
fact graph is PG-only — it landed after the freeze and has no DuckDB
sibling. Renaming a PG-only key is invisible to every ratchet test. Both
revisions are Alembic-only with no `src/db.py` ladder step, as A3
requires.

### 5.3 Wire-break softening (one release)

- **MCP**: the six old names stay registered and callable but are removed
  from `FOUNDATION_TOOL_NAMES` / `tools/list`, so nothing advertises them and
  a stale caller still works. *Needs verification in stage 2 that the tool
  registry supports registration-without-listing; if it does not, the
  fallback is a hard rename and this row gets louder in the changelog.*
- **REST**: old paths re-registered on the same handlers with
  `include_in_schema=False`. Trivial in FastAPI.
- **CLI**: `agnes facts` kept as a hidden alias of `agnes graph`.
- **Config**: switches read `graph.*` then fall back to `facts.*` (and
  `AGNES_GRAPH_*` then `AGNES_FACTS_*`), preferring the new key, with a
  one-time startup warning naming the old one. Same shape as the existing
  `ui_layout` tolerate-and-warn precedent.
- **Correction `kind` values**: accept `fact` as an input alias for `node`;
  always emit `node`.

### 5.4 Churn

Word-boundary accurate (`\b(facts?|fact_…)\b`, so `artifact` / `artefact` /
`factory` / `default_factory` are excluded):

| | files |
|---|---|
| shipped code (`src/ app/ cli/ connectors/`) | 233 |
| tests | 233 |
| docs | 88 |
| scripts (e2e + eval) | 24 |
| **total** | **~578** |

Plus 616 `subject_kind`/`subject_id` occurrences, of which only the
fact-graph ones move — "subject" has at least four unrelated meanings in
this repo (email subject in `src/db.py`, access-policy subject, audit
subject, Store "subject matter").

**Two mechanical hazards for stage 2**, both real:

1. A naive `s/fact/node/` corrupts `factory` (357), `artifact` (207),
   `default_factory` (161), `artifacts` (153), `artefacts` (38),
   `agent_artifacts` (32). The rename must be identifier-scoped, never a
   substring sweep.
2. A naive `s/subject/element/` corrupts the four unrelated `subject`
   meanings above. It must be scoped to fact-graph files *and* to the
   specific identifiers.

Stage 2 should therefore be a scripted, reviewable rename (explicit
identifier list, applied per-file) rather than a global regex — and the
sync-map coupling in [CONTRIBUTING.md](../../../CONTRIBUTING.md) means the
triple surface (REST × CLI × MCP) has to move in one commit.

## 6. Timing — this is the cheap moment, and it is closing

Two facts make now materially cheaper than later:

1. **The subsystem is four weeks old** (first commit `2a6e0476b5`,
   2026-08-27) and the `facts` feature flag is **off by default**
   (`AGNES_FACTS_ENABLED`, default `False`). The population of instances
   that can observe a wire break is the smallest it will ever be.
2. **Teaching material is being authored right now** — a lesson series under
   a separate `agnes-teach` workspace, built from
   [docs/unstructured-data-permissions.md](../../unstructured-data-permissions.md)
   and the fact-graph design doc. **Names fixed before those lessons are
   finished cost nothing; names fixed after are taught twice** — once wrong,
   once as an erratum — and the erratum is what learners remember.

Reviewers should weigh (2) explicitly: it is the only input here with a
deadline, and it is not a deadline this repo controls.

## 6a. What stage 2 actually shipped, and what it did not

Three things in the mapping above were deliberately not taken. Each was found
during implementation, and the reasons constrain any later attempt.

**1. `subject` → `element` (rows 16-17, 24, 28-30) — deferred, for safety.**
`corrections.subject_kind` stores the literal `'fact'`, and the visibility
predicate matches that literal directly
([graph_pg.py](../../../src/repositories/graph_pg.py), `verdict IN ('wrong',
'restricted')` → withheld). Renaming the stored VALUE to `'node'` while a
rolling recreate still has replicas querying `= 'fact'` would stop those
corrections matching for the length of the rollout — and a `restricted`
verdict that silently stops applying is restricted content becoming visible.
A vocabulary change must never be able to widen access, even for two minutes.
Renaming the column but not the value would advertise `element_kind=fact`,
which is worse than `subject_kind=fact`. It needs its own change, which can
accept both values for one release before flipping. `FactNotFound` did become
`SubjectNotFound` — the rename exposed that it was wrong in a second way, as
it is raised for edges too.

**2. The three `fact_id` columns (row 13) — deferred, for coherence.**
`claims.fact_id` cannot move behind a compatibility view, because a view can
only shadow a table whose NAME changes and `claims` keeps its name. Making
`claims` a view instead is not available: `test_alembic_head_materializes_
every_model` introspects `get_table_names()`, which excludes views, and that
guard exists because a schema gap wedges instance boot. With `claims.fact_id`
pinned, renaming `node_aliases.fact_id` and
`node_collection_membership.fact_id` would leave the schema disagreeing with
itself about what the column holding a node id is called. All three move
together, with the `subject` half.

**3. The web fragment route `GET /library/{slug}/facts`, its DOM ids and the
`facts_page` query parameter — out of scope.** These were never in the table
above. They are one coupled unit (the route, the `data-facts-url` attribute
the JS reads it from, `#facts-lazy`/`#facts-section`, and the pager's
`facts_page`), and `facts_page` appears in bookmarkable pager links. Renaming
them buys nothing for the API, MCP and CLI surfaces the lessons teach.

Everything else in §2.3 shipped, with the one-release aliases of §5.3 on every
wire-visible row.

## 6b. Retirement checklist — what comes out, and when

Everything this change added for compatibility has to come out eventually,
and **the pieces do not all expire together.** A single "remove the legacy
stuff" sweep would break two of the groups below, so they are listed by what
actually gates each one. Raised in review: the follow-up revision is named
in prose but nothing tracks it.

**Group A — one release after this lands.** These exist only to carry the
OUTGOING image through a rolling recreate, so they can go as soon as no
instance is still running the previous image.

| What | Where |
|---|---|
| The seven compatibility views | a new revision (prose in `0165_graph_vocabulary_rename` calls it `0166`; use whatever number is free) |
| MCP `fact_*` aliases | `RETIRED_TOOL_ALIASES` + `_register_retired_alias` in `app/api/mcp/foundation_tools.py` |
| REST `/api/facts/*` routes | `legacy_router` in `app/api/graph.py` and `app/api/admin_graph.py` |
| Their audit-posture rows | the two "retired alias" blocks in `src/audit_posture.py` |
| CLI `agnes facts` / `agnes admin facts` | the `hidden=True` typers in `cli/main.py`, `cli/commands/admin.py` |
| Config fallback | `LEGACY_CONFIG_KEYS`, `LEGACY_ENV_VARS`, `get_value_with_legacy`, `feature_enabled_with_legacy`, `_warn_legacy_once` in `app/instance_config.py`; the legacy branch in `app/switches.py`; `_renamed_knob_default` in `app/api/admin.py` |
| The parity-sweep exemptions for the alias routes | both `_PG_ONLY_ROUTE_EXEMPTIONS` blocks |

**Before deploying Group A, verify the gate rather than assuming it.** "One
release later" is a policy, not a check, and two things routinely break it on
this fleet:

- **`:stable` floats, and it can move BACKWARDS.** `rollback-on-smoke-fail`
  re-points `:stable` and `:rapid` at the previous known-good build when a
  post-merge smoke test fails (`docs/RELEASING.md` → *Auto-rollback*), and
  `:daily` is promoted on its own schedule. An instance can therefore be
  running an image OLDER than the rename weeks after it shipped, without
  anyone doing anything unusual.
- **A role-split instance upgrades replica by replica**, so "the deploy ran"
  and "every replica is on the new image" are different statements — the
  second is the one that matters here.

So the precondition is per-instance and per-replica, not calendar-based:

```bash
# every serving replica's actual image digest — not the tag it was asked for
docker compose ps --format '{{.Service}}\t{{.Image}}'
docker inspect --format '{{.Config.Image}} {{.Image}}' $(docker compose ps -q)
```

Each must resolve to a build at or after the one carrying this migration.
`alembic current` reporting the rename revision is **necessary but not
sufficient** — the schema moving says nothing about which code is reading it,
which is the entire reason the views exist.

If any of that cannot be established for an instance, the views stay. They
cost a little clutter and nothing else; dropping them early costs an outage
on the read path.

**Group B — outlives Group A, gated on stored data, not on deploys.** These
read names recorded in the past, which no deploy erases.

| What | Gated on | Where |
|---|---|---|
| Tool-head labels for `fact_*` | no stored transcript still containing the old names | `app/web/static/js/chat.js`, `cli/commands/chat.py` (a drift guard pins the pair equal) |
| `FACT_CHAIN`'s `fact_*` halves | no stored eval trace still containing them | `scripts/eval/tool_chain.py` |

Removing these with Group A would silently degrade a replayed transcript to
a raw tool id, and drop historical runs out of the eval completion rate.

**Group C — permanent.** Not compatibility shims at all.

- The audit `LEGACY_ALIASES` entries: historical `audit_log` rows keep the
  action names they were written under, forever.
- `connectors/internal/access.py`'s `registry_id="agnes_facts_ingest_runs"`:
  the identifier analysts type in SQL, with no alias mechanism available —
  see the comment there.
- The extraction stage's own `facts` vocabulary, which was never renamed.

## 7. Open questions for the reviewer

1. **Does the external producer repo's deploy cadence tolerate a
   one-release alias window?** §5.3 assumes yes. If the producer cannot be
   redeployed within a release, `/api/facts/ingest` should keep its alias
   for two releases instead of one.
2. **Is `agnes graph` the right CLI verb**, or does it collide with a
   planned surface? `agnes facts` → `agnes graph` reads well next to
   `agnes catalog` / `agnes stack`, but that is a product-naming call.
3. **Scope cut, if any.** §2.2 argues the `subject` → `element` half is the
   weaker of the two. Taking rows 1–25 only (internal) and deferring
   26–35 (wire) is a coherent stopping point — but it leaves the lessons
   teaching `fact_search`, which is the one outcome §6 says to avoid.
