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
configured endpoint (`search.embeddings.url` and `.model`) serves both; empty, the
built-in model of the image does (`search.embeddings.builtin_model`: `bge-m3`
default, `bge-small` legacy). Notes, corporate memory and session analysis always
use the built-in model, so their text stays on the instance; say so when the
person asks what leaves the instance.

## Never

- Ask for, print or store a key value in chat, a file in the repo, a commit or a PR.
  The key goes through `agnes admin search-key set --value-stdin` from a file or a
  secret manager the person names. Name the vault row (`search/api_key`), never the value.
- Put a host name, address or key of an instance in a shipped file.
- Change an instance without the approval below, or run a command against an
  instance the person did not name. Check with `agnes whoami` first.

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
   server or keeps the model it has.
3. **Prepare the model server host.** For an endpoint: `host:port` goes on
   `AGNES_LLM_BASE_URL_HOST_ALLOWLIST` (the `llm_base_url_host_allowlist` input of
   the `customer-instance` module for a fleet instance, the instance's `.env`
   on-prem). The operator of the server sets it; this is a change of the
   instance's infrastructure, so it needs approval. Without the host on the list,
   saving the settings is refused.
4. **Store the key** if the server wants one. `agnes admin search-key set
   --value-stdin < file`, then `agnes admin search-key status` (`set` or `unset`).
5. **Write the settings to a file** and show the diff:
   `agnes admin config apply search.yaml --dry-run`. Endpoint: `search.embeddings.url`,
   `.model`, `.dimensions` (and `search.reranker.*` when there is one). Built-in:
   `search.embeddings.builtin_model` only.
6. **Get approval, then apply.** Applying a model change on an instance, and
   turning `features.better_search` on or off, are the steps a human approves,
   with the instance named. Then `agnes admin config apply search.yaml`.
7. **Check.** `agnes admin search-models check`: embeddings `ok` and the
   re-ranker `ok` or `off`, exit 0. On `failed` or `slow`, read the detail: it
   names the cause, the `hint` names the step, and `paused after N failures` means
   searches skip that model for a while (a good check ends it). Fix it before going on.
8. **Verify the effect.** Artifact search: `agnes artifact list "<a phrase from
   one artifact>" --json --envelope` carries `"search_mode": "semantic"`. Collections:
   `agnes collections search "<a phrase>"` answers with `retrieval: hybrid`. Right
   after a model change both stay on words until the background job has embedded
   the texts; `agnes admin search-models check` shows the chunks left.
9. **Watch.** Come back to `check --throughput` until the chunks to embed and
   `artifacts_to_index` reach zero, and report the time it took and the chunks per second.
10. **Roll back** when a search misbehaves: empty `search.embeddings.url` and
    `.model` to return to the built-in model, or set `builtin_model: bge-small`.
    Switching `better_search` off only stops artifact search from using vectors.
    A rollback also embeds the stored texts again.

## Report

Say which instance, the variant, the check output (state, ms, dimensions), the
chunks still to embed and their estimated hours, and what was left for a person.
