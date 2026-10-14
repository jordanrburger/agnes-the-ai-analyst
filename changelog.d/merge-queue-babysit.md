### Internal
- **Agents can babysit their own PRs through the merge queue.** The CI monitor
  never sees an ejection from the merge queue: CI there runs on temporary
  `gh-readonly-queue/` branches, so the PR head stays green while the queue
  removes the PR and turns auto-merge off. `scripts/ci/mq_triage.py own` lists
  the session user's PRs that are queued or were ejected, and `triage <N>`
  rebuilds the ejected group, reads the first real failures and classifies the
  ejection as `own_defect`, `caused_by_ahead`, `infra_crash`,
  `queue_conflict`, `flaky_single` or `unknown`, with the next step. The
  `merge-queue-babysit` skill runs it in a loop and acts on own PRs only.
