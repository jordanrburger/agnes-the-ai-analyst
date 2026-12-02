### Internal
- **Brain Score: answering as a persona, and the run and read APIs.** A chat session can be bound
  to a Brain Score attempt and then answers as the persona viewed by the admin who started it:
  that person's data access, admin powers off, read-only at every tool and passthrough, audited
  as the initiator and kept out of usage, harvest and view-as reads. Admins can price, start and
  cancel a run, read its grid and attempts, decide drift and compare runs over
  `/api/admin/brain-score`, `agnes brain-score run|runs|compare|drift`, and the read-only MCP
  tools `brain_score_sets_list`, `brain_score_run_show` and `brain_score_compare`. The run job
  that asks the questions follows in a later change.
