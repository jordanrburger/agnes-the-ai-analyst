# SA2-3: naming and placement of Conversation Topics

Slice SA2-3 of [the taxonomy design](../specs/2026-10-14-session-analysis-v2-taxonomy-design.md)
(§1.5, §1.7, §1.8). Umbrella #4330. Builds on SA2-2 (#4691), which stores the
durable Topic nodes and matches each fit to them without any LLM call.

**Outcome.** After a fit, every new or drifted Conversation Topic gets a name
and description written by the LLM, and is placed under a Conversation
Category and a Conversation Theme. An instance with no taxonomy yet gets its
Categories and Themes from one induction call. No migration: SA2-2's
`session_taxonomy_nodes` already has `name`, `description`, `parent_id`,
`named_centroid`, `named_at` and `name_pinned`.

**Not in this slice.** The taxonomy API, CLI, MCP tool and admin edits
(SA2-4); moving `task_category` readers (SA2-5); showing the names on the
page (SA2-9). The topics page keeps showing `provisional_name`.

## Pieces

1. **Pure core, `src/session_analysis/naming.py`.** No DB, no client.
   - Prompts: rules in the `system` channel; sample labels and summaries
     fenced as untrusted data, as `src/session_analysis/prompt.py` does.
   - JSON schemas for naming (`name`, `description`, `category`, optional
     `keep_name`) and for induction (`themes`, `categories`, `assignments`
     keyed by short refs the prompt showed).
   - Validation:
     - an unshown id falls back to the largest Category, flagged `unshown_id`;
     - dedup coercion: a `new` Category or Theme whose normalized name
       equals an existing one, or is within `SequenceMatcher` ≥ 0.85 of
       one, is coerced onto it;
     - a Topic name made only of generic words, or equal to another active
       Topic's normalized name, is a collision: one regenerate call, then
       the medoid's `task_label`;
     - caps (`max_new_categories_per_run`, `max_new_themes_per_run`): a
       proposal over the cap goes to the most similar existing node and the
       event records `placement_capped`.
   - Induction parsing: assigns each Topic exactly once; unknown refs are
     dropped and missed Topics reported for a second call. Above
     `induction_max_topics`, Topics are ordered by centroid similarity and
     batched, then a reconcile call groups the batches' Categories. Caps do
     not apply to induction, which is how a taxonomy starts.
2. **Job `session-taxonomy-name`** (`app/worker/kinds_session_taxonomy.py`,
   LIGHT lane), enqueued by `run_fit` after a run completes, keyed per run.
   - Skips cleanly when clustering is off, the backend is DuckDB, or there is
     no active run.
   - **Backfill hold:** while more than `naming_backfill_threshold` (default
     0.10) of analysed conversations lack a current embedding, it records
     nothing and names nothing; the previous names stay.
   - Queue: active Topics of the active run that are not pinned and either
     were never named, or drifted (cos(`centroid`, `named_centroid`) <
     `rename_check_below`, default 0.92). At most `max_naming_calls_per_run`
     calls (default 200), regenerations included; the rest wait for the next
     run.
   - Cold start (no active Category): name every Topic with no Category in
     view, then induce Categories and Themes.
   - Otherwise one call per Topic with the current taxonomy in view: every
     active Theme and Category with its description and up to five Topic
     names each. A drifted Topic is asked keep-or-rename and keeps its
     Category.
   - Writes per Topic: `name`, `description`, `parent_id`, `named_centroid`,
     `named_at`, plus events (`renamed`, `moved`, `created` for a new
     Category or Theme).
3. **Model and accounting.** `session_analysis.taxonomy.model`, else
   `session_analysis.model`, else the `ai:` block's model. Calls go through
   `connectors/llm` `extract_json` under `llm_context(workload=
   "session_analysis", purpose="session_taxonomy")`. Claude 5 thinks
   adaptively and has no request parameter to turn it off, so `max_tokens`
   is bounded instead.
4. **Configuration.** The remaining `session_analysis.taxonomy.*` keys of
   §1.8, read by `get_session_analysis_taxonomy_config()` on every call and
   declared in `_KNOWN_FIELDS`, with server-config layout rows and
   `docs/CONFIGURATION.md` rows. No environment variable.
5. **Docs.** `docs/session-analysis.md` gains "Naming and placement";
   `GLOSSARY.md` drops _(not built yet)_ from Conversation Topic, Category
   and Theme; a changelog fragment.

## Tests (exception 3, plus basic coverage)

- The naming parser and placement validation: an unshown id, an injected
  sample asking for a made-up id (exception 2), dedup coercion, caps,
  generic names.
- Induction parsing: missed Topics, unknown refs.
- Basic coverage of the job, with a stub extractor (a fake LLM transport, not
  a mock of our code): cold start names and places; the backfill hold names
  nothing; the call cap stops at the cap.

No assertion on names the LLM writes.
