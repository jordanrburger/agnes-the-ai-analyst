### Internal
- **`pr_next_step.py --watch` now wakes the agent on every state change**, so
  entering the merge queue is reported instead of passing silently, and a
  wait with a deadline (such as the merge queue's 60 minutes) is watched until
  it escalates instead of the watch giving up first. The 60-minute limit now
  applies only to a wait without a deadline (#4205).
