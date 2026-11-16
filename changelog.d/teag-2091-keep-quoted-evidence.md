### Added
- **A conversation re-read no longer takes away evidence the conversation still contains.** With the
  `memory_keep_quoted_evidence` switch on (off by default), when a re-read does not find a lesson
  again, its proposal evidence stays live if the quote is still in the conversation word for word,
  and no retire, revert or recheck is filed on that basis; the audit log records
  `memory.evidence_kept`. Loop health and `agnes admin memory pipeline` show the evidence re-reads
  kept and withdrew. `scripts/restore_kept_quote_evidence.py` restores evidence withdrawn this way
  before the switch, dry run by default.
