### Fixed
- **A conversation made private after session analysis no longer counts in
  the Conversation Taxonomy or Topic Findings.** When a chat session became
  private after its facets were extracted (or an analyst session was marked
  private), it still counted toward its Topic's health, the taxonomy's
  conversation and placement counts, Impact, and Topic Findings, and its key
  could appear in a finding's evidence or a node's conversation list. Every
  one of those reads now leaves it out, including the evidence of a finding
  detected before the session was made private.
