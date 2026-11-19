### Added
- **A capped, paid check of whether memory items were used.** With the new `memory_use_judge` switch on
  (Corporate memory → Memory use judge, off by default), a super admin can price a run with
  `agnes admin memory use-judge --max-usd N` and start it with `--confirm`. For each chat conversation where
  an approved item was loaded but not cited, or may have been missed, the session analysis model judges
  whether the item applied and whether the final answer used it. The run stops before passing its USD cap,
  sends only the conversation summary, the final answer and the item text, writes nothing to memory, and
  reports counts per item (`agnes admin memory use-judge-result`).
