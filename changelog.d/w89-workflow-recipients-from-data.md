### Added
- **A workflow can contact the people a query finds.** A new `agnes.recipients`
  step runs the author's own query (a key column, an email or phone column, a
  name, and a `max`), and the rest of the workflow runs once for each person,
  for example a payment reminder to every customer with an overdue invoice.
  A person approves the whole list once per run before anyone is contacted,
  and every email or call still needs at least an agent's approval. A send may
  only address someone on that approved list. A list longer than the step's
  `max`, or the instance limit `workflows.recipients_max_per_run` (100 by
  default), stops the run before anyone is contacted. **Preview recipients**
  on the step, `agnes workflow recipients` and the `workflow_recipients_preview`
  tool show who would be contacted now, without sending anything. See
  [Workflows](/documentation/workflows).
