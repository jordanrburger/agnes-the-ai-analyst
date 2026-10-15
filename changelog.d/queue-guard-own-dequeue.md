### Internal
- **The merge queue re-entry guard no longer lets a PR through after its own
  dequeue.** The guard, the ejection re-test plan and the queue triage read the
  latest removal that is not a manual one, so the guard's own dequeue (or a
  person's) no longer hides the failed checks before it. A PR re-queued twice
  on its failing head is now taken out both times, its CI re-run plans the
  `ejection-retest`, and `merge-queue-babysit` acts on the real ejection instead
  of stopping at the manual removal.
