### Fixed
- **A question about "this year" or "YTD" no longer counts future-dated rows
  when the agent can't ask which period you mean.** The shared workspace
  prompt now tells the agent to bound an open-ended or "current" period to
  today's actual date by default, not the calendar period's nominal end,
  unless a metric definition, glossary term, or the question itself says
  otherwise — and to disclose that choice as an `assumption:` in the answer's
  `sources` block. Previously only an interactive question card (web chat)
  forced an explicit period; a surface with no card (`agnes chat --once`, an
  unattended agent-API caller) could land on the wrong upper bound and
  silently include rows dated after today.
