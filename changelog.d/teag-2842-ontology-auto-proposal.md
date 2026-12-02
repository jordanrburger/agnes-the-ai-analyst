### Added
- **The ontology can draft itself from imported documents.** With the
  `features.ontology_auto_proposal` switch on, an hourly job fills an empty
  ontology draft from newly indexed documents of collections shared
  with everyone, and later
  suggests missing types in the builder's Review step, where an admin adds or
  dismisses each one. Nothing is published and hand edits are never overwritten.
  The job uses the light model tier, unless a route
  `ai.routes["semantic_layer/ontology_draft"]` names another.

### Changed
- **Ontology proposals and dry runs count against the daily extraction spend
  cap** (`extraction.facts.daily_spend_cap_usd`) and are refused once it is
  reached.
