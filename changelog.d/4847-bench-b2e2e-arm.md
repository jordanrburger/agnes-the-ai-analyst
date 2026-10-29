### Internal
- **The memory benchmark measures notes plus Past Conversation Search the way people use them.** A new
  `b2e2e` arm asks each LoCoMo item's end-to-end questions in a new signed-in web chat right after B2's
  automatic capture, so the answer reads B2's notes and searches that item's B2 conversations, whose turns
  (at most 843 characters on LoCoMo) the search returns whole. It needs `b2` in `--arms`, sits beside `b1e2e` in the
  report's comparison with keyword search and its count of answers that searched, and `regression-locomo`
  now asks 25 such questions (`scripts/bench_memory/README.md`).
