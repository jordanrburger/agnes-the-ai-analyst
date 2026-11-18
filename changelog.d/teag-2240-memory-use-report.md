### Added
- **A report on whether approved memory items are used.** With the new `memory_use_report` switch on
  (Corporate memory → Memory use report, off by default), `agnes admin memory use-report` and
  `GET /api/memory/use-report` show, per approved item, the conversations it was loaded into, searched
  for and cited in, the context it cost, and candidate misses: conversations where it may have applied
  but was neither loaded nor cited. Candidates are not confirmed. Admin only; the cited, searched and
  candidate counts need transcript access.
