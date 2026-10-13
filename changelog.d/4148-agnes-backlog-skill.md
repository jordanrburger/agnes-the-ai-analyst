### Internal

- New dev-agent skill `agnes-backlog`: turns a one-line bug or idea into a
  deduplicated GitHub issue draft, or a parent with sub-issues. It searches
  open issues, issues closed in the last 180 days, open PRs and (when a Linear
  tool is available) Linear team TEAG before reading code, stops with the link
  and the assignee when the backlog already has it, re-checks for new matches
  just before the write step, sweeps the repo for
  the same defect elsewhere, and proposes type, labels, Priority and Effort.
  This version is a dry run: it prints the issues and the exact `gh` commands
  and writes nothing to GitHub.
