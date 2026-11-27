# ADR 0015 evaluation kit

`eval_fusion.py` compares the fusion variants of the ADR over two corpora.

```
python docs/adr/0015-hybrid-search-fusion-eval/eval_fusion.py \
    --halvorsen ~/dev/keboola/agnes-sharepoint-corpus --skip-bulk
python docs/adr/0015-hybrid-search-fusion-eval/eval_fusion.py \
    --halvorsen ~/dev/keboola/agnes-sharepoint-corpus --skip-bulk --queries halvorsen-queries-cs.json
```

Drop `--skip-bulk` to run the bulk corpus as well. `--queries` selects the Halvorsen query set, a bundled file name or the path of a file of the same shape (for example the `held-out.json` of a split of these queries), and needs `--halvorsen`.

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
