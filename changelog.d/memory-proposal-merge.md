### Added
- **One piece of knowledge waits in one memory proposal.** When the improvement run finds knowledge about
  the same task as an open proposal of the same domains and scope, such as a caveat to a join recipe, a
  model check combines it into that proposal, with the evidence of both, instead of opening a second one.
  Reviewers can also merge two waiting proposals of one domain and scope: **Merge into…** on the proposal
  page, `agnes admin memory proposals merge <keep> <other>` or `POST /api/memory/proposals/{id}/merge`. The
  kept proposal takes the combined statement, which the reviewer edits, and both evidence sets, and its
  checks run again; the other closes as **Merged** and is never approved or delivered. A curator merges
  only within their domains, and proposals of different domains or scopes are never merged. Behind the
  `memory_proposal_merge` switch, off by default.
