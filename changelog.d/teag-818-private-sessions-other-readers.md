### Fixed
- **A conversation made private after session analysis is now left out of
  the rest of session analysis and memory review too.** It no longer counts
  or appears in the session-analysis facets dashboard (totals, trend, audit,
  tool usage, the facet list, the analysed count), in the sessions browser's
  verdicts and verdict filters, in the Conversation Topics list (sizes,
  drift, and a medoid's name and id) and a Topic's conversations, in the
  samples used to name Topics (a Topic with no visible conversation is not
  named), in recurring-failure issue reports, in Open Knowledge Questions, or
  in the Topic shown beside a memory proposal. Nothing is deleted; the fit
  job's own clustering counts are unchanged.
