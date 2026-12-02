# One search index behind LangChain interfaces — design

Status: draft for review, 26 Nov 2026. Ticket: Linear TEAG-2860, parent TEAG-1908. Related:
TEAG-2832 (a model change keeps search working), ADR 0015 (hybrid search blends the raw cosine).

## The problem

Search vectors live in three searched stores and one clustering store, each with its own
table, job, model key and access shape. A model change has to be built once per store
(the four slices of TEAG-2832), and every store carries its own copy of the ranking.

| Store | Table | Vector column | Vector index | Text index | Model key | Access |
|---|---|---|---|---|---|---|
| Collections chunks (up to about 14.5 M rows on the largest instance) | `corpus_chunks` (+ `corpus_chunk_vectors`) | `real[]` | none | GIN on `to_tsvector('simple', text)` | built-in key (`bge-m3`) | collection grants and per-file rules, joined from `corpus_files` |
| Personal notes | `knowledge_repository_chunks` (+ `..._chunk_vectors`) | `real[]` | none | GIN on `tsv` | built-in key | owner, visibility and federation scope, joined from the file row |
| Artifact sections | `artifact_search_sections` | `vector` or `real[]` | partial HNSW per dimension | separate table `artifact_search_index` | `model_fingerprint` string | artifact owner, grants, audience, joined from `artifacts` |
| Session facets | `session_facet_embeddings` | `real[]` | none | none | HF model name | none: only feeds topic clustering |

Facts that shape the design (from a read of the code on 26 Nov 2026):

* Only artifact sections use pgvector. Collections and notes search lexical first, then score the
  cosine in Python (`rank_chunks`): Collections over a shortlist of 500 candidates, notes over up to
  2,000 lexical candidates passed on directly; a hit with no word overlap is invisible by design
  (ADR 0015).
* The three searched stores fuse differently: Collections and notes blend `0.5 * lexical + 0.5 * cosine`,
  artifacts use reciprocal rank fusion plus a re-ranker.
* Access is never a column on the vector row; it is a join to the owning object.
* Facets are not searched. They are out of scope for the one index (see Not in scope).

## Goal

One documents table, one vectors table keyed by `(document, model)`, adapters on LangChain interfaces,
and one place where a model change is built and served from. Customers see the same results as today
until a source is switched, and then results that are no worse.

## Design

### Documents

`search_documents(id, kind, source_id, owner_ref, content, metadata jsonb, content_hash, tsv, created_at, updated_at)`.

* `kind`: `collection_chunk`, `note_chunk`, `artifact_section` (more later).
* `source_id`: the id of the thing in its own store (chunk id, `(user_id, path, ordinal)`, artifact section key).
* `owner_ref`: the id the access check joins on (collection id, user id, artifact id). It is not an access list.
* `content_hash`: change detection per chunk. Collections has it only per file today, so chunks of an unchanged file keep their vectors by file hash and the chunk hash is filled from the migration.
* `tsv`: stored, GIN-indexed, so the word candidates come from one index.

### Vectors

`search_vectors(doc_id, model, embedding)`, primary key `(doc_id, model)`.

* `model` is one key for every store: the model fingerprint (`model|dims|builtin-or-url|revision`, as artifact sections store it today), so a revision change of a model is a new key and the build job sees its vectors as missing. Collections and notes store no fingerprint today, and Collections vectors may come from a configured endpoint instead of the built-in model. The copy therefore uses the model configured when it runs: it keys a vector with the fingerprint of the active configuration (built-in or endpoint) only when the vector's length equals that model's dimension, and leaves any other vector uncopied so the build job makes it under the right key. The serving model stays in `embedding_serving`; that table holds the bare built-in key today, so moving it to the fingerprint (or keeping a mapping) is an open point.
* `embedding` is `halfvec` when pgvector is present. Measured: the table and index are half the size of `vector`, latency did not change, and an exact check on real vectors returned the same top 10 for `halfvec` and `float4` in 30 filtered queries. Without pgvector the column is `real[]` and search stays as today (see On-prem).
* Several models side by side are rows, not columns. The build of a new model is one paced job over `search_documents` left-joined to `search_vectors`; the four `has_missing_embeddings` implementations of TEAG-2832 collapse into one query.

### Access

No access list is copied onto documents. Every kind supplies a SQL subselect of the document ids a reader may see (the generalisation of `RetrievalScope`, which today names the corpus tables), and the one retrieval joins on it. Reason: grants and per-file rules change often, and a copied list would need an update over millions of rows for each change and could go stale. The cost is a join per query, which the current stores already pay.

The contract needs one more member than today: "reaches nothing", so a reader with no grants fails closed without running the query.

The isolation test comes first (step 2 of Delivery): for every kind, user A never sees a row that only user B may see, including through the vector path and the word path, and a reader with an empty scope gets nothing.

### Indexes

* One partial HNSW per model over `embedding::halfvec(dims)`, `WHERE model = '<key>'`. At most two exist during a model change. Nothing is an index per kind.
* `kind` and access stay SQL predicates. Measured on a scratch copy: a very selective predicate makes the planner skip HNSW for the btree plus an exact sort (exact result); a medium one stays on HNSW. pgvector applies filters after the index scan, so the widening and the exact fallback that artifact search already has stay.
* HNSW is not needed for steps 2 to 4 of Delivery. Reads are unchanged until step 5, so the large index is built last, once, on real data (see Risks).

### Adapters

On `langchain-core` interfaces only, over our own tables: `Embeddings` (the built-in and configured models), `VectorStore` (`add_documents`, `delete`, `similarity_search` with a scope predicate argument), `RecordManager` (keyed by `(kind, source_id)`, so two identical chunks of different notes are two records; the content hash is the version it compares, not the key), and one `BaseLoader` per source (`lazy_load`). `langchain-postgres` is not used: one table per store with one embeddings object does not fit a model in the key, and a dict filter cannot express the read scope.

### One retrieval

Vector and word candidates in one SQL, the read scope, then fusion and the re-ranker. Step 5 must decide the fusion: Collections and notes use the raw-cosine blend (ADR 0015), artifacts use reciprocal rank fusion. The decision is made with a measured comparison on real queries, not here. Until step 5 each source keeps its own ranking over the new tables.

### On-prem and no pgvector

The documents table, the word index and the vectors table with `real[]` work without the extension. Retrieval without it stays as today: word candidates in SQL, cosine over the shortlist in Python, and the in-memory snapshot for artifacts up to `search.memory_max_sections`. The column type is chosen at startup the way `enable_vector()` does for artifact sections. No new cloud-provider dependency.

### Migration

One-off, per source, in batches, with no re-embedding:

1. Create the tables (no HNSW yet).
2. Start the dual-write for the source first: every insert, update and delete of the old store also goes to the new tables, and the old table stays authoritative.
3. For each source in order notes, artifacts, Collections (largest last): copy with `INSERT ... SELECT ... ON CONFLICT DO NOTHING` in keyset batches of a few thousand rows, committing per batch, with a short `lock_timeout` and no table-wide lock. A row the live path already wrote wins over the copied one. With pgvector the vector is cast from `real[]` or `vector` to `halfvec`; without it the copy keeps `real[]` and no cast is named.
4. Reconcile: delete from the new tables the documents whose source row no longer exists, and compare content hash and vector presence per batch between old and new. A mismatch is repaired from the old table, not only counted; counts and a sample of vectors do not show a stale row. The repair takes row locks on the source rows of its batch (`SELECT ... FOR UPDATE`) before it reads them, so a live edit either finished before the repair read or waits for it, and the repair never writes a version older than the committed source; the `ON CONFLICT DO NOTHING` rule protects only the batch copy.
5. Switch the reads of one source. The dual-write stays on until the old table is dropped, so flipping back returns a current index and not the one from the cutover.
6. After one release, drop the old table, its job and the dual-write.

Rollback before the drop is the switch itself. The migration does not run by default: nothing reads the new tables until a source is switched.

## Measurements (search-lab, 26 Nov 2026, scratch schema, copy only)

pgvector 0.8.5, 1024 dimensions, real `corpus_chunks` vectors multiplied with noise, default HNSW parameters, `maintenance_work_mem` 2 GB.

| Rows | Layout | Table | Index | Build | Top 10 unfiltered |
|---|---|---|---|---|---|
| 400 k | `vector` column and `vector` index | 2,142 MB | 3,110 MB | 3:24 | 1.5 to 4.6 ms |
| 400 k | `vector` column, `halfvec` index | 2,142 MB | 1,036 MB | 2:04 | 1.4 to 4 ms |
| 400 k | `halfvec` column and index | 1,091 MB | 1,036 MB | 2:18 | 1.6 to 5 ms |
| 1 M | `halfvec` column and index | 2,728 MB | 2,572 MB | 9:02 (graph spilled after 768 k rows) | 4.6 to 7.5 ms |

Extrapolated to 18 M rows by size: `vector` about 236 GB for table plus index, `halfvec` about 96 GB. Recall on this synthetic set is low and falls with size (0.51 at 400 k, 0.40 at 1 M, ef 100) because the added noise is large; on the real vectors alone (19 k rows) it was 0.98, and a filtered query was exact. The synthetic recall is a trend, not a result. The first recall figures of the pass were wrong (a non-deterministic query pick) and were discarded.

## Risks and open points

* Build at 18 M: the graph must fit in `maintenance_work_mem` to build in reasonable time (pgvector documents this); that is about the index size, 50 GB for 18 M `halfvec`. The build runs once, on the machine that holds the data, and the setting is raised for that one session only.
* Recall and the HNSW parameters (`m`, `ef_construction`, `ef_search`) are not known at real scale. They are measured on a copy of real data at step 4 of Delivery, before any read is switched. The two instances checked (a lab instance and an R&D instance) hold about 33 k and 19 k real vectors.
* Binary quantization (an expression index on `binary_quantize(embedding)::bit(n)` with a re-rank by the stored vector) is the documented way to shrink the index further. It needs no schema change and is added only if the build or the memory is a problem; its recall cost is measured then.
* Alternative index extensions (StreamingDiskANN, RaBitQ based) sit on the same table, so choosing pgvector now does not lock the data. They are not evaluated here.
* A separate vector service is rejected: one process, no extra datastore (`docs/architecture.md`), and the on-prem parity rule.
* Fusion differs between stores today; step 5 decides.

## Not in scope

* Session facets: they feed clustering, not search. Their per-model storage from TEAG-2832 stays as it is.
* Corporate memory proper (`memory_items`): lexical only today.
* A live Confluence or Slack connector. A loader per source is an adapter on `BaseLoader`; writing new connectors is separate work.
* Changing the ranking or the re-ranker before step 5.

## Delivery

One issue per step, each its own PR, none of them changes reads until step 5:

1. This note (TEAG-2860).
2. Tables, adapters and the isolation test, with no reader and no writer (migration adds two empty tables).
3. Dual-write and batched copy for notes, then artifacts, each with the verification query.
4. The same for Collections, preceded by a rehearsal on a copy of real data: build time, memory, recall.
5. One retrieval and the switch of reads source by source; delete of the old tables and jobs.
