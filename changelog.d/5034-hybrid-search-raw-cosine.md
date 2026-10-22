### Fixed
- **Collection search no longer loses an indexed document that holds the exact
  term you searched for.** With the embedding model in the standard image,
  semantic scores that differed by noise could push the only passage
  containing a searched identifier out of the top results (seen on a 50-file
  bulk upload). Hybrid ranking now blends the raw semantic similarity instead
  of one stretched over the candidate set, so an exact term match is not
  outvoted. Results ranked by meaning alone now report lower `confidence`, and
  `score` values are on a different scale. Rationale and the evaluation:
  `docs/adr/0015-hybrid-search-raw-cosine-fusion.md`.
