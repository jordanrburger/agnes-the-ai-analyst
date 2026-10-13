### Internal

- The `agnes-backlog` dev skill now files the issues itself once the person
  explicitly approves the proposal and the race guard finds no new match:
  type, existing labels, parent and sub-issue links, Priority and Effort with
  a rationale, approved comments and an optional self-assignment. Labels that
  do not exist are skipped and reported, never created. Afterwards it re-reads
  and lints every created issue; a failed write stops the run and reports what
  was and was not written. Asking for a dry run keeps the old behaviour of
  printing the plan without writing. `scripts/backlog/lint_issue.py` takes the
  title from a file with `--title-file`, so no issue text reaches a command
  line.
