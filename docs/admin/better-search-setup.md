# Set up search models on an instance

An instance embeds text with one model at a time. That model serves artifact
search and document collections. It is either the model built into the image, or a
model server the instance calls. A model server receives the text of documents
and artifacts, search queries (a re-ranker also the text found for them) and,
with a bge-m3 model, the Brain's open knowledge questions, source gaps and the
memory items compared with them. Notes in the knowledge repository, session analysis and
company memory search always use the built-in model in the process. Nothing here needs a code change or a restart: every setting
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
| Keboola GPU, the preset (see [Keboola GPU](#keboola-gpu)) | Yes, to the hosts in the preset | The choice `keboola-gpu`, the key and the allowlist entry; the addresses and models come from `search.keboola_gpu` |
| Our GPU, through the model gateway | Yes, to the gateway host | `search.embeddings.url`, `.model`, `.dimensions`, the reranker, the key and the allowlist entry |
| The customer's own server (vLLM, text-embeddings-inference, another server with the OpenAI embeddings shape) | Only to that server | The same keys as above |
| A vendor API | Yes, to the vendor | The same keys. Not verified yet; the vendor must answer the OpenAI embeddings shape |

What a change costs, and how to leave each variant:

| Variant | Cost of changing the model to or from it | How to turn it off |
|---|---|---|
| Built-in `bge-m3` | Artifacts are embedded again while `better_search` is on. Collection chunks are embedded again when the vector length differs from the new model (`bge-m3` has 1024 numbers, `bge-small` 384) | `search.embeddings.builtin_model: bge-small`; artifact search alone: `better_search` off |
| Built-in `bge-small` | The same rule | `better_search` off for artifact search; there is no lighter built-in model |
| Keboola GPU | The same rule, plus the time the service needs for the whole backlog | Choose `bge-small` or `bge-m3` as the search model (that empties the addresses the choice filled in; see [Keboola GPU](#keboola-gpu)), then `agnes admin search-key clear`, then remove the hosts from the allowlist |
| Our GPU, through the model gateway | The same rule, plus the time the server needs for the whole backlog | Empty `search.embeddings.url`, `.provider` and `.model`, and `search.reranker.url`, `.provider` and `.model` when a re-ranker is set (it keeps receiving queries and passages otherwise), then `agnes admin search-key clear`, then remove the hosts from the allowlist |
| The customer's own server | The same rule | The same steps |
| A vendor API | Artifacts are embedded again with the vendor model while `better_search` is on, so their text goes to the vendor. Collection chunks go there only when their vector has another length than the model's; a vector of the same length stays | The same steps |

An endpoint serves artifact search and collections at once. There is no separate
setting for collections. The table applies to Postgres app-state instances only:
the frozen DuckDB backend ignores the endpoint and always uses `bge-small`.

## Keboola GPU

**Search model** in Instance settings offers **Keboola GPU** (`keboola-gpu`) next
to the two built-in models. It is greyed out, and saving it is refused with
`422 search_model_unavailable`, until both are true:

1. the rollout switch `features.keboola_gpu_search` is on (off by default; it is
   not on the settings page, so whoever runs the server sets it);
2. `search.keboola_gpu` holds the preset, with at least `embeddings_url` and
   `embeddings_model`, and `reranker_url` and `reranker_model` together or not at
   all.

Whoever runs the server writes both, with the values the service gave them:

```yaml
features:
  keboola_gpu_search: true
search:
  keboola_gpu:
    embeddings_url: <embeddings address>
    embeddings_model: <embedding model>
    dimensions: <vector length>
    reranker_url: <rerank address>
    reranker_model: <rerank model>
    reranker_prompt_template: <none or qwen3>
```

`dimensions`, `reranker_prompt_template` and `timeout_ms` are optional; the names
are those of the `search_models` input of the `customer-instance` module, which
does not write this preset. Put the hosts on the allowlist (step 1 below), apply
the file with `agnes admin config apply`, and only then choose the model, in a
second save: the choice is read against the preset already stored.

Choosing it (`search.embeddings.builtin_model: keboola-gpu`) is never stored as a
built-in model. The save copies the preset into `search.embeddings.url`, `.model`,
`.dimensions` and `.timeout_ms` and into `search.reranker.url`, `.model`,
`.prompt_template` and `.timeout_ms`. A value the preset leaves out returns to its
default, and a preset without a re-ranker empties the re-ranker. The built-in
model and `model_revision` stay as they were. Then store the key (step 3) and
check (step 4).

The save also records what it copied in `search.keboola_gpu_applied`; do not
edit it. Choosing `bge-small` or `bge-m3` afterwards empties the settings that
still hold those values; one you changed yourself stays. Turning the switch off
only stops new choices: an instance that already chose the service keeps calling
it until a built-in model is chosen.

The settings page shows Keboola GPU as selected only while the copied values equal
the preset. After the preset changes, the instance keeps calling what was copied
and the page shows a built-in model as selected. Choose `keboola-gpu` again to
copy the new values, or choose a built-in model to stop.

A picked provider (`search.embeddings.provider`, `search.reranker.provider`) is
overridden while the preset's addresses are stored. Choosing a built-in model
empties those addresses and the picked provider.

`agnes admin config apply --dry-run` compares your file with the stored settings,
so it does not list the values the server fills in or empties for this choice.

## What an endpoint needs

| Part | Where it is set | Notes |
|---|---|---|
| Model server host on the allowlist | `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, written by the `llm_base_url_host_allowlist` input of the `customer-instance` module | `host:port`. Whoever runs the server sets it, never an admin in the UI. Checked on save and before every call |
| Embeddings address, model, dimensions | `search.embeddings.*` | Editable in `/admin/server-config` (Integrations → Artifact search) or with `agnes admin config apply`. Both url and model: with only one, search uses words only |
| Optional re-ranking model | `search.reranker.*` | Without it, results are ranked by embeddings and words only. With it, artifact search re-ranks its best candidates (`top_n`), and so does Collections search unless `features.collections_rerank` is set to `false` (on by default since 2026-12-07: the text of those passages goes to the re-ranker; the ranking harness of ADR 0015 ran on both corpora, a question with a digit, fewer than five words or mostly capitalised words is never sent). A failing model leaves the order as it was |
| Or a named provider instead of an address | `search.embeddings.provider`, `search.reranker.provider` | The name of an `openai_compat` entry in `ai.providers` with a `base_url`, so a model server is entered once. Agnes calls `base_url` plus `/embeddings` or `/rerank` with that provider's key only (`agnes admin ai-key set --provider NAME`; none stored, none sent). Set `.model` too. A non-empty `url` wins. Adding a provider in the web UI needs `llm_model_routing`; `agnes admin config apply` does not |
| API key of a typed address | Vault row `search/api_key` | `agnes admin search-key set --value-stdin`, never part of a config file |
| The artifact switch | `features.better_search` | Gates artifact indexing and search only. Collections use the model as soon as it is set |

## The pgvector step

The `vector` extension is optional. Without it, the artifact section vectors are
kept as arrays and each app process ranks them in memory, up to
`search.memory_max_sections`. Collection vectors are plain arrays in every case.

On a database whose section column is still an array, the index sweep converts
it to the `vector` type once `better_search` is on and a model is set. The sweep
creates the extension itself when the Postgres server offers it; when the server
does not, nothing is converted or deleted: the column stays an array and the sweep
keeps indexing stale artifacts into it. A search or an indexed artifact
queues the sweep, so the conversion can start without anyone running a command. It deletes every row of the section index, changes the column
type and, for a model of up to 2,000 dimensions, builds the HNSW index; a larger
model converts without the index. The artifacts are embedded again afterwards. A
database that created the section column as `vector` (the extension could be
created when the table was made) skips the deletion. No code path converts the
column back to arrays, so a rollback of the model or of `better_search` does not
undo it. A person approves it for the named instance before `better_search` goes
on there.
The conversion needs an exclusive lock on the section table and sets no lock
timeout. A database dump holds a shared lock on every table for its whole run,
so the conversion waits behind it and every read of the table queues behind the
conversion (`agnes admin search-models check` then answers `500`). The sweep
reaches the conversion only after the indexing backlog is done, so checking the
dump at the moment you flip the switch is not enough. Turn `better_search` on
right after a dump ends (`systemctl is-active agnes-db-backup.service` says
`inactive`) with several hours left before the next one starts, and confirm
before that dump that the section column has the `vector` type
(`select data_type from information_schema.columns where table_name =
'artifact_search_sections' and column_name = 'embedding'` answers `USER-DEFINED`).
If it happened, set `better_search` back to `false` and cancel the waiting `ALTER TABLE` with `pg_cancel_backend`.

`agnes admin search-models check --throughput` times the model in use and gives
hours for the collection backlog only. For artifacts it shows
`artifacts_to_index` (up to 1000, only with the switch on) and no hours, and that
number counts only the artifacts that are stale now: before the conversion it can
be zero while every artifact is about to be embedded again. Take the number of
live artifacts on the instance as an upper bound of the rebuild: trashed
artifacts and imports in progress are not indexed. Run the check again once the
new model is set to get that model's chunks per second.

## Steps

1. Put the model server's `host:port` on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`. For a
   fleet instance this is the `llm_base_url_host_allowlist` input in its instance
   file; for an on-prem install it is the same variable in the instance's `.env`,
   and the containers are recreated as described above. When you switch from one
   server to another, keep both hosts on the list until the switch is done.
   A new instance created from the module with the `search_models` input already
   has the addresses and models of step 2 in its first `instance.yaml`: store the
   key (step 3), then check (step 4). Do it before the first upload: until the key
   is stored, new documents match by words, the embedding backfill job fails, and
   their vectors are built afterwards.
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
   by default (an instance created from the instance module starts with it on) and separate from the model settings: a model alone never makes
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

## Filling a large backlog faster

The background job that embeds a collection (`corpus-chunks-embed`) sends one
request at a time and runs in the light lane, which has two slots. On an instance
with millions of chunks that is about 20 to 30 chunks per second, so 10 million
chunks take about four days, and while it runs it holds one of the two slots:
background jobs such as sweeps and notifications wait 30 to 40 seconds instead of
under one. A change in the job itself is the real fix; until then, run the walk in
parallel helper processes and keep the job parked. This applies to a Postgres
instance with an embedding endpoint (the helper exits without one); leave the
built-in backfill running:

1. Right after the settings are applied and the key is stored, park the queued
   job: `update jobs set run_after = '<a date after the helpers finish>' where
   kind = 'corpus-chunks-embed' and status = 'queued'`. Its row keeps the
   idempotency key, so the scheduler does not start another one. If it is already
   running it finishes its 60-second slice first; repeat the update until a queued
   row exists. Then read where it stopped: `select after_id from embedding_fill`.
   A helper exits at once when that position is above the start of its range,
   so use the position itself as the first lower bound and leave out any range
   that lies entirely below it; the part below was already done by the job.
2. Start one helper per part of the id range with `docker exec` in an
   `extraction-worker` container. A helper is a plain process, not a job, so it
   takes no job slot. Chunk ids are `ck_` plus random
   hex, so equal parts are equal in work: for four helpers on an untouched fill use
   `ck_00 ck_40`, `ck_40 ck_80`, `ck_80 ck_c0` and `ck_c0 ck_g` (`ck_g` is above
   every id). When the job had already moved, begin the first range at its exact
   position (`ck_0402000000000000 ck_40`); a helper scans strictly after its
   start, so nothing is skipped or done twice. The
   model server decides how many run at once: four with a gateway limit of four
   parallel requests, never more than that limit.
3. Watch the rate in each helper's output (counts only). Three helpers gave about
   93 chunks per second on a measured instance; four should give about 120 (an
   estimate, not measured), which is a million chunks in under three hours. The
   model server's limits on requests, tokens per minute and parallel requests are
   what you meet first. A tokens-per-minute limit that is too low fails requests
   with `429`: set it high (100 million was enough for four helpers).
4. When every helper prints `range finished`, bring the job back:
   `update jobs set run_after = now() where kind = 'corpus-chunks-embed' and
   status = 'queued'`. It walks the whole index once more, finds nothing to embed,
   and the search model switches by itself when a pass ends with at most 2000
   chunks found. Expect the walk itself to take hours on a large index.
5. Stopping: `pkill -f embed-helper` inside each container (stopping the
   `systemd-run` unit alone leaves the process running). Un-park the job after a
   stop for any reason but low disk space; the job has no free-space check of
   its own, so after a low-space stop keep it parked until space is restored. A
   container restart or an upgrade stops the helpers; start them again, the walk
   skips what is embedded. Stop when `/data` free space falls below your floor;
   the script exits below 300 GiB.

The helper (save it as `embed-helper.py`, copy it into the container, run
`python -u embed-helper.py <from id> <to id>` with `PYTHONPATH=/app` from `/app`);
it prints counts and exception names only, never text:

```python
import shutil
import sys
import time

from src.ingest.embedding_backfill import BATCH_SIZE, FILL_WINDOW
from src.ingest.embeddings import embed_texts, endpoint_fill_key
from src.repositories import corpus_chunks_repo, embedding_serving_repo

MIN_FREE_BYTES = 300 * 1024**3
MAX_FAILURES = 20
REPORT_EVERY = 100


def say(message):
    print(time.strftime("%H:%M:%S", time.gmtime()), message, flush=True)


def step(repo, key, after, high, state, max_batches):
    fill = embedding_serving_repo().find_fill(key)
    if fill and fill["after_id"] and fill["after_id"] > after:
        raise SystemExit("stop: the main job caught up")
    rows, end = repo.scan_missing_embeddings(after_id=after, window=FILL_WINDOW, model=key)
    rows = [row for row in rows if row["id"] < high]
    for start in range(0, len(rows), BATCH_SIZE):
        if endpoint_fill_key() != key:
            raise SystemExit("stop: search.embeddings changed or removed")
        if shutil.disk_usage("/data").free < MIN_FREE_BYTES:
            raise SystemExit("stop: /data free space below the floor")
        batch = rows[start : start + BATCH_SIZE]
        vectors = embed_texts([row["text"] for row in batch], key)
        if vectors is None or len(vectors) != len(batch):
            raise RuntimeError("no answer from the embedding endpoint")
        repo.set_missing_embeddings({row["id"]: vector for row, vector in zip(batch, vectors)}, model=key)
        state["failures"] = 0
        state["done"] += len(batch)
        state["batches"] += 1
        if state["batches"] % REPORT_EVERY == 0 or state["batches"] == max_batches:
            rate = state["done"] / (time.monotonic() - state["started"])
            say(f"done {state['done']} rate {rate:.1f}/s at {batch[-1]['id'][:7]}")
        if state["batches"] == max_batches:
            raise SystemExit(0)
    return end


def main(low, high, max_batches):
    key = endpoint_fill_key()
    if key is None:
        raise SystemExit("stop: no embedding endpoint")
    repo = corpus_chunks_repo()
    state = {"done": 0, "batches": 0, "failures": 0, "started": time.monotonic()}
    free = shutil.disk_usage("/data").free // 1024**3
    say(f"start {low}..{high} key {key} /data free {free} GiB")
    after = low
    while after is not None and after < high:
        try:
            after = step(repo, key, after, high, state, max_batches)
        except Exception as exc:
            state["failures"] += 1
            say(f"retry {state['failures']}: {type(exc).__name__}")
            if state["failures"] >= MAX_FAILURES:
                raise SystemExit("stop: too many failures in a row") from None
            time.sleep(min(30 * state["failures"], 300))
    say(f"range finished, embedded {state['done']}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 0)
```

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
index stays unused. Everything else: empty `search.embeddings.url`, `.provider` and `.model` to
use the built-in model again (collection chunks are embedded again when the
vector length differs, artifacts when `better_search` is on), and empty
`search.reranker.url`, `.provider` and `.model` to stop re-ranking, or set
`builtin_model: bge-small` for the lighter model.
