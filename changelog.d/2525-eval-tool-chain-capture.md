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
- **A round now prints the chain grade, not just a file count.** `run_eval run`
  ends with one line — how many of the runs that entered the chain completed it,
  and how many transcripts went unobserved — so the grader reports to an
  operator rather than only to its own tests. Steps are graded in the
  prescribed ORDER: a citation taken before the traversal no longer completes
  `search -> traverse -> cite`, while a single `fact_edges(include_claims=1)`
  still satisfies both, which is what the inline-evidence shortcut means.
  Arguments are read from `args`, the key Agnes actually persists and serves —
  reading `input` left every live argument empty and silently disabled that
  shortcut, grading a correctly-cited run as a missing citation.
