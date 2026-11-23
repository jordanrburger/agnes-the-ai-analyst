### Fixed
- **A Shared Area never shows a note built from someone else's share, or an agent's text the owner has
  not promoted.** A note whose front matter `source:` names `shared:…` or `delegate:…`, and a note under
  `knowledge-base/from-agents/` without a valid `promoted_from: delegate:<id>`, now label with sharing
  scope `none`, whatever its folder default or its own `federation_scope` says, matching Scout's
  classifier. Share readers stop seeing such notes in list, search and read at once, and the relabel
  sweep recomputes the labels already stored.
