### Added
- **Knowledge, one place for what Agnes knows, behind a new switch (off by default).** With
  `features.knowledge_enabled` on, the menu gets a single Knowledge row that replaces Library and Decisions.
  Its home has a search that asks Agnes when nothing matches, a map of topics and the data they use, an
  Unsettled list of things that disagree, the most used topics and the sources Agnes reads. A topic gathers
  everything about one business concept on one page: what agents use, a side-by-side card when two items
  disagree (curators can settle it there), the definition, decisions, what Agnes learned, ready answers and the
  data that uses it; items open in a side panel on the topic. "Everything in Knowledge" lists Topics,
  Definitions, Decisions and Memory by kind, and the Library page becomes "Data and documents" under Knowledge.
  Old Decisions, Memory and Semantic layer index links open the matching list with their search kept. Off:
  nothing changes. Documented in `docs/feature-flags.md`.

### Changed
- **The map on a page no longer zooms when you scroll past it.** Zoom with its buttons or open Explore.
