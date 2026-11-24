# ADR 0015 evaluation kit

`eval_fusion.py` compares the fusion variants of the ADR over two corpora.

```
python docs/adr/0015-hybrid-search-fusion-eval/eval_fusion.py \
    --halvorsen ~/dev/keboola/agnes-sharepoint-corpus [--queries halvorsen-queries-cs.json] [--skip-bulk]
```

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
