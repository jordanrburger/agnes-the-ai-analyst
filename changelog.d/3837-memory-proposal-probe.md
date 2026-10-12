### Internal
- `scripts/memory_proposal_probe.py` reads an instance's corporate-memory
  review queue with an admin's saved `agnes` token and GET requests only: each
  proposal's signal kinds, statements and latest check reason, the memory
  settings, the serving lanes, the memory jobs' result totals and the model
  calls their runs made by purpose and error. `--redact` drops text,
  `--dsn` adds the agent's decision reason over a read-only connection.
