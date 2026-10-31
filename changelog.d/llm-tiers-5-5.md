### Changed
- **The `sonnet` and `opus` model tiers now mean Claude Sonnet 5.5 and Claude
  Opus 5.5** (were Sonnet 4.6 and Opus 4.7). Every setting that names a tier
  moves with it, including `guardrails.review_model: sonnet` and the store
  review's second-opinion ladder, whether or not model routing is on. A
  setting that names a model id is unchanged. On Vertex AI, enable both models
  in Model Garden for the instance's project first.
