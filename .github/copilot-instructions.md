# Copilot code review instructions

These instructions are for Copilot code review on this repository. The project
rules a review enforces are in [`REVIEW.md`](../REVIEW.md) sections 1-6 (no
comments in code, on-prem parity, runtime-resolved configuration and secrets,
paved paths, the C4 model, the test policy); apply them to every pull request
with the severities that file gives.

## Report everything in the first review

Each review round costs the author a push and a re-request, so one review
reports everything it can find. A pull request should need one review with
comments and one clean confirming review.

- Review every changed file of the pull request, against its base branch, on
  every review — including a re-review after new commits. A problem in code
  that was already there in an earlier review is reported now; it is not
  "out of scope because it did not change since last time".
- Post every comment you have. Do not cap the number of comments, do not keep
  a lower-severity comment for a later review, do not stop after the first
  serious problem. Check a suspicion against its callers, guards and
  contracts before posting it; post it when you can name a concrete failure
  scenario, stating whatever uncertainty remains, rather than dropping it.
- One comment per root cause, listing every occurrence. Before commenting,
  search the whole diff for the same mistake: the other branch of the
  condition, the other call sites, error and cancellation paths, the DuckDB
  and Postgres sibling of a repository (`src/repositories/<name>.py` and
  `<name>_pg.py`), the REST, CLI and MCP surfaces of one feature, the Jinja and
  React heads of one page, and the docs, changelog fragment and PR description
  that describe the behaviour. Name each occurrence with its file and line in
  that one comment.
- On a re-review, treat every line changed since the previous review as new
  code: check that a fix covers every occurrence of what it fixed and keeps
  every property of the code it replaced (error handling, cancellation,
  concurrency, the other backend or surface, the docs and PR description).
- Before finishing, check the classes that otherwise surface late:
  concurrency and interleaving (two writers, a lease lost mid-operation, a
  crash between two writes, a retry running twice); failure and refusal
  paths; authorization on every new route; both app-state backends; every
  user-facing surface; docs and config that claim something the code no
  longer does.
- Do not repeat a comment the author answered with a reasoned reply unless a
  later change to the code that reply is about invalidates it, or you have
  new evidence the reply missed.
