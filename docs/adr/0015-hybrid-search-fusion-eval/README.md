# ADR 0015 evaluation kit

`eval_fusion.py` compares the fusion variants of the ADR over two corpora.

```
python docs/adr/0015-hybrid-search-fusion-eval/eval_fusion.py \
    --halvorsen ~/dev/keboola/agnes-sharepoint-corpus --skip-bulk
python docs/adr/0015-hybrid-search-fusion-eval/eval_fusion.py \
    --halvorsen ~/dev/keboola/agnes-sharepoint-corpus --skip-bulk --queries halvorsen-queries-cs.json
```

Drop `--skip-bulk` to run the bulk corpus as well. `--queries` selects the Halvorsen query set, a bundled file name or the path of a file of the same shape (for example the `held-out.json` of a split of these queries), and needs `--halvorsen`.

## Re-ranker variant

Set `EVAL_RERANKER_URL` (the full rerank endpoint) and the harness adds a `raw+rerank` row: the `raw`
(the fusion `rank_chunks` ships) order, its first `EVAL_RERANKER_TOP_N` (default 20) passages re-ordered by the re-ranker, the rest unchanged.
`EVAL_RERANKER_KEY` carries the key, `EVAL_RERANKER_MODEL` (default `Qwen/Qwen3-Reranker-4B`),
`EVAL_RERANKER_TEMPLATE` (default `qwen3`) and `EVAL_RERANKER_TIMEOUT_MS` (default 5000) tune the call. It uses
the production `rerank()`, so the prompt wrapping and the answer parsing are the ones `collections_rerank`
runs. The host allowlist is skipped, because the harness runs outside an instance. A call that fails or times out keeps the fused order, as `collections_rerank` does, and the count is printed above
each table. The `high/medium/low` column of this row still reads the fused scores and means nothing for it. The
key also replaces the key of an embedding endpoint configured on the machine; use `EVAL_EMBED_URL` there.

`EVAL_EMBED_URL` (an OpenAI-style `/v1/embeddings` endpoint, with `EVAL_EMBED_MODEL`, default `BAAI/bge-m3`, and
`EVAL_EMBED_KEY`, default the re-ranker key) replaces the local model, so the run needs no `embeddings` extra.

This is the benchmark `features.collections_rerank` waits for: run both corpora, English and the Czech/Slovak
sets, and turn the switch on only if the row beats `raw` on paraphrases without losing identifiers.

### Result, 2026-11-30

bge-m3 and Qwen3-Reranker-4B on the shared GPU host, top 20 re-ranked, 0 fallbacks. `hit@1` and file MRR, `raw` against `raw+rerank`:

| Set | Kind | raw | raw+rerank |
|---|---|---|---|
| Halvorsen EN | paraphrase (60) | 19, 0.469 | 28, 0.597 |
| Halvorsen EN | keyword (60) | 58, 0.983 | 50, 0.901 |
| Halvorsen EN | identifier (33) | 26, 0.866 | 30, 0.928 |
| Halvorsen CS / SK | paraphrase (60) | 4, 0.100 / 4, 0.108 | 8, 0.176 / 9, 0.184 |
| Bulk uploads (500 docs) | identifier | 500, 1.000 | 195, 0.493 |
| Bulk uploads (500 docs) | question | 500, 1.000 | 218, 0.477 |

The re-ranker wins on paraphrases and loses on exact terms, the failure ADR 0015 warns about. On the bulk corpus,
where documents differ only by an identifier, it loses half the hits. `features.collections_rerank` therefore
stays off. A rule such as skipping the re-ranker when the query holds an identifier, or fusing its score with the
lexical one instead of replacing the order, needs its own run of this harness first.

## Query sets

| File | Content |
|---|---|
| `halvorsen-queries.json` | 153 gold queries in English: 60 paraphrases, 60 keyword queries, 33 identifiers |
| `halvorsen-queries-cs.json` | the same 153 queries; the 60 paraphrases are translated to Czech |
| `halvorsen-queries-sk.json` | the same 153 queries; the 60 paraphrases are translated to Slovak |

Keyword queries (names and codes) and identifiers do not depend on the language and are copied
unchanged, so the `doc` of every query is the same in the three files. The Halvorsen documents are in
English, so the Czech and Slovak sets measure how a multilingual model finds an English document from a
question in another language. They do not measure retrieval over Czech or Slovak documents, which needs a
translated subset of the corpus. Most translated paraphrases share fewer words with the document than the English ones, so the lexical
variants are expected to drop and the vector variants to carry the result. That expectation is not measured yet.

The `cand` column is candidate recall: the share of queries whose document is among the passages that share
at least one token with the query. Every variant scores only those passages, so a query that misses here is a
filtering miss, not a weak embedding match. For a question in another language this column is the ceiling of
every variant.

## Run table

`--csv runs.csv --label "<what this run is>"` appends one row per query kind and variant to `runs.csv` (it
writes the header on the first run), so the morning and the evening run of the same set sit in one file:

| Column | Meaning |
|---|---|
| `date`, `time` | UTC date and `HH:MM` of the run |
| `label` | what the run is: model path, host, time of day |
| `set` | the title of the section (corpus and number of queries) |
| `kind`, `mode` | the query kind and the fusion variant |
| `n`, `hit1`, `hit10`, `mrr`, `candidates` | queries, hits at 1 and at 10, mean reciprocal rank of the document, queries whose document was a candidate |

## Held-out split

`python scripts/search_eval_split.py split <questions.json> --out <dir>` writes `tuned.json`, `held-out.json` and
`manifest.json`. A document is held out by a hash of its name, so a question stays on its side whatever the
order of the file and whether questions are added later; no document is on both sides. `python scripts/search_eval_split.py verify --out <dir>`
fails when a file differs from its manifest hash or a document sits on both sides. Run it before every report
that quotes the held-out numbers.

The questions of the artifact sets (generated and real) are scored by the rtx kit (`rndmeasure/run.py`), not by this
harness; give it the `tuned.json` and `held-out.json` of the split and report both side by side.
