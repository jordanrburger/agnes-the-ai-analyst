---
name: agnes-search-setup
description: Walk an operator or agent through setting up the search models of one Agnes instance, from picking the variant (built-in bge-m3 or bge-small, a GPU model server, the customer's own server, a vendor API), prepare the host and key, check, apply, verify and roll back. Use when someone asks to set up, change, check or switch off embeddings, semantic search or the re-ranker on an instance.
---

# Set up the search models of an instance

The page [`docs/admin/better-search-setup.md`](../../../docs/admin/better-search-setup.md)
is the master: the variants, the settings and what a change costs. This skill is
the order to work in and where a person must approve. When the two differ, the page
wins; fix the skill.

One instance embeds artifact search and collections with one model at a time. A
configured endpoint (`search.embeddings.url` and `.model`, or `.provider` naming an
`openai_compat` entry in `ai.providers` instead of `url`) serves both; empty, the
built-in model of the image does (`search.embeddings.builtin_model`: `bge-small`
while the rollout switch `bge_m3_default` is off, `bge-m3` once it is on or set explicitly). Notes, corporate memory and session analysis always
use the built-in model, so their text stays on the instance; say so when the
person asks what leaves the instance.

## Never

- Ask for, print or store a key value in chat, a file in the repo, a commit or a PR.
  The key goes through `agnes admin search-key set --value-stdin` from a file or a
  secret manager the person names. Name the vault row (`search/api_key`), never the value.
- Put a host name, address or key of an instance in a shipped file.
- Change an instance without the approval below, or run a command against an
  instance the person did not name. Check with `agnes whoami` first.
- Let `better_search` go on, or tell the person to turn it on, without the
  pgvector warning in step 8. On a database whose section column is still an
  array and whose server offers the `vector` extension, the first sweep deletes
  the section index rows and converts the column; nothing converts it back.
  Without the extension nothing is converted or deleted.

## Steps

1. **Name the instance and read its state.** `agnes whoami`, then
   `agnes admin search-models check --throughput --json`. It prints the model in
   use, whether it answers, the collection chunks still to embed and the chunks
   per second. Read-only. If the instance already runs a model, say so and ask
   what the person wants to change.
2. **Decide the variant** with the person, using the table in the page. Ask only
   what the table cannot decide: does text leave the instance, how large is the
   collection (chunks to embed from step 1), is there a GPU. State the cost of a
   change: every stored text is embedded again, and a collection chunk matches by
   words only until its new vector exists. On a CPU, `bge-m3` embeds about 15
   times slower than `bge-small`; an instance with millions of chunks needs a GPU
   server or keeps the model it has. For the **Keboola GPU** preset, follow
   [Keboola GPU](../../../docs/admin/better-search-setup.md#keboola-gpu): the
   rollout switch and `search.keboola_gpu` come first and are the server
   operator's to set.
3. **Prepare the model server host.** For an endpoint: `host:port` goes on
   `AGNES_LLM_BASE_URL_HOST_ALLOWLIST` (the `llm_base_url_host_allowlist` input of
   the `customer-instance` module for a fleet instance, the instance's `.env`
   on-prem). The operator of the server sets it; this is a change of the
   instance's infrastructure, so it needs approval. Without the host on the list,
   saving the settings is refused. A running container keeps its old value: on
   Compose, recreate `app` (and `extraction-worker` when it runs) after editing
   `.env`; a restart does not re-read it.
   A new fleet instance given the module's `search_models` input already has the
   addresses and models in its first `instance.yaml`; it still needs the key.
   Capacity of the instance itself: resizing the VM does not raise the container
   CPU caps (`app_cpus` stays at 2.0), and RAM matters more than vCPU. The one
   search index needs about 2.6 KB per vector (1,024 dimensions, half precision),
   the older artifact section index about 8 KB, and either must fit in the
   Postgres limit; see *Sizing from the VM* in `docs/DEPLOYMENT.md`.
4. **Write the settings to a file** and show the diff:
   `agnes admin config apply search.yaml --dry-run`. Endpoint: `search.embeddings.url`,
   `.model`, `.dimensions` (and `search.reranker.*` when there is one). A server
   already in `ai.providers` can be named with `.provider` instead of `.url`; its
   address is `base_url` plus `/embeddings` or `/rerank`. Built-in:
   `search.embeddings.builtin_model` only, and on an instance that has an endpoint
   also `url: null`, `provider: null` and `model: null` under `search.embeddings`, because a key left
   out of the file keeps its value and the endpoint would stay in use. The
   endpoint variants apply to Postgres app-state instances only; the frozen
   DuckDB backend always uses `bge-small`.
5. **Get approval, then apply.** Applying a model change on an instance is the
   step a human approves, with the instance named. Then
   `agnes admin config apply search.yaml`.
6. **Store the key** if the server wants one, right after the apply: the key goes
   to the address saved at that moment, and one key serves both models.
   `agnes admin search-key set --value-stdin < file`, then
   `agnes admin search-key status` (`set` or `unset`). A part picked with
   `.provider` gets only that provider's key:
   `agnes admin ai-key set --provider NAME < file`.
7. **Check.** `agnes admin search-models check`: embeddings `ok` and the
   re-ranker `ok` or `off`, exit 0. On `failed` or `slow`, read the detail: it
   names the cause, the `hint` names the step, and `paused after N failures` means
   searches skip that model for a while (a good check ends it). Fix it before going on.
8. **Verify the effect.** `features.better_search` is a separate rollout switch,
   off by default, except on an instance created from the instance module, which
   starts with it on. This skill never turns it on or off: that belongs to a staged
   rollout the person runs, with approval. Before that person flips it on an
   instance, say that a section index still stored as arrays is converted once
   when the server offers the `vector` extension, and cannot be converted back
   (the page, *The pgvector step*), that every artifact is embedded again
   afterwards, and that step 1 gives hours for the collection backlog only, not
   for the artifacts; the person approves that for the named instance. With the switch on, `agnes artifact list
   "<a phrase from one artifact>" --json --envelope` carries `"search_mode":
   "semantic"` (`degraded` means words only; the model check can be healthy
   while searches degrade, so read it in real answers). With it off, there is
   no `search_mode` and that is correct. Collections: `agnes collections search
   "<a phrase>" --json` carries `retrieval: hybrid`, but that field only says
   vectors are configured, not that they ranked anything. To see them work, search
   a paraphrase that shares no word with a chunk and expect that chunk, after the
   chunks to embed reach zero. Right after a model change both stay on words
   until the background job has embedded the texts; `agnes admin search-models
   check` shows the chunks left. A change that keeps the vector length leaves old
   collection vectors in place and the count does not show it; see the page.
9. **Watch.** With millions of chunks the single background job needs days and
   holds a light-lane slot; on a Postgres instance with an embedding endpoint, park
   it and run parallel helpers as described in
   [Filling a large backlog faster](../../../docs/admin/better-search-setup.md#filling-a-large-backlog-faster)
   (changing the instance's jobs and starting processes in its containers is the
   operator's step, with approval). Come back to `check --throughput` until the chunks to embed reach
   zero, and report the time it took and the chunks per second. With
   `better_search` on, wait for `artifacts_to_index` to reach zero too. With it
   off the check does not show that field and the indexer does not rebuild
   artifact vectors, after a rollback either.
10. **Roll back** when a search misbehaves: set `search.embeddings.url: null`,
    `.provider: null` and `.model: null` to return to the built-in model, or set `builtin_model: bge-small`.
    Switching `better_search` off only stops artifact search from using vectors,
    and is for the rollout owner to decide. A rollback also embeds the stored
    texts again where the vector length differs.

## Report

Say which instance, the variant, the check output (state, ms, dimensions), the
chunks still to embed and their estimated hours, and what was left for a person.
