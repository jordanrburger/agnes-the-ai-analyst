### Internal
- **`pr_next_step.py` shows where a PR is in the merge queue** (position,
  queue length and entry state, in text and `--json`), and `--watch` wakes on
  queue movement that matters: an entry-state change, a worse position, or
  reaching the front. After the queue escalation a new `--watch` keeps waiting
  on the queue, so agents need no polling loop of their own (#4227).
