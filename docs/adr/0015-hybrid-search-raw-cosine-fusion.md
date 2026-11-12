# ADR 0015: Hybrid search blends the raw cosine, not a min-max-normalized one

Status: accepted (2026-10-21, product owner decision on issue #5034)

## Context

Collections search (`src/ingest/retrieval.py::rank_chunks`) ranks lexical
candidates by `0.5 * lexical + 0.5 * vector`. Since #770 (the fix for #756,
"hybrid search returns the wrong document with top confidence on tiny
corpora") both parts were min-max normalized over the candidate set.

No standard image shipped an embedding model until #4397 ("embeddings in
standard image", merge `25f58fdd99`, release 2026.43.0), so in practice search
was lexical only. With bge-small installed, the regression run found #5034:
one document of a 50-file bulk upload (`bulk-4101-00047.txt`, token
`BULK-4101X00047`) was indexed but never in the top 10.

Cause: bge-small cosines sit in a narrow band. For that query all 66 chunks
scored between 0.603 and 0.768. Min-max stretches that 0.165 noise band to
0..1, so it weighs as much as the only chunk that contains the unique token.
The token chunk had lexical 1.0 but cosine 0.632, which normalizes to 0.18
(fused 0.589). Nineteen title chunks that contain only the word "bulk" had
cosine around 0.76, which normalizes to about 0.95 (fused about 0.63), and
pushed it to rank 20.

## Decision

Keep min-max on the lexical part, because its raw scale changes per query.
Blend the raw cosine (clamped at 0) as it is. The vector score keeps its real,
small spread, so it orders chunks with similar lexical scores but cannot
outvote an exact term match.

## Considered options

We measured every option instead of picking the obvious one. The harness and
the query set are next to this file, in
[`0015-hybrid-search-fusion-eval/`](0015-hybrid-search-fusion-eval/):

```
python docs/adr/0015-hybrid-search-fusion-eval/eval_fusion.py \
    --halvorsen ~/dev/keboola/agnes-sharepoint-corpus
```

It needs the `embeddings` extra and takes a few minutes (it embeds every
chunk on each run). It reuses the lexical, cosine and confidence functions
from `retrieval.py`, scores only the chunks that share a query term (IDF over
that candidate set, as `rank_chunks` does), and counts a hit only when the
document is in the first 10 passages. The server selects candidates with
Postgres full-text search (stemmed, bounded), so absolute ranks can differ
from a live instance; the comparison between variants is what matters.

- **Corpus 1:** the 558 prose documents of the fictional manufacturer in
  `keboola/agnes-sharepoint-corpus` (commit `237e2f7`). Many documents look
  alike: monthly memos, minutes and reports with the same structure.
  `halvorsen-queries.json` holds 153 gold queries written by gemini-2.5-flash
  for 60 sampled documents. Each identifier was checked to appear verbatim in
  its document and in no other.
- **Corpus 2:** the bulk generator of `tests/remote`, run 7 times (500
  documents). Each document is queried by its bare token and by a question
  that contains the token.

hit@1 / hit@10 (the correct document owns the first passage / one of the
first 10 passages, which is what an agent gets with the default `k=10`):

| queries | lexical only | min-max (before) | **raw cosine (chosen)** | cosine / max | min-max, range floor 0.3 |
|---|---|---|---|---|---|
| Halvorsen identifier (33) | 26 / 33 | 29 / **31** | 26 / 33 | 26 / 33 | 28 / **32** |
| Halvorsen keyword (60) | 57 / 60 | 55 / 60 | 58 / 60 | 59 / 60 | 57 / 60 |
| Halvorsen paraphrase (60) | 16 / 42 | 24 / 47 | 20 / 48 | 20 / 47 | 24 / 47 |
| Bulk token (500) | 500 / 500 | 489 / **496** | 500 / 500 | 500 / 500 | 500 / 500 |
| Bulk question (500) | 500 / 500 | 409 / **475** | 500 / 500 | 500 / 500 | 500 / 500 |

- **Min-max on the cosine (before)** puts the right paraphrase first more
  often (24 vs 20 of 60). The cost is lost documents: on real data
  `HP-C-992` drops to the 33rd document (lexical only: 6th) and `Effective
  Date: 2025-08-20` to the 13th, and 25 of 500 bulk questions miss the top
  10.
  Rejected: an indexed document that search cannot return is the worse
  failure.
- **Min-max with a minimum range (0.25-0.35)** keeps the paraphrase gain and
  fixes the bulk test, but on real data it still leaves `HP-C-992` outside
  the top 10 (16th document). It only softens the failure, and the floor is a constant tuned on one
  eval. Rejected.
- **Cosine divided by its maximum** ranks within one query of the raw
  cosine on both corpora, but it still rescales by the candidate set, so it amplifies noise
  when every cosine is weak. Rejected as raw cosine with an extra risk.
- **Reciprocal rank fusion:** worked by hand on the #5034 case, the token
  chunk still loses (lexical rank 1, vector rank about 60). Rejected.
- **Reverting #4397** (no embeddings in the image) restores lexical-only
  search, which keeps only 42 of 60 paraphrases in the top 10 (raw cosine:
  48). Rejected.

## Consequences

- Ordering by meaning alone is weaker. When the lexical scores are close,
  the vector part moves a chunk by at most half the cosine spread, usually
  0.05-0.1. Paraphrase questions put the right document first less often
  (20 vs 24 of 60) but keep it in the top 10 as often or more (48 vs 47).
- `confidence` follows the new scores. An order decided by meaning alone now
  usually reads `low`/`medium` instead of `high`: a cosine gap of 0.09 is a
  weak signal, which is what #756 asked the label to admit.
- The returned `score` values are on a different scale.
- Before changing the fusion again (weights, normalization, RRF, a re-ranker),
  re-run the harness on both corpora. The bulk test alone is not enough, and
  a variant that wins on paraphrases has so far always lost exact
  identifiers.
- Not fixed here: hyphenated codes such as `HP-C-992` tokenize into common
  tokens (`hp`, `c`, `992`), so even lexical-only search ranks the document
  6th (#5085).

## Addendum 2026-10-22: relevance floor (#5272)

The fusion above is unchanged. Search still returned `k` results for any query
that shared one word with the text, and the combined search rescaled every
source to 0..1, so the weakest hit read 0.0 and the strongest 1.0. Behind the
`knowledge_search_relevance_floor` switch, a passage is kept only when its
content-word lexical score is at least `knowledge.retrieval.min_lexical` (0.3)
or its raw cosine is at least `knowledge.retrieval.min_cosine` (0.58), the
combined search returns each hit's own score, and question words do not count
as a match for passages, tables, metrics and plugins. A cosine alone cannot be
the cut-off: on the Halvorsen gold queries the right passage has a cosine of
0.48-0.71 and unrelated queries reach 0.53-0.55. The pair was chosen from a
grid over the 153 gold queries and 15 unrelated ones: it loses one document of
60 paraphrases at the candidate level and leaves 4 of 15 unrelated queries
with a result; 0.55 / 0.30 loses none but leaves 7 of 15. Live hit@10 with the
switch off and on: identifiers 33 / 33 both, keywords 60 / 60 both,
paraphrases 43 and 44 of 60, bulk token and question 50 / 50 both.
