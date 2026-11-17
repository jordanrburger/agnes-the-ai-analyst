### Added
- **A conversation re-read no longer takes away evidence the conversation still contains.** With the
  `memory_keep_quoted_evidence` switch on (off by default), when a re-read does not find a lesson
  again, its proposal evidence stays live if the quote is still in the conversation word for word
  (in the user's own turns for what they taught or corrected, and at least
  `corporate_memory_v2.keep_quoted_min_chars` characters, default 20), and no retire, revert or
  recheck is filed on that basis; the audit log records `memory.evidence_kept`. Kept evidence is
  not listed as unbacked; Loop health and `agnes admin memory pipeline` count it on its own, with
  the evidence re-reads kept and withdrew. `scripts/restore_kept_quote_evidence.py` restores evidence withdrawn this way
  before the switch, dry run by default.
