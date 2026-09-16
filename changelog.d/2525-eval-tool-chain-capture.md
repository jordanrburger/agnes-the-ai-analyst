### Internal
- **The eval harness now records which tools an arm called, and scores whether a
  prescribed chain completed** (#2525). `RunRecord.tool_calls` carries the
  ordered calls; `scripts/eval/tool_chain.py` extracts them from a session
  transcript and grades them against a `ChainSpec`. Previously the harness kept
  only free-text turns, so it could score an answer but never see the failure
  mode behind it — an agent that calls `fact_search`, stops, and answers from
  the first hit while `fact_neighbors`/`fact_edges`/`fact_claims` go unused.
  `FACT_CHAIN` is the shipped spec for that path; the grader itself knows no
  tool names, so a document-search or metric-lookup chain is another
  `ChainSpec`, not another grader. Capture is best-effort and runs after the
  answer: an unreadable transcript records `None` (unobserved), never `[]`,
  which would read as a chain regression that never happened.
- **Chain matching ignores the MCP server namespace.** A live transcript carries
  `mcp__<server>__<tool>`, so matching the raw string reported `entered=false`
  on a real run that had called `mcp__host__fact_search` — a fabricated
  regression of exactly the kind this grader exists to avoid. Matching now
  compares the final `__`-delimited segment; `ChainResult.sequence` still
  records the name as observed.
