# ADR 0015 evaluation kit

`eval_fusion.py` compares the fusion variants of the ADR over two corpora.

```
python docs/adr/0015-hybrid-search-fusion-eval/eval_fusion.py \
    --halvorsen ~/dev/keboola/agnes-sharepoint-corpus --skip-bulk
python docs/adr/0015-hybrid-search-fusion-eval/eval_fusion.py \
    --halvorsen ~/dev/keboola/agnes-sharepoint-corpus --skip-bulk --queries halvorsen-queries-cs.json
```

Drop `--skip-bulk` to run the bulk corpus as well. `--queries` selects the Halvorsen query set and needs `--halvorsen`.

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
