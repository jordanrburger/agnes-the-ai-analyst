# Set up better search on an instance

Better search ranks artifacts by meaning. It needs the `better_search` switch on
and an embedding model server the instance can call. Nothing here needs a code
change or a restart: every setting is read on every call. The knobs are listed in
[`CONFIGURATION.md`](../CONFIGURATION.md) under *Artifact search*.

## What the instance needs

| Part | Where it is set | Notes |
|---|---|---|
| Model server host on the allowlist | `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`, written by the `llm_base_url_host_allowlist` input of the `customer-instance` module | `host:port`. Whoever runs the server sets it, never an admin in the UI. Checked on save and before every call |
| Embeddings address, model, dimensions | `search.embeddings.*` | Editable in `/admin/server-config` (Integrations → Artifact search) or with `agnes admin config apply` |
| Optional re-ranking model | `search.reranker.*` | Without it, results are ranked by embeddings and words only |
| API key of the model server | Vault row `search/api_key` | `agnes admin search-key set --value-stdin`, never part of a config file |
| The switch | `features.better_search` | Off until the steps below pass |

The `vector` extension is optional. Without it, the section vectors are kept as
arrays and each app process ranks them in memory, up to `search.memory_max_sections`.

## Steps

1. Put the model server's `host:port` on `AGNES_LLM_BASE_URL_HOST_ALLOWLIST`. For a
   fleet instance this is the `llm_base_url_host_allowlist` input in its instance
   file; for an on-prem install it is the same variable in the instance's `.env`.
2. Store the key: `agnes admin search-key set --value-stdin < key-file`, then
   `agnes admin search-key status`.
3. Write the models into a file and check it:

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
4. Turn on `better_search` in `/admin/server-config`, or with
   `features: {better_search: true}` in the same file.
5. Check: `agnes artifact list "a phrase from one artifact" --json --envelope` carries
   `"search_mode": "semantic"`. `degraded` means the models could not be reached and
   the search fell back to words; the log line of the call names the reason.

Artifacts are indexed in the background, so a search finds meaning matches for an
artifact only after its sections are indexed. `agnes artifact nearby <id>` answers
`pending` until then.

## Changing the model later

Changing the model, its address, its revision or its dimensions re-indexes every
artifact on the instance. Plan it for a quiet hour and run the evaluation again
before keeping the new model.

## Turning it off

Turn the switch off. Search goes back to matching words and the index stays
unused. Clearing `search.embeddings.url` has the same effect while the switch is on.
