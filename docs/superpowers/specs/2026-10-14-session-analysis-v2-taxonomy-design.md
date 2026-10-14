# Session Analysis v2 — Conversation taxonomy and memory linkage

**Date:** 2026-10-14 · **Umbrella:** [#4330](https://github.com/keboola/agnes-the-ai-analyst/issues/4330) ·
**Memory umbrella:** [#3258](https://github.com/keboola/agnes-the-ai-analyst/issues/3258) / TEAG-293 ·
**Builds on:** [facet extraction](2026-09-14-session-analysis-facet-extraction-design.md) (increment 1),
[clustering](2026-09-16-session-analysis-clustering-design.md) (increment 2),
[corporate memory rebuild](2026-10-01-corporate-memory-rebuild-design.md) §11 (phase 2, skills)

This spec covers increments 3–6 of the facet-extraction plan (naming,
hierarchy, name QA, flattening) and links the result to corporate memory. It
replaces the nine-value `task_category` with a three-level taxonomy that every
instance discovers from its own conversations, keeps stable between runs, and
labels with two fleet-wide attributes.

## Decisions

Taken with Jordan during design on 2026-10-13/14. They are the frame for
everything below and are not reopened here.

| # | Decision | Why |
|---|---|---|
| D1 | Three levels, **Conversation Theme → Conversation Category → Conversation Topic**, all specific to the instance. | KIO, the pipeline Agnes's session analysis was ported from, already uses these three levels. Two instances' Topics barely overlap (below), so a fleet-wide tree would not fit either. |
| D2 | The taxonomy stays **free-form but anchored**: when the LLM names a Topic it sees the current taxonomy and reuses what exists. | KIO rebuilds and renames every level daily, so Categories and Topics change more than the conversations behind them. A fixed list cannot describe what a given organization does. |
| D3 | The taxonomy is injected **at Topic naming**, never into the per-conversation facet prompt. | No re-extraction, no prompt that differs per instance, no coupling with the knowledge signals that share the facet call. |
| D4 | **Business area** and **Task type** are set per Topic from short, defined, fleet-wide lists. | Instance-specific trees still need a comparable layer across the fleet. |
| D5 | Clustering is required and on by default. The embeddings extra ships in the **standard image** (CPU torch, bge-small weights baked in). | Owned by the clustering card (#4330). This spec only says what a custom build without the extra shows. |
| D6 | The page is React (#4332). The hierarchy UI is React-only and ships behind the page's switch to React. | #4332 is the parity port; this spec defines the target. |
| D7 | Full memory linkage, **including skill proposals** (`target_kind='skill'`), which brings rebuild phase 2 forward. | Topics with low success are the strongest signal Agnes has for missing procedure. |
| D8 | The facet definitions change ships as `SIGNALS_PROMPT_VERSION` 4 on its own. M9 (#4314) rebases onto it as 5. | Ruled by the memory track's owner on 2026-10-14. M9 stays parked under Jordan's 2026-10-13 hold. |
| D9 | Names: Conversation Theme / Category / Topic (Jordan, 2026-10-14). | The bare words are taken in `GLOSSARY.md`: Theme is the UI colour scheme, Topic is the Artifacts term. See [Names](#names). |

## Problem

The "Task categories" table on `/admin/session-analysis` is the same nine
generic names on very different instances. The evidence card measured two
corpora: Keboola's dev instance (671 analysed conversations) and one customer
instance (664).

- **The categories are too broad to act on.** The customer's largest category
  spans 23 distinct kinds of work, and dev's largest spans twelve.
- **They are applied inconsistently.** Mean purity of a discovered cluster
  with respect to the old category is 0.68 (dev) and 0.74 (customer). In
  30–38% of clusters a second category holds at least a quarter of the
  members, though the task is the same.
- **`other` hides real work**: 14% on dev and 19% on the customer instance.
  It is a smaller problem than the vagueness. Dev's apparent 55% was 620
  empty analyst transcripts sent to the LLM, fixed separately in #4333.
- **The free text is good but unused.** Every row has a `task_label` and a
  `task_summary`, and nothing aggregates them. Clustering exists (increment 2)
  but has never run in production, because no operated instance runs the
  `-rich` image. One instance has the switch on and silently does nothing.
- **The old clustering default produced 3 topics.** At `target_topic_size =
  200`, both ~670-conversation corpora fit k = 3 (changed by #4351).
- **Sentiment is degenerate**: 97–99% neutral, because 67–87% of
  conversations are a single user turn and the prompt defines no level.
- **Probe and test traffic** (greetings, echo and connectivity prompts) is
  about 9% of dev and 4% of the customer corpus.
- **Memory reads one facet.** Memory uses only `task_succeeded`. Impact and
  attribution count chat conversations only. Nothing turns "this kind of work
  keeps failing" into an improvement.

KIO itself (Keboola AI project, `out.c-kio`) shows what an unanchored design
does at scale: 8 top, 25 mid and 121 leaf clusters, renamed and renumbered
every day. Its one fixed per-cluster list ("primary domain") has no
definitions and no validation, and put 91 of 121 clusters in one value.

## Goals and non-goals

**Goals.** An admin can see what their organization uses Agnes for at three
levels of detail, with names that hold still from week to week. They can see
which Topics fail, and why. Memory gets per-Topic evidence it can act on, up
to drafting a skill. Instances stay comparable on two defined attributes.

**Non-goals.**
- A fleet-wide aggregation pipeline. This spec defines the comparable fields;
  collecting them across instances is fleet work.
- Analyst-facing surfaces. This stays admin-only.
- A 2D map projection (KIO's UMAP stage). Nothing here needs coordinates.
- Changing what gets embedded. Clustering input stays `task_label` +
  `task_summary`, the invariant of increment 2.

## Names

Decided by Jordan on 2026-10-14 (D9).

| Level | Full name | Short form |
|---|---|---|
| top | **Conversation Theme** | Theme |
| middle | **Conversation Category** | Category |
| leaf | **Conversation Topic** | Topic |

- **Short forms** are used only on the session-analysis page, where nothing
  else competes for the words.
- **Full names** are used on any settings or config surface (the settings
  shell shows the UI theme picker), and on any page that shows memory or
  Artifacts terms beside them: Improvement, Impact, an Artifact list.
- **Business area** and **Memory Domain** are different things:
  - a Business area is a fixed, fleet-wide label on a Conversation Topic;
  - a Memory Domain is an admin-created label on knowledge that also controls
    who receives it.
  - Where both appear, both are shown under their full names.

Alternatives considered: Session Theme/Category/Topic ("session" already means
a chat session or a Claude Code session), and Topic Area / Topic Group / Topic
(no precedent in KIO, and two coinages). `GLOSSARY.md` changes in the same PR;
see [Glossary](#14-glossary).

In code the existing `session_topics` tables keep their names; they hold
per-run clusters, now linked to durable Conversation Topics.

## 1. The taxonomy

### 1.1 Shape

```
Conversation Theme          ~4 at 700 conversations, ~8 at KIO scale — emerges, never a target
└─ Conversation Category    ~7 at 700, ~25 at KIO scale — emerges
   └─ Conversation Topic    topic size max(20, √n) (#4351): ~26 at 700, ~158 at 25k
      └─ conversation       keeps its own task_label as the leaf text
```

A conversation's path is its assignment in the active run → that run's
cluster → the cluster's Conversation Topic → its Category → its Theme.

Three kinds of conversation have no path:
- **Unplaced**: in the miscellaneous bucket, or not yet assigned.
- **Probe & test**: flagged deterministically, never clustered (§1.3).
- **Empty**: no user or assistant text. Never sent to the LLM at all, an
  invariant since #4333.

Each kind is counted and shown as its own line, never folded into a Theme.

### 1.2 Storage

All Postgres-only (A3 ratchet): one Alembic revision, `*_pg.py`
repositories registered `PG`-only, models in `src/models/`. The guards that
bit increment 2 apply again:
- composite primary keys go into `_PK_COLUMNS`;
- every `server_default` mirrors the migration literally.

**`session_taxonomy_nodes`**, primary key `id` (uuid4 string). One row per
Theme, Category or Topic, durable across runs.

| column | meaning |
|---|---|
| `level` | `theme` \| `category` \| `topic` |
| `parent_id` | the Category for a Topic, the Theme for a Category, null for a Theme |
| `name`, `description` | LLM- or admin-written, PII-free |
| `name_pinned` | set when an admin renames; the LLM never renames a pinned node |
| `status` | `active` \| `dormant` \| `retired` \| `merged` |
| `merged_into_id` | the surviving node, for `merged` |
| `business_area`, `task_type` | Topics only; values from §2 |
| `lists_version` | the version of the §2 lists those two values come from |
| `centroid` | Topics only, `REAL[]` 384, from the last run that matched it |
| `named_centroid` | Topics only, the centroid when the name was last written |
| `absent_cold_refits` | consecutive cold refits with no match |
| `created_at`, `updated_at`, `named_at`, `first_run_id`, `last_run_id` | |

**`session_taxonomy_events`**, primary key `id`. Columns:
- `created_at`;
- `kind`: `created`, `renamed`, `moved`, `merged`, `split`, `dormant`,
  `reactivated`, `retired`, `attributes_changed`;
- `node_id`, `related_node_id`, `run_id`;
- `actor_user_id` (null for a job);
- `before` and `after` (JSONB).

It is append-only. "What changed this week" is a query on this table.

**`session_topics`** (existing, per run) gains:
- `node_id`: null for the miscellaneous bucket;
- `match_kind`: `warm` \| `matched` \| `new`;
- `match_cosine`.

**`session_conversation_paths`**: a Postgres view joining the active run's
assignments to clusters, nodes and their parents. It is increment 6's
"flatten", made a view because there is no warehouse to flatten into.

`session_facets` gains `is_probe` (§1.3).

### 1.3 The fit

The increment-2 pipeline is unchanged except for the following.

- **Already changed by #4351** (clustering on by default):
  - the fit is `KMeans(n_init=10)` instead of `MiniBatchKMeans(n_init=3)`;
  - `target_topic_size` defaults to 20 and acts as a floor: k is sized at
    max(20, round(√n)), so ~26 Topics at 670 conversations and ~158 at 25k;
  - `min_topic_size` stays 5 and `min_conversations` stays 100.

  The fit takes 22 s at 25k conversations on 2 CPUs, inside the lane's lease.
- **Warm refits are the routine.** Initialization comes from the active run's
  centroids (miscellaneous bucket excluded). When k grows, the extra centres
  are farthest-point seeds. When k shrinks, initialization comes from the
  largest previous clusters. Measured: 100% of Topics survive, median member
  overlap 0.96–1.00, at +1.3–1.6% inertia. The existing triggers (age, drift)
  start warm refits.
- **Cold refits** start from k-means++. They run:
  - every `cold_refit_interval_days` (default 30);
  - after an `EMBEDDING_VERSION` change, which the active run's centroids
    cannot survive;
  - when an admin asks.

  A cold refit is how early clusters are prevented from locking in: only a
  cold refit creates, splits or retires Topics in bulk.
- **Probe and test traffic.** `is_probe` is a pure, deterministic function in
  `src/session_analysis/deterministic.py` over the record:
  - a single user turn, with no tool calls;
  - short user text matching greeting, echo or connectivity patterns ("reply
    with exactly …", "are you there", a bare greeting).

  A flagged conversation gets no facet LLM call and is never embedded or
  clustered. It is counted as "Probe & test". The rule is deliberately
  conservative: a missed probe costs one small Topic, a false positive hides
  a real conversation.

### 1.4 Matching a fit to the taxonomy

After every fit, each new cluster is matched to an active or dormant Topic
node. The match is Hungarian assignment on centroid cosine, accepted at
**cos ≥ 0.95**. In bge-small space the median cosine between a cluster and its
nearest other cluster is already 0.88–0.91, so 0.90 cannot tell a match from
a neighbour.

| Outcome | Effect |
|---|---|
| matched | The cluster links to the node. The node's `centroid` and `last_run_id` move; a dormant node is reactivated (event). No LLM call. |
| matched, drifted | As matched. Additionally, when cos(`centroid`, `named_centroid`) < `rename_check_below` (default 0.92), the node is queued for a keep-or-rename call (§1.5). |
| unmatched cluster | A new Topic candidate, queued for naming and placement. |
| unmatched node | Becomes `dormant`. After `retire_after_cold_refits` (default 2) consecutive unmatched cold refits, it is `retired`. Its history stays readable. |
| two clusters best-match one node | The closer one keeps the node; the other becomes new, with a `split` event naming the node. |
| one cluster best-matches two nodes | The closer node keeps the cluster; the other goes `dormant`, with a `merged` event. |

Warm refits match nearly everything by construction. The rules above matter
on cold refits.

### 1.5 Naming and placement

There is **one LLM call per new or drifted Topic**, made by a
`session-taxonomy-name` job that runs after a fit completes.

**Input**, with instructions in the `system` channel as increment 1 does:
- **Sample:** a stratified sample of up to 15 member conversations, nearest
  the centroid first. Each contributes its `task_label`, `task_summary` and
  source. This is fenced as untrusted text and never placed beside an
  instruction.
- **Current taxonomy:** every active Theme and Category with its
  description, and up to five Topic names under each Category.
- **Fleet lists:** Business areas and Task types with their definitions
  (§2).
- **For a drifted Topic:** its current name and description.

**Output** (JSON schema):
- `name`: 3–6 words, the user's intent, not a list of tools;
- `description`: 1–2 sentences, PII-free;
- `category`: an existing Category id, or `new` with a name, description and
  `theme`. The theme is likewise an existing Theme id or `new` with a name
  and description;
- `business_area` and `task_type`: enums;
- for a drifted Topic, `keep_name: bool`.

**Validation** (deterministic, after the call):
- An id must be one that was shown; anything else falls back to the
  instance's largest Category and is flagged for review.
- **Dedup coercion.** A `new` Category or Theme whose normalized name equals
  an existing node's, or is within `SequenceMatcher` ≥ 0.85 of one, is
  coerced onto the existing node.
- A new Topic name colliding with an active Topic name gets one regenerate
  call, given the colliding names. If it still collides, it falls back to the
  medoid's `task_label`. This is increment 5's QA stage, narrowed to new names.
- A name made only of generic words ("data analysis", "support requests") is
  treated as a collision. The generic-word list is a constant beside the
  prompt.
- **Caps:** `max_new_categories_per_run` (default 3) and
  `max_new_themes_per_run` (default 1). A proposal over the cap goes to the
  best existing node and records a `placement_capped` flag on the event.

**Cold start** (no taxonomy yet):
1. Every Topic is named, with no Category in view.
2. **One induction call** receives every Topic's name, description and size,
   and returns Categories and Themes with descriptions, assigning each Topic
   exactly once. Topics it misses go through a second call.
3. Above `induction_max_topics` (default 400) the call is batched by
   Business area.

Centroid clustering is **not** used for the middle and top levels.
Agglomerative clustering of Topic centroids chained half of one corpus into a
single group. LLM grouping of named Topics produced sensible groups and filed
five of five held-out Topics under existing Categories.

**Rebuild categories** is an admin action. It reruns induction with the
current Categories and Themes in view and pinned nodes held fixed, so most
names survive. It is the only path that regroups the middle and top levels
wholesale.

**Model and accounting:**
- The model setting is `session_analysis.taxonomy.model`. When blank it falls
  back to `session_analysis.model`, then to the instance's `ai.model`.
- Calls go through `connectors/llm` `extract_json`, tagged
  `workload="session_analysis"`, `purpose="session_taxonomy"` in `llm_calls`.
- Extended thinking is off and `max_tokens` is bounded. Most of the
  evidence run's output tokens were thinking.

### 1.6 Admin edits

Every admin edit writes a taxonomy event with the admin as actor.

- **Rename** a node. This pins it.
- **Move** a Topic to another Category, or a Category to another Theme.
- **Merge** two nodes at the same level. Children move to the survivor.
- **Retire** a node. Its Topics become Unplaced until the next fit places
  them.
- **Set** a Topic's Business area or Task type. This pins the attribute.
- **Rebuild categories** (§1.5).
- **Cold refit now**.

### 1.7 Cost and cadence

Each call is ~3.5k input and ~250 output tokens, about $0.005 on a small
model.

| Event | Calls | Cost |
|---|---|---|
| Cold start, 700 conversations (~26 Topics) | ~27 | ~$0.10 (evidence measured $0.06–0.10) |
| Cold start, 25k conversations (~158 Topics) | ~160 | ~$0.80 |
| Warm refit | 0–3 | cents |
| Cold refit | the new and drifted Topics only, typically 5–15% | ~$0.10 at 25k |

**Naming follows a fit automatically.** Increment 2 left that choice
open (`docs/session-analysis.md`, "the renaming bill"). Matching bounds the
bill, so no operator step is needed.

**Naming waits while the embedding backfill is draining.** That is the period
of hourly refits the docs describe. A fit while more than
`naming_backfill_threshold` (default 10%) of analysed conversations lack a
current embedding records the run but does not name it; the previous names
stay in place.

`max_naming_calls_per_run` (default 200) is a hard cap. Calls over it wait
for the next run.

### 1.8 Configuration

All settings are `instance.yaml` keys, read on every call and editable in
`/admin/server-config` (runtime-resolved, no restart):

| key | default |
|---|---|
| `session_analysis.clustering.cold_refit_interval_days` | 30 |
| `session_analysis.taxonomy.model` | blank |
| `session_analysis.taxonomy.match_threshold` | 0.95 |
| `session_analysis.taxonomy.rename_check_below` | 0.92 |
| `session_analysis.taxonomy.retire_after_cold_refits` | 2 |
| `session_analysis.taxonomy.max_naming_calls_per_run` | 200 |
| `session_analysis.taxonomy.max_new_categories_per_run` | 3 |
| `session_analysis.taxonomy.max_new_themes_per_run` | 1 |
| `session_analysis.taxonomy.induction_max_topics` | 400 |
| `session_analysis.taxonomy.naming_backfill_threshold` | 0.10 |

The taxonomy runs whenever clustering runs; there is no separate on/off
switch. A new `taxonomy` section is classified in
`_SECTION_BASELINE_EFFECT`. The settings shell labels it "Conversation
taxonomy", never "Themes".

## 2. Fleet-comparable attributes

Two attributes are set on each Conversation Topic by the naming call, and
every conversation inherits them through its Topic.

**Business area:**
- **What it says:** which part of an organization the work serves.
- **Primary area only.** Asked for a second area only where two fit about
  equally, the model added one for 91–100% of Topics, so a second area would
  be noise.
- **Fit:** good for 85–94% of Topics. Every weak fit on dev was a probe
  Topic.
- **Values:**

| value | definition |
|---|---|
| Finance | accounting, billing, revenue, cost, budgeting, financial reporting |
| Sales | pipeline, deals, accounts, quotas, sales enablement |
| Marketing | campaigns, acquisition, brand, web and content performance |
| Product | product usage, features, roadmap, product analytics |
| Operations | internal processes, supply, logistics, workforce and utilization |
| People | hiring, headcount, compensation, people analytics |
| Engineering & data | data platform, pipelines, data modelling, infrastructure, internal tooling |
| Customer support | tickets, customer issues, service quality |
| Client delivery & professional services | work delivered to an organization's own clients: engagements, due diligence, client deliverables |
| No business area | platform and test traffic, and work about Agnes itself |

**Task type:**
- **What it says:** the kind of work.
- **Replaces `task_category`.** It moves from per-conversation to per-Topic,
  because the per-conversation enum was applied inconsistently for the same
  task.
- **Values:**

| value | definition |
|---|---|
| Analyse & report | answer a business question from data, with numbers, a table or a chart |
| Explore & look up | find data, a definition, or where something lives, without computing an answer |
| Write or fix queries | author, debug or optimize SQL or code against data |
| Build & run pipelines | set up, change, run or repair extraction, transformation or loading |
| Model metrics & semantics | define metrics, semantic models, relationships or business rules |
| Create documents & deliverables | produce a document, deck, report, app or other artifact for people to use |
| Configure Agnes & agents | set up the platform, agents, access, connectors or settings |
| Learn & get help | understand how something works or how to do something |

- **Versioning.** Both lists are constants beside the naming prompt, with
  `TAXONOMY_LISTS_VERSION`.
  - Changing a list bumps the version.
  - Topics named under an older version keep their values, and are
    re-attributed on their next naming call or by a one-off backfill job.
  - A fleet rollup groups by version.
- **Admin override.** An admin can set either attribute on a Topic, which
  pins it (§1.6).

Proposed list edits beyond the eight areas of the evidence run ("Client
delivery & professional services", "No business area") are an open decision
for Jordan in the PR.

## 3. The facet definitions change (prompt version 4)

The taxonomy needs no prompt change (D3). Three facets are still undefined,
and one is redundant, so one deliberate bump follows:

- **Definitions** in the system prompt for every outcome type and failure
  type.
- **Sentiment levels**, judged only from the user's own messages after their
  first request:
  - **no_reaction** (new, the default): the user sent nothing after the
    request, or nothing evaluative. It is never counted as neutral.
  - **positive**: thanks, praise, acceptance, or building on the answer
    approvingly.
  - **neutral**: further engaged turns without affect.
  - **negative**: the user says the answer is wrong, unhelpful or not what
    they asked, or corrects it once.
  - **frustrated**: repeated correction, restating the same request,
    escalating tone, or giving up.

  The page reports sentiment over multi-turn conversations only, where there
  is a reaction to read.
- **`task_category` leaves the prompt and the schema.** Task type comes from
  the Topic (§2).
- **`estimated_satisfaction` leaves the prompt and the schema.** It was the
  extractor's 1–5 guess, mostly over single-turn conversations, so it carried
  no more than the sentiment it duplicated. Its one reader, the Audit
  contradiction check (`session_facets_pg.py`, `DISSATISFIED_AT_OR_BELOW` /
  `SATISFIED_AT_OR_ABOVE`), is rebased on sentiment `negative`/`frustrated`
  against `task_succeeded`, plus explicit feedback. Multi-turn only.
- **Columns stay.** Both columns stay nullable for history. Rows extracted at
  version 4 or later leave them null.

**Versions and the shared call:**
- `SIGNALS_PROMPT_VERSION` 3 → 4 and `PROMPT_VERSION` 1 → 2 move in the same
  PR, so both corpora re-extract once.
- M9 (#4314) rebases onto this as version 5. Its fifth signal kind
  `user_stated_self` is not taken here.
- The `knowledge_signals` section and property are edited only where the
  definitions require, and nothing assumes exactly four kinds.
- Edits to the version constants, `KNOWLEDGE_SIGNALS_SECTION`/`PROPERTY`,
  `tests/session_analysis/test_extract.py` and `docs/session-analysis.md`
  stay minimal, because M9's rebase touches the same lines.

**Readers of `task_category` move first** (slice SA2-5). Each switches to the
Topic's Task type through `session_conversation_paths`. A row with no Topic
reads "Unplaced".

| reader | today | after |
|---|---|---|
| `src/repositories/usage_pg.py` `facet_category` filter (usage and sessions browser) | `f.task_category = :facet_category` | `task_type` through the path view |
| `src/repositories/session_facets_pg.py` `summary()` `by_category` | groups on `task_category` | `by_task_type` and `by_business_area` through the path view |
| `session_facets_pg.py` Audit "uncategorised" check | null/blank/`other` category | conversations with no Topic, excluding probes and empty |
| `session_facets_pg.py` `outcomes_for` and `agnes admin sessions --category` | `task_category` | `--task-type`. `--category` stays as a frozen alias that maps through the Topic. |
| `src/repositories/session_topics_pg.py` per-topic category breakdown | counts `task_category` per cluster | removed; a Topic has one Task type |
| `src/session_analysis/reconcile.py` `LLMVerdict.task_category`, `.estimated_satisfaction` | dataclass fields, no rule reads them | removed |
| the page (#4332 React head, and the Jinja twin until the switch) | Task categories table | Business area and Task type breakdowns (§6) |

**Ordering on an instance.** Version 4 must not stop extracting
`task_category` until Topic-level Task type is live there: the image with the
embeddings extra has shipped and a first fit has been named. Otherwise the
breakdown goes blank between two releases. The bump PR therefore depends on
SA2-5 having shipped. SA2-5's own readers handle an instance with no fit by
showing the gate's reason (§8).

**Signal consumption carries across the bump** (slice SA2-6, a hard
prerequisite):
- Capture and consumption are keyed by `prompt_version`. A bump with no
  carry-over would hand the improvement agent every conversation again as
  unconsumed. Every lesson rejected earlier would return as a new proposal
  (ruling D5 in #3877), and every signal would be paid for twice.
- **The rule:** when a capture at the new version is written for a
  conversation state whose previous-version capture was consumed, each new
  signal matching a consumed old signal is written consumed. The match is on
  kind and normalized subject. The new signal inherits the old one's
  `consumed_by_proposal_id`.
- Signals the new prompt finds that the old one did not stay unconsumed.
- Open Knowledge Questions re-derive from the new version's
  `knowledge_missing` signals. An answered or dismissed question keeps its
  state when its subject matches.

**Cost.** One re-extraction at the documented ~$0.0024 per conversation (`docs/session-analysis.md`) is
about $1.60 per 700-conversation instance and $60 at 25k. The labelled-corpus
re-score that memory requires for a signals bump is a separate paid run,
gated on the benchmark budget, which returns 2026-11-01.

## 4. Cross-instance comparability

**Comparable across the fleet:**
- Business area and Task type, which are per-Topic, defined, versioned and
  inherited by conversations;
- outcome, failure type and category (technical/behavioural), success and
  sentiment, which are per-conversation and defined from version 4.

A fleet rollup can read these, grouped by `TAXONOMY_LISTS_VERSION` and prompt
version.

**Not comparable, by design:** Themes, Categories and Topic names and ids.
- Only 15% of one instance's Topics had a counterpart in the other at
  cos ≥ 0.95.
- The shared ones were platform noise: greetings, probes, CLI setup and tool
  discovery.

The two-backend embedding rejection from increment 2 still holds: every
instance uses the same model, so vectors are comparable in principle, but
nothing here relies on that.

## 5. Memory linkage

### 5.1 Per-node health

One repository query (`session_taxonomy_pg.node_health(window, level)`)
serves both pages. For every node it returns:
- conversations and distinct users;
- success rate;
- the share of failures that are behavioural, and the failure-type mix;
- memory signals per conversation, by kind, and the knowledge_missing count;
- the share of conversations with an attributed memory item.

Signals get their Topic at read time, through the conversation's row in
`session_conversation_paths`. `memory_signals` gains no column, because
Topics move and a stored Topic id would go stale.

### 5.2 Impact per node

`src/corporate_memory/impact.py` keeps its definition: attributed
conversations' success against unattributed conversations in the same Topics.

- It reads durable node ids instead of per-run `topic_id` and
  `provisional_name`, so the comparison holds across refits.
- It rolls up to Category and Theme.
- `CORPUS = "chat"` and `_CHAT_CONVERSATIONS`' source filter are lifted once
  analyst attribution exists (5.3). Until then the analyst corpus is shown as
  "not attributable yet", never silently left out.

### 5.3 Analyst attribution

Today every `memory_item_usage` row is written by `usage.py` with `source =
'chat'`. The analyst corpus receives memory through the `agnes pull` bundle
and CLI `knowledge_search`, and neither records usage.

- **Delivered.**
  - `agnes pull` already writes the bundle. It records the item revisions the
    bundle carried in the workspace (a manifest beside the `km_*.md` files).
  - `agnes push` sends, with each session upload, the manifest that was
    current when the session started.
  - The server writes `delivered` rows with `source = 'analyst'` and the
    session's `thread_id`.
- **Retrieved.**
  - CLI `knowledge_search` sends the Claude Code session id when the CLI knows
    it.
  - The server records `retrieved` rows keyed to the analyst `thread_id` that
    upload will later use.
  - The slice first verifies how a Claude Code session id maps to the
    uploaded `thread_id`. If no reliable mapping exists, retrieved
    attribution for analysts is dropped and the page says so.
- `usage.py` stops hard-coding `chat`.

### 5.4 What memory reads from facets

- **`failure_category`** and **`failure_type`**. Technical failures (tool
  error, rate limit, technical error, context overflow, abrupt termination)
  are platform problems. They never count toward a finding and never become a
  proposal.
- **Task type**, through the Topic. It routes a finding to a skill or to
  memory (5.6).
- **Sentiment is not read.** It describes how a person reacted, not what the
  organization knows.

### 5.5 Topic Findings

A daily, deterministic `session-topic-findings` job evaluates each active
Topic, and each Category, over a window (default 30 days).

| kind | condition (defaults are `instance.yaml` keys under `session_analysis.findings`) | goes to |
|---|---|---|
| low success | success ≥ 15 pp below the instance's rate, n ≥ 20, ≥ 3 users, behavioural failures ≥ 60% | Improvement page; a skill proposal when the Task type is procedural (5.6) |
| recurring missing knowledge | ≥ 3 `knowledge_missing` signals from ≥ 2 users in the Topic | Open Knowledge Questions show the Topic and sort higher |
| repeated teaching | `user_taught` + `user_corrected` per conversation ≥ 2× the instance's rate, ≥ 3 users | memory proposals from the Topic carry it as context for the reviewer |

**Storage.** Findings are rows in **`session_topic_findings`**, primary key
`id`:
- `node_id`, `kind`, `window_start`, `window_end`;
- `metrics` (JSONB) and `evidence` (JSONB: a sample of conversation keys);
- `status`: `open` \| `acted` \| `dismissed` \| `resolved`;
- `proposal_id`, `detected_at`, `updated_at`, `dismissed_by`.

There is at most one open finding per node and kind. A finding resolves itself
when its condition stays clear for a full window. A finding never changes
anything by itself.

### 5.6 Skill proposals (`target_kind = 'skill'`)

Rebuild spec §11 (phase 2), brought forward by D7.

- **Trigger.** A low-success finding on a Topic whose Task type is
  procedural:
  - Write or fix queries;
  - Build & run pipelines;
  - Model metrics & semantics;
  - Configure Agnes & agents;
  - Create documents & deliverables.

  A `knowledge_missing` signal whose subject is procedural (how to do
  something, not what is true) feeds the same drafter when its Topic has an
  open finding.
- **Drafting.** A `skill-draft` job writes one candidate skill per finding
  (name, description, body). Its inputs are:
  - the Topic's name and description;
  - summaries of sampled failed and succeeded conversations, with their
    `improvement_suggestion` facets;
  - related active memory items.

  Before proposing, it compares the candidate with existing marketplace and
  Store skills. If one overlaps, it proposes an update to that skill rather
  than a new one.
- **The proposal.** An `improvement_proposals` row with
  `target_kind='skill'`, never `memory`; M10's scope backfill and the memory
  readers filter on `memory`.
  - The payload carries the candidate skill, the source finding, the Topic
    node and the target: a marketplace repository path or a Store item.
  - The Business area → Memory Domain mapping (5.7) suggests the domain
    shown to the reviewer.
- **Checks.**
  - Skill checks reuse the memory-check runner's with/without shape on a
    **shadow agent profile** that carries the candidate skill (there is no
    per-request skill override).
  - Tasks are phrased from the Topic's real conversations.
  - Pass/fail is a rubric judged by the configured judge model, because
    skill quality is not a literal-phrase property.
  - A candidate that loses a known pass is rejected.
  - `CHECKED_TARGET_KINDS` gains `skill` when this lands. Until then skill
    proposals can be reviewed but not applied.
- **Apply.** Never a direct write. It opens a pull request against the
  curated marketplace repository (a git credential from the vault), or puts
  a pending Store revision through `PUT
  /api/store/entities/{id}/from-markdown`, which lands under guardrail review.
  On-prem has the Store path whatever its git hosting.
- **Lineage.** M13's planned `memory_item_links` records the applied target
  with no change: `skill` is one more `target_kind` value.

### 5.7 Business area → Memory Domain mapping

An admin-editable mapping, seeded by matching names: Finance→finance,
Product→product, Operations→operations, Engineering & data→engineering and
data. It is built in the skill-proposal slice, because its only consumer is
the domain suggestion on proposals born from findings. It is a hint shown to
the reviewer and to the improvement agent, never an access rule.

## 6. UI target

Built on #4332's React page: a wide `DetailPage`, with Overview,
Conversations and Audit as `ViewTabs` whose state lives in the URL. The
hierarchy replaces `overviewSections()` and the topics section in
`web/src/features/admin-session-analysis/`, and leaves the rest alone. Every
new field is added to the routes' pydantic `response_model`s and to `api.ts`,
or the API drops it.

**Overview:**
- the headline numbers, as today;
- **Business area** and **Task type** breakdowns, each with conversations,
  share and success. They replace the Task categories table;
- the **taxonomy table**: Themes expand to Categories, Categories to Topics.
  Each row shows conversations, share, success with a 4-week trend,
  behavioural failure share, signals per conversation, and (Topics only)
  Business area and Task type;
- **Unplaced** and **Probe & test** as their own lines;
- **What changed**: taxonomy events since a chosen date, defaulting to 7
  days ago;
- a fit status line (fitted, kind, drift, pending embeddings), as today.

**Topic drill-through**, in a `SidePanel`:
- the path, description, Business area and Task type;
- metrics, sample conversations nearest the centroid, and a link to the
  Conversations tab filtered to the Topic;
- a **memory panel** with signals by kind, open findings, linked proposals
  and Impact;
- for admins: rename/pin, move, merge, retire, and set Business area or Task
  type.

Category and Theme drill-throughs show the same metrics, aggregated.

**Conversations tab:**
- Theme, Category, Topic, Business area and Task type filters;
- a `q` text search over `task_label` and `task_summary` (a new `q` parameter
  on `/facets`);
- paging with the `Pager` pattern (#4368).

**Improvement page:** the Findings list, a Conversation Topic column on
proposals and Open Knowledge Questions, and Impact per node. Labels there use
full names.

No layout here needs a pattern the catalogue lacks once `Pager` lands. If the
slice finds one, it is a pattern PR first.

## 7. API, CLI, MCP

New routes under `/api/admin/session-analysis/taxonomy`, all `require_admin`,
each with an audit posture in `src/audit_posture.py` and a `response_model`.

- **Reads:**
  - the tree with node health;
  - one node with its members and memory panel;
  - events, filterable by date and kind;
  - findings.

  CLI: `agnes admin session-analysis taxonomy list|show|events`, plus
  `findings list`. MCP: one admin-gated read tool over the tree and findings,
  so the chat agent can answer "what is Agnes used for here, and what keeps
  failing", classified `_COHORT`.
- **Writes:**
  - rename, move, merge, retire;
  - set an attribute;
  - rebuild categories;
  - cold refit now;
  - dismiss a finding.

  Each is an audited action registered in `src/audit_events.py` and written
  through `log_safe`. CLI: `agnes admin session-analysis taxonomy
  rename|move|merge|retire|set|rebuild|refit`. These are taxonomy curation by
  an admin, not agent work, so they are classified `_EXEMPT` from MCP with
  that reason.
- `/facets` gains `q`, and the existing `--category` filter keeps working as
  a frozen alias (§3).
- `docs/api-reference.md` and the OpenAPI snapshot are updated in the same
  slice.

Skill-proposal routes reuse the improvement-proposal API; `target_kind`
gains `skill` in its `Literal`.

## 8. An image without the embeddings extra

With D5 the standard image has the extra, so this path covers only a custom
on-prem build that strips it.

- Turning `session_analysis.clustering.enabled` on is refused, or saved with
  a visible warning, when the extra is missing. Today one instance has the
  switch on and silently does nothing.
- The page uses #4351's `clustering: {available, reason}` wording wherever
  the taxonomy would be.
- Per-conversation facets (outcome, failure, sentiment, success) work as
  before.
- Business area and Task type show "needs Conversation Topics" instead of
  vanishing.
- Impact falls back to its all-conversations baseline, and Topic Findings do
  not run. Both say so in place.

On a standard-image instance, Business area and Task type appear only once
the release with the extra has arrived and its first fit has been named.
Until then the same "needs Conversation Topics" state shows.

## 9. Security

- **Sample text is untrusted.** Every naming, induction and skill-drafting
  prompt fences the sampled labels and summaries as data, keeps every rule in
  the `system` channel, and treats text addressed to the model as data.
- **No PII.** Output fields are instructed and validated to be PII-free.
  Names and descriptions are rendered escaped and never interpolated into
  SQL.
- **Authority.** Taxonomy edits are admin-only and audited. Findings change
  nothing.
- **Skill application** opens a reviewed PR or a pending Store revision,
  never a direct write. The marketplace credential is a vault row.
- **No new egress.** The LLM calls go to the instance's configured provider,
  so there is no new outbound destination for `docs/on-prem-deployment.md`
  Appendix A. The embedding weights are baked in (D5).

## 10. Testing

Verified mainly by running it: the evidence corpora replayed locally, the page,
and the CLI. New tests only under the rule's named exceptions:

- **Non-obvious logic** (exception 3):
  - Hungarian matching and its split, merge and dormancy outcomes;
  - warm-start initialization when k grows and shrinks;
  - the probe rule (fixtures, with false-positive cases);
  - dedup coercion and caps;
  - placement validation of returned ids;
  - signal consumption carry-over;
  - the findings conditions.
- **Security** (exception 2): an injected sample cannot change placement
  rules or produce an unshown id.
- **Migration** (exception 3): the Alembic revision round-trips.
- **Basic coverage** of each new route (one main case, one refusal, one
  boundary) through the API with `shared_app`.

No assertions on names the LLM writes, on copy, or on markup.

## 11. Build slices

Labelled SA2-n. M8–M14 belong to the memory track (#4123). ⓜ marks a
memory-facing slice, whose PR carries `Refs TEAG-293`. Every slice carries
`Refs #4330`.

| # | Slice | Depends on |
|---|---|---|
| SA2-1 | Fit stability: warm-start refits from the active run's centroids, scheduled and admin cold refits, deterministic `is_probe` (no LLM call, not clustered). Full KMeans, the √n sizing and default-on are already in #4351. | #4351, standard image with the extra |
| SA2-2 | Taxonomy store and matching: one Alembic revision (`session_taxonomy_nodes`, `session_taxonomy_events`, `session_topics.node_id`/`match_*`, `session_conversation_paths` view); Hungarian match; dormant/retire; events. No LLM. | SA2-1 |
| SA2-3 | Naming and placement: the naming job, cold-start induction, Business area and Task type lists, validation, dedup, caps, backfill hold, `session_analysis.taxonomy.*` config | SA2-2 |
| SA2-4 | Taxonomy API, CLI and MCP read tool, admin edits, audit catalog, API reference | SA2-3 |
| SA2-5 | Move every `task_category` reader to Task type through the path view; "Unplaced"; `--task-type` with the `--category` alias | SA2-3 |
| SA2-6 ⓜ | Signal consumption carries across a prompt-version change | none |
| SA2-7 ⓜ | Definitions change: `SIGNALS_PROMPT_VERSION` 4 + `PROMPT_VERSION` 2, sentiment levels, outcome/failure definitions, remove `task_category` and `estimated_satisfaction`, rebase the Audit contradiction check, multi-turn sentiment reporting | SA2-5 shipped, SA2-6, labelled-corpus re-score (budget from 2026-11-01) |
| SA2-8 | Node health query, used by the API | SA2-2 |
| SA2-9 | Hierarchy UI (§6) and `q` on `/facets` | SA2-4, SA2-8, #4332, `Pager` (#4368); ships behind the page's switch to React (batch 7 at the earliest — ask the switch owner to include the page) |
| SA2-10 ⓜ | Analyst attribution: bundle manifest on pull and push, session id on CLI search, `usage.py` source | none |
| SA2-11 ⓜ | Impact per node, both corpora | SA2-8, SA2-10 |
| SA2-12 ⓜ | Topic Findings: job, table, Improvement-page list, Topic on Open Knowledge Questions and proposals | SA2-8 |
| SA2-13 ⓜ | Skill proposals: `target_kind='skill'`, drafter, overlap check, review on the Improvement page, Business area → Memory Domain hint | SA2-12 |
| SA2-14 ⓜ | Shadow agent profile, skill checks, apply via marketplace PR or Store revision; `skill` joins `CHECKED_TARGET_KINDS` | SA2-13 |

**Where the skill slices sit relative to the M-series.** SA2-13 and SA2-14
are rebuild phase 2. They reuse the M-series machinery (proposals, checks,
the review page) and depend on nothing in M9–M14. M13's `memory_item_links`
takes a `skill` target without change. The rebuild owner sequences them
against M10–M14 in the rebuild spec's §14.

Memory slices SA2-6, SA2-10 and SA2-12 can run in parallel with the taxonomy
track.

## 12. Rollout

On each instance, in order:

1. A release with the embeddings extra in the standard image arrives (D5).
2. The first fit runs (SA2-1, SA2-2) and is named (SA2-3). Themes,
   Categories, Topics, Business area and Task type appear.
3. SA2-5's readers show Task type instead of the old categories.
4. Only after SA2-5 has shipped fleet-wide does SA2-7's version bump stop
   extracting `task_category`. Re-extraction runs once, and SA2-6 keeps the
   improvement agent from seeing old lessons again.

User documentation (`app/user_docs/`) changes in each slice that changes the
page, and `docs/session-analysis.md` changes with each slice. Every
user-visible slice adds a `changelog.d/` fragment.

## 13. Open decisions

Tracked in #4330's "Open decisions" section.

1. **Business-area list edits**: whether to add "Client delivery &
   professional services" and "No business area" to the eight areas the
   evidence run used. Recommended: both.
2. **Task type values** as listed in §2. Recommended as written; the evidence
   run did not test them, so SA2-3's first real run on two instances confirms
   or corrects them before the list is versioned 1.

Decided during the review and recorded here so they are not reopened:
- names (D9);
- the prompt version (D8);
- dropping `estimated_satisfaction` (coordinator and memory owner,
  2026-10-14);
- the embeddings extra in the standard image (D5).

## 14. Glossary

`GLOSSARY.md` gains a **Session Analysis** area:
- Session Analysis and Conversation Facet, which exist today;
- Conversation Topic, Conversation Category, Conversation Theme, Business
  Area, Task Type and Topic Finding, marked _(not built yet)_.

Three _Avoid_ lists change so the words cannot drift together:
- Memory Domain lists Conversation Topic and Business Area;
- the Artifacts Topic lists Conversation Topic;
- Design system's "Theme" note points at Conversation Theme.

## 15. Out of scope

- A fleet-wide collection of the comparable fields.
- A 2D map or projection of the taxonomy.
- Clustering on anything but `task_label` + `task_summary`.
- `target_kind = prompt` (rebuild phase 3).
- Per-conversation Business area or Task type. Both come from the Topic, by
  design.
