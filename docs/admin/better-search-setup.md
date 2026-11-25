# Set up search models on an instance

An instance embeds text with one model at a time. That model serves artifact
search and document collections. It is either the model built into the image, or a
model server the instance calls. Notes in the knowledge repository, corporate
memory and session analysis always use the built-in model in the process, so
their text never leaves the instance. Nothing here needs a code change or a restart: every setting
is read on every call. The one exception is the allowlist, an environment
variable: a running container keeps the value it started with. On a Compose
install, editing `.env` is not enough; recreate the containers that call the
model (`docker compose up -d --force-recreate app`, and `extraction-worker` when
you run it). A fleet instance gets the new value when its infrastructure is
applied. The knobs are listed in
[`CONFIGURATION.md`](../CONFIGURATION.md) under *Artifact search*.

An agent can run these steps with the `agnes-search-setup` skill.

## Pick a variant

| Variant | Text leaves the instance? | Set |
|---|---|---|
| Built-in `bge-m3` | No | `search.embeddings.builtin_model: bge-m3`, or the rollout switch `bge_m3_default` on for every instance that sets no model. An instance that sets nothing keeps `bge-small` while the switch is off. On a CPU it embeds about 0.6 chunks per second (a 900 character chunk, measured on one machine), and each process that embeds holds about 2.3 GB of memory |
| Built-in `bge-small` (what an instance without a setting uses while `bge_m3_default` is off) | No | Nothing, or `search.embeddings.builtin_model: bge-small` to keep it after the switch goes on. English only, 384 numbers per text, 15 times faster on a CPU. For an instance that already holds a large embedded collection and must not embed it again |
| Our GPU, through the model gateway | Yes, to the gateway host | `search.embeddings.url`, `.model`, `.dimensions`, the reranker, the key and the allowlist entry |
| The customer's own server (vLLM, text-embeddings-inference, another server with the OpenAI embeddings shape) | Only to that server | The same keys as above |
| A vendor API | Yes, to the vendor | The same keys. Not verified yet; the vendor must answer the OpenAI embeddings shape |

An endpoint serves artifact search and collections at once. There is no separate
setting for collections. The table applies to Postgres app-state instances only:
the frozen DuckDB backend ignores the endpoint and always uses `bge-small`.

## What an endpoint needs

| Part | Where it is set | Notes |
|---|---|---|
| Model server host on the allowlist | `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, written by the `llm_base_url_host_allowlist` input of the `customer-instance` module | `host:port`. Whoever runs the server sets it, never an admin in the UI. Checked on save and before every call |
| Embeddings address, model, dimensions | `search.embeddings.*` | Editable in `/admin/server-config` (Integrations → Artifact search) or with `agnes admin config apply`. Both url and model: with only one, search uses words only |
| Optional re-ranking model | `search.reranker.*` | Without it, results are ranked by embeddings and words only |
| API key of the model server | Vault row `search/api_key` | `agnes admin search-key set --value-stdin`, never part of a config file |
| The artifact switch | `features.better_search` | Gates artifact indexing and search only. Collections use the model as soon as it is set |

The `vector` extension is optional. Without it, the artifact section vectors are
kept as arrays and each app process ranks them in memory, up to
`search.memory_max_sections`. Collection vectors are plain arrays in every case.

## Steps

1. Put the model server's `host:port` on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`. For a
   fleet instance this is the `llm_base_url_host_allowlist` input in its instance
   file; for an on-prem install it is the same variable in the instance's `.env`,
   and the containers are recreated as described above. When you switch from one
   server to another, keep both hosts on the list until the switch is done.
2. Write the models into a file and check it:

   ```yaml
   search:
     embeddings:
       url: https://models.example.com:10000/v1/embeddings
       model: BAAI/bge-m3
       dimensions: 1024
   ```

   `agnes admin config apply search.yaml --dry-run` shows the change, and the same
   command without `--dry-run` saves it. The address must answer the OpenAI shape
   (`POST {model, input: [str]}` answers `data[].embedding`).
3. Store the key: `agnes admin search-key set --value-stdin < key-file`, then
   `agnes admin search-key status`. One key serves both models, so the
   embeddings server and the re-ranker must accept it. The key is sent to
   whatever address is saved at that moment, so when you switch providers apply
   the new addresses first and store the new key right after; until then the new
   host gets the old key and refuses it, and searches match by words only.
4. Check what the server can reach: `agnes admin search-models check`. It calls the
   embedding model and the re-ranker once, and says `ok`, `slow`, `failed` with the
   reason, or `off`. It exits 1 unless the models are ready. A failed part carries
   a hint with the step that fixes the cause (allowlist, key, route, unreachable
   server, answer shape). A model that failed several times in a row is paused for
   searches (`search.breaker_failures`, `search.breaker_pause_seconds`): the check
   still calls it, shows the pause and its last error, and a good answer ends it.
5. Estimate the work before you keep the model: `agnes admin search-models check
   --throughput` times eight full-size chunks through the model in use and prints
   how many collection chunks still need a vector, the chunks per second and the
   hours the rest would take.
6. For artifact search, turn on `better_search` in `/admin/server-config`, or with
   `features: {better_search: true}` in the same file. It is a rollout switch, off
   by default and separate from the model settings: a model alone never makes
   artifact search semantic. Turn it on as part of a staged rollout, not as a
   side effect of the model setup (see
   [`feature-flags.md`](../feature-flags.md)).
7. Check: `agnes artifact list "a phrase from one artifact" --json --envelope` carries
   `"search_mode": "semantic"`. `degraded` means that search fell back to words:
   the models could not be reached, or the search deadline or the database cut it
   short. `agnes admin search-models check` can be healthy while searches still
   degrade, so read `search_mode` in real answers and watch
   `agnes_artifact_searches_total{mode}` (the share of `degraded`); do not rely
   on the check alone.

With the switch on, the `index` part of the check also counts the artifacts the
indexer still has to work on (`artifacts_to_index`, up to 1000), which follows the
progress after an upgrade or a model change. With the switch off the field is
absent and the indexer does not rebuild artifact vectors, after a rollback
either. Artifacts and collection chunks are embedded in the background. A text matches by
words only until its vector exists. `agnes artifact nearby <id>` answers `pending`
until the artifact's sections are indexed.

## Changing the model later

Changing the model, its address, its revision, its dimensions or `builtin_model`
indexes every artifact again, as long as `better_search` is on; with it off the
indexer leaves artifact vectors alone. A collection chunk is embedded again only when its
vector has another length than the model's: it matches by words only until the
background job replaces it; the job stops for nothing but a missing model, and
an endpoint that does not answer leaves the rest for the next run. A change that
keeps the vector length (another model, address or revision with the same
dimensions) leaves the old collection vectors in place, the backlog does not
count them, and new queries are compared against them. Prefer a change of vector
length, or ingest the files again (`agnes collections reingest <collection> <file>`,
one file per call). Run `agnes admin search-models check --throughput` first. An
instance with millions of chunks needs a model server on a GPU, or stays on the
model it has. Run the evaluation again before keeping the new model.

## Turning it off

Artifact search: turn the switch off. Search goes back to matching words and the
index stays unused. Everything else: empty `search.embeddings.url` and `.model` to
use the built-in model again (collection chunks are embedded again when the
vector length differs, artifacts when `better_search` is on), or set
`builtin_model: bge-small` for the lighter model.
