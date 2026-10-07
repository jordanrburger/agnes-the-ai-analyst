### Added
- **`/admin/session-analysis` now shows what actually produced each verdict.** The
  manage strip carries a "Prompt & vocabularies" panel disclosing the live
  extraction system prompt and its four closed vocabularies (task category,
  outcome type, failure type, sentiment), version-stamped. Each conversation's
  detail panel gets an "Extraction" section that reconstructs the transcript
  slice the model saw for that row — `faithful` when the transcript is still
  locatable and the prompt hasn't changed since, `stale` when the prompt has
  moved on (with a one-click re-extract), or `gone` when the transcript can no
  longer be located. The raw model response is never stored and this never
  fabricates one; only the clipped transcript plus the row's stored facets are
  shown.

### Changed
- **`/admin/session-analysis` is denser**, matching the visual language of
  `/admin/sessions` and `/admin/access`: tighter card and section padding,
  shorter table rows, smaller section-head type, and reduced whitespace
  throughout the manage strip, KPI tiles, charts, panels, conversation cards
  and detail drawer — including the new Prompt & vocabularies panel and
  Extraction section, so they read as part of the same page rather than
  standing out from it. No functional change.
