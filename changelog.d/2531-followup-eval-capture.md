### Fixed
- **Capture now works on an agent PAT.** The transcript read went only to the
  legacy chat endpoint, which an agent PAT may not reach
  (`app/auth/pat_resolver.py` allows it under `/api/v1/` only), so the A4 arm
  recorded every completed run as unobserved on the very credential it is meant
  to run on. It now falls back to `GET /api/v1/sessions/{id}`, whose
  positionless projection is the honest second-best; the richer `parts`
  endpoint is still preferred when the token can read it.
- **A persona no longer overwrites its sibling's record.** `record_path` puts
  the persona in the filename, since a round loops personas inside
  `(prompt, run_index)` and every later persona was clobbering the earlier
  one's file. A run with no persona keeps the original name; two personas
  that sanitise alike (`sales/eu` and `sales eu`) are kept apart by a digest
  of the original, and a re-run retires the pre-persona file for that one run
  slot so a stale record cannot be counted as an extra run.
- Inline evidence only counts on the tools it means something on: a
  `ChainStep` declaring `inline_arguments` must now name `inline_tools`, so
  `include_claims` on a later unrelated `fact_search` no longer cites a
  traversal it had nothing to do with. A structurally unreadable transcript is
  reported as unobserved rather than as an empty call list — one rule, at the
  container boundary.
