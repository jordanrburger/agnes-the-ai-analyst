# Session Analysis — Embeddings & Clustering (increment 2)

**Status:** Implemented (see docs/superpowers/plans/2026-09-16-session-analysis-clustering.md; shipped as migration `0139_session_topics`)
**Date:** 2026-09-16
**Umbrella:** TEAG-23
**Predecessor:** [`2026-09-14-session-analysis-facet-extraction-design.md`](2026-09-14-session-analysis-facet-extraction-design.md)
(increment 1, merged to `main` 2026-09-16, validated end to end)

## Problem

Increment 1 gives every conversation ~30 structured facets, including a
`task_category` drawn from a nine-value enum Agnes authors. That enum answers
"what kind of work is this instance used for" at the resolution its designer
guessed in advance. It cannot answer the question an operator actually
develops after a month of looking at it: *within* `data-analysis`, what are
people repeatedly doing, and which of those repeated things go badly?

The reference pipeline resolves 25k+ conversations into 121 leaf topics. That
is roughly one topic per 200 conversations — a resolution no hand-authored
enum reaches, and it is discovered from the data rather than declared ahead of
it.

This increment produces those leaf topics. It does not name them beyond a
provisional label (increment 3), does not build the hierarchy above them
(increment 4), and does not deduplicate names (increment 5).

## The invariant this design exists to preserve

**Cluster distilled facets, never raw transcripts.** Facets are cheap to
embed, safe to store and show, and cluster far better than transcripts because
extraction has already discarded the surface variation — greetings, formatting,
tool-call noise, the user's phrasing habits — that dominates transcript
embedding distance. Every decision below is downstream of this, and any future
change that reaches back to the transcript for clustering input is a regression
of the central idea, not an optimization of it.

## Decisions taken up front

Four questions were settled before the design, because each one changes the
shape of the work rather than its detail.

### 1. Embeddings are rich-image-only, degrading cleanly

Agnes ships self-hosted embeddings — `src/ingest/embeddings.py`, bge-small-en-v1.5,
384-dim — so no external embedding API is required. But that module lives behind
the `embeddings` extra, which pulls torch, and `Dockerfile:169` installs
`server slack-socket telegram extraction session-analysis` and *not* `embeddings`.
Only the `-rich` variant (`.github/workflows/image-rich.yml`) has it. On a
default deployment `embed_texts()` returns `None` today.

**Clustering therefore requires `agnes[embeddings]` (the `-rich` image).**
Where absent, the feature reports that specific reason and the page shows an
explanatory empty state — exactly the contract retrieval already uses when it
degrades to lexical-only.

Two alternatives were considered and rejected. A torch-free fallback embedder
(ONNX/fastembed, or hashing + SVD) would reach every image, but two embedding
backends means clusters are not comparable between deployments and the cheaper
one silently produces worse topics. Using the LLM provider's embedding endpoint
(`openai` is already a core dependency, so it needs no new package) would also
reach every image, but it reintroduces an external per-conversation API cost
that increment 1 explicitly established was unnecessary.

### 2. `scikit-learn`, declared in the `embeddings` extra

`scikit-learn` 1.9.0 and `scipy` 1.17.1 are **already resolved in `uv.lock`**,
as transitive dependencies of `sentence-transformers`. Because clustering only
runs where that extra is installed (decision 1), sklearn is already present
wherever this feature can execute at all. Declaring it adds a dependency *edge*
and one `uv lock` re-run — not a new package.

It is declared explicitly rather than relied on transitively: depending on
another project's dependency list not changing is not a dependency policy.

A hand-rolled numpy KMeans was the serious alternative — numpy is a core
dependency, so it would add nothing at all, and Lloyd's algorithm with
k-means++ is ~100 lines. It was rejected because we would then own empty-cluster
handling, seeding, convergence, `n_init` restarts and a MiniBatch path for
25k×384, on a code path whose output is close to impossible to eyeball. A subtle
convergence bug would present as "the topics look a bit off", which is not a
bug report anyone can act on.

A separate `clustering` extra was also considered; given decision 1 it separates
nothing today and adds a third extra to reason about.

### 3. One joint fit over both corpora

`chat` and `analyst` cluster together in a single KMeans run. `source` remains
what increment 1 made it: a reporting dimension, not a partition.

If the leaves come out corpus-pure, that is a **finding** — "analysts and chat
users never work on the same thing" — and it is only observable if the two are
allowed to compete for the same centroids. Fitting separately would make that
question permanently unanswerable, and would force increments 3–5 to name and
roll up two disjoint trees.

The known risk is stated rather than designed around: if one corpus outnumbers
the other by an order of magnitude, it dominates `k` and the minority corpus's
fine structure is under-resolved. Per-topic `source` breakdown is surfaced on
the page precisely so this is visible if it happens, and revisiting it is a
later decision made from evidence rather than a knob shipped on speculation.

### 4. Provisional names from the medoid

Each topic is named with the `task_label` of the conversation nearest its
centroid. Zero LLM cost, computed inside the fit.

This is what makes increment 2 independently useful, the way increment 1 was:
"Debug a failing BigQuery snapshot fetch (+212 similar)" is already actionable,
where "Cluster 47 (213)" is not. It also shrinks increment 3 to *replacing a
provisional name with a generated one on an existing row*, rather than landing
clustering and naming and a surface in one change.

## Architecture: three cache tiers

Facets arrive continuously — hourly ticks, one conversation at a time. A KMeans
fit is a batch operation over the whole corpus. The two obvious reconciliations
are both wrong: refitting every tick is expensive and makes topic ids meaningless
from hour to hour; fitting once and never again makes every subsequent
conversation invisible.

Instead: **three cache tiers, each invalidated only by the tier above it.**

| Tier | Key | Invalidated by | Cost |
|---|---|---|---|
| Facet (increment 1) | `(source, thread_id, conversation_end)` | a new turn | 1 LLM call |
| **Embedding** | `text_sha256` of the composed facet text | the facet text changing | local, free |
| **Assignment** | `(run_id, source, thread_id)` | a new fit, **or a newer embedding** | k dot products |

Change cascades downward and never upward. A conversation gains a turn →
`conversation_end` moves → re-extract → new facet text → new sha → re-embed →
re-assign against the current active run. A fit does not cascade backwards at
all: it mints a new run and leaves facets and embeddings untouched.

That last cascade step is why the assign job's selection is **`assigned_at <
embedded_at`, not merely "has no assignment row"**. A re-extracted conversation
already *has* an assignment for the active run — a stale one, pointing at the
topic its previous facet text landed in. Selecting only unassigned rows would
leave it stale forever. Comparing the two timestamps needs no extra column and
covers both cases at once: never assigned, and assigned before the current
embedding. This matters most under a `PROMPT_VERSION` bump, which re-extracts
the entire corpus and would otherwise leave every assignment in the instance
silently pointing at a vector that no longer exists.

Note that `text_sha256`, not `conversation_end`, is the embedding's key. A
re-extraction that happens to produce the same composed text — a new turn that
did not change what the conversation was about — correctly skips the re-embed.
The tier below only recomputes when its own input actually moved.

### Fit and assign are separate operations

**Fit** — batch, slow cadence or admin-triggered. Reads every embedded facet
row, runs KMeans, writes a new `session_topic_runs` row with its topics and
assignments, then flips it `active` and marks the previous run `superseded`.
A completed run is immutable.

**Assign** — incremental, hourly, behind facet extraction. Its embedding
selection is three-part, and all three parts are load-bearing:

```
embed WHERE  no embedding row
          OR stored text_sha256      != current text_sha256
          OR stored embedding_version != EMBEDDING_VERSION
```

then assign every row whose embedding is newer than its assignment for the
active run (including rows with no assignment at all) to the nearest centroid.
No refit, no renaming, no LLM.

**The third clause is not redundant, and omitting it fails silently.**
`text_sha256` is computed from the composed text alone, so it does *not* move
when only `EMBEDDING_VERSION` changes — a model swap, a normalization tweak, a
composition change that happens to produce identical output for a given row. On
a two-clause predicate, a version bump would leave every row whose facet text
had not independently changed embedded under the *old* model indefinitely, and
the next fit would blend old- and new-model vectors in one KMeans run:
numerically valid floats, semantically incomparable, silently worse clusters
with no error and no self-correction. The fit additionally filters to rows whose
`embedding_version` matches the current constant — belt and braces, and
consistent with the run-level check already treating a version mismatch as fully
invalid rather than trusting the tier above it to have been cleaned.

A row that had no embedding when the fit ran is simply unassigned until the next
assign tick picks it up — the fit does not wait for the embedding backlog to
drain, and a partially-embedded corpus produces a valid run over the rows it
had.

### Drift is measured, not assumed

Every assignment stores its distance to the centroid and whether it came from
the fit (`assigned_by='fit'`) or from incremental assignment
(`'nearest_centroid'`). The run stores the fit's own mean distance. So the page
can state "31% of conversations were assigned after the last fit, at 1.4× its
mean distance" rather than leaving an operator to guess whether the topics are
still true — and the refit trigger is that measurement rather than a cadence
picked in advance.

**Drift is not a coverage metric, and must not be read as one.** It is computed
over rows that *have* an assignment, so a row that never got embedded — because
the backlog has not drained, or because this worker's embedder degraded (see
*Degradation* below) — is invisible to it. A growing never-embedded backlog would
leave drift looking healthy while an increasing share of the corpus silently
falls out of clustering altogether. **Pending-embedding count is therefore
reported as its own first-class number** beside drift, not folded into it: one
answers "are the topics still true", the other answers "are the topics still
about everything".

**"Drift" means exactly one thing** so the config key is unambiguous: the
fraction of the active run's assignments carrying `assigned_by='nearest_centroid'`.
`refit_drift_threshold: 0.20` therefore reads "refit once a fifth of the corpus
was placed without having been fitted". The mean-distance ratio is reported
alongside it because it is what tells an operator *whether* that fifth landed
anywhere sensible, but it is not part of the trigger — one number decides, and
the other explains.

## Storage

Four new tables, one Alembic revision (`0139_session_topics`, parented on
`0138_session_annotations`). It was authored as `0123` against the head of the
day; by the time the branch first landed, `main` had taken `0123` twice over,
so it was renumbered to `0138` on rebase — and then, before this branch itself
merged, `main` took `0138` too (for the unrelated `session_annotations`
table), forcing a second renumber to `0139`. Worth knowing if you read the
plan doc, which still shows the original `0123` number throughout. All
**Postgres-only** under the A3 PG-first ratchet: `*_pg.py` repositories
registered `PG`-only in `src.repositories._REGISTRY`, no DuckDB siblings, no
`src/db.py` `_vN_to_v(N+1)` step. SQLAlchemy models in `src/models/`, as always.
Multiple related tables in one revision follows `0029_collections_v82.py`, which
lands `file_corpora` + `corpus_files` + `corpus_chunks` together.

Two guards these tables trip that are easy to discover only via a red CI run, so
they are stated here rather than left to the implementer:

- **`_PK_COLUMNS` registration.** Three of the four have a composite (non-`id`)
  primary key, and `tests/db_pg/test_data_migration.py::test_non_id_pk_tables_are_in_pk_columns_map`
  fails on any `Base.metadata` table with a non-`id` PK missing from
  `scripts/migrate_duckdb_to_pg/__init__.py`'s `_PK_COLUMNS`. `session_facets`
  is already registered there; `session_facet_embeddings`, `session_topics` and
  `session_topic_assignments` must be too. (`docs/migrations.md` → "Adding a
  PG-only feature".)
- **`server_default` mirroring.** `tests/db_pg/test_alembic_roundtrip.py` runs
  with `compare_server_default=True`, so every default on a model column must
  mirror the migration's literal exactly — a client-side-only `default=` with no
  `server_default` reads as drift even when type and nullability agree. This
  bites the boolean and enum-ish columns here (`is_misc`, `status`,
  `assigned_by`). `src/models/session_facets.py`'s docstring explains the
  constraint in full.

### `session_facet_embeddings` — PK `(source, thread_id)`

FK to `session_facets(source, thread_id)` `ON DELETE CASCADE`. Columns:
`text_sha256`, `embedding_version`, `embedding` (`sa.ARRAY(sa.REAL)`, 384),
`embedded_at`. Length is validated at write time, matching the live check in
`src/repositories/corpus_chunks_pg.py` (`_EMBED_DIM = 384`, raising
`ValueError`).

**On the column type.** `corpus_chunks.embedding` is the shape precedent but
*not* the rationale: that table chose `real[]` over pgvector to match DuckDB's
`FLOAT[384]` storage precision so embeddings round-trip identically on both
backends, and it is a frozen pre-A3 pair that still has a DuckDB side. These
tables are PG-only and have no such sibling, so that reason does not transfer.
The reason `real[]` is still correct here is simpler: pgvector is not installed
in this codebase — no migration issues `CREATE EXTENSION vector`, and the only
mentions of it are comments calling it a future option. Choosing `real[]` avoids
introducing a new Postgres extension dependency for one feature, which is a
deployment burden well out of proportion to k=125 centroid comparisons per
assignment.

**Why this is not a column on `session_facets`.** `SessionFacetsPgRepository.upsert`
builds its `ON CONFLICT DO UPDATE` set as *every column except the primary key*,
read from `table.columns`. An `embedding` column would therefore be overwritten
on every re-extraction — including by a facets driver running on the default
image with no embedder available, which would write `NULL`. The separation is
forced by the existing write path, not a matter of taste. It also reflects a
real difference: facets are gated on `session_analysis.enabled`, embeddings
additionally on an image variant.

**The one genuine trade here is caching embeddings at all.** 25k short texts
through bge-small is on the order of a minute or two of CPU and costs nothing,
so a refit could recompute from scratch and this table would not exist. They are
stored because it makes a refit's runtime dominated by KMeans rather than by
torch — which is what lets the refit cadence be a policy choice instead of a
cost ceiling — and because a fit that fails partway should not repay the whole
embedding bill. Roughly 38 MB of Postgres at 25k rows.

### `session_topic_runs` — PK `id` (`String`, uuid4)

`created_at`, `completed_at`, `status` (`running` | `active` | `superseded` |
`failed`), `algorithm`, `k`, `n_conversations`, `random_seed`, `n_init`,
`embedding_model`, `embedding_version`, `mean_distance`, `error`.

### `session_topics` — PK `(run_id, topic_id)`

`size`, `centroid` (`REAL[]`, 384 — the same vector space as `embedding`, and
length-validated on the same rule), `mean_distance`, `medoid_source`,
`medoid_thread_id`, `provisional_name`, `is_misc`. Increment 3 adds `name`,
`description`, `named_at` here.

### `session_topic_assignments` — PK `(run_id, source, thread_id)`

`topic_id`, `distance`, `assigned_by` (`fit` | `nearest_centroid`),
`assigned_at`. Indexed on `(run_id, topic_id)` for drill-through.

**Why assignments are run-scoped rather than columns on `session_facets`.**
The reason applies in increment 2, not only later: a fit that dies halfway
leaves a `status='failed'` run beside an untouched `active` one. Assignments as
columns would leave the corpus half-old and half-new with nothing recording
which half is which. The run scoping additionally gives increment 3 the property
it will need — the previous run stays live and fully named while the new fit is
being named, instead of every topic name blanking for the duration of a naming
pass.

## What gets embedded

`compose_facet_text(row)` — pure, stdlib only — joins `task_label` and
`task_summary`, normalized (stripped, whitespace collapsed).

It **deliberately excludes `task_category` and `outcome_type`.** Putting the
enum in the vector pulls the clusters toward the enum's own boundaries, after
which the clusters can only ever confirm it. Left out, the leaves are
independent evidence: a cluster straddling `sql-authoring` and
`troubleshooting` is a finding *about* the enum, and increment 4 gets to decide
which of the two owns the mid-tier of the hierarchy. This is the same reasoning
as the top-level invariant — do not feed the clustering anything whose surface
structure will dominate the distance you actually care about.

Rows where extraction produced neither field are **excluded from clustering**,
not embedded as empty strings.

`EMBEDDING_VERSION` lives beside the composer and is bumped when the
composition, the normalization, or the model changes. With `text_sha256` it is
the complete embedding cache key.

**A bump also invalidates the active run, not just the embeddings.** The stored
centroids are points in the old vector space, so assigning a newly-embedded row
against them is meaningless rather than merely imprecise. This is what
`session_topic_runs.embedding_version` is for: an active run whose
`embedding_version` differs from the current constant is treated as invalid and
forces a refit, ahead of the age and drift triggers. Cheap to honor, and it is
the difference between a version bump degrading gracefully and the dashboard
quietly reporting nonsense.

## The fit

- **k** = `clamp(round(n / target_topic_size), 2, max_topics)`. Default
  `target_topic_size = 200`, `max_topics = 500`. At 25k conversations that is
  k = 125, next to the reference pipeline's 121 from 25k+.

  **No silhouette sweep.** A sweep multiplies runtime by the candidate count for
  a score that is notoriously flat on cosine-normalized 384-dim text embeddings,
  and the real constraint on k here is not a statistical optimum — it is how many
  topics a human can review and increment 3 can afford to name. Sizing k by
  target topic size states that constraint directly instead of laundering it
  through a metric that does not measure it.

- **Minimum corpus.** Below `min_conversations` (default 100) the fit refuses
  and reports "not enough analysed conversations", rather than emitting k = 2
  noise that looks like a result.

- **Algorithm.** `MiniBatchKMeans`, k-means++ init, `random_seed` (default 42)
  and `n_init` stored on the run. `embed_texts` returns L2-normalized vectors
  (`normalize_embeddings=True`), so Euclidean KMeans over them *is* spherical /
  cosine clustering — plain KMeans is correct here, not an approximation of
  what is wanted.

- **Miscellaneous bucket.** Any cluster with `size < min_topic_size` (default 5)
  collapses into reserved `topic_id = 0`, `is_misc = true`. This targets the
  failure mode that actually bites: KMeans emitting degenerate slivers that
  increment 3 would then pay an LLM call each to name.

  Per-point outliers are **not** bucketed. Their distance is stored and
  surfaced, because a conversation far from every centroid is information about
  the run, not a defect in the conversation.

- **Provisional name.** For each surviving topic, the conversation whose vector
  is nearest the centroid; its `task_label` becomes `provisional_name`, and
  `(medoid_source, medoid_thread_id)` is stored so the page links through and
  increment 3 can seed its stratified sample from a known-representative row.

- **Determinism.** The same embeddings, seed and k produce the same topics. This
  is a tested property, not an incidental one: without it a changed dashboard
  cannot be explained.

## Keeping the core pure

`src/session_analysis/` keeps its no-DB / no-HTTP / no-LLM contract. The sklearn
surface is one thin adapter; everything else is plain Python over lists, so it
tests the way `reconcile.py` does.

```
src/session_analysis/
├── facet_text.py   stdlib only — compose_facet_text, text_sha256,
│                   EMBEDDING_VERSION
├── topics.py       stdlib only — choose_k(n, cfg),
│                   collapse_small_topics(labels, floor),
│                   summarize_topics(labels, distances)
└── fit.py          the ONLY module importing sklearn/numpy, and lazily:
                    _kmeans(vectors, k, seed) -> (labels, centroids,
                    distances), then hands off to topics.py
```

`choose_k` and `collapse_small_topics` are where a bug would be silent and
expensive, and both test with hand-written integer lists — no model, no vectors,
no database.

## Jobs and scheduling

Two job kinds:

- **`session-topics-assign`** — LIGHT lane, hourly on
  `SCHEDULER_SESSION_TOPICS_INTERVAL` (seconds, default `3600`). Embeds
  unembedded rows (bounded by `max_embed_per_run`), assigns unassigned rows to
  the active run's nearest centroid.
- **`session-topics-fit`** — LIGHT lane, `lease_seconds =
  _DEFAULT_HEARTBEAT_PROTECTED_LEASE_S` (300), `retry_in_seconds = None`. No
  scheduler row of its own.

**Both kinds are LIGHT, and the EXTRACTION lane is deliberately not used** —
this reverses an earlier draft of this design, for two reasons that only
surfaced on review:

1. **EXTRACTION is not polled by default.** `app/worker/runtime.py`'s
   `_DEFAULT_LANES` is `(HEAVY, LIGHT)`; a process polls `extraction` only when
   `AGNES_WORKER_LANES` names it, which in practice means the profile-gated
   `extraction-worker` compose service that exists for the SharePoint connector
   and requires the full role-split (Postgres, Redis coordination, explicit
   secrets). Worse, no published image is both EXTRACTION-capable and
   embeddings-capable: `image-rich.yml` builds with no `--target`, so it
   produces the `app` stage, never `worker`. A fit enqueued onto EXTRACTION on
   any documented deployment shape would sit `queued` forever, producing no
   topics and no error.
2. **The fit is not actually the expensive step.** The earlier draft justified a
   special lane with "minutes of CPU", which mis-attributed the cost:
   `MiniBatchKMeans` over 25k×384 at k=125 is seconds. The minutes belong to
   *embedding*, which lives in the assign job and is already bounded by
   `max_embed_per_run` per tick. With the cost in the right place, the fit is an
   ordinary LIGHT job and needs no lane of its own.

`LIGHT` runs at concurrency 2 and already hosts `session-facets` (which holds a
slot for up to its 240s budget), so a fit taking one slot briefly is the same
shape as what that lane already carries. Tuning follows `app/worker/kinds.py`'s
"Lease/retry tuning" note — size the lease to the heartbeat, never to expected
duration. `retry_in_seconds=None` on the fit is deliberate rather than an
oversight: a failed fit needs no auto-retry because the next assign tick
re-enqueues it anyway (there is still no valid active run), and the tested
invariant that a failed fit leaves the previous active run intact means nothing
degrades while an operator looks at it.

`session-topics-assign` takes `retry_in_seconds=300`, matching `session-facets`.

**The fit is enqueued by the assign job, not cron'd.** At the end of each assign
tick: if there is no active run, the active run's `embedding_version` no longer
matches the current constant, the run is older than `refit_interval_days`, or
drift exceeds `refit_drift_threshold`, enqueue a fit. One scheduler row in
total; the first fit happens automatically after the feature is enabled; and the
refit trigger is measured state rather than a cadence guessed in advance.

**The enqueue must use a FIXED idempotency key** —
`enqueue("session-topics-fit", {}, idempotency_key="session-topics-fit")`,
mirroring `_maybe_enqueue_distribution_mirror` in `app/worker/kinds.py`. The
jobs table carries a partial unique index on
`idempotency_key WHERE status IN ('queued','running')`, so a fixed key dedupes
against a fit that is *already running*, not merely one still pending. Two
overlapping assign ticks therefore cannot spawn two concurrent KMeans runs.
`POST /api/admin/session-analysis/topics/refit` uses the **same key**, so an
operator clicking "refit" while an automatic fit is in flight joins it instead
of racing it.

(An adjacent docstring is stale and should be corrected in the implementation
PR: `src/repositories/session_facets_pg.py` says the queue "dedupes a pending
key, not a running one", which does not match the index in
`src/repositories/jobs_pg.py`. One line, in a file this increment touches
anyway.)

**Ordering inside the fit job matters.** The run row's `status` must flip to
`active` / `failed` as the *last* step before `jobs_repo().complete()` /
`.fail()`. Completing the job first would open a window where the idempotency
key is released but the domain state still reads "no active run", so the next
assign tick would enqueue a second fit — reopening exactly the race the fixed
key closes.

Registration follows the same off-by-default discipline as `session-facets`: the
row is built in `services/scheduler/__main__.py::build_jobs()` only when the
feature is on, so a disabled feature emits no row rather than a row whose
handler no-ops. As with every conditionally-registered row, enabling takes
effect on the next scheduler restart; the admin refit endpoint needs no restart,
which is the point of it.

**A note increment 3 must not inherit silently.** Auto-refit is free here —
increment 2 makes no LLM call anywhere. Once naming lands, an automatic refit
implies an automatic re-naming bill across every topic. Increment 3 must decide
explicitly whether naming follows a refit automatically or waits for an
operator; it is recorded here so that decision is made rather than defaulted.

## Configuration

```yaml
session_analysis:
  enabled: false
  clustering:
    enabled: false            # separate gate — needs a different image variant
    target_topic_size: 200    # clamp [20, 5000]
    min_topic_size: 5         # clamp [2, 100]
    min_conversations: 100    # clamp [10, 100000]
    max_topics: 500           # clamp [2, 2000]
    refit_interval_days: 7    # clamp [1, 365]
    refit_drift_threshold: 0.20  # clamp [0.01, 1.0]
    random_seed: 42
    max_embed_per_run: 2000   # clamp [1, 50000]
```

`clustering.enabled` is a **separate** gate from `session_analysis.enabled`,
because clustering needs a different image variant: an operator running facets
on the default image must be able to leave clustering off without that reading
as a misconfiguration. Clustering is meaningless without facets, so it nests
under and requires `session_analysis.enabled`.

`get_session_analysis_clustering_config()` (`app/instance_config.py`) is the
single resolution point. It returns `None` — not a dict with `enabled: False` —
when the feature is off, so every caller guards with one `if cfg is None:
return`, matching `get_session_analysis_config()`. Malformed values are clamped
or defaulted, never raised: this is read on a scheduler tick, and a typo in
`instance.yaml` should degrade the feature rather than take the tick down. The
commented block in `config/instance.yaml.example` documents the same keys and
defaults.

### Availability is a five-way gate with five distinct messages

Never one generic "unavailable":

1. `session_analysis.enabled` false → session analysis is off
2. `clustering.enabled` false → clustering is off
3. the embeddings extra is absent → requires `agnes[embeddings]` (the `-rich`
   image)
4. DuckDB app-state backend → `available: false`, reason "requires the
   Postgres app-state backend", as a clean `200`, not a `501` (implementation
   note: the design's original intent here was a typed `501`
   `requires_postgres_backend`, matching `session_facets`' raw repo-resolution
   behavior; the shipped endpoints and both job handlers instead catch
   `RequiresPostgresBackend` explicitly and degrade to this reason, the same
   way `/api/admin/session-analysis/summary` already does for facets — which
   is what lets these routes stay out of `_PG_ONLY_ROUTE_EXEMPTIONS`: the
   parity sweep only exempts a route that actually diverges by status code
   between backends, and catch-and-degrade means these never do)
5. the extra is installed but this worker's embedder degraded at runtime →
   restart the worker (see *Degradation* below) — **never** conflated with 3

Check 3 uses `embedding_capability()` on every read/labeling path — the cheap
import-spec probe that never triggers a model load — and `embedding_available()`
only inside the job, honoring the split that module's own docstring draws.

**But `embedding_capability()` alone cannot separate 3 from 5, and the page
could not use it for that even if it could.** The probe returns `False` both
when the extra is absent and when a load/encode already failed (`_model` is
`False`, which that function documents as the truth). More decisively, the
degradation is *per-process* and the page renders in the **api** process, which
has no visibility into the **worker** process's cached `_model` at all — a probe
run on the api side would cheerfully report "capable" while every assign tick on
the worker is silently no-opping. The persisted failure signal written by the
assign job is therefore not a convenience for a nicer error message; it is the
only channel through which the api process can learn this happened.

## API and surface

Three endpoints, all `Depends(require_admin)`, all with an audit posture
declared in `src/audit_posture.py`; the refit action is registered in
`src/audit_events.py`'s `CATALOG` and written through `log_safe`.

- `GET /api/admin/session-analysis/topics` — active run summary plus topic rows
- `GET /api/admin/session-analysis/topics/{topic_id}` — sample conversations
- `POST /api/admin/session-analysis/topics/refit` — enqueue a fit

The UI is a **Topics section on the existing `/admin/session-analysis` page**,
not a new page. No nav change is required, so `tests/test_web_admin_nav.py`
needs nothing, and the topic mix belongs directly beside the category mix it
refines. Page-shell contract as always: `ds.*` macros (auto-imported), `--ds-*`
tokens only, page CSS in `{% block head_extra %}`, guarded by
`tests/test_design_system_contract.py`.

Content:

- run banner — fitted when, k, n, % assigned since the fit, drift vs. the fit's
  mean distance
- topic table — provisional name, size, share, `source` breakdown, mean
  distance, link to the medoid conversation
- drill-through — conversations ordered by distance ascending, so the most
  representative appear first

**No CLI or MCP surface**, following increment 1. This is admin telemetry, like
`/admin/telemetry`; the REST×CLI×MCP sync-map row is satisfied by the deliberate
scope call recorded here, not by an omission.

## Testing

TDD, with the pure modules carrying the weight exactly as in increment 1.

- **`facet_text.py`** — composition and normalization, table-driven; sha
  stability across runs; an explicit test that `task_category` / `outcome_type`
  text never reaches the composed string (the exclusion is a design decision, so
  it gets a guard, not a comment)
- **`topics.py`** — `choose_k` boundary table (below minimum, 25000 → 125, both
  clamps); `collapse_small_topics` over hand-written label lists including
  all-small and none-small; `summarize_topics` medoid selection
- **`fit.py`** — three synthetic well-separated blobs with a fixed seed; assert
  k = 3 recovers them and that two runs produce identical labels; skipped when
  sklearn is absent
- **repositories** — PG contract tests for all four tables, including the
  cascade delete from `session_facets`
- **drivers** — fake embedder; assert each of the three cache tiers skips and
  re-does correctly, and the invariant that matters most: **a failed fit leaves
  the previous active run intact**. Three review-driven cases specifically:
  (a) bumping `EMBEDDING_VERSION` with facet text **unchanged** re-embeds every
  row and forces a refit — the silent-failure case a two-clause predicate would
  miss; (b) two overlapping assign ticks, and a manual refit during a running
  fit, each produce exactly one fit, proving the fixed idempotency key;
  (c) an embedder that raises on encode leaves a persisted, distinguishable
  degradation signal, and the fit still completes over the already-stored
  vectors
- **API** — `shared_app` fixture, never `create_app()`
- **guards** — design-system contract; parity sweep `_PG_ONLY_ROUTE_EXEMPTIONS`
  with `assert_pg_only_exemptions_fail_clean` proving a typed `501` rather than
  a raw 500; audit catalog and route posture

## Degradation: an inherited failure mode

`src/ingest/embeddings.py::embed_texts` flips its module-global `_model` to
`False` on **any** encode failure — a malformed input, or a `MemoryError`
surfacing from the torch runtime under pressure, both anticipated in that
module's own docstring — and `_load_model` short-circuits on a non-`None` cached
value. The degradation is therefore **process-wide and permanent until
restart**, by design: it exists so a retrieval request that just failed can
honestly label itself lexical-only rather than repeat an expensive failure.

Increment 1 never touched embeddings, so this risk is new here and is recorded
rather than inherited silently.

- **The assign job is exposed.** It is the only new caller of `embed_texts`. One
  bad encode and that worker process stops embedding — every hourly tick,
  forever, silently — until someone restarts it.
- **The fit job is not**, because it only reads stored vectors and never calls
  `embed_texts`. That is a real dividend of the tier separation and is stated
  here as intentional: on a poisoned process the fit still runs correctly, just
  over a corpus that has stopped growing.
- **The availability gate must distinguish this from a missing extra.** Once
  `_model` is `False`, `embedding_capability()` documents that this *is* the
  truth and returns `False` — so a naive gate reports "requires
  `agnes[embeddings]`" on an instance that demonstrably has the right image,
  sending an operator to rebuild a container when the fix is to restart a
  worker. The assign job therefore RAISES a typed `EmbedderDegraded` whose
  message carries the marker `embedder_degraded:`; the worker runtime persists
  that message into `jobs.error`, and the page reads it back via
  `jobs_repo().list(kind="session-topics-assign", limit=1)` to say
  **"embeddings degraded on this worker since <ts> — restart to recover"** as
  its own fifth state, distinct from the four gates above.

  **It must be PERSISTED, not a process-local flag.** An earlier draft of this
  design's implementation plan specified a module global, which cannot work:
  the page renders in the api process and a worker's global is invisible to
  it, so the fifth gate would never fire in production — the plan's own comment
  justified the global by citing exactly the cross-process invisibility that
  rules a global out. `jobs.error` is the cheapest correct channel: it already
  exists, it already crosses the process boundary, and a degraded embedder
  genuinely IS a job failure, so marking the job failed is honest rather than a
  workaround. Raising also means the job retries and keeps failing until
  someone restarts the worker, which is the loud signal this state deserves.

Deciding whether a scheduled batch job *should* inherit an interactive path's
permanent degradation flag at all — rather than attempting a fresh load on its
next tick — is out of scope here: it would change `src/ingest/embeddings.py`'s
contract for retrieval too. The distinguishable signal is the increment-2
obligation; revisiting the shared flag is a separate, wider change.

## Security

Per `.claude/skills/agnes-conventions/references/security.md`:

- `provisional_name` and medoid labels are LLM-derived from untrusted transcript
  content and now render in HTML. Jinja autoescape covers them and **nothing
  gets `|safe`**.
- Vectors, names and ids are parameterized into SQL, never interpolated.
  `REAL[]` length is validated at write time.
- **Forward-looking, recorded now because it is cheap now and expensive later:
  a medoid label can carry prompt injection aimed at increment 3's naming LLM.**
  Increment 3 must pass cluster samples through the untrusted channel and never
  the system prompt — the same boundary increment 1 drew for transcripts.

**Increment 2 adds zero network egress and zero LLM cost.** Embedding is local,
KMeans is local, the fit is local. That is a large part of why auto-refit is
safe here, and it is the property increment 3 changes.

## Out of scope

- LLM cluster naming (increment 3) — provisional medoid names only
- Hierarchy, categories, themes, 2D projection (increment 4)
- Name QA and deduplication (increment 5) — the known failure mode of this
  pattern, addressed where the names are actually generated
- The flattened per-conversation topic-path view (increment 6)
- Any analyst-facing surface; this stays admin-only
- A torch-free embedding backend, and any external embedding API

## Later increments

Unchanged from increment 1's sketch, with 2 now specified:

- **3 — Cluster naming.** LLM names each leaf from a stratified sample seeded at
  the medoid. Must settle whether naming auto-follows a refit (see *Jobs and
  scheduling*), and must treat sample text as untrusted (see *Security*).
- **4 — Hierarchy & projection.** Roll leaves into categories and themes; decide
  whether the `task_category` enum or the discovered clusters own the mid-tier.
  2D coordinates for a map view.
- **5 — QA & deduplication.** Distinct clusters collapsing to identical names is
  the known failure mode of this pattern. Not skippable.
- **6 — Flatten.** Likely a view rather than a materialized table, since Agnes
  has no separate warehouse to flatten into.
