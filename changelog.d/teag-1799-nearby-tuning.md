### Changed
- **Nearby artifacts ignores template text and hides weak results.** The artifact index
  marks a section that has a copy in many other artifacts (by default 10 artifacts at a
  similarity of 0.90, set with `search.nearby_template_min_artifacts` and
  `search.nearby_template_similarity`) as template text, such as a pasted
  "Definition of done" or the same postmortem sections, and Nearby leaves it out. Results
  below `search.nearby_min_score` (default 0.65) are not shown, and a long document is
  compared through its 32 longest sections spread over its home document and Pages, which
  makes large comparisons faster.
