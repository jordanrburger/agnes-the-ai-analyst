### Added
- **Open questions and source gaps reach the curators of their domain.** Behind the
  `memory_curator_routing` switch (off by default): a question or source gap with no
  domain gets a suggested one, from the source gaps found in the same conversations or
  from the domain whose wording matches. Admins confirm suggestions one by one or in
  bulk, and a confirmed domain's curators see the question. Questions
  sort by how many people asked, then conversations, then how long they waited; entries
  that only state something is missing move to a Not questions view; look-alike
  questions and look-alike gaps are offered for merging as one cluster, keeping every
  count. Source gaps get Open, Resolved and Dismissed status, Resolve for a gap that
  needs a fix at the source, Dismiss, a domain an admin sets, and the questions each gap
  would answer. New `agnes admin memory gaps` commands and `/api/memory/source-gaps`
  routes. See [Corporate memory](/documentation/admin-guide).
