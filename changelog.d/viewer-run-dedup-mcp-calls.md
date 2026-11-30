### Changed
- **Reports that fetch each reader's numbers through certified queries refresh
  faster.** Within one refresh for one reader, an MCP tool call that several
  entries make with the same arguments now reaches the upstream once and its
  answer is shared; every entry still runs its own access checks, call budget
  and audit record. Nothing is shared between readers or between refreshes.
