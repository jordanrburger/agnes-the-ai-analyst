### Fixed
- **A source gap becomes a memory proposal only when it carries a rule, and the
  proposal states that rule.** The improvement agent now writes a source gap's
  statement as the one-sentence rule a later assistant must follow (which field
  to use, which rows to exclude, where the right figure lives), not the bug
  report that led to it, and a gap that is only a defect, a bug or a missing
  record proposes nothing: the signal is kept and the run counts it as
  `held_findings`. Every proposal statement is one sentence, two at most, under
  40 words. Instances still on the previous default improvement policy move to
  the new one on their own.
