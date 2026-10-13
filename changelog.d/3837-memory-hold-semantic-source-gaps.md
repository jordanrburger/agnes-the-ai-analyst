### Fixed
- **A source gap about something a semantic model describes no longer arrives in
  the memory review queue as a new memory item.** When a `source_gap` signal
  names a dataset, field, metric or glossary term of a valid semantic model
  (singular or plural, as `orders`, `orders.status` or `revenue/net_sales`),
  and none names a registered table that no semantic model covers, the
  improvement agent holds it for the semantic layer instead of proposing a
  memory item; the signal row stays and the run counts it as
  `held_source_gaps`. A source gap about a table no semantic model covers still
  becomes a memory proposal, the stopgap until that table is modelled.

### Internal
- The criterion-2 corpus harness seeds the corpus's semantic model
  (`semantic_model` in `scripts/bench_memory/cbb/company.yaml`), so its
  semantic-route source gaps are scored against a layer that exists, and its
  `signals.json` records each signal's entities; the report counts the source
  gaps held for the semantic layer.
